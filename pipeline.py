"""Local portrait pipeline with optional, explicitly requested Ark edge repair."""
import sys
from pathlib import Path

LAB = Path(__file__).resolve().parent.parent / "mirafans-five-view-lab"
sys.path.insert(0, str(LAB))
from render import MergedStudio
from portrait import decode, PhotoError
from layout import W, H, measure, plan_group
from extension import project, restore, check_garment, padded_bottom, missing_shoulder
from subject_edges import refine_hair, subject_matte
from hair_contour import natural_hair
from edges import edge_aware, composite
from portrait_color import source_rgb, protect_skin, png_bytes, jpeg_bytes
import cv2
import ark_fill
from ark_access import ArkFailure
import numpy as np


def check_plans(plans, photo_count):
    if not isinstance(plans,list) or len(plans)!=photo_count:
        raise PhotoError("本组参考位置有误，请重新选择。")
    if any(not isinstance(p,dict) or type(p.get("front"))!=bool for p in plans):
        raise PhotoError("请核对正脸。")
    # A single clearly turned view can be aligned without a separate frontal reference.
    if photo_count > 1 and sum(p["front"] for p in plans) != 1:
        raise PhotoError("每组需要一张正脸。")


def original_view(engine, data, white, beauty):
    """Use the whole upright photo. No head anchors, crop, padding or extension."""
    original=decode(data)
    h,w=original.shape[:2]
    scale=H/max(w,h)
    size=(max(1,round(w*scale)),max(1,round(h*scale)))
    face=alpha=None
    if white or beauty:
        face=engine.face(original)
        alpha,_=subject_matte(engine,original,face,white)
        alpha=cv2.resize(alpha,size,interpolation=cv2.INTER_LINEAR)
    rgb=cv2.resize(original,size,interpolation=cv2.INTER_AREA if scale<1 else cv2.INTER_CUBIC)
    return source_rgb(rgb,data),alpha,face,scale


def process_original(engine, data, options):
    with engine.matting_gate:
        rgb,alpha,face,scale=original_view(engine,data,options["white"],options["beauty"])
    h,w=rgb.shape[:2]
    report={"colorSpace":"sRGB", "box":[0,0,1,1], "size":[w,h], "marks":[], "note":""}
    # These hints are only used by optional hair refinement, never to place the image.
    if face:
        report["frame"]=[max(0.,face.y-.3*face.height)*scale,face.eyes*scale,
                         min(h,(face.y+face.height)*scale)]
    if options["white"]:
        with engine.matting_gate:
            alpha=protect_skin(engine,rgb,edge_aware(rgb,alpha))
            rgb=composite(rgb,alpha)
    report["beauty"]=False
    if options["beauty"]:
        rgb,finish=engine.beauty.apply(rgb,alpha,face.move(0,0,scale) if face else None,
                                       face.height if face else 0.)
        report["beauty"]=finish!="crop"
        report["note"]="未能定位皮肤 · 已跳过美颜" if finish=="crop" else "轻美颜"
    image,thumb=encode_pair(rgb)
    return image,thumb,report


def process(engine, data, options, plan, cloud_edit=None):
    if not options["align"]:
        return process_original(engine,data,options)
    if isinstance(plan,PhotoError):
        raise plan
    white, beauty, fill = options["white"],options["beauty"],options["fill"]
    cloud = fill and options.get("cloud", False)
    note=[]
    image=decode(data) if cloud or plan.joined is None else plan.joined
    face=plan.face
    k=plan.scale
    box=[-plan.dx/(plan.w*k),-plan.dy/(plan.h*k),W/(plan.w*k),H/(plan.h*k)]
    aligned=face.move(plan.dx/k,plan.dy/k,k) if face else None
    pad=padded_bottom(image) if white and plan.joined is None else 0
    warning=missing_shoulder(plan,pad)
    if warning:
        note.append(warning)
    # Pick the route from the confirmed settings, never from whether an API
    # callback is available or happened to return a usable result.
    if cloud:
        rgb,matte=ark_fill.original_canvas(image,plan)
        marks=[]
    else:
        rgb,matte,marks=project(image,plan,white)
    if np.count_nonzero(matte>.35)<500:
        raise PhotoError("未能定位主体，请更换清晰的单人照片。")
    rgb=source_rgb(rgb, data)
    if white:
        with engine.matting_gate:
            matte=protect_skin(engine, rgb, edge_aware(rgb,matte))
            rgb=composite(rgb,matte)
    cloud_done = False
    cloud_notice = ""
    areas = list(ark_fill.hair_regions(plan)) + list(ark_fill.garment_regions(plan, pad))
    if cloud and not plan.front:
        try:
            if areas:
                if cloud_edit is None:
                    raise ArkFailure("Seedream 当前不可用。")
                rgb, matte, lines = ark_fill.repair(engine, cloud_edit, rgb, matte, plan, aligned, areas, white)
                marks.extend(lines)
                cloud_done = True
                note.append("Seedream 5.5 补全 · 请复核")
            else:
                note.append("仅对齐")
        except ArkFailure as exc:
            cloud_notice = str(exc)
        except Exception as exc:
            print("Cloud completion:", type(exc).__name__, flush=True)
            cloud_notice = "云端修补未完成，未自动重试。"
        if cloud_notice:
            note.append(cloud_notice + "未补全，请复核。")
    elif fill and not plan.front and areas:
        weight,_,lines=ark_fill.repair_weights(areas,aligned,plan)
        rgb,matte,repaired=restore(engine,rgb,matte,weight,white)
        if repaired:
            marks.extend(line for line in lines if line not in marks)
            note.append("本地补全 · 请复核")
        else:
            note.append("本地未补全 · 请检查边缘")
    elif not cloud and plan.used:
        note.append("参考图补全")
    elif fill:
        note.append("正脸锁定" if plan.front else "仅对齐")
    elif areas:
        note.append("等比对齐 · 请检查边缘")
    if not check_garment(matte):
        note.append("请检查衣服边缘")
    applied_beauty=False
    if beauty and not (fill and plan.front):
        rgb,finish=engine.beauty.apply(rgb,matte,aligned,face.height if face else 0.)
        applied_beauty=finish!="crop"
        note.append("未能定位皮肤 · 已跳过美颜" if finish=="crop" else "轻美颜")
    image, thumb = encode_pair(rgb)
    # Only garment requests may touch exposed skin below the chin. A side
    # marker alone can also mean that only the back of the head was repaired.
    skin_cuts = [[side, int(seam), int(first)] for side, seam, first, _, subject in areas
                 if "头发" not in subject] if cloud_done else []
    return image, thumb, {"colorSpace":"sRGB", "uniform":True, "box": [round(float(v),7) for v in box],
                          "arkDone":cloud_done, "arkNotice":cloud_notice,
                          "skinCuts":skin_cuts, "beauty":applied_beauty,
                          "marks":marks, "note":" · ".join(note),
                          "frame":[round(float(y*k+plan.dy),1) for y in (plan.top,plan.eye,plan.chin)]}


def encode_pair(rgb, standard=True):
    h,w=rgb.shape[:2]
    ratio=min(252/w,336/h)
    thumb = cv2.resize(rgb, (max(1,round(w*ratio)),max(1,round(h*ratio))), interpolation=cv2.INTER_AREA)
    return png_bytes(rgb, standard), jpeg_bytes(thumb, standard)


def finish_portrait(engine,rgb,prior):
    """Add a single beauty pass to an already completed sRGB image."""
    with engine.matting_gate:
        face=engine.face(rgb)
        alpha=engine.segment(rgb)
    matte=cv2.resize(alpha,rgb.shape[1::-1],interpolation=cv2.INTER_LINEAR)
    rgb,mode=engine.beauty.apply(rgb,matte,face,face.height if face else 0.)
    report=dict(prior,reused=True,kept=False,beauty=mode!="crop")
    report.pop("hair",None)
    if report.pop("tone",None):
        # The selected tone is baked into this input. The source group still
        # owns its reversible pair, and this version must not correct it twice.
        report["toneSkipped"]=True
    report["note"]="沿用补全 · "+("未能定位皮肤，已跳过美颜" if mode=="crop" else "轻美颜")
    return (*encode_pair(rgb),report)


def process_hair(engine, root, index, job):
    """Rebuild only the guide. The existing, unmodified PNG supplies all colours."""
    report = job["items"][index]
    base = decode((root/f"{index}.png").read_bytes())
    standard = report.get("colorSpace") == "sRGB"
    w,h = report.get("size", (W,H))
    if base.shape[:2] != (h,w):
        raise PhotoError("成片尺寸不匹配，请从原图重做。")
    top, eye, chin = report.get("frame") or (.12*h, .42*h, .65*h)
    unit = max(100., .7*(chin-top)+.30*(chin-eye)/.472)
    with engine.matting_gate:
        if report.get("size"):
            guide,alpha,_,scale=original_view(engine,(root/f"{index}.src").read_bytes(),True,False)
        elif job["options"].get("cloud") or report.get("marks") or not report.get("box") or not report.get("uniform"):
            # Never rebuild a Seedream guide through the local stretching path.
            guide, scale = base, 1.
            alpha = cv2.resize(engine.segment(base), (W,H), interpolation=cv2.INTER_LINEAR)
        else:
            data = (root/f"{index}.src").read_bytes()
            front = bool(job.get("plans") and job["plans"][index]["front"])
            plan = measure(engine, data, front, False, True)
            # Recover the actual group transform. Reframing the single image
            # would move the contour relative to the already reviewed face.
            x, y, width, height = report["box"]
            scale = plan.scale = W/(width*plan.w)
            plan.dx, plan.dy = -x*W/width, -y*H/height
            guide = decode(data)
            guide, alpha, _ = project(guide, plan, True)
            if standard:
                guide = source_rgb(guide, data)
        alpha = refine_hair(guide, alpha, chin+.38*unit, scale)
        alpha = edge_aware(guide, alpha)
        parts = engine.beauty._skin_parts(base)
    result = natural_hair(base, alpha, parts, chin, unit)
    return None if result is None else encode_pair(result, standard)
