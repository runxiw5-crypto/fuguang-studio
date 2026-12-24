"""Opt-in B contour pass for a finished 1440 x 1920 white portrait."""
import cv2
import numpy as np

from subject_edges import ramp


def smooth(line, sigma):
    # Normalized Gaussian over arc length. Do not connect the two shoulders.
    r = int(np.ceil(3.5*sigma))
    kernel = np.exp(-.5*(np.arange(-r, r+1)/sigma)**2)
    def blur(col):
        return np.convolve(col, kernel, "full")[r:r+len(col)]
    n = blur(np.ones(len(line)))
    return np.column_stack([blur(col)/n for col in line.T])


def normals(line):
    i = np.arange(len(line))
    dx, dy = (line[np.minimum(i+5, len(line)-1)]-line[np.maximum(i-5, 0)]).T
    return np.column_stack((-dy, dx))/np.maximum(.001, np.hypot(dx, dy))[:, None]


def sample(field, points, shape):
    # The parts model and the matte run at different resolutions.
    h, w = field.shape
    x, y = (points * (w/shape[1], h/shape[0])).T.astype(np.float32)
    return cv2.remap(field, x[None], y[None], cv2.INTER_LINEAR,
                     borderMode=cv2.BORDER_REPLICATE)[0]


def outline(alpha):
    """Trace the outer 50% crossing at subpixel positions, then sample every pixel."""
    h, w = alpha.shape
    fg = (alpha >= .5).astype(np.uint8)
    code = fg[:-1, :-1]+2*fg[:-1, 1:]+4*fg[1:, 1:]+8*fg[1:, :-1]
    ys, xs = np.nonzero((code != 0) & (code != 15))
    if len(xs) < 150 or len(xs) > 100000:
        return None
    # One id per grid edge, shared by both of its cells. Resolve saddle
    # points with the average coverage to keep the path continuous.
    sides = ((), (0,3), (0,1), (1,3), (1,2), (0,1,2,3), (0,2), (2,3),
             (2,3), (0,2), (0,1,2,3), (1,2), (1,3), (0,1), (0,3), ())
    links = {}
    for y, x, c in zip(ys.tolist(), xs.tolist(), code[ys,xs].tolist()):
        key = 2*(w*y+x)
        edges = (key, key+3, key+2*w, key+1)
        which = sides[c]
        if len(which) == 4 and bool(c & 1) != (alpha[y:y+2,x:x+2].sum() >= 2.):
            which = (1,2,3,0)
        for a, b in zip(which[::2], which[1::2]):
            u, v = edges[a], edges[b]
            links.setdefault(u, []).append(v)
            links.setdefault(v, []).append(u)
    starts = [u for u in links if len(links[u]) == 1]
    longest = []
    for start in starts + list(links):
        if start not in links:
            continue
        chain, cur = [], start
        while cur is not None:
            chain.append(cur)
            cur = next((n for n in links.pop(cur) if n in links), None)
        if len(chain) > len(longest):
            longest = chain
    if len(longest) < 150:
        return None
    ids = np.asarray(longest)
    y, x = np.divmod(ids//2, w)
    dy = ids % 2
    dx = 1-dy
    base = alpha[y,x]
    t = (.5-base)/(alpha[y+dy,x+dx]-base)
    points = np.column_stack((x+dx*t, y+dy*t))
    if len(starts) == 0:
        points = np.roll(points, -np.argmax(points[:,1]), axis=0)
    s = np.r_[0., np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]
    if not 140 <= s[-1] < 30000:
        return None
    steps = np.arange(0, s[-1])
    line = np.column_stack([np.interp(steps, s, axis) for axis in points.T])
    # Orient toward the subject even for a crop through the side of the head.
    n = normals(smooth(line, 2))
    if sample(alpha, line+4*n, alpha.shape).mean() < sample(alpha, line-4*n, alpha.shape).mean():
        line = line[::-1]
    return line


def fit_contour(line, alpha, parts, chin, unit):
    fine = smooth(line, 2)
    inward = normals(fine)
    inside = fine + 16*inward
    hair = sample(parts["hair"], inside, alpha.shape)
    other = sample(parts["face_skin"]+parts["clothes"]+parts["body_skin"], inside, alpha.shape)
    # Leave profile features, clothing, thin detached wisps and cut edges alone.
    weight = ramp(hair, .20, .68)*(1.-ramp(other, .20, .58))
    weight *= ramp(sample(alpha, inside, alpha.shape), .55, .91)
    weight *= 1.-ramp(sample(alpha, fine-10*inward, alpha.shape), .22, .66)
    confidence = smooth(weight[:,None], 10)[:,0]
    confidence *= ramp(weight, .03, .48)
    if np.count_nonzero(confidence > .35) < 45:
        return None
    # B: 39 px radius parameter, .20 curvature compensation, .088 detail
    # retention and at most 13 px displacement at the workbench resolution.
    q, r = smooth(line, 39), smooth(line, 78)
    delta = (q+.20*(q-r)-fine)*(1.-.088)
    length = np.linalg.norm(delta, axis=1)
    core = fine + delta*np.minimum(1., 13./np.maximum(.0001, length))[:,None]
    fitted = smooth(core+.61*normals(core), 4)
    # Fade geometry before blending into each shoulder. Keep this tied to
    # the measured head height, independent of pose, neckline or input size.
    z = (fine[:,1]-chin)/unit
    taper = (1.-ramp(z, .015, .215))*smooth(confidence[:,None], 8)[:,0]
    curve = smooth(fine+(fitted-fine)*taper[:,None], 1.6)
    return curve.astype(np.float32), (confidence*(1.-ramp(z, .17, .32))).astype(np.float32)


def near_curve(curve, alpha, weight):
    # Label seeds to avoid an all-pairs distance search. Refine against
    # neighbouring subpixel segments instead of using a raster staircase.
    seeds = np.arange(0, len(curve)-2, 2, dtype=np.int32)
    sx, sy = np.rint(curve[seeds]).astype(np.int32).T
    h, w = alpha.shape
    sx, sy = sx.clip(0,w-1), sy.clip(0,h-1)
    field = np.ones((h,w), np.uint8)
    field[sy,sx] = 0
    distances, labels = cv2.distanceTransformWithLabels(
        field, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
    lookup = np.zeros(len(seeds)+1, np.int32)
    lookup[labels[sy,sx]] = seeds
    y, x = np.nonzero(distances <= 52)
    closest = lookup[labels[y,x]]
    mask = weight[closest] > .001
    y, x, closest = y[mask], x[mask], closest[mask]
    px, py = x.astype(np.float32), y.astype(np.float32)
    best = np.full(len(x), 1e8, np.float32)
    index = closest.copy()
    offset = np.zeros_like(best)
    for step in (0, -2, 2, -4, 4, -6, 6):
        i = (closest+step).clip(0, seeds[-1])
        a, b = curve[i].T
        u, v = curve[i+2].T
        ax, ay, dx, dy = u-a, v-b, px-a, py-b
        t = np.clip((dx*ax+dy*ay)/np.maximum(.0001, ax*ax+ay*ay), 0., 1.)
        score = (dx-t*ax)**2+(dy-t*ay)**2
        use = score < best
        index[use], offset[use], best[use] = i[use], t[use], score[use]
    keep = best <= 50**2
    return x[keep], y[keep], index[keep], offset[keep]


def edge_coverage(d, nx, ny):
    # Sixteen subpixel samples only across the soft 3.15 px transition.
    a = (d > 3.95).astype(np.float32)
    edge = np.abs(d) <= 3.95
    v, u, w = d[edge], nx[edge], ny[edge]
    total = np.zeros_like(v)
    for ix in (-1.5,-.5,.5,1.5):
        for iy in (-1.5,-.5,.5,1.5):
            total += ramp(v+(u*ix+w*iy)*.25, -3.15, 3.15)
    a[edge] = total/16.
    return a


def natural_hair(rgb, alpha, parts, chin, unit):
    line = outline(alpha)
    if line is None:
        return None
    fit = fit_contour(line, alpha, parts, chin, unit)
    if fit is None:
        return None
    curve, weight = fit
    x, y, i, t = near_curve(curve, alpha, weight)
    ax, ay = curve[i].T
    vx, vy = (curve[i+2]-curve[i]).T
    norm = np.maximum(np.hypot(vx, vy), .001)
    nx, ny = -vy/norm, vx/norm
    d = (x.astype(np.float32)-ax)*nx + (y.astype(np.float32)-ay)*ny
    line = line.astype(np.float32)
    old_x, old_y = ((1.-t[:,None])*line[i]+t[:,None]*line[i+2]).T
    shift = (old_x-ax)*nx + (old_y-ay)*ny
    required = np.maximum(0., shift+7.)
    push = required*(1.-ramp(d, 0., np.maximum(18., required*1.85))) + np.maximum(0., -d)
    inherit = .055*(1.-ramp(np.abs(d), 4., 11.))*(1.-ramp(np.abs(shift), 1.5, 5.))
    mix = ((1.-t)*weight[i]+t*weight[i+2])*(1.-inherit)
    # Protect adjacent contours and the skin underneath short hair.
    keep = ((d <= 3.95) | (push > .001)) & (mix > .001)
    keep &= ~((d < -18.) & (alpha[y,x] > .55))
    keep &= (d > -4.) | (rgb[y,x].min(axis=1) < 255)
    x, y, nx, ny, d, push, mix = (v[keep] for v in (x,y,nx,ny,d,push,mix))
    if not len(x):
        return None
    pos = np.column_stack((x,y))
    inward = np.column_stack((nx,ny))
    src = pos + inward*push[:,None]
    protection = parts["face_skin"]+parts["body_skin"]+parts["clothes"]+parts["others"]
    result = rgb.copy()
    # Bound remap width, including on unusually long hairlines.
    for start in range(0, len(x), 16384):
        s = slice(start, start+16384)
        point = src[s]
        protect = np.maximum(sample(protection, pos[s], alpha.shape),
                             sample(protection, point, alpha.shape))
        blend = mix[s]*(1.-ramp(protect, .18, .56))
        mx, my = point.T.astype(np.float32)
        fg = cv2.remap(rgb, mx[None], my[None], cv2.INTER_LINEAR,
                       borderMode=cv2.BORDER_REPLICATE)[0].astype(np.float32)
        a = edge_coverage(d[s], nx[s], ny[s])
        base = rgb[y[s],x[s]].astype(np.float32)
        val = base + (255.-a[:,None]*(255.-fg)-base)*blend[:,None]
        result[y[s],x[s]] = np.clip(val+.5, 0, 255).astype(np.uint8)
    return result if not np.array_equal(result, rgb) else None
