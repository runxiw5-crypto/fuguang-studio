"""Proportional placement and optional local inpainting at cut edges."""
import cv2
import numpy as np

from layout import W,H,ease


def flat_margin(strip):
    """Recognise a straight crop edge inside a previously padded input."""
    if not strip.size:
        return 0
    n=strip.shape[1]
    area=np.mean(strip>.45,axis=0)
    contact=np.flatnonzero(area>.28)
    if not len(contact):
        return 0
    k=int(contact[0])
    radius=max(2,round(.006*n))
    if not radius<=k<.30*n or np.max(area[:max(1,k-radius)])>.05:
        return 0
    if np.median(area[k:k+radius])<.4:
        return 0
    return k


def shoulder(v, side):
    # Look for a sustained clothing edge, below the chin. A tuft of hair above
    # the shoulder must not be mistaken for the upper edge of the sleeve.
    a=v.alpha if side=="left" else v.alpha[:,::-1]
    mh,mw=a.shape
    ih,iw=v.joined.shape[:2] if v.joined is not None else (v.h,v.w)
    sx,sy=iw/mw*v.scale,ih/mh*v.scale
    top=v.dy-v.offset[1]*v.scale
    first=max(0,int((v.chin+v.offset[1]-.045*v.unit)*mh/ih))
    inset=flat_margin(a[first:])
    xx=inset+np.linspace(2,max(5,int(.094*mw)),16,dtype=int)
    starts=[]
    for x in xx:
        rows=np.flatnonzero(a[first:,x]>.42)
        if len(rows)<.025*mh:continue
        # Ignore short runs separated from the body by a large empty interval.
        gaps=np.flatnonzero(np.diff(rows)>max(3,mh*.02))
        y=rows[gaps[-1]+1] if len(gaps) else rows[0]
        starts.append(((x-inset)*sx,top+(first+y)*sy))
    if len(starts)<7 or starts[0][0]>.03*mw*sx:
        return None
    near=np.median(starts[:4],axis=0)
    far=np.median(starts[-4:],axis=0)
    slope=float(np.clip((near[1]-far[1])/max(1,far[0]-near[0]),.09,.92))
    return float(near[1]+near[0]*slope),slope,inset*sx


def extend_backdrop(image,matte,rgb,mx,my,coverage):
    """Match the original backdrop at uncropped edges. Never repeat a hair pixel into the margin."""
    if coverage.min()>=1.:
        return
    h,w=image.shape[:2]
    size=(max(8,round(320*w/max(h,w))),max(8,round(320*h/max(h,w))))
    low=cv2.resize(image,size,interpolation=cv2.INTER_AREA)
    person=cv2.resize(matte,size,interpolation=cv2.INTER_AREA)>.025
    mask=cv2.dilate(person.astype(np.uint8),np.ones((5,5),np.uint8))
    if mask.all():
        return
    clean=cv2.inpaint(low,mask,3,cv2.INPAINT_TELEA)
    clean=cv2.GaussianBlur(clean,(0,0),1.2)
    background=cv2.remap(clean,mx*(size[0]/w),my*(size[1]/h),cv2.INTER_LINEAR,
                         borderMode=cv2.BORDER_REFLECT_101)
    weight=coverage[:,:,None]
    rgb[:]=np.clip(rgb*weight+background*(1.-weight)+.5,0,255).astype(np.uint8)


def padded_bottom(image):
    """Find a real horizontal seam. A white wall or white clothing is not padding."""
    h,w=image.shape[:2]
    rows=image[::-1,::max(1,w//260)]
    blank=np.mean(rows.min(axis=2)>=249,axis=1)>.995
    active=np.flatnonzero(~blank)
    if not len(active):
        return 0
    pad=int(active[0])
    if not .04*h<pad<.46*h:
        return 0
    # JPEG blocks can put a few faint grey pixels on the blank side of the seam.
    # The actual photo begins with a sustained, full-width change in brightness.
    window=rows[pad:pad+min(20,max(10,h//75))]
    changed=np.mean(window.min(axis=2)<232,axis=1)>.38
    first=np.flatnonzero(changed[:-2] & changed[1:-1] & changed[2:])
    return pad+int(first[0]) if len(first) else 0


def missing_shoulder(v, pad):
    """Flag a padded source that ends just below the chin, in camera coordinates."""
    if not pad or v.joined is not None or v.h-pad-v.chin>.58*v.unit:
        return ""
    h,w=v.alpha.shape
    end=round((v.h-pad)*h/v.h)
    start=max(0,round(end-.12*v.unit*h/v.h))
    band=v.alpha[start:end]>.50
    valid=band[band.sum(1)>w*.06]
    side=""
    if len(valid):
        left=float(np.median(valid.argmax(1)))*v.w/w
        right=float(w-np.median(valid[:,::-1].argmax(1)))*v.w/w
        if left>v.left+.08*v.unit and right>=v.right-.08*v.unit:
            side="左"
        elif right<v.right-.08*v.unit and left<=v.left+.08*v.unit:
            side="右"
    return "请检查"+side+"肩 · 原片下方留白，建议补拍"


def project(image, v, white):
    """One scale and translation for every pixel, including the torso and edges."""
    h,w=image.shape[:2]
    k=v.scale
    left,top=v.dx-v.offset[0]*k, v.dy-v.offset[1]*k
    mh,mw=v.alpha.shape
    matrix=np.array([[k,0.,left],[0.,k,top]], np.float64)
    rgb=cv2.warpAffine(image,matrix,(W,H),flags=cv2.INTER_CUBIC,
                       borderMode=cv2.BORDER_CONSTANT,borderValue=(255,255,255))
    matrix[0,0]*=w/mw
    matrix[1,1]*=h/mh
    alpha=cv2.warpAffine(v.alpha,matrix,(W,H),flags=cv2.INTER_LINEAR,
                         borderMode=cv2.BORDER_CONSTANT,borderValue=0)
    if not white:
        # Only the backdrop may extend past the available photograph.
        x=(np.arange(W,dtype=np.float32)-left)/k
        y=(np.arange(H,dtype=np.float32)-top)/k
        mx,my=np.meshgrid(x,y)
        coverage=((mx>=0)&(mx<=w-1)&(my>=0)&(my<=h-1)).astype(np.float32)
        extend_backdrop(image,v.alpha,rgb,mx,my,coverage)
    marks=[]
    for edge in v.used:
        origin={"left":v.dx/W,"right":(v.dx+v.w*k)/W,"top":v.dy/H,
                "bottom":(v.dy+v.h*k)/H}[edge]
        if 0<origin<1:marks.append([edge,round(float(origin),6)])
    return rgb,np.clip(alpha,0.,1.),marks


def restore(engine, rgb, alpha, weight, white):
    """Predict missing pixels once, using a square context and the protected repair mask."""
    zone=weight>0
    ys,xs=np.nonzero(zone)
    if len(xs)<64:
        return rgb,alpha,False
    # A vertical crop can be taller than the canvas is wide. Pad the model
    # input to a square instead of squeezing the photograph to 512 x 512.
    span=min(max(W,H),max(512,int(max(np.ptp(xs),np.ptp(ys)))+1+round(.18*H)))
    w,h=min(span,W),min(span,H)
    x=max(0,min(W-w,(int(xs.min())+int(xs.max())-w)//2))
    y=max(0,min(H-h,(int(ys.min())+int(ys.max())-h)//2))
    region=np.s_[y:y+h,x:x+w]
    x0,y0=(span-w)//2,(span-h)//2
    inner=np.s_[y0:y0+h,x0:x0+w]
    chip=np.full((span,span,3),255,np.uint8)
    chip[inner]=rgb[region]
    missing=np.zeros((span,span),np.float32)
    missing[inner]=zone[region]
    small=cv2.resize(chip,(512,512),interpolation=cv2.INTER_AREA).astype(np.float32)/255.
    mask=(cv2.resize(missing,(512,512),interpolation=cv2.INTER_AREA)>.05).astype(np.float32)
    result=engine.beauty.lama.run(None,{"image":np.ascontiguousarray(small.transpose(2,0,1)[None]),
                                        "mask":mask[None,None]})[0][0]
    predicted=cv2.resize(result.transpose(1,2,0),(span,span),interpolation=cv2.INTER_CUBIC)[inner]
    candidate=rgb.copy()
    candidate[region][zone[region]]=np.clip(predicted[zone[region]],0,255).astype(np.uint8)
    with engine.matting_gate:
        matte=cv2.resize(engine.segment(candidate),(W,H),interpolation=cv2.INTER_LINEAR)
    matte=np.clip(matte,0.,1.)
    if np.count_nonzero((matte>.36)&(weight>.5))<64:
        return rgb,alpha,False
    fill=candidate[zone].astype(np.float32)
    if white:
        fill=255.-(255.-fill)*ease(matte[zone,None]/.33)
    opacity=weight[zone,None]
    rgb[zone]=np.clip(rgb[zone]*(1.-opacity)+fill*opacity+.5,0,255).astype(np.uint8)
    return rgb,alpha*(1.-weight)+matte*weight,True


def check_garment(alpha):
    # If a significant strip vanished, ask for review rather than report a completed repair.
    for band in (alpha[-int(.16*H):,:],alpha[int(.71*H):,:].T,alpha[int(.71*H):,::-1].T):
        row=np.mean(band>.4,axis=1)
        if len(row)>64 and np.max(row)>0 and np.max(np.abs(np.diff(row)))>.55:
            return False
    return True
