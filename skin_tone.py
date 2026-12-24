"""Colour continuity on exposed skin crossing a Seedream crop boundary."""
import cv2
import numpy as np

from layout import ease


def _outward(image, side):
    # In these coordinates the original is above the cut and the fill below it.
    if side == "bottom":
        return image
    transposed = image.swapaxes(0, 1)
    return transposed[::-1] if side == "left" else transposed


def _match_band(original, result, skin, hair, cut):
    if cut < 12 or cut + 9 > len(original):
        return
    # Sample the same short skin tracks on either side, excluding the 3px
    # feather. A collar shadow that moves laterally must not set the exposure.
    before = slice(cut-9, cut-3)
    after = slice(cut+1, cut+7)
    band = original[cut-9:cut+7].astype(np.float32)
    warm = (band[:, :, 0] - band[:, :, 2] > 4) & (band[:, :, 0] > band[:, :, 1])
    neck = skin[max(0, cut-60):cut-3].max(axis=0) > .45
    paired = neck & warm[:6].all(axis=0) & warm[-6:].all(axis=0)
    paired &= (hair[before].max(axis=0) < .15) & (hair[after].max(axis=0) < .15)
    if paired.sum() < 10:
        return

    top = cut-9
    lab = cv2.cvtColor(original[top:].astype(np.float32)/255., cv2.COLOR_RGB2LAB)
    light, red, yellow = cv2.split(lab)
    # The semantic mask can miss the tip of a narrow V-neck. Follow its
    # connected warm pixels, stopping at the cloth, hair and neutral whites.
    confidence = skin[top:]
    tint = ease((red + yellow - 1.) / 6.) * ease((red + 2.) / 4.)
    support = np.maximum(ease((confidence-.24)/.42), tint)
    # Even a coarse prediction spilling past the collar cannot recolour
    # white/blue fabric. Fade out softly on anti-aliased boundary pixels.
    warmth = original[top:, :, 0].astype(np.float32) - original[top:, :, 2]
    support *= ease((warmth-1.)/7.)
    support *= ease((light-10.)/13.) * ease((98.-light)/4.) * ease((.2-hair[top:])/.17)
    support *= ease((32.-np.hypot(red, yellow))/9.)
    # Only components in the generated half may receive colour. Do not use
    # connected skin elsewhere on the portrait to transfer a different tone.
    _, labels = cv2.connectedComponents((support[7:] > .12).astype(np.uint8))
    anchors = labels[5]
    paired &= (support[:6].min(axis=0) > .55) & (support[10:16].min(axis=0) > .55)
    for part in np.unique(anchors[paired]):
        cols = np.flatnonzero(paired & (anchors == part))
        if part == 0 or len(cols) < 10:
            continue
        old = np.median(lab[:6, cols], axis=0)
        new = np.median(lab[10:16, cols], axis=0)
        lit = (old[:, 0] >= np.percentile(old[:, 0], 35)) & (new[:, 0] >= np.percentile(new[:, 0], 35))
        if lit.sum() < 6:
            continue
        shifts = (old-new)[lit]
        delta = np.median(shifts, axis=0)
        spread = np.median(np.linalg.norm(shifts-delta, axis=1))
        size = np.linalg.norm(delta)
        if size < 1.8 or size > 32 or spread > max(3., size*.65):
            continue
        delta = np.clip(delta, [-19., -13., -13.], [19., 13., 13.]).astype(np.float32)
        # Use an offset, never a flat recolour. Keep natural texture, protect
        # deep folds and reject connected pixels unlike the sample at the cut.
        ref = np.median(new[lit], axis=0)
        distance = np.hypot(red[7:]-ref[1], yellow[7:]-ref[2])
        amount = support[7:] * (labels == part) * ease((17.-distance)/9.)
        amount *= ease((light[7:]-ref[0]+54.)/36.)
        amount = cv2.GaussianBlur(amount, (5, 5), 1.) * (labels == part)
        amount[:2] *= ease(np.array([[1/3], [2/3]], np.float32))
        mask = amount > .01
        if not mask.any():
            continue
        adjusted = lab[7:][mask] + amount[mask, None]*delta
        adjusted[:, 0] = np.clip(adjusted[:, 0], 0., 100.)
        pixels = cv2.cvtColor(adjusted[:, None, :], cv2.COLOR_LAB2RGB)[:, 0]
        result[cut-2:][mask] = np.rint(255*pixels).clip(0, 255).astype(np.uint8)


def match_fill_skin(engine, rgb, report):
    """Return a corrected variant, or None if there is no reliable colour step."""
    if not report.get("arkDone") or report.get("colorSpace") != "sRGB" or not report.get("frame"):
        return None
    h, w = rgb.shape[:2]
    below_chin = max(0, round(report["frame"][2]) + 36)
    edges = report.get("skinCuts")
    if edges is None:
        # Older results only recorded marker positions. A bottom cut is
        # unambiguous, whereas a side mark may have repaired hair alone.
        edges = [("bottom", round(pos*h), 0) for side, pos in report.get("marks", [])
                 if side == "bottom" and 0 < pos < 1]
    if not edges or below_chin >= h:
        return None
    with engine.matting_gate:
        parts = engine.beauty._skin_parts(rgb)
    skin = cv2.resize(parts["body_skin"] + parts["face_skin"], (w, h))
    hair = cv2.resize(parts["hair"], (w, h))
    output = rgb.copy()
    # Restrict every view to below the chin. Always estimate from the unedited
    # base so intersecting cuts cannot accumulate two colour corrections.
    for side, seam, first in edges:
        start = max(below_chin, first + 44) if side != "bottom" else below_chin
        if start >= h:
            continue
        cut = seam-start if side == "bottom" else seam
        if side == "left":
            cut = w-1-seam
        views = [_outward(value[start:], side) for value in (rgb, output, skin, hair)]
        _match_band(*views, cut)
    return output if np.any(output != rgb) else None
