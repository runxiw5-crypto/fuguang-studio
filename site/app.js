"use strict";
const $ = id => document.getElementById(id);
const pad = (n,len=2) => String(n).padStart(len,"0");
const label = j => "第 " + pad(j.number,3) + " 组";
const removalLabel = j => "移出"+label(j)+"（共 "+j.items.length+" 张）";
const media = (j,i,ext) => "/media/"+j.id+"/"+i+"."+ext+"?v="+j.revision;
const names = {white:"抠白底",align:"自动对齐",hair:"发丝优化",beauty:"轻美颜",fill:"形象补全"};
const defaults = () => ({white:true,align:true,hair:false,beauty:false,fill:false});
const settingsText = options => Object.keys(names).filter(k=>options[k])
  .map(k=>k==="fill"&&options.cloud?"云端补全":names[k]).join(" · ")||"原图构图";
const buttons = ["white","align","hair","wand","fill"];
const baseText = j=>(j.targets?.length<j.items.length?"选中 "+j.targets.length+" 张 · ":"")+settingsText({...j.options,hair:false});
const isWhite = (j,v)=>v?.white??j.options.white;
let downloading=null;
let data = {jobs:[],folder:""}, tab="review", selected=null, loaded=false, saving=false, picker=null;
let lastSeen=null, clockOffset=0, timer=0, displayMode="both", focusIndex=0, comparePos=50;
const staging = [];
let uploads = Promise.resolve();

function el(tag,cls="",text="") {
  const n=document.createElement(tag); n.className=cls;n.textContent=text;return n;
}
function icon(id) {
  const ns="http://www.w3.org/2000/svg", s=document.createElementNS(ns,"svg");
  const use=document.createElementNS(ns,"use");use.setAttribute("href","#i-"+id);
  s.setAttribute("aria-hidden","true");s.append(use);return s;
}
function img(src,alt="") {
  const n=el("img");n.draggable=false;n.alt=alt;n.src=src;return n;
}
function button(text,cls,act,ico) {
  const b=el("button",cls,text);b.type="button";b.onclick=act;if(ico)b.prepend(icon(ico));return b;
}
function message(id,msg="") {
  $(id).textContent=msg;$(id).hidden=!msg;
}
function toast(msg,job) {
  clearTimeout(timer);
  message("toast",msg);
  if(job)$("toast").append(button("打开文件夹","",()=>showSaved(job)));
  timer=setTimeout(()=>$("toast").hidden=true,job?7800:3700);
}
async function request(url,body) {
  let response;
  try {
    response=await fetch(url,body===undefined?{cache:"no-store"}:{
      method:"POST",headers:{"X-Mira-Queue":"1","Content-Type":body instanceof Blob?"application/octet-stream":"application/json"},
      body:body instanceof Blob?body:JSON.stringify(body),cache:"no-store"
    });
  } catch {
    throw Error("未连接到本机服务。请重新打开浮光并核对队列。");
  }
  const r=await response.json();
  if(!response.ok)throw Error(r.error||"操作未完成，请重试。");
  return r;
}
const act = (j,action,values={})=>request("/api/"+action+"/"+j.id,{revision:j.revision,...values});
function showKeyStatus(configured) {
  data.arkConfigured=!!configured;
  $("apiSettings").classList.toggle("configured",!!configured);
  $("apiSettings").title=configured?"方舟密钥已保存，点击更换或清除":"设置火山方舟 API Key";
  $("keyStatus").textContent=configured?"已保存":"未配置";
  $("keyStatus").classList.toggle("good",!!configured);
  $("keyClear").hidden=!configured;
  $("arkKey").placeholder=configured?"输入新密钥以替换当前密钥":"粘贴火山方舟 API Key";
  document.querySelectorAll(".tools").forEach(t=>t.refreshArk?.());
}
function openKeySettings() {
  message("keyError");
  showKeyStatus(data.arkConfigured);
  $("arkKey").value="";
  $("arkDialog").showModal();
  $("arkKey").focus();
}
$("apiSettings").onclick=openKeySettings;
$("keyClose").onclick=()=>$("arkDialog").close();
$("arkDialog").onclose=()=>{$("arkKey").value="";};
$("arkDialog").oncancel=e=>{if($("keySave").disabled)e.preventDefault();};
async function changeKey(clear) {
  if($("keySave").disabled)return;
  const input=$("arkKey");
  if(clear&&!window.confirm("从本机清除方舟密钥？尚未发出的云端请求将跳过，不会自动改用本地补全。"))return;
  if(!clear&&!input.value.trim()){
    message("keyError","请粘贴火山方舟 API Key。");input.focus();return;
  }
  const controls=[input,$("keySave"),$("keyClear"),$("keyClose")];
  controls.forEach(b=>b.disabled=true);
  message("keyError");
  try {
    const result=await request("/api/ark-key",clear?{clear:true}:{key:input.value.trim()});
    showKeyStatus(result.configured);
    $("arkDialog").close();
    if(!$("review").open)toast(clear?"已清除本机密钥":"方舟密钥已保存，尚未调用模型");
  } catch(e) {
    message("keyError",e.message);
  } finally {
    input.value="";
    controls.forEach(b=>b.disabled=false);
  }
}
$("keySave").onclick=()=>changeKey(false);
$("keyClear").onclick=()=>changeKey(true);
$("arkKey").onkeydown=e=>{if(e.key==="Enter"&&!e.isComposing){e.preventDefault();changeKey(false);}};

function settings(id,initial,count) {
  const container=typeof id==="string"?$(id):id;
  const section=el("div","arkChoices");
  function option(text) {
    const wrap=el("label","",text),box=el("input");
    box.type="checkbox";wrap.prepend(box);section.append(wrap);return box;
  }
  const cloud=option("使用 Seedream 5.5");
  const reference=option("附正脸参考");
  const setup=button("配置 API Key","plain",openKeySettings,"key");
  const cost=el("span","arkCost");
  section.append(setup,cost);
  // Paid options always start off, including redo and old groups.
  function refreshArk() {
    const fill=container.querySelector('[data-key="fill"]');
    section.hidden=fill.getAttribute("aria-pressed")!=="true";
    if(section.hidden||!data.arkConfigured)cloud.checked=false;
    cloud.disabled=!data.arkConfigured;
    setup.hidden=!!data.arkConfigured;
    reference.parentElement.hidden=!cloud.checked||count()<2;
    if(reference.parentElement.hidden)reference.checked=false;
    cost.hidden=!cloud.checked;
    cost.textContent=reference.checked?
      "仅用方舟补全，发送缺口照片和正脸参考，每次约 0.33 元。":
      "仅用方舟补全，发送有缺口的照片，每次约 0.28 元。";
  }
  container.refreshArk=refreshArk;
  cloud.onchange=reference.onchange=refreshArk;
  function matchOptions() {
    const fill=container.querySelector('[data-key="fill"]');
    fill.disabled=container.querySelector('[data-key="align"]').getAttribute("aria-pressed")!=="true";
    if(fill.disabled)fill.setAttribute("aria-pressed","false");
    fill.title=fill.disabled?"保留原构图时不扩图，开启自动对齐后可补全":"";
    const hair=container.querySelector('[data-key="hair"]');
    hair.disabled=container.querySelector('[data-key="white"]').getAttribute("aria-pressed")!=="true";
    if(hair.disabled)hair.setAttribute("aria-pressed","false");
    hair.title=hair.disabled?"需先开启抠白底":"背景杂乱时，建议开启发丝优化";
    refreshArk();
  }
  container.replaceChildren(...Object.keys(names).map((key,i)=>{
    const b=button(names[key],"tool",()=>{
      b.setAttribute("aria-pressed",b.getAttribute("aria-pressed")!=="true");
      if(key==="white"||key==="align"||key==="fill")matchOptions();
    },buttons[i]);
    if(key==="align")b.title="取消后保留原构图，不居中、不裁切、不补全";
    b.dataset.key=key;b.setAttribute("aria-pressed",!!initial[key]);
    b.append(el("span","toggle"));return b;
  }));
  container.append(section);
  matchOptions();
}
function choices(id) {
  const container=typeof id==="string"?$(id):id;
  const chosen=Object.fromEntries([...container.querySelectorAll(".tool[data-key]")].map(b=>[b.dataset.key,b.getAttribute("aria-pressed")==="true"]));
  const [cloud,reference]=container.querySelectorAll(".arkChoices input");
  return {...chosen,cloud:chosen.fill&&cloud.checked,reference:chosen.fill&&cloud.checked&&reference.checked};
}
function updateFolder(value) {
  data.folder=value;
  $("destination").textContent=value?value.split(/[\\/]/).filter(Boolean).pop()||value:"选择下载总目录";
  $("directory").title=value?"更换总目录 · "+value:"选择成片总目录";
  $("rootPath").querySelector("span").textContent=value||"选择下载总目录";
  $("rootPath").title=value;
}
async function pickFolder() {
  if(picker)return picker;
  $("directory").disabled=$("rootPath").disabled=true;
  $("destination").textContent="请选择文件夹…";
  $("rootPath").querySelector("span").textContent="请在 Windows 窗口中选择总目录…";
  picker=request("/api/folder",{}).then(r=>{
    if(r.cancelled)return false;
    updateFolder(r.folder);return true;
  }).finally(()=>{
    picker=null;$("directory").disabled=$("rootPath").disabled=false;updateFolder(data.folder);
  });
  return picker;
}
$("directory").onclick=()=>pickFolder().catch(e=>toast(e.message));
$("rootPath").onclick=()=>pickFolder().catch(e=>message("reviewError",e.message));

function renderIngest() {
  $("ingest").hidden=!staging.length;
  if(!data.jobs.some(j=>j.state==="waiting"||j.state==="running"))renderQueue();
  $("ingest").replaceChildren(...staging.map(task=>{
    const a=el("article"), row=el("div","rowHead");
    row.append(el("strong","",task.job?label(task.job)+(task.targets?" · 继续处理":" · 重做"):"新的一组 · "+task.files.length+" 张"),
      el("span","pill"+(task.error?" warn":""),task.status));
    a.append(row);
    if(task.uncertain) {
      const choices=el("div","fronts");
      choices.style.setProperty("--photos",task.photos.length);
      task.photos.forEach((p,i)=>{
        const b=button("","tile",()=>{
          task.front=i;task.uncertain=false;
          task.status="正在对齐";renderIngest();enqueue(task);
        });
        b.setAttribute("aria-label","锁定第 "+(i+1)+" 张为正脸");
        b.append(img(p.src));choices.append(b);
      });
      a.append(choices);
    }
    if(task.error||task.uncertain) {
      const cancel=button("移除","plain",()=>forget(task));
      cancel.style.marginLeft="auto";row.append(cancel);
    }
    if(task.error) {
      a.append(el("p","error",task.error));
      a.append(button("重试本组","plain",()=>{
        task.error="";task.status="正在准备";renderIngest();enqueue(task);
      },"retry"));
    }
    return a;
  }));
}
function release(task) {
  for(const p of task.photos) {
    if(p.src.startsWith("blob:"))URL.revokeObjectURL(p.src);
    p.img.removeAttribute("src");
  }
  task.photos=[];
}
function forget(task) {
  release(task);
  const n=staging.indexOf(task);if(n>=0)staging.splice(n,1);
  renderIngest();
}
async function alignment(task) {
  const indices=Array.from((task.job?.items??task.files).keys());
  if(task.targets&&Number.isInteger(task.job.frontIndex)){
    return indices.map(i=>({front:i===task.job.frontIndex}));
  }
  if(!task.photos.length) {
    for(const i of indices) {
      task.status="正在定位头肩 "+(i+1)+" / "+indices.length;renderIngest();
      const src=task.job?media(task.job,i,"src"):URL.createObjectURL(task.files[i]);
      const photo={src,img:img(src)};
      task.photos.push(photo);
      try { await photo.img.decode(); } catch {throw Error("第 "+(i+1)+" 张照片无法读取。");}
      if(photo.img.naturalWidth*photo.img.naturalHeight>48000000)throw Error("请提供 4800 万像素以内的照片。");
      photo.measure=await Locate.analyze(photo.img);
    }
  }
  const photos=task.photos;
  const yaw=i=>Math.abs(photos[i].measure.yaw??90);
  const faceCandidates=indices.filter(i=>yaw(i)<17);
  if(photos.length===1)task.front=0;
  if(task.front==null && faceCandidates.length!==1) {
    task.status="点选正脸，锁定后继续";task.uncertain=true;renderIngest();return null;
  }
  const front=task.front??faceCandidates[0];
  if(photos.length>1&&photos[front].measure.method==="mesh"&&yaw(front)>35) {
    task.front=null;task.uncertain=true;task.status="这张明显转头，请重新点选正脸";renderIngest();return null;
  }
  // The server measures every photograph together, including basic-only jobs.
  // This flag solely protects the selected frontal reference during completion.
  const singleProfile=photos.length===1&&photos[0].measure.yaw!=null&&yaw(0)>35;
  return indices.map(i=>({front:!singleProfile&&i===front}));
}
async function prepare(task) {
  try {
    const plans=task.options.fill?await alignment(task):null;
    if(task.uncertain)return;
    task.status="正在加入队列";renderIngest();
    const meta={id:task.id,options:task.options,plans};
    if(task.targets) {
      const result=await act(task.job,"continue",{...meta,targets:task.targets});
      tab="review";renderResults(true);
      toast(label(result)+" 已排队，来自"+label(task.job));
    } else if(task.job) {
      await act(task.job,"redo",meta);
    } else {
      meta.sizes=task.files.map(f=>f.size);
      const bytes=new TextEncoder().encode(JSON.stringify(meta));
      const header=new DataView(new ArrayBuffer(4));header.setUint32(0,bytes.length);
      await request("/api/add",new Blob([header,bytes,...task.files]));
    }
    forget(task);
  } catch(e) {
    release(task);task.front=null;task.error=e.message;task.status="未加入";renderIngest();
  }
}
function enqueue(task) {
  uploads=uploads.then(()=>prepare(task)).catch(e=>message("inputError",e.message));
}
function addGroup(files,options,job=null,targets=null) {
  const id=job&&!targets?job.id:crypto.randomUUID().replaceAll("-","");
  const task={id,files,options,job,targets,photos:[],status:"准备入队"};
  staging.push(task);renderIngest();enqueue(task);
}
function receive(files) {
  message("inputError");
  if(!files.length)return;
  if(files.some(f=>!["image/jpeg","image/png","image/webp"].includes(f.type)||!f.size||f.size>20*1024**2)) {
    message("inputError","请选择有效的 JPG、PNG 或 WebP 照片，每张最多 20 MB。");return;
  }
  const drafts=$("drafts"),card=el("article","draft"),top=el("div","rowHead");
  const entries=files.map(file=>({file,src:URL.createObjectURL(file)}));
  const title=el("strong"),list=el("div","strip"),bar=el("div","draft-choices");
  const controls=el("div","tools"), hint=el("p","hint");
  hint.hidden=true;
  function refreshLabel() {
    title.textContent="已选 "+entries.length+" 张";
    controls.refreshArk?.();
    $("drop").classList.toggle("compact",!!drafts.childElementCount);
    $("pickLabel").textContent=drafts.childElementCount?"再选一组":"选择照片";
  }
  function discard() {
    entries.forEach(p=>URL.revokeObjectURL(p.src));
    card.remove();refreshLabel();
  }
  top.append(title,button("移除本组","plain",discard));
  for(const p of entries) {
    const tile=el("div","tile"),preview=img(p.src,p.file.name);
    preview.loading="lazy";
    const remove=button("","icon",()=>{
      entries.splice(entries.indexOf(p),1);
      URL.revokeObjectURL(p.src);tile.remove();
      if(!entries.length)discard();else refreshLabel();
    },"close");
    remove.setAttribute("aria-label","移除 "+p.file.name);
    tile.append(preview,remove);list.append(tile);
  }
  settings(controls,defaults(),()=>entries.length);
  function refreshHint() {
    const options=choices(controls);
    const tips=[];
    if(!options.align)tips.push("保留原构图，不裁切、不补全。");
    if(options.white&&!options.hair)tips.push("背景杂乱时，建议开启发丝优化。");
    if(options.fill)tips.push("锁定正脸，只修补其他角度缺损的轮廓。");
    else if(options.align)tips.push("等比对齐，不拉伸补边。出片后可继续处理。");
    hint.hidden=!tips.length;
    hint.textContent=tips.join(" ");
  }
  controls.addEventListener("click",refreshHint);
  refreshHint();
  const accept=button("确定","primary",()=>{
    const options=choices(controls);
    if(!entries.length||!card.isConnected)return;
    accept.disabled=true;
    addGroup(entries.map(p=>p.file),options);
    discard();
  });
  bar.append(controls,accept);card.append(top,list,bar,hint);drafts.append(card);refreshLabel();
}
$("drop").onclick=()=>$("files").click();
$("files").onchange=()=>{const files=Array.from($("files").files);$("files").value="";receive(files);};
let dragDepth=0;
for(const event of ["dragenter","dragover","dragleave","drop"])window.addEventListener(event,e=>{
  e.preventDefault();
  if(event==="dragenter")dragDepth++;
  if(event==="dragleave")dragDepth=Math.max(0,dragDepth-1);
  if(event==="drop"){dragDepth=0;receive([...e.dataTransfer.files]);}
  document.body.classList.toggle("drag",dragDepth>0);
});
window.addEventListener("beforeunload",e=>{
  if($("drafts").childElementCount||staging.length||saving){e.preventDefault();e.returnValue=true;}
});

function timeLabel(seconds) {
  const v=Math.max(0,Math.floor(seconds));
  return pad(Math.floor(v/60))+":"+pad(v%60);
}
function summary(j,badge,cls="") {
  const row=el("div","rowHead");
  row.append(el("h3","",label(j)),el("span","pill "+cls,badge));
  const clock=el("small","jobTime");
  clock.textContent=j.state==="running"?"":new Date(j.created*1000).toLocaleTimeString("zh-CN",{hour:"2-digit",minute:"2-digit"});
  row.append(clock);return row;
}
function strip(j) {
  const line=el("div","strip");
  line.style.setProperty("--photos",j.items.length);
  j.items.forEach((v,i)=>{
    const tile=el("span","tile");
    if(v && !v.error) {
      const image=img(media(j,i,"jpg"),"成片 "+pad(i+1));image.loading="lazy";tile.append(image);
    } else {
      tile.textContent=v?.error?"失败":pad(i+1);
      if(v?.error)tile.classList.add("warn");
    }
    line.append(tile);
  });
  return line;
}
function updateTime() {
  const j=data.jobs.find(j=>j.state==="running"),slot=$("active").querySelector(".jobTime");
  if(!j||!slot)return;
  const elapsed=Date.now()/1000+clockOffset-j.started;
  const recent=data.jobs.filter(v=>v.elapsed>0&&["review","saved"].includes(v.state)&&
    settingsText(v.options)===settingsText(j.options)).slice(-5);
  const total=recent.length?j.items.length*recent.reduce((s,v)=>s+v.elapsed,0)/recent.reduce((s,v)=>s+v.items.length,0):0;
  slot.textContent="已用 "+timeLabel(elapsed)+(total>elapsed+1?" · 约剩 "+timeLabel(total-elapsed):"");
}
setInterval(updateTime,1000);

async function dismiss(j) {
  if(downloading===j.id||hairBusy(j))return;
  if(!window.confirm("确定"+removalLabel(j)+"？\n将清理本组工作缓存，原片和已下载的照片会保留。"))return;
  try {
    await act(j,"hide");
    if(selected?.id===j.id)$("review").close();
  } catch(e) {if($("review").open)message("reviewError",e.message);else toast(e.message);}
}
function renderQueue() {
  const current=data.jobs.find(j=>j.state==="running"),waiting=data.jobs.filter(j=>j.state==="waiting");
  $("counter").textContent=(current?"1 组处理中":"")+(waiting.length?(current?" · ":"")+waiting.length+" 组排队":"");
  const stage=$("active");stage.replaceChildren();
  if(current) {
    const row=summary(current,current.options.cloud?"处理中 · 按需调用方舟":"处理中");
    row.querySelector(".pill").prepend(el("i","spin"));
    const count=current.items.filter(Boolean).length;
    const track=el("div","runbar"),prog=el("progress");
    prog.max=current.items.length;prog.value=count;prog.setAttribute("aria-label","本组已处理照片数");
    track.append(el("span","",settingsText(current.options)),prog,el("strong","",count+" / "+current.items.length));
    stage.append(row,strip(current),track);updateTime();
  } else if(!waiting.length&&!staging.length) {
    const empty=el("div","empty","等待下一组照片");empty.prepend(icon("queue"));stage.append(empty);
  }
  $("waiting").replaceChildren(...waiting.map((j,i)=>{
    const row=el("div","waitItem rowHead");
    row.append(el("span","pill","排队 "+(i+1)),el("strong","",label(j)+" · "+j.items.length+" 张"),el("span","",settingsText(j.options)),el("span","spacer"),
      button("移出","plain",()=>dismiss(j)));
    return row;
  }));
}
async function showSaved(j) {
  try {await act(j,"show");}catch(e){toast(e.message);}
}
function openNext(j,only=null) {
  if(!j||saving||hairBusy(j)||$("nextEdit").open||!["saved","review"].includes(j.state))return;
  const dialog=$("nextEdit"),tools=$("nextTools"),photos=$("nextPhotos");
  const checked=()=>Array.from(photos.querySelectorAll("input:checked"),box=>Number(box.value));
  $("nextTitle").textContent=label(j)+" · 继续处理";
  message("nextError");
  photos.replaceChildren(...j.items.map((v,i)=>{
    const tile=el("label","nextChoice"),box=el("input");
    box.type="checkbox";box.value=i;box.checked=only===null||only===i;
    box.setAttribute("aria-label","处理第 "+(i+1)+" 张");
    const tag=i===j.frontIndex?" · 正脸":v.note?.includes("等比对齐 · 请检查边缘")?" · 检查边缘":"";
    tile.append(box,img(media(j,i,"jpg"),""),el("span","",pad(i+1)+tag));
    return tile;
  }));
  const first=j.items[only??0];
  const initial={...j.options,white:only===null?j.options.white:isWhite(j,first),
    beauty:only===null?j.options.beauty:(first.beauty??j.options.beauty),
    align:only===null?j.options.align:!first.size,fill:false,
    hair:checked().every(i=>j.items[i].hair)};
  settings(tools,initial,()=>j.items.length);
  function refresh() {
    const ids=checked(),options=choices(tools);
    $("nextCount").textContent="已选 "+ids.length+" / "+j.items.length+" 张";
    $("nextAll").textContent=ids.length===j.items.length?"取消全选":"全选";
    $("nextRun").textContent=options.cloud?"确认云端补全并新建组":"确定并生成新组";
    const finished=ids.filter(i=>j.items[i].arkDone||j.items[i].uniform&&j.items[i].marks?.length);
    const reuse=finished.some(i=>options.align&&isWhite(j,j.items[i])===options.white&&
      (!(j.items[i].beauty??j.options.beauty)||options.beauty));
    const mode=options.fill?"从缓存原片补全，锁定正脸，只处理有缺口的其他角度。":
      reuse?"将沿用已有补全。需重新扩图时，开启「形象补全」从原片处理。":
      options.align?"从缓存原片等比对齐，不拉伸。需要扩图时请开启「形象补全」。":
      "保留原片构图。开启自动对齐后可选择形象补全。";
    $("nextHint").textContent=mode+(!options.fill&&finished.length&&!reuse?" 更改构图、白底或取消美颜会从原片重做。":"");
    message("nextError");
  }
  tools.onclick=refresh;
  tools.onchange=refresh;
  photos.onchange=refresh;
  $("nextAll").onclick=()=>{
    const all=checked().length===j.items.length;
    photos.querySelectorAll("input").forEach(box=>box.checked=!all);
    refresh();
  };
  $("nextRun").onclick=()=>{
    const ids=checked(),options=choices(tools);
    if(!ids.length){message("nextError","请至少勾选一张照片。");return;}
    if(options.fill&&ids.every(i=>i===j.frontIndex)){
      message("nextError","所选照片为锁定的正脸，请选择其他角度进行补全。");return;
    }
    const current=data.jobs.find(v=>v.id===j.id);
    if(!current||current.revision!==j.revision||hairBusy(current)||!["review","saved"].includes(current.state)){
      message("nextError","本组已更新，请重新打开继续处理。");return;
    }
    if(staging.some(t=>t.job?.id===j.id)){
      message("nextError","本组正在准备，请先查看工作区里的任务。");return;
    }
    dialog.close();
    if($("review").open)$("review").close();
    addGroup(null,options,j,ids);
  };
  refresh();
  dialog.showModal();dialog.scrollTop=0;
}
$("nextClose").onclick=()=>$("nextEdit").close();
$("nextEdit").onclose=()=>{
  $("nextPhotos").replaceChildren();
  $("nextTools").replaceChildren();
  $("nextTools").refreshArk=null;
};
$("nextOne").onclick=()=>openNext(selected,focusIndex);
$("nextGroup").onclick=()=>openNext(selected);
function resultCard(j) {
  const article=el("article","result");
  if(j.state==="review"||j.state==="failed") {
    const remove=button("","icon removeGroup",()=>dismiss(j),"close");
    remove.title=removalLabel(j);
    remove.setAttribute("aria-label",remove.title);
    remove.dataset.job=j.id;
    remove.disabled=downloading===j.id||hairBusy(j);
    article.classList.add("removable");
    article.append(remove);
  }
  if(j.state==="failed") {
    article.append(summary(j,"需处理","warn"),strip(j));
    const errors=j.items.flatMap((v,i)=>v?.error?[pad(i+1)+" "+v.error]:[]);
    article.append(el("p","error",errors.join("　")));
    const actions=el("div","rowHead");
    actions.append(button("重试失败照片","plain",async()=>{
      try {await act(j,"retry");}catch(e){toast(e.message);}
    },"retry"),button("调整本组","plain",()=>openReview(j)));
    article.append(actions);return article;
  }
  const saved=j.state==="saved",action=button("","cardOpen",()=>saved?showSaved(j):openReview(j));
  const marked=j.items.some(v=>v.marks?.length);
  const skipped=j.items.some(v=>!v.kept&&/跳过|请检查/.test(v.note));
  const arkNotices=[...new Set(j.items.filter(v=>!v.kept).map(v=>v.arkNotice).filter(Boolean))];
  const completed=j.items.filter(v=>v.arkDone&&!v.kept).length;
  const busy=hairBusy(j),warn=skipped||!!j.hairNotice||!!arkNotices.length;
  const row=summary(j,saved?"已下载":busy?hairProgress(j):warn?"请复核":marked?"有补全":j.items.length+" 张就绪",busy?"":warn?"warn":"good");
  if(busy)row.querySelector(".pill").prepend(el("i","spin"));
  const foot=el("div","footnote");
  const hair=j.items.filter(v=>v.hair).length;
  const text=saved?j.saved:baseText(j)+(hair?" · 已优化 "+hair+" 张":"")+"　"+j.elapsed.toFixed(1)+" 秒";
  const info=el("span","",text);
  info.title=text;
  action.setAttribute("aria-label",label(j)+(saved?"打开文件夹":"放大查看本组成片"));
  action.title=saved?j.saved:"点击照片放大查看";
  action.append(row,strip(j));
  const link=button(saved?"打开文件夹":downloading===j.id?"保存中…":"下载",
    saved?"action":"primary download",()=>saved?showSaved(j):downloadGroup(j),saved?"folder":"save");
  link.dataset.job=j.id;link.disabled=!saved&&(saving||busy);
  link.setAttribute("aria-label",(saved?"打开文件夹 · ":"下载 · ")+label(j)+" · "+j.items.length+" 张");
  foot.append(info);
  const eligible=j.items.filter(v=>isWhite(j,v));
  if(!saved&&eligible.length) {
    const all=eligible.every(v=>v.hair);
    const quick=button(all?"撤销优化":"发丝优化","subtle quickHair",()=>changeHair(j,"all",!all),all?"retry":"hair");
    quick.title=all?"撤销本组发丝优化":hair?"优化其余照片的发丝":"背景杂乱时，建议开启发丝优化";
    quick.setAttribute("aria-label",label(j)+(all?" 撤销发丝优化":" 发丝优化"));
    quick.dataset.job=j.id;
    quick.disabled=busy||downloading===j.id;
    foot.append(quick);
  }
  foot.append(link);article.append(action,foot);
  if(j.fromNumber)article.append(el("div","fromGroup","来自第 "+pad(j.fromNumber,3)+" 组"));
  if(!saved&&j.options.cloud){
    const status=completed?"Seedream 5.5 已补 "+completed+" 张":arkNotices.length?"未采用云端结果":"无需云端补全";
    const reason=arkNotices.length?" · "+arkNotices.join(" "):"";
    article.append(el("p","arkOutcome"+(arkNotices.length?" warning":""),status+reason));
  }
  if(!saved&&j.hairNotice&&!busy)article.append(el("p","error",j.hairNotice));
  const actions=el("div","resultActions");
  const next=button("继续处理","subtle nextAction",()=>openNext(j),"fill");
  next.setAttribute("aria-label","继续处理"+label(j));
  next.disabled=busy||downloading===j.id;
  actions.append(next);
  if(saved)actions.append(button("清理本组缓存","plain",()=>dismiss(j)));
  article.append(actions);
  return article;
}
let lastList="";
function renderResults(force=false) {
  const review=data.jobs.filter(j=>["review","failed"].includes(j.state)),saved=data.jobs.filter(j=>j.state==="saved").reverse();
  $("reviewCount").textContent=review.length;$("savedCount").textContent=saved.length;
  $("reviewTab").setAttribute("aria-pressed",tab==="review");
  $("savedTab").setAttribute("aria-pressed",tab==="saved");
  const list=tab==="review"?review:saved;
  const stamps=list.map(j=>[j.id,j.revision,j.state,hairStage(j)].join(":"));
  const signature=tab+stamps.join("/");
  if(!force&&signature===lastList)return;
  lastList=signature;
  if(list.length) {
    // Keep other groups' buttons and images stable as progress comes in.
    const results=$("results");
    const cards=[...results.children];
    list.forEach((job,i)=>{
      if(!force&&cards[i]?.dataset.stamp===stamps[i])return;
      const card=resultCard(job);
      card.dataset.stamp=stamps[i];
      if(cards[i])cards[i].replaceWith(card);
      else results.append(card);
    });
    cards.slice(list.length).forEach(card=>card.remove());
  } else {
    const empty=el("div","empty");
    empty.append(icon(tab==="review"?"box":"folder"),el("strong","",tab==="review"?"还没有待审成片":"还没有下载记录"),
      el("span","",tab==="review"?"每完成一组，成片就会出现在这里":"确认下载后，在这里打开对应文件夹"));
    $("results").replaceChildren(empty);
  }
}
for(const name of ["review","saved"])$(name+"Tab").onclick=()=>{
  tab=name;renderResults(true);$("results").scrollTop=0;
};
async function subscribe() {
  for(;;) {
    try {
      const next=await request("/api/state?after="+(data.version??""));
      $("connection").textContent="本机已连接";$("connection").classList.add("live");
      if(next.version===data.version)continue;
      for(const [id,pending] of hairRequests) {
        const job=next.jobs.find(j=>j.id===id);
        if(!job||job.hairTask||next.version>=pending.until)hairRequests.delete(id);
      }
      const isReady=j=>j.state==="review"&&!j.hairTask;
      const ready=new Set(next.jobs.filter(isReady).map(j=>j.id));
      const arrived=lastSeen&&next.jobs.find(j=>isReady(j)&&!lastSeen.has(j.id));
      lastSeen=ready;
      const changeKeyStatus=data.arkConfigured!==next.arkConfigured;
      data=next;clockOffset=data.now-Date.now()/1000;
      if(changeKeyStatus)showKeyStatus(next.arkConfigured);
      updateFolder(data.folder);renderQueue();renderResults();
      if(arrived&&!$("review").open) {
        const hair=arrived.items.some(v=>v.hair);
        toast(label(arrived)+(arrived.hairNotice?" · "+arrived.hairNotice:hair?" 发丝优化完成":" 已完成，"+arrived.items.length+" 张成片待审查"));
      }
      syncReview();
    } catch(e) {
      $("connection").textContent="正在重新连接";$("connection").classList.remove("live");
      if(e.message.includes("重新打开")){message("inputError","本机服务已重启，请刷新页面恢复队列。");return;}
      await new Promise(resolve=>setTimeout(resolve,2200));
    }
  }
}
function boundaries(item) {
  const marks=el("span","marks");
  for(const [side,fraction] of item.marks||[]) {
    const vertical=["left","right"].includes(side);
    const line=el("i",vertical?"vertical":"horizontal");
    line.style[vertical?"left":"top"]=(fraction*100)+"%";marks.append(line);
  }
  return marks;
}
function dateName(j) {
  const d=new Date(j.created*1000);
  return d.getFullYear()+pad(d.getMonth()+1)+pad(d.getDate())+"_第"+pad(j.number,3)+"组";
}
// POST only reserves this group. The durable task and its progress arrive via /api/state.
const hairRequests=new Map();
const hairBusy=j=>!!j&&(!!j.hairTask||hairRequests.has(j.id));
const hairStage=j=>j.hairTask?j.hairTask.status+"-"+j.hairTask.done:hairRequests.has(j.id)?"posting":"";
function hairProgress(j) {
  const task=j.hairTask;
  if(!task)return hairRequests.get(j.id)?.enabled===false?"撤销中…":"提交中…";
  return task.status==="waiting"?"发丝优化排队中":"发丝优化 "+task.done+" / "+task.total;
}
function reviewControls() {
  const j=selected;
  if(!j)return;
  const busy=hairBusy(j);
  // Only operations that replace or consume this result must wait.
  $("confirm").disabled=saving||busy||!loaded;
  for(const id of ["dismiss","rerun","toggleRedo","nextGroup","nextOne"])$(id).disabled=busy||saving;
  $("nextGroup").hidden=$("nextOne").hidden=j.state!=="review";
  const photo=$("detail").hidden?null:j.items[focusIndex];
  const tone=$("toneButton");
  tone.hidden=j.state!=="review"||!photo?.arkDone||photo.colorSpace!=="sRGB"||photo.toneSkipped||
    !(photo.skinCuts?.length??photo.marks?.some(([side])=>side==="bottom"));
  tone.disabled=busy||saving||!loaded;
  tone.textContent=photo?.tone?"撤销校色":"校正肤色";
  const eligible=j.items.filter(v=>isWhite(j,v));
  $("hairTools").hidden=j.state!=="review"||!eligible.length||!!photo&&!isWhite(j,photo);
  if($("hairTools").hidden)return;
  const group=$("detail").hidden&&j.items.length>1;
  const index=$("detail").hidden?0:focusIndex;
  const count=eligible.filter(v=>v.hair).length;
  const active=group?count===eligible.length:!!j.items[index].hair;
  const partial=group&&count>0&&!active;
  $("hairUndo").hidden=busy||!partial;
  $("hairApply").disabled=$("hairUndo").disabled=saving||busy||!loaded;
  $("hairTools").setAttribute("aria-busy",String(busy));
  $("hairApply").classList.toggle("undo",!busy&&active);
  $("hairApply").querySelector("use").setAttribute("href",!busy&&active?"#i-retry":"#i-hair");
  $("hairLabel").textContent=busy?hairProgress(j):active?(group?"撤销整组优化":"撤销发丝优化"):
    partial?"优化其余 "+(eligible.length-count)+" 张":group?"整组发丝优化":"发丝优化";
  $("hairHint").textContent=busy?"可关闭窗口，后台继续处理":active?(group?"整组发丝已优化":"本张发丝已优化"):
    partial?count+" 张发丝已优化":"背景杂乱时，建议开启发丝优化";
  $("hairApply").onclick=()=>changeHair(j,group?"all":index,!active);
}
$("hairUndo").onclick=()=>changeHair(selected,"all",false);
$("toneButton").onclick=async()=>{
  const j=selected, target=focusIndex;
  if(!j||saving||hairBusy(j)||!loaded||$("detail").hidden)return;
  const enabled=!j.items[target].tone;
  message("reviewError");
  saving=true;
  reviewControls();
  $("toneButton").textContent=enabled?"本地校色中…":"撤销中…";
  try {
    await act(j,"tone",{target,enabled});
  } catch(e) {
    message("reviewError",e.message);
  } finally {
    saving=false;
    syncReview();
  }
};

async function changeHair(job,target,enabled) {
  if(!job||hairBusy(job)||downloading===job.id||job.state!=="review")return;
  const pending={enabled,until:Infinity};
  hairRequests.set(job.id,pending);
  if(selected?.id===job.id){message("reviewError");reviewControls();}
  renderResults();
  try {
    const result=await act(job,"hair",{target,enabled});
    pending.until=result.version??0;
  } catch(e) {
    pending.until=0;
    if(selected?.id===job.id)message("reviewError",e.message);
    else toast(label(job)+" · "+e.message);
  } finally {
    // The state response may precede the POST acknowledgement.
    if(hairRequests.get(job.id)===pending&&(data.version??0)>=pending.until) {
      hairRequests.delete(job.id);
      if(selected?.id===job.id)reviewControls();
      renderResults();
    }
  }
}

function syncReview() {
  if(!selected||saving||!$("review").open)return;
  const current=data.jobs.find(j=>j.id===selected.id);
  if(!current||current.state!==selected.state) {
    $("review").close();toast("本组状态已更新");return;
  }
  const refreshed=current.revision!==selected.revision;
  if(refreshed&&(current.state!=="review"||(!current.hairNotice&&!current.items.some(v=>"hair" in v||"tone" in v)))) {
    $("review").close();toast("本组状态已更新");return;
  }
  if(refreshed||current.hairTask&&!selected.hairTask)message("reviewError",current.hairNotice||"");
  selected=current;
  if(refreshed) {
    loadLineup(current);
    // Keep zoom, pan, the active image, slider and folder name in place.
    if(!$("detail").hidden){drawThumbs();drawCompare();}
  }
  reviewControls();
}
function openReview(j) {
  if(saving||$("review").open)return;
  selected=j;loaded=false;
  const failed=j.state==="failed";
  $("reviewTitle").textContent=label(j)+" · "+(failed?"调整本组":"成片审查");
  $("reviewInfo").textContent=baseText(j);
  $("markers").checked=true;$("review").classList.remove("noMarks");
  $("markControl").hidden=!j.items.some(v=>v?.marks?.length);
  $("setName").value=dateName(j);
  $("confirm").hidden=$("saveRow").hidden=failed;
  $("confirm").disabled=true;
  $("redoArea").hidden=!failed;
  $("toggleRedo").hidden=failed;
  $("defer").textContent=failed?"返回队列":"稍后审查";
  settings("redoTools",{...j.options,hair:false},()=>j.items.length);
  message("reviewError",j.hairNotice||"");overview();
  loadLineup(j);
  $("review").showModal();
  $("review").scrollTop=0;
}
function loadLineup(j) {
  loaded=false;
  $("confirm").disabled=true;
  const failed=j.state==="failed",ready=[];
  $("lineup").style.setProperty("--photos",j.items.length);
  $("lineup").replaceChildren(...j.items.map((v,i)=>{
    const card=el("figure"),tile=button("","portrait",()=>detail(i));
    const image=img(media(j,i,v?.error?"src":"png"),"第 "+(i+1)+" 张");
    tile.append(image);tile.disabled=!!v?.error;
    if(!v?.error)tile.append(boundaries(v));
    const caption=el("figcaption","",v?.error||(v?.kept?"沿用上版":v?.note)||"");
    caption.prepend(el("b","",pad(i+1)));
    if(v?.hair)caption.append(el("span","pill","发丝已优化"));
    if(v?.tone)caption.append(el("span","pill","肤色已校正"));
    if(v?.toneRetry)caption.append(el("span","pill","校色未完成，可点开重试"));
    card.append(tile,caption);
    ready.push(image.decode());
    return card;
  }));
  Promise.all(ready).then(()=>{
    if(selected?.id!==j.id||selected.revision!==j.revision||failed)return;
    loaded=true;reviewControls();
  }).catch(()=>{
    if(selected?.id===j.id&&selected.revision===j.revision)message("reviewError","本组照片未全部加载，请关闭后重新查看。");
  });
}
function overview() {
  $("overview").hidden=$("footer").hidden=false;
  $("detail").hidden=$("back").hidden=true;
  $("compare").replaceChildren();
  reviewControls();
}
$("back").onclick=overview;
$("markers").onchange=()=>$("review").classList.toggle("noMarks",!$("markers").checked);
$("close").onclick=$("defer").onclick=()=>{if(!saving)$("review").close();};
$("review").oncancel=e=>{
  if(saving||!$("detail").hidden){e.preventDefault();if(!saving)overview();}
};
$("review").onclose=()=>{
  selected=null;loaded=false;
  for(const id of ["lineup","thumbs","compare"])$(id).replaceChildren();
};
$("toggleRedo").onclick=()=>$("redoArea").hidden=!$("redoArea").hidden;
$("dismiss").onclick=()=>dismiss(selected);
$("rerun").onclick=()=>{
  if(!selected||saving||hairBusy(selected))return;
  const options=choices("redoTools");
  const job=selected;
  if(staging.some(t=>t.job?.id===job.id)){message("reviewError","本组正在准备，请回到队列查看。");return;}
  $("review").close();
  addGroup(null,options,job);
};
async function downloadGroup(j,fromReview=false) {
  if(saving||hairBusy(j)||j.state!=="review"||!j.items.every(v=>v&&!v.error))return;
  if(fromReview&&(!loaded||selected!==j||!$("detail").hidden))return;
  const name=fromReview?$("setName").value.trim():dateName(j);
  if(!name){message("reviewError","请填写子文件夹名称。");$("setName").focus();return;}
  message("reviewError");
  saving=true;downloading=j.id;
  const controls=fromReview?[...$("review").querySelectorAll("button:not(:disabled), input:not(:disabled)")]:[];
  controls.forEach(b=>b.disabled=true);
  function progress(text) {
    if(fromReview)$("confirm").lastChild.textContent=saving?text:"下载本组";
    for(const b of $("results").querySelectorAll(".removeGroup,.quickHair")){
      if(b.dataset.job===j.id)b.disabled=saving||hairBusy(j);
    }
    for(const b of $("results").querySelectorAll(".download")){
      b.disabled=saving||hairBusy(data.jobs.find(v=>v.id===b.dataset.job));
      if(b.dataset.job===j.id)b.lastChild.textContent=text;
    }
  }
  try {
    progress(data.folder?"保存中…":"选择目录…");
    if((!data.folder||picker)&&!await pickFolder())return;
    progress("保存中…");
    const result=await act(j,"export",{confirmed:true,name,folder:data.folder});
    if(fromReview)$("review").close();
    toast("已保存 "+j.items.length+" 张 · "+result.saved,j);
  } catch(e) {
    if(fromReview)message("reviewError",e.message);else toast(e.message);
  } finally {
    saving=false;downloading=null;
    progress("下载");
    controls.forEach(b=>b.disabled=false);
  }
}
$("confirm").onclick=()=>{if(selected)downloadGroup(selected,true);};

let scale=1, panX=0, panY=0;
function transform() {
  const bound=(scale-1)/2;
  panX=Math.max(-bound,Math.min(bound,panX));panY=Math.max(-bound,Math.min(bound,panY));
  for(const plane of $("compare").querySelectorAll(".plane")) {
    plane.style.transform="translate("+panX*100+"%,"+panY*100+"%) scale("+scale+")";
  }
  $("zoom").value=scale;$("zoomText").textContent=scale.toFixed(1)+"×";
}
$("zoom").oninput=()=>{scale=+$("zoom").value;transform();};
function layer(j,i,before) {
  const n=el("div","layer"),plane=el("div","plane");
  const image=img(media(j,i,before?"src":"png"),before?(j.options.align?"对齐原图":"原图"):"成片");
  if(before) {
    const [x,y,w,h]=j.items[i].box;
    Object.assign(image.style,{width:(100/w)+"%",height:(100/h)+"%",left:(-x*100/w)+"%",top:(-y*100/h)+"%"});
  }
  plane.append(image);if(!before)plane.append(boundaries(j.items[i]));
  n.append(plane);return n;
}
function comparison(type) {
  const view=el("div","view"),j=selected,i=focusIndex;
  if(j.items[i].size) {
    const [w,h]=j.items[i].size;
    view.style.aspectRatio=w+" / "+h;
    view.style.maxWidth=(46*4/3*w/h)+"svh";
  }
  if(type!=="after")view.append(layer(j,i,true));
  if(type==="slide") {
    const result=layer(j,i,false), divider=el("i","separator"), input=el("input","cut");
    input.type="range";input.min=0;input.max=100;input.value=comparePos;
    input.setAttribute("aria-label","拖动查看原图与成片");
    input.oninput=()=>{
      comparePos=+input.value;divider.style.left=comparePos+"%";
      result.style.clipPath="inset(0 0 0 "+comparePos+"%)";
    };
    input.oninput();view.append(result,divider,input);
  } else if(type==="after")view.append(layer(j,i,false));
  view.append(el("span","",type==="before"?"原图":type==="after"?"成片":"滑动对比"));
  view.addEventListener("wheel",e=>{
    e.preventDefault();
    const box=view.getBoundingClientRect(),factor=scale;
    scale=Math.min(4,Math.max(1,scale+(e.deltaY>0?-.2:.2)));
    panX+=((e.clientX-box.left)/box.width-.5-panX)*(1-scale/factor);
    panY+=((e.clientY-box.top)/box.height-.5-panY)*(1-scale/factor);
    transform();
  },{passive:false});
  let pan=null;
  view.onpointerdown=e=>{
    const r=view.getBoundingClientRect();
    if(type==="slide" && (scale===1||Math.abs(e.clientX-r.left-r.width*comparePos/100)<24))return;
    if(scale===1)return;
    e.preventDefault();view.setPointerCapture(e.pointerId);
    pan={x:e.clientX,y:e.clientY,left:panX,top:panY};
  };
  view.onpointermove=e=>{
    if(!pan)return;
    panX=pan.left+(e.clientX-pan.x)/view.clientWidth;
    panY=pan.top+(e.clientY-pan.y)/view.clientHeight;transform();
  };
  view.onlostpointercapture=view.onpointercancel=view.onpointerup=()=>pan=null;
  return view;
}
function drawCompare() {
  const types=displayMode==="both"?["before","slide","after"]:displayMode==="pair"?["before","after"]:["slide"];
  $("compare").replaceChildren(...types.map(comparison));
  for(const b of $("modes").children)b.setAttribute("aria-pressed",b.dataset.mode===displayMode);
  transform();
}
function detail(i) {
  if(!selected||!selected.items[i]||selected.items[i].error||saving)return;
  focusIndex=i;scale=1;panX=panY=0;
  $("detail").hidden=$("back").hidden=false;
  $("overview").hidden=$("footer").hidden=true;
  reviewControls();drawThumbs();drawCompare();$("review").scrollTop=0;
}
function drawThumbs() {
  const i=focusIndex;
  $("thumbs").replaceChildren(...Array.from(selected.items.keys()).filter(k=>!selected.items[k]?.error).map(k=>{
    const b=button("","",()=>detail(k));b.append(img(media(selected,k,"jpg"),"查看第 "+(k+1)+" 张"));
    b.setAttribute("aria-pressed",k===i);return b;
  }));
}
for(const b of $("modes").children)b.onclick=()=>{displayMode=b.dataset.mode;drawCompare();};
document.addEventListener("keydown",e=>{
  if(!selected||$("nextEdit").open||$("detail").hidden||e.target.tagName==="INPUT"||!["ArrowLeft","ArrowRight"].includes(e.key))return;
  e.preventDefault();
  const direction=e.key==="ArrowLeft"?-1:1;
  const total=selected.items.length;
  for(let n=1;n<=total;n++) {
    const i=(focusIndex+direction*n+total)%total;
    if(!selected.items[i]?.error){detail(i);break;}
  }
});
subscribe();
