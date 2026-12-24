"""Geometry-only shoulder continuation and local repair of a severed hair contour."""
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


def taper(distance, gap, reach):
    # Smooth monotone inverse sampling. No repeated, mirrored or blank columns.
    extent=max(reach+gap,1.86*gap)
    return gap*np.maximum(0,1-distance/extent)**1.55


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


def project(image,v,fill,white,pad=0):
    """Local processing only. Seedream jobs use the original image canvas."""
    h,w=image.shape[:2]
    scale=v.scale
    left=v.dx-v.offset[0]*scale
    top=v.dy-v.offset[1]*scale
    right=left+w*scale
    mh,mw=v.alpha.shape
    inset=flat_margin(v.alpha[::-1,mw//4:3*mw//4].T)
    bottom=top+scale*(h-pad) if pad else top+h*scale*(1.-inset/mh)
    y,x=np.ogrid[:H,:W]
    x=x.astype(np.float32);y=y.astype(np.float32)
    mx=np.broadcast_to(x,(H,W)).copy()
    my=np.broadcast_to(y,(H,W)).copy()
    marks=[]
    for edge in v.used:
        origin={"left":v.dx/W,"right":(v.dx+v.w*scale)/W,"top":v.dy/H,
                "bottom":(v.dy+v.h*scale)/H}[edge]
        if 0<origin<1:marks.append([edge,round(float(origin),6)])
    # Keep normal chest crops reaching the bottom of the frame. Only the
    # lower part of the garment is sampled more gradually, never the face.
    if bottom<H+6:
        gap=H-bottom+max(6,scale*3)
        chin=v.chin*scale+v.dy
        if pad and gap>.085*H and bottom-chin>max(36,.095*H):
            # Avoid collapsing several hundred output rows into the last few
            # pixels of a letterboxed selfie. Ramp in gradually below the chin.
            reach=H-1-chin
            fade=min(.095*H,.28*reach)
            dist=np.maximum(0.,y-chin)
            blend=np.where(dist<fade,dist*dist/(2*fade),dist-.5*fade)
            my-=gap*blend/(reach-.5*fade)
        else:
            my-=taper(H-1-y,gap,max(32,min(.19*H,bottom-.69*H)))
    for side,gap,direction in [("left",left,1),("right",W-right,-1)]:
        contact=shoulder(v,side)
        inset=contact[2] if contact is not None else 0.
        if gap+inset < -6:continue
        distance=x if direction>0 else W-1-x
        margin=max(6.,scale*3)
        if contact is not None:
            shoulder_y,slope,_=contact
            pull=taper(distance,max(0,gap+inset+margin),.159*W)
            start=max(.595*H,min(shoulder_y-.067*H,.703*H))
            end=max(start+22,min(shoulder_y-7,.798*H))
            transition=ease((my-start)/(end-start))
            offset=pull*transition
            mx+=direction*offset
            my-=offset*slope*(1-.90*ease((y-shoulder_y)/max(100,H-shoulder_y)))
        if side in v.cuts and (not fill or v.front):
            # With generation disabled only real source pixels are sampled.
            pull=taper(distance,max(0,gap+margin),.159*W)
            mx+=direction*pull*(1-transition if contact is not None else 1.)
    mx=(mx-left)/scale
    my=(my-top)/scale
    rgb=cv2.remap(image,mx,my,cv2.INTER_CUBIC,borderMode=cv2.BORDER_REPLICATE)
    alpha=cv2.remap(v.alpha,mx*mw/w,my*mh/h,cv2.INTER_CUBIC,borderMode=cv2.BORDER_REPLICATE)
    alpha=np.clip(alpha,0.,1.)
    # Replication is needed to locate a genuinely severed contour. Everywhere
    # else stop at the last real pixel, including isolated flyaways at the top.
    coverage=np.ones_like(alpha)
    for side,d in (("top",my),("left",mx),("right",w-1-mx)):
        if side not in v.cuts or not fill or v.front:
            np.minimum(coverage,ease((d*scale+1.)/6.),out=coverage)
    alpha*=coverage
    if not white:
        extend_backdrop(image,v.alpha,rgb,mx,my,coverage)
    # Missing pixels are precisely those beyond this pose's known source.
    # Garment pixels already covered by the smooth projection are excluded.
    gaps={}
    if fill and not v.front:
        for side in v.cuts:
            if side=="left": missing=mx<0
            elif side=="right": missing=mx>=w
            elif side=="top": missing=my<0
            else:continue
            actual=missing & (alpha>.13)
            if np.count_nonzero(actual)<64:continue
            mark={"left":left/W,"right":right/W,"top":top/H}[side]
            if 0<mark<1:
                gaps[side]=(missing,actual,float(mark))
    return rgb,alpha,marks,gaps


def restore(engine,rgb,alpha,gaps,marks,white):
    # Use a local high-resolution context and an overlap, not a full-frame
    # 512px prediction pasted at the source boundary.
    for side,(missing,actual,mark) in gaps.items():
        ys,xs=np.nonzero(actual)
        y0,y1=int(ys.min()),int(ys.max()+1)
        x0,x1=int(xs.min()),int(xs.max()+1)
        span=max(384,min(W,max(y1-y0,x1-x0)+int(.18*H)))
        cx=int((x0+x1)/2);cy=int((y0+y1)/2)
        if side=="top":cy=y0
        x0=max(0,min(W-span,cx-span//2))
        y0=max(0,min(H-span,cy-span//2))
        section=np.s_[y0:y0+span,x0:x0+span]
        tile=rgb[section]
        outside=missing[section].astype(np.uint8)
        # Give the model adjacent real hair and a small clean background margin.
        distance=cv2.distanceTransform(1-outside,cv2.DIST_L2,3)
        overlap=max(22,int(.047*span))
        area=(distance<overlap).astype(np.float32)
        chip=cv2.resize(tile,(512,512),interpolation=cv2.INTER_AREA).astype(np.float32)/255.
        mask=cv2.resize(area,(512,512),interpolation=cv2.INTER_NEAREST)
        result=engine.beauty.lama.run(None,{"image":np.ascontiguousarray(chip.transpose(2,0,1)[None]),
                                             "mask":np.ascontiguousarray(mask[None,None])})[0][0]
        pred=cv2.resize(np.clip(result.transpose(1,2,0),0.,255.),(span,span),interpolation=cv2.INTER_CUBIC)
        # Match the local low-frequency colour. Preserve the detailed inner
        # band and use a feathered transition instead of a vertical paste.
        blurred=cv2.GaussianBlur(tile,(0,0),1.35)
        fine=tile.astype(np.float32)-blurred
        weight=1.-ease(distance/overlap)
        blend=weight[:,:,None]
        tile[:]=np.clip((1-blend)*tile+blend*pred+fine*blend*(1-blend),0,255).astype(np.uint8)
        if white:
            # Broken hair can produce a weak fringe. Re-segment the extension
            # and whiten only background pixels beyond the source.
            with engine.matting_gate:
                a=engine.segment(rgb)
            a=cv2.resize(a,(W,H),interpolation=cv2.INTER_LINEAR)[section]
            tile[:]=np.clip(tile+(255.-tile)*((1.-ease(a/.33))*weight)[:,:,None],0,255).astype(np.uint8)
            alpha[section]=alpha[section]*(1-weight)+a*weight
        marks.append([side,round(mark,6)])
    return rgb,alpha


def check_garment(alpha):
    # If a significant strip vanished, ask for review rather than report a completed repair.
    for band in (alpha[-int(.16*H):,:],alpha[int(.71*H):,:].T,alpha[int(.71*H):,::-1].T):
        row=np.mean(band>.4,axis=1)
        if len(row)>64 and np.max(row)>0 and np.max(np.abs(np.diff(row)))>.55:
            return False
    return True
