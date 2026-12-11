"""Find the roads and trails painted on a zone's MnM Atlas map art.

The art draws a road as a thin pale line, less saturated than the ground around it. A ridge filter on the
colour saturation finds such lines on open ground; short stray bits are dropped and the gaps where sand drifts
over the road are bridged along the faint line. The result is a list of polylines in atlas map pixels,
cached beside the sheet (it takes about half a minute).

Tuned on desert art (Vale of Zintar). Zones whose ground is not sand need their own ground colour range.
"""
import io, json, subprocess
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage as ndi
from skimage import color, filters, graph, measure, morphology

ZOOM = 5                 # tile zoom to read; the atlas's coordinate zoom is 6, so 1 tile pixel = 2 map pixels
GROUND = {'desert': dict(sat=(.35, 1), val=(.85, 1), hue=(.07, .13))}


def stitch(site, zone, rev=''):
    """The zone's art at ZOOM, read from the atlas repository (tiles are fetched from git if not checked out)."""
    root = Path(site)
    names = subprocess.run(['git', '-C', str(root), 'ls-files', f'assets/tiles/{zone}/{ZOOM}'],
                           capture_output=True, text=True, check=True).stdout.split()
    if not names:
        return None, 0
    tiles = {}
    for n in names:
        x, y = int(n.split('/')[-2]), int(Path(n).stem)
        f = root / n
        data = f.read_bytes() if f.exists() else subprocess.run(['git', '-C', str(root), 'show', f'HEAD:{n}'],
                                                                capture_output=True, check=True).stdout
        tiles[x, y] = Image.open(io.BytesIO(data)).convert('RGB')
    ts = next(iter(tiles.values())).size[0]
    nx, ny = max(x for x, _ in tiles) + 1, max(y for _, y in tiles) + 1
    im = Image.new('RGB', (nx * ts, ny * ts))
    for (x, y), t in tiles.items():
        im.paste(t, (x * ts, y * ts))
    return np.asarray(im).astype(np.float32) / 255, 2 ** (6 - ZOOM)


def trace(sk):
    """Skeleton pixels -> polylines (lists of (row, col)), split at junctions."""
    pts = set(zip(*np.nonzero(sk)))
    nb = lambda p: [(p[0] + dy, p[1] + dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1) if (dy or dx) and (p[0] + dy, p[1] + dx) in pts]
    deg = {p: len(nb(p)) for p in pts}
    nodes = {p for p, d in deg.items() if d != 2}
    seen, lines = set(), []
    for s in nodes:
        for q in nb(s):
            if (s, q) in seen:
                continue
            line, prev, cur = [s], s, q
            while True:
                seen.add((prev, cur)); seen.add((cur, prev))
                line.append(cur)
                if cur in nodes:
                    break
                nxt = [r for r in nb(cur) if r != prev and (cur, r) not in seen]
                if not nxt:
                    break
                prev, cur = cur, nxt[0]
            lines.append(line)
    left = pts - {p for l in lines for p in l}          # closed loops with no junction
    while left:
        s = left.pop(); line = [s]; cur = s
        while True:
            nxt = [r for r in nb(cur) if r in left]
            if not nxt:
                break
            cur = nxt[0]; left.discard(cur); line.append(cur)
        lines.append(line)
    return lines


def find_roads(site, zone, biome='desert', min_len=60, bridge=320):
    im, k = stitch(site, zone)
    if im is None or biome not in GROUND:
        return []
    gr = GROUND[biome]
    hsv = color.rgb2hsv(im)
    H, S, V = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    ground = (S >= gr['sat'][0]) & (V >= gr['val'][0]) & (H >= gr['hue'][0]) & (H <= gr['hue'][1])
    ground = morphology.remove_small_objects(ground, max_size=20000)
    ground = ndi.binary_dilation(ground, morphology.disk(6))       # over the road itself (it is not sand-coloured)
    ground = ndi.binary_erosion(ground, morphology.disk(3))
    water = (H > .4) & (H < .6) & (S > .3)
    ground &= ~ndi.binary_dilation(water, iterations=25)          # shorelines look like pale lines too
    rid = filters.sato(ndi.gaussian_filter(S, 1), sigmas=[1.5, 2.5], black_ridges=True)
    th = np.percentile(rid[ground], 98.8)
    m = (rid > th) & ground & (S < .4)
    m = morphology.remove_small_objects(m, max_size=40)
    sk = morphology.skeletonize(m)
    lab = measure.label(sk, connectivity=2)
    sizes = np.bincount(lab.ravel())
    keep = sizes >= min_len
    keep[0] = False
    sk = keep[lab]
    # bridge the gaps: join each loose end to the nearest other piece along the faint line, over open ground
    cost = np.where(ground, 1.0 / (rid / th + .3), np.inf)      # about 3 off the line, under 1 on it
    lab = measure.label(sk, connectivity=2)
    nbr = ndi.convolve(sk.astype(int), np.ones((3, 3), int), mode='constant') - 1
    ends = [tuple(p) for p in np.argwhere(sk & (nbr == 1))]
    mcp_paths = []
    for e in ends:
        r0, c0 = e
        win = (slice(max(r0 - bridge, 0), r0 + bridge + 1), slice(max(c0 - bridge, 0), c0 + bridge + 1))
        other = (lab[win] > 0) & (lab[win] != lab[e])
        if not other.any():
            continue
        oy, ox = np.nonzero(other)
        d = np.hypot(oy + win[0].start - r0, ox + win[1].start - c0)
        j = np.argmin(d)
        if d[j] > bridge:
            continue
        sub = cost[win]
        try:
            path, c = graph.route_through_array(sub, (r0 - win[0].start, c0 - win[1].start), (oy[j], ox[j]), fully_connected=True, geometric=True)
        except ValueError:
            continue
        if np.isfinite(c) and c < d[j] * 3.2:                     # only along something line-like
            mcp_paths.append([(r + win[0].start, q + win[1].start) for r, q in path])
    for p in mcp_paths:
        for r, q in p:
            sk[r, q] = True
    sk = morphology.skeletonize(ndi.binary_dilation(sk, iterations=1))
    lab = measure.label(sk, connectivity=2)
    sizes = np.bincount(lab.ravel())
    keep = sizes >= 3 * min_len                                      # what is still short and alone is not a road
    keep[0] = False
    sk = keep[lab]
    lines = [l for l in trace(sk) if len(l) >= 12]
    return [[(float(c * k), float(r * k)) for r, c in l] for l in lines]


def roads_cached(site, zone, cache_dir, biome='desert'):
    rev = subprocess.run(['git', '-C', str(site), 'rev-parse', f'HEAD:assets/tiles/{zone}/{ZOOM}'],
                         capture_output=True, text=True).stdout.strip()
    f = Path(cache_dir) / f'{zone}.roads.json'
    if f.exists():
        d = json.loads(f.read_text())
        if d.get('rev') == rev and d.get('biome') == biome:
            return d['lines']
    lines = find_roads(site, zone, biome)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({'rev': rev, 'biome': biome, 'lines': [[[round(x, 1), round(y, 1)] for x, y in l] for l in lines]}))
    return lines


if __name__ == '__main__':
    import sys
    ls = roads_cached(sys.argv[1], sys.argv[2], sys.argv[3])
    print(len(ls), 'road lines,', sum(len(l) for l in ls), 'points')
