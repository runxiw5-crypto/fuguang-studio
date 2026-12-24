"use strict";
const Portrait=(()=>{
  // Keep provider input dimensions independent of the final PNGs.
  const W=1200,H=1600;
  const size=Object.freeze({w:1440,h:1920});
  const bound=(v,a,b)=>Math.max(a,Math.min(b,v));
  // The facial center is 36% of the distance from the eye line to the chin.
  // All views use the same target. A particular photo never supplies the target.
  const guide={x:.5,y:.5,eye:.41,chin:.66};
  const fraction=(guide.y-guide.eye)/(guide.chin-guide.eye);
  const surface=(w=W,h=H)=>{
    const node=document.createElement("canvas");
    node.width=w;node.height=h;return node;
  };
  function anchor(p,i) {
    const {naturalWidth:w,naturalHeight:h}=p.img,m=p.measure;
    const span=(m.chin-m.eye)*h;
    if(!Number.isFinite(span)||span<.05*h)throw Error("未能定位完整头肩，请更换清晰的人像。");
    const turn=i?bound(Math.abs(m.yaw??75)/75,.33,1):0;
    const axis=m.eyeX==null?m.headX:m.eyeX*(1-turn)+m.headX*turn;
    const x=bound(axis*(i ? .49 : .82)+m.headX*(i ? .23 : .08)+m.torso*(i ? .28 : .10),.045,.955);
    return {x:x*w,y:(m.eye+fraction*(m.chin-m.eye))*h,span,w,h};
  }
  function plan(input) {
    if(!input.length||input.some(p=>!p?.measure))throw Error("请添加同一人的照片。");
    const points=input.map(anchor);
    const front=points[0];
    // Keep the entire frontal photograph at 1:1 on the shared working surface.
    // When it needs more room all frames get the same final reduction.
    const span=front.span;
    let height=Math.max(size.h,span/(guide.chin-guide.eye),2*Math.max(front.y,front.h-front.y),
      2*Math.max(front.x,front.w-front.x)*4/3);
    const scales=points.map((p,i)=>{
      const k=i===0?1:span/p.span;
      if(i){
        const m=input[i].measure;
        const side=Math.max(p.x-m.x0*p.w,m.x1*p.w-p.x);
        const above=p.y-m.top*p.h;
        // Accommodate large hairstyles without using a different zoom per angle.
        height=Math.max(height,side*k/(.455*.75),above*k/.442);
      }
      return k;
    });
    const h=4*Math.ceil(height/4),w=h*3/4;
    if(!Number.isFinite(w))throw Error("影像定位异常，请换一张清晰的单人照片。");
    // Working coordinates are virtual. Do not allocate an oversized intermediate canvas.
    const plan=points.map((p,i)=>{
      const k=scales[i],dw=Math.round(p.w*k),dh=Math.round(p.h*k);
      const x=Math.round(w*guide.x-p.x*dw/p.w),y=Math.round(h*guide.y-p.y*dh/p.h);
      if(!i&&(x<0||y<0||dw!==p.w||dh!==p.h||x+dw>w||y+dh>h))
        throw Error("正脸原图未能完整保留，已停止输出。");
      const checkX=x+p.x*dw/p.w,checkY=y+p.y*dh/p.h;
      if(Math.abs(checkX-w/2)>1||Math.abs(checkY-h/2)>1)throw Error("主体未对齐，请检查输入照片。");
      return {x,y,dw,dh,w,h,front:i===0,cut:input[i].measure.cut,eye:(y+input[i].measure.eye*dh)/h,
        chin:(y+input[i].measure.chin*dh)/h,kind:input[i].measure.method};
    });
    const spread=key=>Math.max(...plan.map(p=>p[key]))-Math.min(...plan.map(p=>p[key]));
    if(spread("eye")*h>2||spread("chin")*h>2)throw Error("人像高度超出对齐范围，已停止导出。");
    return plan;
  }
  function bounds(p) {
    return {left:p.x/p.w,right:(p.x+p.dw)/p.w,top:p.y/p.h,bottom:(p.y+p.dh)/p.h};
  }
  function needsFill(p) {
    if(p.front||!p.cut)return false;
    const b=bounds(p);
    return (p.cut.left&&b.left>0)||(p.cut.right&&b.right<1)||
      (p.cut.top&&b.top>0)||(p.cut.bottom&&b.bottom<1);
  }
  function draw(canvas,pic,p) {
    const ctx=canvas.getContext("2d");
    ctx.imageSmoothingQuality="high";
    const factor=canvas.width/p.w;
    if(canvas.width*p.h!==canvas.height*p.w)throw Error("构图画布的宽高比例不一致。");
    if(p.front&&factor===1){
      ctx.imageSmoothingEnabled=false;
      ctx.drawImage(pic,p.x,p.y);
    }else{
      // Project the same 3:4 frame into the output directly, in one resampling pass.
      ctx.drawImage(pic,p.x*factor,p.y*factor,p.dw*factor,p.dh*factor);
    }
  }
  function prepare(item) {
    const p=item.pose;
    if(p.front||!needsFill(p))throw Error("该照片不需要模型补图。");
    const canvas=surface(),mask=surface(),ctx=mask.getContext("2d");
    draw(canvas,item.img,p);
    const b=bounds(p);
    const l=b.left>0?b.left*W+24:0,r=b.right<1?b.right*W-24:W;
    const t=b.top>0?b.top*H+24:0,bot=b.bottom<1?b.bottom*H-24:H;
    ctx.fillRect(l,t,r-l,bot-t);
    return {image:canvas.toDataURL("image/png"),mask:mask.toDataURL("image/png")};
  }
  function reference(item) {
    const img=item.img,ratio=Math.min(1,1280/Math.max(img.naturalWidth,img.naturalHeight));
    const node=surface(Math.round(img.naturalWidth*ratio),Math.round(img.naturalHeight*ratio));
    node.getContext("2d").drawImage(img,0,0,node.width,node.height);
    return node.toDataURL("image/jpeg",.93);
  }
  async function output(item,generated=null) {
    const p=item.pose;
    if(p.front&&generated)throw Error("正脸仅允许原尺寸平移。");
    const {w,h}=size;
    const canvas=surface(w,h),ctx=canvas.getContext("2d");
    ctx.imageSmoothingQuality="high";
    if(generated){
      const img=new Image();img.src=generated;await img.decode();
      if(img.naturalWidth*h!==img.naturalHeight*w)throw Error("补全结果不是竖版 3∶4，已停止合成以免拉伸。");
      ctx.drawImage(img,0,0,w,h);
      // Only a narrow strip of the source is allowed to blend with the fill.
      // Never copy the generated face back into the protected interior.
      const src=surface(w,h),c=src.getContext("2d");
      draw(src,item.img,p);
      c.globalCompositeOperation="destination-in";
      const edge=Math.max(2,Math.round(h*18/H)),b=bounds(p);
      function fade(x,y,dx,dy) {
        const gradient=c.createLinearGradient(x,y,x+dx,y+dy);
        gradient.addColorStop(0,"rgba(0,0,0,0)");gradient.addColorStop(1,"black");
        c.fillStyle=gradient;c.fillRect(0,0,w,h);
      }
      if(b.left>0)fade(b.left*w,0,edge,0);
      if(b.top>0)fade(0,b.top*h,0,edge);
      if(b.right<1)fade(b.right*w,0,-edge,0);
      if(b.bottom<1)fade(0,b.bottom*h,0,-edge);
      ctx.drawImage(src,0,0);src.width=1;
    } else {
      draw(canvas,item.img,p);
    }
    const blob=await new Promise((resolve,reject)=>canvas.toBlob(b=>b?resolve(b):reject(Error("照片编码失败。")),"image/png"));
    canvas.width=1;
    return blob;
  }

  function placeSample(item,front,p){
    const ref=anchor(front,0),source=anchor(item,4),k=ref.span/source.span;
    return {...p,x:Math.round(p.w*guide.x-source.x*k),y:Math.round(p.h*guide.y-source.y*k),
      dw:Math.round(source.w*k),dh:Math.round(source.h*k)};
  }
  return {bound,plan,bounds,prepare,needsFill,reference,output,guide,placeSample,size};
})();
