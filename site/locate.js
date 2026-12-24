"use strict";
const Locate = (() => {
  // All input is decoded in this browser. Only numeric landmarks and coarse
  // silhouette statistics are kept. The packed single page uses Blob URLs.
  const clamp=(v,a,b)=>Math.min(b,Math.max(a,v));
  const q=(xs,p)=>xs.slice().sort((a,b)=>a-b)[Math.floor((xs.length-1)*p)];
  const data=document.getElementById("visionAssets");
  const inline=data?JSON.parse(data.textContent):{};
  function bytes(name) {
    const raw=atob(inline[name]), out=new Uint8Array(raw.length);
    for(let i=0;i<raw.length;i++)out[i]=raw.charCodeAt(i);
    return out;
  }
  function asset(name,type="text/javascript"){
    return inline[name]?URL.createObjectURL(new Blob([bytes(name)],{type})):
      new URL("./vision/"+name,document.baseURI).href;
  }
  let runtime;
  const models=new Map();
  async function getModel(kind,name,options) {
    if(!runtime)runtime=Promise.all([import(asset("vision_bundle.mjs")),{
      wasmLoaderPath:asset("vision_wasm_nosimd_internal.js"),
      wasmBinaryPath:asset("vision_wasm_nosimd_internal.wasm","application/wasm")
    }]);
    if(!models.has(kind))models.set(kind,runtime.then(([lib,files])=>{
      const config=inline[name]?{modelAssetBuffer:bytes(name)}:{modelAssetPath:asset(name)};
      return lib[kind].createFromOptions(files,{baseOptions:{...config,delegate:"CPU"},runningMode:"IMAGE",...options});
    }));
    return models.get(kind);
  }
  function canvasFor(img,limit) {
    const el=document.createElement("canvas"),s=Math.min(1,limit/Math.max(img.naturalWidth,img.naturalHeight));
    el.width=Math.round(img.naturalWidth*s);el.height=Math.round(img.naturalHeight*s);
    el.getContext("2d",{willReadFrequently:true}).drawImage(img,0,0,el.width,el.height);
    return el;
  }
  function valid(eye,chin) {
    return eye>.04&&eye<.83&&chin-eye>.055&&chin-eye<.55&&chin<1.03;
  }
  async function landmarks(input) {
    try{
      const model=await getModel("FaceLandmarker","face_landmarker.task",{
        numFaces:2,minFaceDetectionConfidence:.38,minFacePresenceConfidence:.4,outputFacialTransformationMatrixes:true
      });
      const prediction=model.detect(input),pts=prediction.faceLandmarks[0];
      if(prediction.faceLandmarks.length>1)return {multiple:true};
      if(pts?.length>=468){
        const eyes=[33,133,362,263].map(i=>pts[i]);
        const eye=eyes.reduce((s,k)=>s+k.y/4,0),eyeX=eyes.reduce((s,k)=>s+k.x/4,0);
        const chin=pts[152].y,mid=(pts[234].x+pts[454].x)/2;
        const mat=prediction.facialTransformationMatrixes?.[0]?.data;
        const delta=pts[1].x-(mid*.66+eyeX*.34);
        const depth=clamp(Math.abs(delta)/Math.max(.09,Math.abs(pts[454].x-pts[234].x)),0,1);
        const degrees=mat?Math.abs(Math.atan2(mat[8],mat[10]))*180/Math.PI:depth*145;
        const yaw=Math.sign(delta)*Math.min(90,degrees);
        if(valid(eye,chin)&&eyeX>.015&&eyeX<.985)return {eye,eyeX,chin,yaw,mid,method:"mesh"};
      }
    }catch{ /* A second detector covers obscured and near-profile faces. */ }
    try{
      const detector=await getModel("FaceDetector","face_detection_full_range_sparse.tflite",{minDetectionConfidence:.38});
      const list=detector.detect(input).detections;
      if(list.length>1)return {multiple:true};
      if(list.length){
        const [a,b,n,m,l,r]=list[0].keypoints;
        const eye=(a.y+b.y)/2,eyeX=(a.x+b.x)/2,mid=(l.x+r.x)/2;
        const bh=list[0].boundingBox.height/input.height;
        const chin=eye+.62*bh+.38*(m.y-eye)*1.48;
        const yaw=clamp((n.x-mid)*186/(list[0].boundingBox.width/input.width),-90,90);
        if(valid(eye,chin))return {eye,eyeX,chin,mid,yaw,method:"box"};
      }
    }catch{ /* Continue with the outline if WebGL or the face detector is unavailable. */ }
    return null;
  }
  async function outline(img,face) {
    const input=canvasFor(img,296),w=input.width,h=input.height;
    let segmentation,mask;
    try{
      const model=await getModel("ImageSegmenter","selfie_segmenter.tflite",{
        outputCategoryMask:false,outputConfidenceMasks:true
      });
      segmentation=model.segment(input);
      const buffer=segmentation.confidenceMasks?.[0];
      if(buffer?.width===w&&buffer.height===h)mask=buffer.getAsFloat32Array();
    }catch{ /* Color contrast provides an offline fallback for simple walls. */ }
    const px=input.getContext("2d").getImageData(0,0,w,h).data;
    const rgb=(x,y,c)=>px[4*(y*w+x)+c];
    const bg=[0,1,2].map(c=>q([.01,.03,.97,.99].flatMap(x=>[.01,.035,.065].map(y=>rgb(Math.floor(w*x),Math.floor(h*y),c))),.5));
    const rows=[];
    for(let y=0;y<h;y++) {
      let l=w,r=-1,n=0,skin=0,sum=0;
      for(let x=0;x<w;x++){
        const R=rgb(x,y,0),G=rgb(x,y,1),B=rgb(x,y,2);
        const fg=mask?mask[y*w+x]>.53:Math.abs(R-bg[0])+Math.abs(G-bg[1])+Math.abs(B-bg[2])>110;
        if(!fg)continue;
        l=Math.min(l,x);r=x;n++;
        if(R>65&&R>G+14&&G>B+4&&R-B>32){skin++;sum+=x;}
      }
      if(n>w*.075)rows.push({y:y/h,l:l/w,r:(r+1)/w,width:(r+1-l)/w,neck:skin>w*.09?sum/skin/w:null});
    }
    segmentation?.close();
    const top=rows[0]?.y??.08;
    const forehead=rows.filter(row=>row.y>top+.05&&row.y<(face?.chin??.63)-.045);
    let x0=forehead.length?q(forehead.map(r=>r.l),.1):.13;
    let x1=forehead.length?q(forehead.map(r=>r.r),.9):.87;
    if(x0<.012&&x1<.925)x0=-.08;
    if(x1>.988&&x0>.075)x1=1.08;
    const headX=(x0+x1)/2,headWidth=x1-x0;
    // Hair across an eye can create a spurious, tiny face mesh. Compare the
    // eye-to-chin span with the whole head before allowing any enlargement.
    const spanRatio=face?(face.chin-face.eye)*h/(headWidth*w):0;
    const reliable=!!face&&spanRatio>=.31&&spanRatio<=.72;
    const chin=reliable?face.chin:clamp(top+headWidth*w/h*.855,.27,.99);
    const necks=rows.filter(r=>r.y>chin-.012&&r.y<chin+.095&&r.neck!==null).map(r=>r.neck);
    const shoulders=rows.filter(r=>r.y>chin-.01&&r.y<chin+.18&&r.width>headWidth*.72&&r.l>.01&&r.r<.99);
    let torso=necks.length>=3?q(necks,.5):shoulders.length?q(shoulders.map(r=>(r.l+r.r)/2),.5):headX;
    torso=clamp(torso,headX-.135,headX+.135);
    const eye=reliable?face.eye:(top+.505*(chin-top));
    // Only sustained contact with the frame counts. Isolated flyaways, a
    // close-fitting background and a natural chest crop are not missing limbs.
    const span=chin-eye;
    const upper=rows.filter(r=>r.y>eye-1.35*span&&r.y<chin-.05*span);
    const edge=Math.max(1.5/w,.008);
    const margin=Math.max(3,Math.round(h*span*.16));
    const clippedLeft=upper.filter(r=>r.l<=edge).length>=margin;
    const clippedRight=upper.filter(r=>r.r>=1-edge).length>=margin;
    const crown=rows.filter(r=>r.y<.009&&r.width>.18).length>=2;
    // A shoulder that hits an edge much earlier than its counterpart is
    // cut off. Ignore the two lower corners of a normal headshot.
    const shoulderRows=rows.filter(r=>r.y>chin-.03*span&&r.y<chin+.24*span);
    const earlyLeft=shoulderRows.filter(r=>r.l<=edge&&r.r<.92).length>=margin;
    const earlyRight=shoulderRows.filter(r=>r.r>=1-edge&&r.l>.08).length>=margin;
    const cut={left:clippedLeft||earlyLeft,right:clippedRight||earlyRight,
      top:crown,bottom:chin>=.98};
    return {headX,top,headWidth,torso,chin,eye,x0,x1,cut,reliable};
  }
  async function analyze(img) {
    const face=await landmarks(canvasFor(img,800));
    if(face?.multiple)throw Error("检测到多张脸，请使用单人照片。");
    const body=await outline(img,face);
    return {...(body.reliable?face:{}),...body,method:body.reliable?face.method:"outline",
      yaw:body.reliable?face.yaw:null};
  }
  return {analyze};
})();
