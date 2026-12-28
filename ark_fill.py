"""Create a single edit request, then composite only the missing edge bands locally."""
import cv2
import numpy as np

from ark_access import ArkFailure
from extension import flat_margin, shoulder
from layout import H, W, ease, registration
from portrait import PhotoError


def original_canvas(image, plan):
    """Place original pixels on the target canvas. No synthesis or edge warping."""
    if plan.joined is not None or image.shape[:2] != (plan.h, plan.w):
        raise PhotoError("需要从原图重新定位后才能使用 Seedream。")
    transform = np.array([[plan.scale, 0, plan.dx], [0, plan.scale, plan.dy]], np.float64)
    rgb = cv2.warpAffine(image, transform, (W, H), flags=cv2.INTER_CUBIC,
                         borderMode=cv2.BORDER_CONSTANT, borderValue=(255, 255, 255))
    mh, mw = plan.alpha.shape
    transform[0, 0] *= plan.w / mw
    transform[1, 1] *= plan.h / mh
    alpha = cv2.warpAffine(plan.alpha, transform, (W, H), flags=cv2.INTER_LINEAR,
                           borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    return rgb, np.clip(alpha, 0., 1.)


def hair_regions(plan):
    # Locate real contact on the inside of the cut. Never propagate hair or
    # sleeve pixels into the margin just to decide where to request outpainting.
    a = plan.alpha
    mh, mw = a.shape
    h,w = plan.joined.shape[:2] if plan.joined is not None else (plan.h,plan.w)
    left,top = plan.dx-plan.offset[0]*plan.scale, plan.dy-plan.offset[1]*plan.scale
    sx, sy = plan.scale * w / mw, plan.scale * h / mh
    head_end = min(mh, max(1, round((plan.chin + plan.offset[1] + .04*plan.unit) * mh / h)))
    for side in plan.cuts:
        if side == "top":
            seam, length = round(top), W
            contact = a[:max(2, round(.008*mh)), :].max(0)
            offset, step = left, sx
        elif side in ("left", "right"):
            seam, length = round(left + (w*plan.scale if side == "right" else 0)), H
            strip = a if side == "left" else a[:, ::-1]
            contact = strip[:head_end, :max(2, round(.008*mw))].max(1)
            offset, step = top, sy
        else:
            continue
        along = np.flatnonzero(contact > .13)
        limit = H if side == "top" else W
        gap = W - seam if side == "right" else seam
        if not 0 < seam < limit or len(along) * step * gap < 256:
            continue
        start = max(0, round(offset + along[0]*step) - 70)
        end = min(length, round(offset + (along[-1]+1)*step) + 70)
        if end - start > 32:
            yield side, seam, start, end, "头发与发际轮廓"


def garment_regions(plan, pad):
    # Inspect the actual crop, including any registered reference margins.
    scale = plan.scale
    chin = plan.chin * scale + plan.dy
    h,w = plan.joined.shape[:2] if plan.joined is not None else (plan.h,plan.w)
    left,top = plan.dx-plan.offset[0]*scale, plan.dy-plan.offset[1]*scale
    for side in ("left", "right"):
        contact = shoulder(plan, side)
        if contact is None:
            continue
        y, _, inset = contact
        gap = (left if side == "left" else W - left - w * scale) + inset
        if 32 <= gap < .43 * W and y < H - 42:
            seam = round(gap if side == "left" else W - gap)
            yield side, seam, max(0, round(max(y - 74, chin - 52))), H, "肩线、袖子和衣料"
    a = plan.alpha
    mh, mw = a.shape
    inset = flat_margin(a[::-1, mw//4:3*mw//4].T)
    rows = round((h - pad) / h * mh) if pad else mh - inset
    end = round(top + h * scale * rows / mh)
    band = a[max(0, rows - max(4, round(mh * .022))):rows]
    if (chin + 16 < end <= H - 36 and band.size and np.mean(band > .42) > .18):
        yield "bottom", end, 0, W, "上衣下沿、肩膀和布料纹理"


def repair_weights(areas, face, plan):
    # Feather into the known side of each seam without writing to the face.
    weight = np.zeros((H, W), np.float32)
    boxes, marks = [], []
    for side, seam, first, last, subject in areas:
        vertical = side in ("left", "right")
        n, length = (W, H) if vertical else (H, W)
        if not 0 < seam < n or first >= last:
            continue
        sign = 1 if side in ("left", "top") else -1
        across = (np.arange(n, dtype=np.float32) - seam) * sign
        # Prompt context may extend inside the crop. Only a thin seam may
        # actually blend there, so a shifted prediction cannot replace a temple.
        depth = 22 if "头发" in subject else 42
        ramp = ease((3 - across) / 3)
        span = np.ones(length, np.float32)
        along = np.arange(length, dtype=np.float32)
        if first > 0:
            span *= ease((along - first) / 44)
        if last < length:
            span *= ease((last - 1 - along) / 44)
        layer = np.outer(span, ramp) if vertical else np.outer(ramp, span)
        np.maximum(weight, layer, out=weight)
        l, r = (0, min(n, seam+depth)) if sign > 0 else (max(0, seam-depth), n)
        x, y, u, v = (l, first, r, last) if vertical else (first, l, last, r)
        box = [round(999*t) for t in (x/W, y/H, u/W, v/H)]
        boxes.append("<bbox>" + " ".join(map(str, box)) + "</bbox> 补齐" + subject)
        mark = [side, round(seam/n, 6)]
        if mark not in marks:
            marks.append(mark)

    if face is not None:
        x, y = face.x - 12, face.y - 10
        u, v = face.x + face.width + 12, face.y + face.height + 18
    else:
        # A very oblique profile can be missed by the face detector.
        x, u = W * .19, W * .81
        y = (plan.eye - plan.unit * .26) * plan.scale + plan.dy
        v = plan.chin * plan.scale + plan.dy + 18
    yy, xx = np.ogrid[:H, :W]
    outside = np.maximum(np.maximum(x-xx, xx-u), np.maximum(y-yy, yy-v))
    weight *= ease(outside / 18)
    return weight, boxes, marks


def _registered(source, candidate, weight):
    # Reject a new composition. A near-identical unshifted image needs no resampling.
    if candidate.shape != source.shape:
        h,w = candidate.shape[:2]
        if abs(w*H/(h*W)-1.) > .01:
            raise ArkFailure("云端结果宽高比已变化，已保留原构图。")
        k = max(W/w,H/h)
        transform = np.float64([[k,0,(W-k*w)/2],[0,k,(H-k*h)/2]])
        candidate = cv2.warpAffine(candidate,transform,(W,H),flags=cv2.INTER_CUBIC,
                                   borderMode=cv2.BORDER_REPLICATE)
    anchors = (weight == 0) & (source.min(axis=2) < 222)
    if np.count_nonzero(anchors) < 4096:
        raise ArkFailure("原图缺少可靠的对齐区域。")

    def difference(image):
        return cv2.absdiff(source, image)[anchors].mean()

    error = difference(candidate)
    if error <= 6:
        return candidate
    try:
        small = (W//2, H//2)
        matrix = registration(cv2.resize(source, small), cv2.resize(candidate, small))
        matrix[:, 2] *= 2
    except (PhotoError, cv2.error):
        raise ArkFailure("云端图与原片未能对齐。") from None
    if abs(matrix[0, 0] - 1) > .04 or np.max(np.abs(matrix[:, 2])) > 46:
        raise ArkFailure("云端图构图变化过大。")
    aligned = cv2.warpAffine(candidate, matrix, (W, H), flags=cv2.INTER_CUBIC,
                             borderMode=cv2.BORDER_REPLICATE)
    aligned_error = difference(aligned)
    if min(error, aligned_error) > 22:
        raise ArkFailure("云端图与原片差异过大。")
    return aligned if aligned_error < error else candidate


def repair(engine, send, rgb, alpha, plan, face, areas, white):
    weight, boxes, marks = repair_weights(areas, face, plan)
    if not boxes or np.count_nonzero(weight > .5) < 512:
        raise ArkFailure("缺口太小或靠近面部，未上传。")
    prompt = ("图1是按原始比例放入画布的人像。只从原片截断处向外延续，限定在"
              + "，".join(boxes) + "。保持原有头部大小、朝向、姿态、五官、耳朵、下巴、发际线和光线不变。"
              "禁止重新绘制人脸、增加人物或配饰、改变构图、美颜或添加文字。")
    if any("头发" in subject for *_, subject in areas):
        prompt += "沿截断处的头部曲线和发丝走向自然延伸，保持发量和头顶留白，不增加额外轮廓。"
    if any("头发" not in subject for *_, subject in areas):
        prompt += ("沿原有肩线、衣服颜色和褶皱继续补齐衣料，自然衔接到画面边缘。"
                   "领口、颈部和肩部露出的皮肤以图1截断处相邻的原有皮肤为准，保持肤色、明暗和白平衡连续，"
                   "保留衣领投影，不美白、不加深、不偏红，不扩大露肤范围。")
    prompt += "背景保持纯白。" if white else "延续原有背景和光影。"
    generated = _registered(rgb, send(rgb, prompt), weight)
    with engine.matting_gate:
        matte = cv2.resize(engine.segment(generated), (W, H), interpolation=cv2.INTER_LINEAR)
    matte = np.clip(matte, 0., 1.)
    # Check each edge just beyond its original cut. A new sleeve must not
    # mask a failed repair at the back of the head on the same photograph.
    for side, seam, first, last, _ in areas:
        vertical = side in ("left", "right")
        start, end = (max(0, seam-28), seam) if side in ("left", "top") else (seam, seam+28)
        block = np.s_[first:last, start:end] if vertical else np.s_[start:end, first:last]
        new = weight[block] > .95
        if new.sum() < 256 or np.count_nonzero(new & (matte[block] > .36)) < min(192, .04*new.sum()):
            raise ArkFailure("云端结果未能补齐所有缺口。")
    if white:
        keep = ease(matte / .32)[:, :, None]
        generated = np.clip(generated * keep + 255 * (1 - keep), 0, 255)
    # Only composite the narrow repair area. All protected pixels remain byte-identical.
    zone = weight > 0
    blend = weight[zone, None]
    merged = rgb.copy()
    merged[zone] = np.clip(rgb[zone]*(1-blend) + generated[zone]*blend + .5, 0, 255).astype(np.uint8)
    return merged, alpha*(1-weight) + matte*weight, marks
