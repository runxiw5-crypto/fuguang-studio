"""Extra checks for cluttered backgrounds. Only requested for white cutouts."""
import cv2
import numpy as np

from portrait import main_matte


def ramp(x, lo, hi):
    t = np.clip((x-lo)/(hi-lo), 0., 1.)
    return t*t*(3.-2.*t)


def trim_props(engine, image, a):
    """Find substantial background attached to a sleeve, not isolated hairs.

    The parts model locates the clothing independently of PP-Matting. A single
    weak prediction never removes detail. Limit the correction to large
    disagreements connected to the outside, and keep the original soft matte
    as an upper bound throughout.
    """
    h, w = a.shape
    size = (w, h)
    parts = engine.beauty._skin_parts(image)
    person = cv2.resize(1.-parts["background"], size)
    solid = a > .64
    small = min(h, w)
    minimum = max(24, round(.00085*small*small))
    if np.count_nonzero(solid & (person < .25)) < minimum:
        return a
    # Hair, accessory and skin probabilities are already included in person.
    alternate = engine.beauty._skin_parts(image[:, ::-1])
    other = cv2.resize(1.-alternate["background"][:, ::-1], size)
    support = np.maximum(person, other)
    shared = solid & (support > .65)
    if np.count_nonzero(shared) < .46*np.count_nonzero(solid):
        return a
    outside = (support < .31).astype(np.uint8)
    # Background may meet any of the four sides (including the lower edge).
    border = cv2.copyMakeBorder(outside, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=1)
    cv2.floodFill(border, None, (0, 0), 2)
    suspect = ((border[1:-1, 1:-1] == 2) & (a > .39)).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(suspect)
    if count < 2:
        return a
    thick = cv2.distanceTransform(suspect, cv2.DIST_L2, 3)
    substantial = np.zeros(count, bool)
    substantial[labels[thick > max(2.4, .008*small)]] = True
    substantial &= stats[:, cv2.CC_STAT_AREA] >= minimum
    substantial[0] = False
    region = substantial[labels]
    if not region.any():
        return a
    distance = cv2.distanceTransform((~region).astype(np.uint8), cv2.DIST_L2, 3)
    weight = 1.-ramp(distance, .028*small, .065*small)

    # Fit the semantic transition to the real colour boundary. Avoid bleeding
    # from a coarse skin or clothing mask into the untouched portrait.
    guide = cv2.resize(cv2.cvtColor(image, cv2.COLOR_RGB2GRAY), size,
                       interpolation=cv2.INTER_AREA).astype(np.float32)
    def mean(field):
        return cv2.blur(field, (9, 9))
    mu, p = mean(guide), mean(support)
    slope = (mean(guide*support)-mu*p)/(mean(guide*guide)-mu*mu+55.)
    fit = mean(slope)*guide + mean(p-slope*mu)
    bound = ramp(.55*fit+.45*support, .21, .82)
    return a - weight*np.maximum(0., a-bound)


def subject_matte(engine, image, face, white):
    alpha, body = main_matte(engine.segment(image), image.shape, face)
    if not white:
        return alpha, body
    refined = trim_props(engine, image, alpha)
    if refined is alpha:
        return alpha, body
    # Remove disconnected remnants before measuring, so a cushion cannot move
    # the portrait or trigger the existing shoulder extension.
    return main_matte(refined, image.shape, face)


def refine_hair(rgb, alpha, limit, scale):
    """Tighten haze on low-contrast or magnified edges without resampling the face."""
    h, w = alpha.shape
    stop = max(0, min(h, int(limit)))
    if stop < 16:
        return alpha
    a = alpha[:stop]
    gray = cv2.cvtColor(rgb[:stop], cv2.COLOR_RGB2GRAY).astype(np.float32)
    r = max(5, round(.008*w))
    size = (2*r+1, 2*r+1)
    avg = cv2.blur(gray, size)
    variance = np.maximum(0., cv2.blur(gray*gray, size)-avg*avg)
    dark = (1.-ramp(avg, 42., 86.))*(1.-ramp(variance, 95., 490.))
    # A small subject magnified several times has wide, fuzzy bands even
    # against a light background. Estimate detail at the output pixel scale.
    enlarged = float(ramp(scale, 1.45, 3.25))
    residual = np.abs(gray-cv2.GaussianBlur(gray, (0, 0), 1.35))
    texture = cv2.blur(residual, (9, 9))
    smooth = 1.-ramp(texture, 1.35, 6.)
    weight = np.maximum(dark, smooth*(.59+.39*enlarged))

    # Use the continuous central contour for position, not the outermost wisps.
    # Normalizing by the gradient keeps the transition narrow even on a plateau.
    core = ramp(a, .35, .88)
    # Estimate the outer curve at reduced resolution. This rejects short
    # stepped protrusions without blurring the RGB image or its texture.
    reduced = cv2.resize(core, (max(1,w//3), max(1,stop//3)), interpolation=cv2.INTER_AREA)
    reduced = cv2.GaussianBlur(reduced, (0, 0), max(.75, (.0024+.0008*enlarged)*w))
    guide = cv2.resize(reduced, (w, stop), interpolation=cv2.INTER_CUBIC)
    gx = cv2.Sobel(guide, cv2.CV_32F, 1, 0, scale=.125)
    gy = cv2.Sobel(guide, cv2.CV_32F, 0, 1, scale=.125)
    distance = (guide-.5)/np.maximum(cv2.magnitude(gx, gy), .023)
    # Only return texture very close to the true edge. A detached bright or
    # dark fleck farther out is usually window grain or a background object.
    strands = ramp(residual, 1.7, 13.) * ramp(distance, -5., -1.)
    edge = ramp(distance + strands, -2.6, 2.2)
    edge += strands*.47*(1.-edge)
    # Protect dense hair, sharp wisps and transparent gaps. All changes stay
    # inside the existing mask, so no face or backdrop is synthesized.
    edge = np.minimum(edge, ramp(a, .02, .52))
    edge = np.maximum(edge, ramp(a, .87, .99))
    # Avoid isolated stubble outside the contour while retaining fine lines
    # with local contrast. Never alter the opaque interior.
    weight = np.maximum(weight, smooth*ramp(-distance, 3., 9.)*(1.-ramp(a, .36, .7)))
    weight *= 1.-ramp(np.arange(stop, dtype=np.float32)[:, None], stop-.055*h, stop)
    mask = alpha.copy()
    mask[:stop] = a + weight*(edge-a)
    return mask
