"""Hand-drawn wobble baked into geometry (pure vector, prints crisp; no SVG filters needed)."""
import math
import numpy as np
from scipy import ndimage as ndi

_G = 128
_FIELDS = {}


def _field(seed):
    if seed not in _FIELDS:
        rng = np.random.default_rng(seed)
        f = ndi.gaussian_filter(rng.standard_normal((2, _G, _G)), (0, 2.2, 2.2), mode='wrap')
        f /= f.std()
        _FIELDS[seed] = f
    return _FIELDS[seed]


def noise(x, y, seed=1, scale=70.0):
    """Smooth 2-D noise in roughly [-2, 2], two channels (dx, dy)."""
    f = _field(seed)
    u = np.asarray(x) / scale % _G
    v = np.asarray(y) / scale % _G
    return (ndi.map_coordinates(f[0], [v, u], order=1, mode='wrap'),
            ndi.map_coordinates(f[1], [v, u], order=1, mode='wrap'))


def densify(pts, step=10.0):
    pts = np.asarray(pts, float)
    out = [pts[0]]
    for a, b in zip(pts[:-1], pts[1:]):
        n = int(math.hypot(*(b - a)) // step)
        for k in range(1, n + 1):
            out.append(a + (b - a) * k / (n + 1))
        out.append(b)
    return np.array(out)


def jitter(pts, seed=1, amp=2.0, scale=70.0, step=10.0):
    p = densify(pts, step)
    dx, dy = noise(p[:, 0], p[:, 1], seed, scale)
    return np.c_[p[:, 0] + dx * amp, p[:, 1] + dy * amp]


def path(pts, close=True):
    return 'M' + 'L'.join(f'{x:.1f},{y:.1f}' for x, y in pts) + ('Z' if close else '')


def rect(x, y, w, h, r=8, seed=3, amp=1.6):
    """A rounded rectangle that looks drawn by hand."""
    k = []
    for cx, cy, a0 in ((x + w - r, y + r, -90), (x + w - r, y + h - r, 0), (x + r, y + h - r, 90), (x + r, y + r, 180)):
        for t in range(0, 91, 30):
            a = math.radians(a0 + t)
            k.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return path(jitter(k, seed, amp, 40, 14))


def curve(p0, c, p1, seed=5, amp=2.5, n=40):
    t = np.linspace(0, 1, n)[:, None]
    p0, c, p1 = map(np.asarray, (p0, c, p1))
    pts = (1 - t) ** 2 * p0 + 2 * (1 - t) * t * c + t ** 2 * p1
    return path(jitter(pts, seed, amp, 60, 30), close=False)
