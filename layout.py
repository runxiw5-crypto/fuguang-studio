"""Measure the full set before choosing any output crop. All coordinates are upright."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import cv2
import numpy as np

from portrait import decode, PhotoError
from subject_edges import subject_matte

W,H = 1440,1920
REFERENCE_DIR = Path(__file__).resolve().parent / "补全参考"
SIDES = ("left","right","top","bottom")


def ease(f):
    f=np.clip(f,0.,1.)
    return f*f*(3.-2.*f)


def registration(image, reference):
    """Match an approved extension of this exact exposure. Reject weak or rotated fits."""
    sift=cv2.SIFT_create(nfeatures=2200, contrastThreshold=.013)
    def descriptors(rgb):
        pts,features=sift.detectAndCompute(cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY),None)
        if len(pts)<18:
            raise PhotoError("补全参考与原片无法可靠对齐。")
        return np.float32([pt.pt for pt in pts]),features
    p,a=descriptors(image)
    q,b=descriptors(reference)
    matches=[x for x,y in cv2.BFMatcher().knnMatch(b,a,k=2) if x.distance<.77*y.distance]
    if len(matches)<18:
        raise PhotoError("补全参考的匹配点不足，已停止合成。")
    dst=p[[m.trainIdx for m in matches]]
    src=q[[m.queryIdx for m in matches]]
    tolerance=max(3.,min(image.shape[:2])*.0065)
    matrix,inliers=cv2.estimateAffinePartial2D(src,dst,ransacReprojThreshold=tolerance)
    if (matrix is None or inliers is None or inliers.sum()<max(14,.28*len(matches))
            or matrix[0,0]<=0 or abs(matrix[1,0])>.06*matrix[0,0]
            or np.min(np.ptp(dst[inliers.ravel()>0],axis=0)/image.shape[1::-1])<.14):
        raise PhotoError("补全参考与原片偏差较大，已停止合成。")
    return matrix


def join_reference(image,reference,cuts):
    """Align in camera space, blend through a narrow overlap, then matte the joined photo once."""
    m=registration(image,reference)
    h,w=image.shape[:2]
    rh,rw=reference.shape[:2]
    corners=np.float64([[0,0,1],[rw-1,0,1],[0,rh-1,1],[rw-1,rh-1,1]])@m.T
    margins=[-max(corners[0,0],corners[2,0]),min(corners[1,0],corners[3,0])-w,
             -max(corners[0,1],corners[1,1]),min(corners[2,1],corners[3,1])-h]
    l,r,t,b=[max(0,min(int(v)-3,round(min(w,h)*.42))) if edge in cuts else 0
             for v,edge in zip(margins,SIDES)]
    if not any((l,r,t,b)):
        return None
    m[:,2]+=(l,t)
    full=cv2.warpAffine(reference,m,(w+l+r,h+t+b),flags=cv2.INTER_LANCZOS4,borderMode=cv2.BORDER_REPLICATE)
    inside=full[t:t+h,l:l+w]
    band=max(18,round(min(w,h)*.087))
    yy,xx=np.ogrid[:h,:w]
    dist=np.full((h,w),band,np.float32)
    for edge,d in [(l,xx),(r,w-1-xx),(t,yy),(b,h-1-yy)]:
        if edge:
            np.minimum(dist,d,out=dist)
    # Correct the local exposure across the seam, without smoothing the hair texture.
    gain=1-ease((dist-.05*band)/(.95*band))
    small_size=(max(16,w//12),max(16,h//12))
    delta=cv2.resize(image,small_size,interpolation=cv2.INTER_AREA).astype(np.float32)
    delta-=cv2.resize(inside,small_size,interpolation=cv2.INTER_AREA)
    delta=cv2.GaussianBlur(np.clip(delta,-22,22),(0,0),2)
    delta=cv2.resize(delta,(w,h))
    correction=cv2.copyMakeBorder(delta,t,b,l,r,cv2.BORDER_REPLICATE)
    full[:]=np.clip(full.astype(np.float32)+correction+.5,0,255).astype(np.uint8)
    blend=gain[:,:,None]
    inside[:]=np.clip(inside*blend+image*(1-blend)+.5,0,255).astype(np.uint8)
    return full,(l,t),[s for s,n in zip(SIDES,(l,r,t,b)) if n]


@dataclass
class View:
    w: int
    h: int
    alpha: object
    face: object
    front: bool
    x: float
    eye: float
    chin: float
    top: float
    left: float
    right: float
    unit: float
    cuts: list
    offset: tuple
    joined: object
    used: list
    scale: float=1.
    dx: float=0.
    dy: float=0.


def silhouette(alpha,shape,face,mesh,front):
    h,w=shape[:2]
    mh,mw=alpha.shape
    fg=alpha>.47
    sx,sy=w/mw,h/mh
    rows=np.flatnonzero(fg.sum(1)>max(4,.065*mw))
    if len(rows)<.12*mh:
        raise PhotoError("主体轮廓过小，请使用清晰单人照。")
    top=float(rows[0]*sy)
    bottom=float((rows[-1]+1)*sy)
    if face is not None:
        top=max(top,face.eyes-1.23*face.height)
    reliable=False
    if mesh is not None and len(mesh)>=468 and np.isfinite(mesh).all():
        chin=float(mesh[152,1]*h)
        eye=float(mesh[[33,133,362,263],1].mean()*h)
        ratio=(chin-eye)/max(1,chin-top)
        reliable=(.375<=ratio<=.59 and .09*h<chin-top<.95*h and
                  (not face or abs(eye-face.eyes)<.21*face.height))
    if not reliable:
        if face:
            chin=min(bottom,face.y+face.height*(1.027 if mesh is None else 1.0))
        else:
            # Occluded profiles cannot supply a trustworthy eye line.
            upper=rows[:max(5,int(.36*len(rows)))]
            breadth=np.percentile(fg[upper].sum(1),82)*sx
            chin=top+min((bottom-top)*.81,breadth*1.02)
        eye=chin-.472*(chin-top)
    if chin-top<.08*h or chin<=eye or eye<=top:
        raise PhotoError("无法稳定定位头部，请核对所选照片。")
    head=chin-top
    band=fg[max(0,int((top+.16*head)/sy)):min(mh,int((chin-.095*head)/sy))]
    band=band[band.sum(1)>mw*.055]
    if len(band)<4:
        raise PhotoError("未能定位头部两侧，请核对照片。")
    edges_l=band.argmax(1)
    edges_r=mw-np.flip(band,axis=1).argmax(1)
    left=float(np.percentile(edges_l,4)*sx)
    right=float(np.percentile(edges_r,96)*sx)
    if right-left<.06*w:
        raise PhotoError("头肩轮廓不完整。")
    threshold=max(3,int(.055*head/sy))
    cuts=[]
    if np.count_nonzero(edges_l<=max(2,.008*mw))>=threshold:cuts.append("left")
    if np.count_nonzero(edges_r>=mw-max(2,.008*mw))>=threshold:cuts.append("right")
    if top<=2*sy and np.mean(fg[:2])>.12:cuts.append("top")
    # A cut across the back of the head must not pull the crop toward the nose.
    expected=max(0.,head*1.09-(right-left))
    a=left-(min(expected,.16*head) if "left" in cuts else 0.)
    b=right+(min(expected,.16*head) if "right" in cuts else 0.)
    mid=(a+b)*.5
    if front and reliable:
        eyes=float(mesh[[33,133,362,263],0].mean()*w)
        mid+=np.clip((eyes-mid)*.34,-head*.027,head*.027)
    unit=.7*head+.30*(chin-eye)/.472
    return dict(x=float(mid),eye=float(eye),chin=float(chin),top=top,left=a,right=b,
                unit=float(unit),cuts=cuts)


def measure(engine, data, front, fill, white=True):
    image=decode(data)
    h,w=image.shape[:2]
    face=engine.face(image)
    alpha,_=subject_matte(engine,image,face,white)
    mesh=engine.beauty._landmarks(image,face)
    shape=silhouette(alpha,image.shape,face,mesh,front)
    joined=None
    offset=(0,0)
    used=[]
    if fill and not front and shape["cuts"]:
        path=REFERENCE_DIR/(sha256(data).hexdigest()+".png")
        if path.is_file():
            ref=decode(path.read_bytes())
            result=join_reference(image,ref,shape["cuts"])
            if result:
                joined,offset,used=result
                alpha,_=subject_matte(engine,joined,face.move(*offset) if face else None,white)
                # Retain the original eye and chin anchors. Use recovered hair for centering.
                l,t=offset
                mh,mw=alpha.shape
                sx,sy=joined.shape[1]/mw,joined.shape[0]/mh
                band=alpha[int((shape["top"]+t+.17*shape["unit"])/sy):
                           int((shape["chin"]+t-.09*shape["unit"])/sy)]>.47
                band=band[band.sum(1)>mw*.055]
                if len(band):
                    shape["left"]=float(np.percentile(band.argmax(1),4)*sx-l)
                    shape["right"]=float(np.percentile(mw-band[:,::-1].argmax(1),96)*sx-l)
                    shape["x"]=(shape["left"]+shape["right"])*.5
                shape["cuts"]=[s for s in shape["cuts"] if s not in used]
    return View(w,h,alpha,face,front,offset=offset,joined=joined,used=used,**shape)


def plan_group(engine, root, job):
    views=[]
    # A reference join changes the silhouette, the detected cuts and group scale.
    # Seedream must see the original exposure even when a historical patch exists.
    local_fill = job["options"]["fill"] and not job["options"].get("cloud", False)
    framing = job.get("framing")
    for i in range(len(job["types"])):
        prior=job["items"][i]
        if framing and ((prior and "error" not in prior) or str(i) in job.get("finish",{})):
            views.append(None)
            continue
        front=bool(job.get("plans") and job["plans"][i]["front"])
        try:
            with engine.matting_gate:
                views.append(measure(engine,(root/f"{i}.src").read_bytes(),front,
                                     local_fill,job["options"]["white"]))
        except PhotoError as err:
            views.append(err)
        except Exception as exc:
            print("Measuring portrait:",type(exc).__name__,flush=True)
            views.append(PhotoError("无法定位这张照片，请核对原图。"))
    valid=[v for v in views if isinstance(v,View)]
    if not valid:
        return views
    # The entire set has one target head size, with clearance for wide hairstyles.
    target=min(.523*H,min(.424*W*v.unit/max(v.right-v.x,v.x-v.left) for v in valid))
    for i,v in enumerate(views):
        if not isinstance(v,View):
            continue
        if framing and framing[i]:
            # Reuse only the camera-to-canvas transform, never a previous
            # stretched raster. x and y use one shared, isotropic scale.
            x,y,width,_=framing[i]
            v.scale=W/(v.w*width)
            v.dx=-x*v.w*v.scale
            v.dy=-y*v.h*v.scale
            continue
        v.scale=target/v.unit
        v.dx=W*.5-v.x*v.scale
        # 36% down from eyes to chin is the invariant facial centre.
        v.dy=H*.5-(.64*v.eye+.36*v.chin)*v.scale
    return views
