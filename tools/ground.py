"""Decode mnmatlas ground.bin walk grids into per-level cell arrays in atlas pixel space.

Mirrors the loader in mnmatlas/route-worker.js (vector format v4 and raster format v3).
"""
import json, zlib, struct
from pathlib import Path
import numpy as np


def _varints(b, o, count):
    out = np.empty(count, dtype=np.int64)
    c = 0
    for i in range(count):
        v = s = 0
        while True:
            x = b[o]; o += 1
            v += (x & 127) << s; s += 7
            if not x & 128:
                break
        c += v
        out[i] = c
    return out, o


def _tenths(b, o, n):
    d = np.frombuffer(b, dtype='<i2', count=n, offset=o).astype(np.int32)
    v = np.cumsum(d)
    v = ((v + 32768) % 65536) - 32768  # wrap like <<16>>16
    return v.astype(np.float32) / 10, o + 2 * n


def _place(meta, col, h, lv):
    projs = meta.get('projects') or [meta['project']]
    many = 'projects' in meta and meta['projects'] is not None
    nx, cell, x0, z0 = meta['nx'], meta['cell'], meta['x0'], meta['z0']
    xi = (col % nx + .5) * cell + x0
    zi = (col // nx + .5) * cell + z0
    px = np.empty(len(col), np.float32); py = np.empty(len(col), np.float32)
    idx = lv if many else np.zeros(len(col), np.int64)
    for k, p in enumerate(projs):
        m = idx == k
        a, b2 = p['x'], p['y']
        px[m] = a[0] * xi[m] + a[1] * h[m] + a[2] * zi[m] + a[3]
        py[m] = b2[0] * xi[m] + b2[1] * h[m] + b2[2] * zi[m] + b2[3]
    return px, py


def _stretch(meta, px, py):
    w = meta.get('warp')
    if not w:
        return
    d = np.asarray(w['d'], np.float32) / 10
    inv = 1 / w['step']
    u = np.clip((px - w['x0']) * inv, 0, w['nx'] - 1.0001)
    v = np.clip((py - w['y0']) * inv, 0, w['ny'] - 1.0001)
    i = u.astype(int); j = v.astype(int); fu = u - i; fv = v - j
    a = (j * w['nx'] + i) * 2; b = a + w['nx'] * 2
    k00 = (1 - fu) * (1 - fv); k10 = fu * (1 - fv); k01 = (1 - fu) * fv; k11 = fu * fv
    dx = k00 * d[a] + k10 * d[a + 2] + k01 * d[b] + k11 * d[b + 2]
    dy = k00 * d[a + 1] + k10 * d[a + 3] + k01 * d[b + 1] + k11 * d[b + 3]
    px += dx; py += dy


def load(site: Path, zone: str):
    """Return dict(meta, px, py, h, lv, swim) for a zone, or None if it has no ground."""
    rp = site / 'data' / zone / 'routes.json'
    if not rp.exists():
        return None
    meta = json.loads(rp.read_text(encoding='utf8'))
    raw = (site / meta['file']).read_bytes()
    b = zlib.decompress(raw)
    if meta.get('format') == 'raster':
        n = meta['nx'] * meta['nz']
        swim0 = np.frombuffer(b, np.uint8, n, n)
        q = np.frombuffer(b, '<i2', n, 2 * n).reshape(meta['nz'], meta['nx']).astype(np.int32)
        hole = q == -32768
        # running sum within each row, restarting after each hole
        vals = np.where(hole, 0, q)
        out = np.zeros_like(vals)
        for r in range(meta['nz']):
            acc = 0; prev = False; row = vals[r]; hr = hole[r]; o = out[r]
            for c in range(meta['nx']):
                if hr[c]:
                    prev = False; continue
                acc = acc + row[c] if prev else row[c]
                o[c] = acc; prev = True
        keep = ~hole.ravel()
        col = np.nonzero(keep)[0]
        h = out.ravel()[keep].astype(np.float32) * meta['hstep']
        swim = (swim0[keep] & 1).astype(bool)
        lv = np.zeros(len(col), np.int64)
    else:
        count = struct.unpack_from('<I', b, 0)[0]
        col, o = _varints(b, 4, count)
        h, o = _tenths(b, o, count)
        lv = np.frombuffer(b, np.uint8, count, o).astype(np.int64)
        flags = np.frombuffer(b, np.uint8, count, o + count)
        swim = (flags & 1).astype(bool)
    px, py = _place(meta, col, h, lv)
    _stretch(meta, px, py)
    return dict(meta=meta, col=col, px=px, py=py, h=h, lv=lv, swim=swim)


if __name__ == '__main__':
    import sys
    site = Path(sys.argv[1]); zone = sys.argv[2]
    g = load(site, zone)
    print(zone, len(g['px']), 'cells; levels', g['meta']['levels'])
    for k, name in enumerate(g['meta']['levels']):
        m = g['lv'] == k
        if m.any():
            print(f"  {name}: {m.sum()} cells, px {g['px'][m].min():.0f}-{g['px'][m].max():.0f}, "
                  f"py {g['py'][m].min():.0f}-{g['py'][m].max():.0f}, swim {g['swim'][m].sum()}")
