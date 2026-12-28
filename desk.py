"""Loopback desktop queue. Only confirmed Seedream jobs can send images to Ark."""
import concurrent.futures
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import struct
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

ORIGINAL_ENV = {k:v for k,v in os.environ.items() if k != "OPENAI_API_KEY"}
from pipeline import MergedStudio, PhotoError, check_plans, process, plan_group, process_hair, encode_pair, finish_portrait
from skin_tone import match_fill_skin
from PIL import Image, UnidentifiedImageError
from portrait_color import result_bytes, source_rgb
from portrait import decode
import ark_access

HOME = Path(__file__).resolve().parent
SITE, CACHE = HOME/"site", HOME/".queue"
PORT = 4025
HOST = f"127.0.0.1:{PORT}"
TOKEN = secrets.token_hex(32)
MAX = 20*1024*1024
LOCK = threading.Condition()
EXPORT = threading.Lock()
PICKER = threading.Lock()
ARK_SLOT = threading.Lock()
FILES = {"index.html":"text/html; charset=utf-8", "app.js":"text/javascript; charset=utf-8",
         "desk.css":"text/css; charset=utf-8", "fuguang.png":"image/png", "fuguang.ico":"image/x-icon",
         "locate.js":"text/javascript", "portrait.js":"text/javascript"}
for path in (SITE/"vision").iterdir():
    if path.suffix in (".js",".mjs",".tflite",".wasm",".task"):
        FILES["vision/"+path.name] = {".js":"text/javascript",".mjs":"text/javascript",
                                       ".wasm":"application/wasm"}.get(path.suffix, "application/octet-stream")
jobs = {}
version = 1
folder = ""
sequence = 0


def atomic(path, data):
    temp = path.with_suffix(path.suffix+".writing")
    temp.write_bytes(data)
    temp.replace(path)


def packed(value):
    return json.dumps(value, ensure_ascii=False, separators=(",",":")).encode("utf-8")


def changed(job=None):
    global version
    if job:
        atomic(CACHE/job["id"]/"job.json", packed(job))
    version += 1
    LOCK.notify_all()


def recover():
    global folder, sequence
    CACHE.mkdir(exist_ok=True)
    if (CACHE/"folder.txt").is_file():
        folder = (CACHE/"folder.txt").read_text(encoding="utf-8")
    for path in CACHE.glob("*/job.json"):
        if not re.fullmatch("[a-f0-9]{32}", path.parent.name):
            continue
        try:
            job = json.loads(path.read_bytes())
            if job["id"] != path.parent.name:
                continue
            # Before the alignment switch every saved group used automatic framing.
            if job["state"] != "hidden":
                job["options"].setdefault("align", True)
            if job["state"] == "running":
                job["state"] = "waiting"
            if job.get("hairTask"):
                job["hairTask"]["status"] = "waiting"
            jobs[job["id"]] = job
            sequence = max(sequence,job["number"])
        except (ValueError, OSError, KeyError):
            print("One queue record requires manual recovery.",flush=True)


def view(job):
    public={k:v for k,v in job.items() if k not in ("plans","priority","arkKeyId","arkSent","framing","finish")}
    plans=job.get("plans")
    if (isinstance(plans,list) and len(plans)==len(job["types"]) and
            all(isinstance(p,dict) and type(p.get("front")) is bool for p in plans)):
        public["frontIndex"]=next((i for i,p in enumerate(plans) if p["front"]),-1)
    return public


def state(since):
    with LOCK:
        if since == str(version):
            LOCK.wait_for(lambda:since != str(version), timeout=15)
        visible = sorted((j for j in jobs.values() if j["state"] != "hidden"), key=lambda j:j["priority"])
        return packed({"version":version,"folder":folder,"jobs":[view(j) for j in visible],
                       "arkConfigured":bool(ark_access.key_id()),"now":time.time()})


def validate_edits(meta, photo_count):
    options = meta.get("options")
    if isinstance(options,dict):
        options = {"hair":False, "align":True, "cloud":False, "reference":False, **options}
    if not isinstance(options,dict) or set(options) != {"white","align","beauty","fill","hair","cloud","reference"} or not all(
            type(v) is bool for v in options.values()):
        raise PhotoError("处理选项有误，请重新选择。")
    if options["hair"] and not options["white"]:
        raise PhotoError("请先开启抠白底，再选择发丝优化。")
    if options["fill"] and not options["align"]:
        raise PhotoError("保留原构图时不扩图，请先开启自动对齐再选择形象补全。")
    if options["cloud"] and not options["fill"]:
        raise PhotoError("使用 Seedream 前请开启形象补全。")
    if options["reference"] and (not options["cloud"] or photo_count < 2):
        raise PhotoError("仅多张照片的云端补全可附正脸参考。")
    plans = meta.get("plans") if options["fill"] else None
    if options["fill"]:
        check_plans(plans, photo_count)
    return options, plans


def ark_binding(options):
    if not options["cloud"]:
        return {}
    tag = ark_access.key_id()
    if not tag:
        raise PhotoError("请在「API 设置」中保存火山方舟 API Key，或改用本地补全。")
    return {"arkKeyId": tag, "arkSent": []}


def image_header(path):
    try:
        with Image.open(path,formats=["JPEG","PNG","WEBP"]) as photo:
            if min(photo.size) < 100 or photo.width*photo.height > 48_000_000 or getattr(photo,"is_animated",False):
                raise PhotoError("请使用静态单人照，短边至少 100 像素，总像素不超过 4800 万。")
            return {"JPEG":"image/jpeg","PNG":"image/png","WEBP":"image/webp"}[photo.format]
    except (OSError, Image.DecompressionBombError, UnidentifiedImageError, SyntaxError):
        raise PhotoError("照片无法读取，请检查 JPG、PNG 或 WebP 文件。") from None


def submit(stream, length):
    global sequence
    if length < 7:
        raise PhotoError("请至少添加一张照片。")
    header = stream.read(4)
    if len(header) != 4:
        raise PhotoError("上传中断。")
    count = struct.unpack(">I",header)[0]
    if not 2 <= count <= 262144 or count + 4 >= length:
        raise PhotoError("照片清单不完整。")
    meta = json.loads(stream.read(count))
    if not isinstance(meta,dict):
        raise PhotoError("照片清单不完整。")
    sizes = meta.get("sizes")
    if not isinstance(sizes,list) or not sizes or any(type(n)!=int or n<=0 or n>MAX for n in sizes):
        raise PhotoError("请添加有效照片，每张最多 20 MB。")
    if sum(sizes)+4+count != length:
        raise PhotoError("本组上传不完整，请重新添加。")
    options, plans = validate_edits(meta, len(sizes))
    key = meta.get("id")
    if not isinstance(key,str) or not re.fullmatch("[0-9a-f]{32}",key):
        raise PhotoError("请重新添加本组。")
    if shutil.disk_usage(CACHE).free < sum(sizes)+256*1024**2:
        raise PhotoError("工作台所在磁盘剩余空间不足，请先腾出空间。")
    temp = CACHE/("upload-"+secrets.token_hex(12))
    temp.mkdir()
    try:
        kinds = []
        for i, size in enumerate(sizes):
            file = temp/f"{i}.src"
            with file.open("xb") as buffer:
                remaining = size
                while remaining:
                    chunk = stream.read(min(1024**2,remaining))
                    if not chunk:
                        raise PhotoError("照片上传中断。")
                    remaining -= len(chunk)
                    buffer.write(chunk)
            kinds.append(image_header(file))
        with LOCK:
            if key in jobs:
                return {"id":key}
            sequence += 1
            job = dict(id=key,number=sequence,created=time.time(),priority=time.time_ns(),options=options,
                       plans=plans,types=kinds,items=[None]*len(sizes),state="waiting",revision=1,elapsed=0,
                       **ark_binding(options))
            atomic(temp/"job.json", packed(job))
            temp.rename(CACHE/key)
            jobs[key]=job
            changed()
            return {"id":key}
    finally:
        # Only the temporary spool created by this request, never a selected source.
        if temp.is_dir():
            shutil.rmtree(temp,ignore_errors=True)


def copy_cached(root, temp, name, target=None):
    source=root/name
    dest=temp/(target or name)
    if not source.is_file() or source.is_symlink() or source.resolve().parent!=root:
        raise PhotoError("缺少本组缓存，请重新选择原片。")
    # Originals are immutable and edits are published by atomic replacement.
    # Each link survives clearing the other group. Copy on non-NTFS volumes.
    try:
        os.link(source,dest)
    except OSError:
        shutil.copyfile(source,dest)


def continue_group(key,meta):
    """Fork a reviewable version without overwriting the original review or export."""
    global sequence
    child=meta.get("id")
    if not isinstance(child,str) or not re.fullmatch("[0-9a-f]{32}",child) or child==key:
        raise PhotoError("请重新打开继续处理窗口。")
    with EXPORT:
        with LOCK:
            previous=jobs.get(child)
            if previous:
                if previous.get("parentId")==key:
                    return {"id":child,"number":previous["number"]}
                raise PhotoError("版本已变化，请重新选择。")
            source=check_job(key,meta,("saved","review"))
            count=len(source["types"])
            targets=meta.get("targets")
            if (not isinstance(targets,list) or not targets or len(targets)>count or
                    any(type(i) is not int or not 0<=i<count for i in targets) or
                    len(set(targets))!=len(targets)):
                raise PhotoError("请勾选要继续处理的照片。")
            options,plans=validate_edits(meta,count)
            binding=ark_binding(options)
            targets=set(targets)
            if plans and all(plans[i]["front"] for i in targets):
                raise PhotoError("所选照片是锁定的正脸，请选择需要补全的侧面照片。")
        root=CACHE/key
        if root.is_symlink() or root.resolve().parent!=CACHE.resolve():
            raise PhotoError("缓存位置异常，请重新添加原片。")
        if shutil.disk_usage(CACHE).free < 256*1024**2:
            raise PhotoError("工作室所在磁盘剩余空间不足。")
        temp=CACHE/("upload-"+secrets.token_hex(12))
        temp.mkdir()
        try:
            items=[None]*count
            framing=[]
            finish={}
            for i,report in enumerate(source["items"]):
                copy_cached(root,temp,f"{i}.src")
                framing.append(report.get("box") if options["align"] and not report.get("size") else None)
                white=report.get("white",source["options"]["white"])
                beauty=report.get("beauty",source["options"]["beauty"])
                if i in targets:
                    # An additional cosmetic pass can keep the completed geometry.
                    # A new fill always starts at the cached camera exposure.
                    completed=report.get("arkDone") or (report.get("uniform") and report.get("marks"))
                    if (not completed or options["fill"] or not options["align"] or
                            white!=options["white"] or (beauty and not options["beauty"])):
                        continue
                    if options["beauty"] and not beauty:
                        suffix=".tone" if report.get("tone") else ""
                        copy_cached(root,temp,f"{i}{suffix}.png",f"{i}.prior.png")
                        finish[str(i)]=report
                        continue
                # Snapshot the original pair and all active reversible variants.
                items[i]=dict(report,kept=i not in targets,white=white,beauty=beauty)
                if i in targets:
                    items[i]["reused"]=True
                    if not options["hair"]:
                        items[i].pop("hair",None)
                suffixes=[""]
                if items[i].get("hair"):
                    suffixes.append(".hair")
                if report.get("tone"):
                    suffixes.extend([s+".tone" for s in suffixes])
                for suffix in suffixes:
                    for ext in ("png","jpg"):
                        copy_cached(root,temp,f"{i}{suffix}.{ext}")
            with LOCK:
                check_job(key,meta,("saved","review"))
                if child in jobs:
                    raise PhotoError("本组已入队，请核对列表。")
                sequence+=1
                job=dict(id=child,number=sequence,created=time.time(),priority=time.time_ns(),
                         parentId=key,fromNumber=source["number"],targets=sorted(targets),
                         options=options,plans=plans,types=list(source["types"]),items=items,
                         framing=framing,finish=finish,state="waiting",revision=1,elapsed=0,**binding)
                atomic(temp/"job.json",packed(job))
                temp.rename(CACHE/child)
                jobs[child]=job
                changed()
                return {"id":child,"number":job["number"]}
        finally:
            if temp.is_dir():
                shutil.rmtree(temp,ignore_errors=True)


def cloud_editor(job, index):
    if not job["options"].get("cloud") or job["plans"][index]["front"]:
        return None

    def reserve():
        with LOCK:
            sent = job.setdefault("arkSent", [])
            if index in sent:
                raise ark_access.ArkFailure("上次调用结果未确认，已跳过重复请求。")
            sent.append(index)
            changed(job)

    def send(canvas, prompt):
        # Never hold the queue, export or matting locks during HTTP.
        with ARK_SLOT:
            reference = None
            if job["options"].get("reference"):
                front = next(i for i,p in enumerate(job["plans"]) if p["front"])
                data = (CACHE/job["id"]/f"{front}.src").read_bytes()
                reference = source_rgb(decode(data), data)
                prompt += "图2仅作发型、发色和同款服装参考，不使用图2的肤色或光照，不改变图1人物的角度、表情和构图。"
            return ark_access.generate(canvas, reference, prompt, job.get("arkKeyId"), reserve)

    return send


def write_tone(root, index, rgb, hair=False):
    suffix = ".hair.tone" if hair else ".tone"
    png, jpg = encode_pair(rgb)
    atomic(root/f"{index}{suffix}.png", png)
    atomic(root/f"{index}{suffix}.jpg", jpg)


def combine_hair_tone(root, index):
    # Apply only the changed skin pixels to the independently reversible hair edit.
    base = decode((root/f"{index}.png").read_bytes())
    tone = decode((root/f"{index}.tone.png").read_bytes())
    hair = decode((root/f"{index}.hair.png").read_bytes()).copy()
    mask = (tone != base).any(axis=2) & (hair == base).all(axis=2)
    hair[mask] = tone[mask]
    write_tone(root, index, hair, hair=True)


def make_tone(engine, root, index, report):
    base = decode((root/f"{index}.png").read_bytes())
    corrected = match_fill_skin(engine, base, report)
    if corrected is None:
        return False
    write_tone(root, index, corrected)
    return True


def item(engine, job, index, plan):
    root = CACHE/job["id"]
    try:
        prior=job.get("finish",{}).get(str(index))
        if prior:
            rgb=decode((root/f"{index}.prior.png").read_bytes())
            image,thumb,report=finish_portrait(engine,rgb,prior)
        else:
            image, thumb, report = process(engine,(root/f"{index}.src").read_bytes(),job["options"],plan,
                                           cloud_editor(job, index))
        report["white"]=job["options"]["white"]
        atomic(root/f"{index}.png", image)
        atomic(root/f"{index}.jpg", thumb)
        if not prior and report.get("arkDone") and report.get("skinCuts"):
            try:
                if make_tone(engine, root, index, report):
                    report["tone"] = True
                else:
                    report["toneSkipped"] = True
            except Exception as exc:
                # A local colour check must never discard a paid result or queue a retry.
                print("Skin tone:", type(exc).__name__, flush=True)
                report["toneRetry"] = True
        return report
    except PhotoError as err:
        return {"error":str(err)}
    except Exception as err:
        print("Photo processing:",type(err).__name__, flush=True)
        return {"error":"这张处理失败，请检查磁盘空间或换图重试。"}


def work(engine):
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        while True:
            with LOCK:
                LOCK.wait_for(lambda:any(j["state"]=="waiting" for j in jobs.values()))
                job = min((j for j in jobs.values() if j["state"]=="waiting"),key=lambda j:j["priority"])
                job.update(state="running",started=time.time())
                changed(job)
            if job["options"]["align"]:
                views=plan_group(engine,CACHE/job["id"],job)
            else:
                views=[None]*len(job["items"])
            tasks={pool.submit(item,engine,job,i,views[i]):i for i,v in enumerate(job["items"]) if not v or v.get("error")}
            for future in concurrent.futures.as_completed(tasks):
                result=future.result()
                with LOCK:
                    job["items"][tasks[future]]=result
                    changed(job)
            del views, tasks
            with LOCK:
                job["elapsed"] = round(time.time()-job["started"],2)
                job["state"] = "failed" if any("error" in v for v in job["items"]) else "review"
                if job["state"] == "review" and job["options"].get("hair"):
                    indices=[i for i,v in enumerate(job["items"]) if not v.get("kept") and not v.get("hair")]
                    if indices:
                        prepare_hair(job,indices)
                changed(job)


def guarded_work(engine):
    while True:
        try:
            work(engine)
        except Exception as exc:
            print("Worker interrupted:",type(exc).__name__, flush=True)
            with LOCK:
                for job in jobs.values():
                    if job["state"]=="running":
                        job["state"]="failed"
                        job["items"]=[i or {"error":"队列暂时中断，请重试。"} for i in job["items"]]
                changed()
            time.sleep(2)


def choose():
    global folder
    if not PICKER.acquire(False):
        raise PhotoError("已有选择窗口，请在桌面选择总目录。")
    try:
        result = subprocess.run([sys.executable,"-I","-B",str(HOME/"choose_folder.py"),folder],
                                stdin=subprocess.DEVNULL, capture_output=True, env=ORIGINAL_ENV,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            raise PhotoError("打开目录选择器失败，请检查Windows PowerShell 是否可用。")
        value=result.stdout.decode("utf-8").strip()
        if not value:
            return {"cancelled":True}
        directory=Path(value).resolve(strict=True)
        if not directory.is_dir() or directory.is_relative_to(CACHE):
            raise PhotoError("请选择工作缓存以外的总目录。")
        with EXPORT, LOCK:
            atomic(CACHE/"folder.txt",str(directory).encode("utf-8"))
            folder=str(directory)
            changed()
            return {"folder":folder}
    finally:
        PICKER.release()


def check_job(key,meta,states):
    job=jobs.get(key)
    if job and job.get("hairTask"):
        raise PhotoError("本组发丝优化正在后台进行，完成后即可操作。")
    if not job or job["state"] not in states or job.get("revision")!=meta.get("revision"):
        raise PhotoError("本组状态已变化，请刷新后再操作。")
    return job


def media_files(job, index, ext):
    # All previews and the download resolve the same pair of files.
    suffix = ".hair" if ext != "src" and job["items"][index].get("hair") else ""
    if ext != "src" and job["items"][index].get("tone"):
        suffix += ".tone"
    root = CACHE/job["id"]
    legacy = ext != "src" and job["items"][index].get("colorSpace") != "sRGB"
    return root/f"{index}{suffix}.{ext}", root/f"{index}.src" if legacy else None


def prepare_hair(job, indices):
    # The review card stays usable while this independent, durable task runs.
    job.pop("hairNotice", None)
    job["hairTask"] = dict(status="waiting", queued=time.time(), indices=indices,
                           done=0, total=len(indices), skipped=[])


def publish_review(job):
    # Caller holds LOCK. Never publish a selection before its files exist.
    changed(job)
    jobs[job["id"]] = job


def tone_action(key, meta):
    index, enable = meta.get("target"), meta.get("enabled")
    with EXPORT:
        with LOCK:
            job = check_job(key, meta, ("review",))
            if type(index) is not int or not 0 <= index < len(job["items"]) or type(enable) is not bool:
                raise PhotoError("请选择一张待审查的补全照片。")
            report = job["items"][index]
            if not report.get("arkDone") or report.get("colorSpace") != "sRGB":
                raise PhotoError("仅可校正已用 Seedream 补全的照片。")
            if bool(report.get("tone")) == enable:
                return {"ok":True}
        root = CACHE/key
        if enable:
            # Only an explicit undo indicates a cached variant for this revision.
            cached = report.get("tone") is False and all(
                (root/f"{index}.tone.{ext}").is_file() for ext in ("png", "jpg"))
            if not cached and not make_tone(engine, root, index, report):
                raise PhotoError("未检测到明确的肤色分界，已保留原成片。")
            if report.get("hair"):
                combine_hair_tone(root, index)
        with LOCK:
            job = check_job(key, meta, ("review",))
            items = list(job["items"])
            items[index] = dict(report, tone=enable)
            items[index].pop("toneRetry", None)
            publish_review(dict(job, items=items, revision=job["revision"]+1))
            return {"ok":True}


def hair_action(key, meta):
    target, enable = meta.get("target"), meta.get("enabled")
    with EXPORT, LOCK:
        job = check_job(key, meta, ("review",))
        if type(enable) is not bool:
            raise PhotoError("发丝优化仅用于待审查的白底成片。")
        count = len(job["items"])
        if target == "all":
            indices = range(count)
        elif type(target) is int and 0 <= target < count:
            indices = [target]
        else:
            raise PhotoError("请选择要处理的照片。")
        indices = [i for i in indices if job["items"][i].get("white",job["options"]["white"])]
        if not indices:
            raise PhotoError("发丝优化仅用于待审查的白底成片。")
        indices = [i for i in indices if bool(job["items"][i].get("hair")) != enable]
        if indices:
            job = dict(job)
            if enable:
                prepare_hair(job, indices)
            else:
                items = list(job["items"])
                for i in indices:
                    items[i] = dict(items[i], hair=False)
                job.update(items=items, revision=job["revision"]+1)
                job.pop("hairNotice", None)
            publish_review(job)
        return {"accepted":bool(job.get("hairTask")), "version":version}


def next_hair():
    waiting = (j for j in jobs.values() if j.get("hairTask") and j["state"] == "review")
    return min(waiting, key=lambda j:j["hairTask"]["queued"], default=None)


def run_hair(engine, job):
    # Only this worker processes hair tasks. No queue or export lock is held
    # during model calls. Commit both files before recording a checkpoint.
    root = CACHE/job["id"]
    task = job["hairTask"]
    with LOCK:
        task["status"] = "running"
        changed(job)
    for i in task["indices"][task["done"]:]:
        png, jpg = root/f"{i}.hair.png", root/f"{i}.hair.jpg"
        skipped = False
        # An explicit False represents a reverted pair for this exact base.
        if job["items"][i].get("hair") is not False or not (png.is_file() and jpg.is_file()):
            pair = process_hair(engine, root, i, job)
            if pair is None:
                skipped = True
            else:
                atomic(png, pair[0])
                atomic(jpg, pair[1])
        if not skipped and job["items"][i].get("tone"):
            combine_hair_tone(root, i)
        with LOCK:
            if skipped:
                task["skipped"].append(i)
            task["done"] += 1
            changed(job)
    with LOCK:
        items = list(job["items"])
        skipped = set(task["skipped"])
        for i in task["indices"]:
            if i not in skipped:
                items[i] = dict(items[i], hair=True)
        result = dict(job, items=items, revision=job["revision"]+1)
        result.pop("hairTask")
        if skipped:
            numbers = "、".join(str(i+1) for i in sorted(skipped))
            result["hairNotice"] = "第 "+numbers+" 张未识别到清晰发缘，已保留原成片。"
        publish_review(result)


def hair_work(engine):
    while True:
        with LOCK:
            job = LOCK.wait_for(next_hair)
        try:
            run_hair(engine, job)
        except Exception as exc:
            print("Hair optimization:", type(exc).__name__, flush=True)
            with LOCK:
                # A failed pass must not strand the group or replace its last preview.
                result = dict(job, revision=job["revision"]+1,
                              hairNotice="发丝优化未完成，已保留上次成片，可点击重试。")
                result.pop("hairTask", None)
                try:
                    publish_review(result)
                except OSError:
                    # The previous on-disk checkpoint can be resumed at next startup.
                    jobs[job["id"]] = result
                    changed()


def export(key,meta):
    with EXPORT:
        with LOCK:
            job=check_job(key,meta,("review","saved"))
            if job["state"]=="saved":
                return {"saved":job["saved"]}
            if not folder or folder!=meta.get("folder"):
                raise PhotoError("总目录已变化，请核对后重新确认。")
            if meta.get("confirmed") is not True or not job["items"] or len(job["items"])!=len(job["types"]) or not all(
                    v and "error" not in v for v in job["items"]):
                raise PhotoError("请先查看并确认本组全部成片。")
            name=meta.get("name","").strip()
            if (not name or len(name)>72 or re.search(r'[<>:"/\\|?*\x00-\x1f]',name)
                    or name.endswith(".") or re.fullmatch(r"(?i)(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?",name)):
                raise PhotoError("请换一个有效的子文件夹名称。")
            root=Path(folder)
        if not root.is_dir():
            raise PhotoError("找不到已选总目录，请重新选择。")
        # Only write after explicit confirmation. Windows renames never replace existing folders.
        temp=root/(".mira-"+secrets.token_hex(12))
        temp.mkdir(exist_ok=False)
        try:
            for i in range(len(job["types"])):
                source,original=media_files(job,i,"png")
                target=temp/f"{i+1:02}.png"
                if original is None:
                    shutil.copyfile(source,target)
                    expected=source.stat().st_size
                else:
                    # Older workbench versions wrote camera RGB without the profile.
                    data=result_bytes(source,original)
                    target.write_bytes(data)
                    expected=len(data)
                if not expected or target.stat().st_size!=expected:
                    raise PhotoError("成片未完整写入，请检查磁盘空间。")
            for n in range(1,10000):
                dest=root/(name if n==1 else f"{name} ({n})")
                if dest.exists():
                    continue
                try:
                    temp.rename(dest)
                    break
                except FileExistsError:
                    continue
            else:
                raise PhotoError("同名目录过多，请更换名称。")
        finally:
            if temp.is_dir():
                shutil.rmtree(temp,ignore_errors=True)
        with LOCK:
            job.update(saved=str(dest),state="saved")
            changed(job)
        return {"saved":str(dest)}


def update(action,key,meta):
    if action=="continue":
        return continue_group(key,meta)
    if action=="tone":
        return tone_action(key,meta)
    if action=="hair":
        return hair_action(key,meta)
    if action=="export":
        return export(key,meta)
    with EXPORT, LOCK:
        if action=="hide":
            job=check_job(key,meta,("waiting","failed","review","saved"))
            root = CACHE / key
            if root.is_symlink() or root.resolve().parent != CACHE.resolve():
                raise PhotoError("缓存路径异常，未清理。")
            # Only local copies in this exact batch, never a selected source or an export.
            for i in range(len(job["types"])):
                for ext in ("src", "png", "jpg", "prior.png", "hair.png", "hair.jpg", "tone.png", "tone.jpg",
                            "hair.tone.png", "hair.tone.jpg"):
                    (root / f"{i}.{ext}").unlink(missing_ok=True)
            number=job["number"]
            job.clear()
            job.update(id=key,number=number,state="hidden",priority=0)
            changed(job)
        elif action=="retry":
            job=check_job(key,meta,("failed",))
            job["items"]=[i if i and "error" not in i else None for i in job["items"]]
            job.update(state="waiting",priority=time.time_ns(),revision=job["revision"]+1)
            changed(job)
        elif action=="redo":
            job=check_job(key,meta,("review","failed"))
            options,plans=validate_edits(meta, len(job["types"]))
            binding = ark_binding(options)
            job.pop("arkSent", None)
            job.pop("arkKeyId", None)
            job.pop("framing", None)
            job.pop("finish", None)
            job.pop("targets", None)
            job.pop("hairNotice", None)
            job.update(options=options,plans=plans,items=[None]*len(job["types"]),state="waiting",
                       priority=time.time_ns(),revision=job["revision"]+1,elapsed=0,**binding)
            changed(job)
        elif action=="show":
            job=check_job(key,meta,("saved",))
            if not Path(job["saved"]).is_dir():
                raise PhotoError("文件夹已移动，请在资源管理器里查看。")
            os.startfile(job["saved"])
        else:
            raise PhotoError("未知操作。")
        return {"ok":True}


class Handler(BaseHTTPRequestHandler):
    timeout=60
    def log_message(self,*args):
        pass

    def send(self,code,data,kind="application/json; charset=utf-8",cookie=False):
        if isinstance(data,dict):
            data=packed(data)
        self.send_response(code)
        self.send_header("Content-Type",kind)
        self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","private,no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Cross-Origin-Resource-Policy","same-origin")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
                         "img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; "
                         "script-src 'self' 'wasm-unsafe-eval'; connect-src 'self' data:; object-src 'none'; form-action 'none'")
        if cookie:
            self.send_header("Set-Cookie","mira4025="+TOKEN+"; Path=/; HttpOnly; SameSite=Strict")
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass

    def allowed(self):
        return (self.headers.get("Host")==HOST and
                self.headers.get("Sec-Fetch-Site") in (None,"same-origin","none") and
                "mira4025="+TOKEN in self.headers.get("Cookie","").split("; "))

    def do_GET(self):
        url=urlsplit(self.path)
        path=url.path
        if self.headers.get("Host") != HOST:
            return self.send(403,{})
        if path=="/health":
            with LOCK:
                pending = sum(bool(j.get("hairTask")) for j in jobs.values())
            return self.send(200,{"service":"mira-five-queue-v1","ready":worker.is_alive() and hair_worker.is_alive(),
                                  "worker":worker.is_alive(),"gpu":engine.matte.gpu,"hair":"background-b",
                                  "hairWorker":hair_worker.is_alive(),"hairPending":pending,"color":"icc-srgb-v1"})
        if path in ("/","/index.html"):
            return self.send(200,(SITE/"index.html").read_bytes(),FILES["index.html"],cookie=True)
        if not self.allowed():
            return self.send(403,{"error":"请重新打开本机工作台。"})
        if path[1:] in FILES:
            return self.send(200,(SITE/path[1:]).read_bytes(),FILES[path[1:]])
        if path=="/api/state":
            return self.send(200,state(url.query.removeprefix("after=")))
        match=re.fullmatch(r"/media/([0-9a-f]{32})/(0|[1-9][0-9]{0,5})\.(src|jpg|png)",path)
        if match:
            key,index,ext=match.groups()
            with LOCK:
                job=jobs.get(key)
                if not job or job["state"]=="hidden" or int(index)>=len(job["types"]):
                    return self.send(404,{})
                value=job["items"][int(index)]
                if ext!="src" and (not value or "error" in value):
                    return self.send(404,{})
                file,original=media_files(job,int(index),ext)
                kind={"src":job["types"][int(index)],"jpg":"image/jpeg","png":"image/png"}[ext]
            try:
                return self.send(200,result_bytes(file,original),kind)
            except FileNotFoundError:
                pass
        self.send(404,{})

    def do_POST(self):
        if (not self.allowed() or self.headers.get("Origin")!="http://"+HOST
                or self.headers.get("X-Mira-Queue")!="1" or self.headers.get("Transfer-Encoding")):
            return self.send(403,{"error":"请从本机工作台操作。"})
        try:
            length=int(self.headers.get("Content-Length","0"))
            if self.path=="/api/add":
                return self.send(202,submit(self.rfile,length))
            if not 0<length<=262144:
                raise PhotoError("请求格式有误。")
            meta=json.loads(self.rfile.read(length))
            if not isinstance(meta,dict):
                raise PhotoError("请求格式有误。")
            if self.path=="/api/ark-key":
                if self.headers.get_content_type() != "application/json" or length > 2048:
                    raise PhotoError("请检查 API Key 格式。")
                with LOCK:
                    configured = bool(ark_access.configure(meta))
                    changed()
                return self.send(200,{"configured":configured})
            if self.path=="/api/folder":
                return self.send(200,choose())
            match=re.fullmatch(r"/api/(export|redo|retry|show|hide|hair|tone|continue)/([0-9a-f]{32})",self.path)
            if match:
                result=update(*match.groups(),meta)
                return self.send(202 if result.get("accepted") else 200,result)
            self.send(404,{})
        except (PhotoError, ark_access.ArkFailure) as exc:
            self.send(422,{"error":str(exc)})
        except OSError:
            self.send(500,{"error":"文件读写失败，请检查目录权限和可用空间。"})
        except Exception as exc:
            print("Request:",type(exc).__name__,flush=True)
            self.send(400,{"error":"请求未完成，请刷新后核对队列。"})


def claim_desktop_queue():
    # The desktop shortcut and the command launcher can overlap during model
    # loading. Only one server may recover and publish this local queue.
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes
    create = ctypes.WinDLL("kernel32", use_last_error=True).CreateMutexW
    create.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    create.restype = wintypes.HANDLE
    handle = create(None, False, r"Local\MiraFans.PortraitQueue.4025")
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        sys.exit(0)
    return handle  # Windows releases the handle at process exit.


if __name__=="__main__":
    queue_handle=claim_desktop_queue()
    with ThreadingHTTPServer(("127.0.0.1",PORT),Handler) as service:
        recover()
        engine=MergedStudio()
        worker=threading.Thread(target=guarded_work,args=(engine,),daemon=True)
        hair_worker=threading.Thread(target=hair_work,args=(engine,),daemon=True)
        worker.start()
        hair_worker.start()
        print("Mira queue ready",flush=True)
        service.serve_forever()
