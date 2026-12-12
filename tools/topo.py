"""Topographic zone sheets (trial style): a true top-down plan with contour lines, a real coastline and labels that sit
on the map instead of in boxes.

The MnM Atlas draws its terrain at a slant: every point is lifted up the page by its height, like an illustrated
3D view. Here that height term is dropped, so the sheet is a plain orthographic plan in game metres (Unity world
units), and every marker is moved to match. Heights come from the walk grid, which has one height every 3 m of
ground a player can reach; ground nobody can reach (cliff tops, mountains) has no heights and gets a soft,
see-through made-up relief instead (rock_relief).

Usage: python topo.py <mnmatlas dir> <out dir> [zone ...]      (trial: writes <out>/trial/<zone>.topo.svg, a preview and
       one stand-alone file)
       python topo.py <mnmatlas dir> <out dir> --site [zone ...]  (the build: every zone it can draw, to <out>/topo/)
"""
import base64, io, math, os, re, sys, datetime
from pathlib import Path
from html import escape

import numpy as np
from scipy import ndimage as ndi
from scipy.spatial import cKDTree
from skimage import draw as skdraw, graph as skgraph, measure, morphology
from shapely.geometry import LineString, Point
from PIL import Image, ImageFont

import ground
import roads as RD
import render as R
from fsutil import write_atomic
from zones_meta import portal_kind, theme, DESERT

FONTS = R.FONTS
PX_PER_M = 0.8          # sheet pixels per game metre (set per sheet: cities are drawn larger, see CITY_PX_PER_M)
TOPO_PX_PER_M = 0.8
CITY_PX_PER_M = 3.0     # a city plan: streets a few metres wide must read, and every shop needs room for its name
CI, INDEX = 5, 25       # contour interval and index contour interval, metres
GRID_M = 250            # coordinate grid, metres
MARGIN = 64             # frame around the map (grid labels)
TOP = 132               # title block
FAMILY = "Inter, 'Segoe UI', Helvetica, Arial, sans-serif"

C = dict(paper='#ffffff', land='#f0dcae', ink='#24201b', label='#2b2620', sub='#5a4e42',
         contour='#8a6a48', index='#7a5634', cliff='#8b5a30', rock='#ebe7e1', hatch='#c3b9ab',
         water='#8ec2e4', shallow='#bfe0f2', water_line='#4a86b8', grid='#3e63ad', gridtxt='#2c4c8c',
         camp='#c0392b', named='#7d3c98', npc='#2e5f9e', service='#2e7d4f', exit='#d06a00', out='#b03a2e',
         travel='#24201b', halo='#fbfaf7', foul='#93cf9b', road='#0f766e', road_est='#e08a00',
         building='#dcb995', bld_line='#7a5a3c', wall='#a48f78')
# ground colours by height (low to high), per kind of land; a zone not listed uses 'temperate'
BIOME = {'vale-of-zintar': 'desert', 'glass-flats': 'desert', 'shaded-dunes': 'desert'}
TINTS = {'desert': [(0, (247, 237, 211)), (.35, (241, 221, 174)), (.68, (229, 196, 139)), (1, (205, 157, 100))],
         'temperate': [(0, (230, 240, 211)), (.4, (209, 228, 180)), (.72, (226, 214, 166)), (1, (204, 176, 130))],
         # a city's paving: pale stone, a little lighter on the higher terraces
         'city': [(0, (226, 219, 204)), (.5, (236, 230, 217)), (1, (246, 242, 233))]}
# unreachable ground (mesa tops, cliffs, closed-off rock): coloured like the zone's own stone, with its hatch
ROCK_COL = {'desert': ('#d2a48e', '#ad7d67'), 'temperate': ('#c6c4b5', '#9c998a')}
LS = 1.35              # label scale on the map: names, camps, NPCs and grid numbers
WEIGHT = {'Regular': ('400', 'normal'), 'SemiBold': ('600', 'normal'), 'Bold': ('700', 'normal'), 'Italic': ('400', 'italic')}

_F = {}


def font(size, w='Regular'):
    k = (size, w)
    if k not in _F:
        _F[k] = ImageFont.truetype(str(FONTS / f'Inter-{w}.sub.otf'), size, layout_engine=ImageFont.Layout.BASIC)
    return _F[k]


def tw(text, size, w='Regular'):
    return font(size, w).getlength(text)


def fonts_css():
    return ''.join(f"@font-face{{font-family:'Inter';font-weight:{wt};font-style:{st};src:url(data:font/woff2;base64,"
                   f"{base64.b64encode((FONTS / f'Inter-{w}.sub.woff2').read_bytes()).decode()}) format('woff2');}}"
                   for w, (wt, st) in WEIGHT.items())


def tattr(size, w):
    wt, st = WEIGHT[w]
    return f'font-size="{size}"' + (f' font-weight="{wt}"' if wt != '400' else '') + (' font-style="italic"' if st == 'italic' else '')


# ---------------------------------------------------------------- plan projection

class Plan:
    """Atlas projection without its slant: (world x, world z) -> plan pixels, in the atlas' own orientation."""

    def __init__(self, pr):
        ax, bx, cx, dx = pr['x']; ay, by, cy, dy = pr['y']
        # the slant mixes height into the world-x screen axis and shortens it; give that axis its full length back
        kx = math.hypot(ax, ay, bx, by) / max(math.hypot(ax, ay), 1e-9)
        self.M = np.array([[ax * kx, cx], [ay * kx, cy]], float)
        self.Minv = np.linalg.inv(self.M)
        self.d = np.array([dx, dy], float)
        self.per_m = math.sqrt(abs(np.linalg.det(self.M)))     # plan pixels per metre

    def fwd(self, xi, zi):
        return self.M[0, 0] * xi + self.M[0, 1] * zi + self.d[0], self.M[1, 0] * xi + self.M[1, 1] * zi + self.d[1]

    def inv(self, u, v):
        u2, v2 = u - self.d[0], v - self.d[1]
        return self.Minv[0, 0] * u2 + self.Minv[0, 1] * v2, self.Minv[1, 0] * u2 + self.Minv[1, 1] * v2


# ---------------------------------------------------------------- terrain classes

LAND, ROCK, SHALLOW, WATER, SEA = 1, 0, 2, 3, 4


def classify(meta, col, h, swim):
    """Grid of terrain classes and heights at walk-grid resolution (rows = world z, columns = world x)."""
    nx, nz = meta['nx'], meta['nz']
    Hg, Sg, Dg, shallow = R.wet_grid(meta, col, h, swim)
    dry = Dg & ~Sg
    wet = Sg | shallow

    # outside the walk data: open sea where the nearest known ground is water and the area runs off the grid's edge;
    # anything else nobody can reach (enclosed cliffs, mountains, islands' rocky tops) is impassable
    nod = ~Dg
    bl, _ = ndi.label(nod)
    edge = np.unique(np.concatenate([bl[0], bl[-1], bl[:, 0], bl[:, -1]]))
    border = np.isin(bl, edge[edge > 0])
    _, (ri2, ci2) = ndi.distance_transform_edt(nod, return_indices=True)
    sea = border & wet[ri2, ci2]

    cls = np.full((nz, nx), ROCK, np.int8)
    cls[dry] = LAND
    cls[shallow] = SHALLOW
    cls[Sg] = WATER
    cls[sea] = SEA
    # heights everywhere (nearest known value) so the sampled surface is smooth up to the edges
    _, (ri3, ci3) = ndi.distance_transform_edt(~Dg, return_indices=True)
    Hf = ndi.gaussian_filter(Hg[ri3, ci3], 1.0)
    return cls, Hf, dry


# a city's people and services, by kind: colour, glyph, key label. Those in CITY_ALWAYS are named even where crowded.
CITY_ICON = {'Vendor': ('#1f7a4d', 'V', 'Vendor'), 'Quest NPC': ('#b7791f', '!', 'Quest giver'),
             'Quest': ('#b7791f', '!', 'Quest giver'), 'Notable NPC': ('#2e5f9e', '•', 'Notable NPC'),
             'Class trainer': ('#6b46c1', 'G', 'Class trainer (guild)'), 'Guild': ('#6b46c1', 'G', 'Class trainer (guild)'),
             'Tradeskill': ('#8a5a2b', 'T', 'Tradeskill trainer or station'), 'Forge': ('#8a5a2b', 'F', 'Forge'),
             'Bank': ('#0f766e', 'B', 'Bank'), 'Inn': ('#c2410c', 'Z', 'Inn (Z: rest)'), 'Stable': ('#7c5e10', 'S', 'Stable'),
             'Fishing spot': ('#2b6cb0', '~', 'Fishing spot'), 'Respawn point': ('#4a5568', 'R', 'Respawn point'),
             'Secret': ('#6b6b6b', '?', 'Secret')}
# soft colours for a city's districts (buildings take the colour of the nearest district name)
DISTRICT_COLS = ['#f2c7a5', '#bfdcae', '#f3dc9a', '#c5d3ee', '#e8c1d6', '#b9e0da', '#e9cfa7', '#d6c8ec', '#f0b9a8', '#cfe3a6']
TREE_CITY = {'faelindral'}   # built on platforms in the trees: drawn as wooden decks over the forest canopy
# a city is drawn by hand, like the classic maps: parchment streets, inked buildings, hatched water
CITY_C = dict(paper='#f4ead0', ink='#3a3128', building='#e6c79c', hatch='#9a7f4c', water='#acd7ec', water_line='#4f88a6',
              rock='#d9ccae', rock_hatch='#5d5446', canopy='#5e7d45', deck='#d9b07a', deck_line='#5a3d22')
CITY_ALWAYS = {'Bank', 'Inn', 'Stable', 'Class trainer', 'Guild', 'Forge', 'Respawn point'}


def city_plan(meta, col, h, swim):
    """Buildings, walls and open ground (streets, squares, parks) of a city, at walk-grid resolution.

    The walk grid covers streets and the floors inside buildings alike, but a wall shows as a sudden step in height
    between neighbouring cells (the grid samples the top of the wall). So: cells next to a step of more than a metre
    are walls; the rest falls into pieces separated by walls. The big pieces are open ground, the small ones the floors
    of buildings, and ground nobody can walk on, closed in by the city, is a solid building."""
    nx, nz, cell = meta['nx'], meta['nz'], meta['cell']
    Hg, Sg, Dg, shallow = R.wet_grid(meta, col, h, swim)
    P = np.pad(Hg, 1, constant_values=np.nan)
    up = np.zeros((nz, nx), np.float32)                 # how far a cell stands above its lowest neighbour ...
    jump = np.zeros((nz, nx), np.float32)               # ... and the biggest step to any neighbour (or the grid's edge)
    for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0)):
        d = Hg - P[1 + dy:nz + 1 + dy, 1 + dx:nx + 1 + dx]
        up = np.fmax(up, np.nan_to_num(d, nan=0))
        jump = np.fmax(jump, np.nan_to_num(np.abs(d), nan=99))
    ground = Dg & ~Sg & ~shallow
    # both sides of a step split the ground (that also closes most doors); only the top of it is drawn as the wall
    split = ground & (jump > 1.0)
    wall = ground & (up > 1.0)
    lab, _ = ndi.label(ground & ~split)
    area = np.bincount(lab.ravel()) * cell * cell
    area[0] = 0
    a_ = area[lab]
    open_ = (lab > 0) & (a_ > 5600)
    floor = (lab > 0) & ~open_ & (a_ >= 25)
    sl, _ = ndi.label(~Dg)                              # solid blocks: unwalkable, closed in, not too big
    edge = np.unique(np.concatenate([sl[0], sl[-1], sl[:, 0], sl[:, -1]]))
    sa = np.bincount(sl.ravel()) * cell * cell
    solid = (sl > 0) & ~np.isin(sl, edge) & (sa[sl] < 20000)
    bld = floor | solid
    bld |= split & ndi.binary_dilation(bld)             # a building's own walls are part of it
    bld = ndi.binary_closing(bld, iterations=1) | bld
    return bld, wall & ~bld, open_


def tree_decks(site, m):
    """The platforms of a tree city, read from the atlas map art: ([(x, y, r, trunks)] in atlas pixels, lowest first,
    and the bridges and walkways between them as a mask with its atlas pixels per mask pixel).

    The walk grid of a tree city is flat (every platform at the same height), but the art draws each platform as a
    round deck with a dark rim, and where two overlap, the rim of the upper one runs across the lower one. So: the
    decks are found as circles on the rims (Hough transform), the trunk rings inside them as pale round blobs, and
    each pair of overlapping decks is put in order by which rim is drawn across the other."""
    import subprocess
    from skimage import color as skcolor, transform as sktf
    tp = (m.get('tilePath') or '').split('/{z}')[0]
    cz = int(m.get('coordinateZoom') or 4)
    z_ = cz - 1                                   # half the map's resolution is plenty for circles
    names = subprocess.run(['git', '-C', str(site), 'ls-files', f'{tp}/{z_}'], capture_output=True, text=True).stdout.split()
    if not names:
        return [], None, 1
    tiles = {}
    for n in names:
        f = Path(site) / n
        data = f.read_bytes() if f.exists() else subprocess.run(['git', '-C', str(site), 'show', f'HEAD:{n}'], capture_output=True).stdout
        tiles[int(n.split('/')[-2]), int(Path(n).stem)] = Image.open(io.BytesIO(data)).convert('RGB')
    ts = next(iter(tiles.values())).size[0]
    im = Image.new('RGB', ((max(x for x, _ in tiles) + 1) * ts, (max(y for _, y in tiles) + 1) * ts))
    for (x, y), t in tiles.items():
        im.paste(t, (x * ts, y * ts))
    B = np.asarray(im).astype(np.float32) / 255
    k = 2 ** (cz - z_)                            # atlas pixels per art pixel
    g = B.mean(2)
    hsv = skcolor.rgb2hsv(B)
    paper = ndi.binary_opening((hsv[..., 1] < .22) & (g > .8), iterations=2)
    plat = ndi.binary_opening(ndi.binary_fill_holes(~paper) & ~paper, iterations=3)
    trunk = ndi.binary_opening((ndi.gaussian_filter(g, 2) > .70) & ~ndi.binary_dilation(paper, iterations=2)
                               & (ndi.gaussian_filter(hsv[..., 1], 2) > .3), iterations=2)
    dark = g < .30
    radii = np.arange(36, 118, 2)
    acc = sktf.hough_circle(dark & ndi.binary_dilation(plat, iterations=4), radii)
    _, cx, cy, rr = sktf.hough_circle_peaks(acc, radii, min_xdistance=12, min_ydistance=12, threshold=.3,
                                            num_peaks=200, total_num_peaks=200)
    cov = np.zeros(g.shape, bool)
    sel = []
    for x, y, r in zip(cx, cy, rr):          # strongest first; a circle mostly on decks already found, or a trunk, is not a deck
        R_, C_ = skdraw.disk((y, x), r, shape=g.shape)
        if plat[R_, C_].mean() < .93 or cov[R_, C_].mean() > .6 or trunk[R_, C_].mean() > .45:
            continue
        sel.append((int(x), int(y), int(r)))
        cov[R_, C_] = True

    def rim_across(i, j):                     # how much of deck i's rim is drawn across deck j
        x, y, r = sel[i]; X, Y, R = sel[j]
        t = np.linspace(0, 2 * np.pi, 720, endpoint=False)
        px, py = x + r * np.cos(t), y + r * np.sin(t)
        ins = (px - X) ** 2 + (py - Y) ** 2 < (R - 6) ** 2
        if ins.sum() < 8:
            return None
        return float(np.mean([dark[int(b) - 1:int(b) + 2, int(a) - 1:int(a) + 2].any() for a, b in zip(px[ins], py[ins])]))
    n = len(sel)
    over = []
    for i in range(n):
        for j in range(i + 1, n):
            (xi, yi, ri), (xj, yj, rj) = sel[i], sel[j]
            if math.hypot(xi - xj, yi - yj) >= ri + rj - 4:
                continue
            a, b = rim_across(i, j), rim_across(j, i)
            if a is not None and b is not None and abs(a - b) > .15:
                over.append((i, j) if a > b else (j, i))
    depth = [0] * n
    for _ in range(n):
        for u, l in over:
            depth[u] = max(depth[u], depth[l] + 1)
    lab, _ = ndi.label(trunk)
    rings = [(c[1], c[0], math.sqrt(a_ / math.pi)) for c, a_ in
             zip(ndi.center_of_mass(trunk, lab, range(1, lab.max() + 1)), ndi.sum(trunk, lab, range(1, lab.max() + 1))) if a_ > 300]
    out = []
    for d_, (x, y, r) in sorted(zip(depth, sel)):
        tr_ = [(tx * k, ty * k, tr * k) for tx, ty, tr in rings if math.hypot(tx - x, ty - y) < r - tr * .5]
        out.append((x * k, y * k, r * k, tr_))
    disc = np.zeros(g.shape, bool)
    for x, y, r in sel:
        R_, C_ = skdraw.disk((y, x), r + 6, shape=g.shape)
        disc[R_, C_] = True
    # bridges: the art's woodwork outside the decks (paper, trees' blue roofs and lifts left as they are)
    bridges = morphology.remove_small_objects(ndi.binary_opening(plat & ~disc, iterations=4), max_size=300)
    bridges = ndi.binary_dilation(bridges, iterations=12) & plat      # on under the decks they join (drawn first)
    return out, bridges, k


def city_ground(W, H, tree, land_d, rock_d, shallow_d, bld_d, wall_d, bld_parts=(), decks=()):
    """A city's ground, drawn by hand like the classic maps: parchment streets with a paper grain, buildings inked
    and lightly hatched with a slight wobble to their lines, the sea hatched with a ripple along the shore. A tree
    city (TREE_CITY) is wooden decks, casting a shadow on the forest canopy far below."""
    K = CITY_C
    o = ['<defs>'
         '<filter id="cgrain" x="0" y="0" width="100%" height="100%"><feTurbulence type="fractalNoise" baseFrequency=".8" numOctaves="3" seed="2"/>'
         '<feColorMatrix values="0 0 0 0 .35  0 0 0 0 .28  0 0 0 0 .15  0 0 0 -.9 .62"/><feComposite in2="SourceGraphic" operator="in"/></filter>'
         '<filter id="cwob"><feTurbulence type="fractalNoise" baseFrequency=".035" numOctaves="2" seed="7"/>'
         '<feDisplacementMap in="SourceGraphic" scale="3.5" xChannelSelector="R" yChannelSelector="G"/></filter>'
         '<filter id="cshadow" x="-5%" y="-5%" width="110%" height="110%"><feGaussianBlur stdDeviation="7"/><feOffset dx="9" dy="11"/></filter>'
         '<filter id="ccanopy" x="0" y="0" width="100%" height="100%"><feTurbulence type="fractalNoise" baseFrequency=".022" numOctaves="4" seed="11"/>'
         '<feColorMatrix values="0 0 0 0 .16  0 0 0 0 .3  0 0 0 0 .1  0 0 0 -2.2 1.35"/><feComposite in2="SourceGraphic" operator="in"/></filter>']
    for name, col, ang, sp, sw, op in (('chw', K['water_line'], 0, 11, 1.2, .45), ('chb', K['hatch'], -40, 8, 1, .3),
                                       ('chr', K['rock_hatch'], 45, 7, 1.3, .45), ('chd', K['deck_line'], 90, 9, 1, .35)):
        o.append(f'<pattern id="{name}" width="{sp}" height="{sp}" patternUnits="userSpaceOnUse" patternTransform="rotate({ang})">'
                 f'<line x1="0" y1="{sp / 2}" x2="{sp}" y2="{sp / 2}" stroke="{col}" stroke-width="{sw}" opacity="{op}"/></pattern>')
    o.append('</defs>')
    full = f'width="{W}" height="{H}"'
    if tree:
        o.append(f'<rect {full} fill="{K["canopy"]}"/><rect {full} fill="{K["canopy"]}" filter="url(#ccanopy)"/>')
        if land_d:                               # walkways and bridges (and any deck the art did not show as a circle)
            o.append(f'<path d="{land_d}" fill="#1d2a14" fill-opacity=".55" fill-rule="evenodd" filter="url(#cshadow)"/>'
                     f'<path d="{land_d}" fill="{K["deck"]}" fill-rule="evenodd"/>'
                     f'<path d="{land_d}" fill="url(#chd)" fill-rule="evenodd"/>'
                     f'<path d="{land_d}" fill="none" stroke="{K["deck_line"]}" stroke-width="2.2" stroke-linejoin="round"/>')
        for X, Y, R, rings in decks:             # each deck on its own, lowest first: an upper one shades the ones below
            o.append(f'<circle cx="{X:.1f}" cy="{Y:.1f}" r="{R:.1f}" fill="#1d2a14" fill-opacity=".5" filter="url(#cshadow)"/>'
                     f'<circle cx="{X:.1f}" cy="{Y:.1f}" r="{R:.1f}" fill="{K["deck"]}"/>'
                     f'<circle cx="{X:.1f}" cy="{Y:.1f}" r="{R:.1f}" fill="url(#chd)"/>'
                     f'<circle cx="{X:.1f}" cy="{Y:.1f}" r="{R - 2.5:.1f}" fill="none" stroke="{K["deck_line"]}" stroke-width="5" '
                     f'stroke-dasharray="3 {max(6.0, R * .22):.1f}" stroke-opacity=".8"/>'
                     f'<circle cx="{X:.1f}" cy="{Y:.1f}" r="{R:.1f}" fill="none" stroke="{K["deck_line"]}" stroke-width="2.4"/>')
            for tx, ty, tr in rings:             # the tree the deck is built around
                o.append(f'<circle cx="{tx:.1f}" cy="{ty:.1f}" r="{tr:.1f}" fill="#f1d3a2" stroke="{K["deck_line"]}" stroke-width="1.6"/>'
                         + ''.join(f'<circle cx="{tx:.1f}" cy="{ty:.1f}" r="{tr * f_:.1f}" fill="none" stroke="#b9895a" stroke-width=".9"/>'
                                   for f_ in (.25, .5, .75)))
        o.append(f'<rect {full} fill="{K["paper"]}" filter="url(#cgrain)" opacity=".25"/>')
        return ''.join(o)
    o.append(f'<rect {full} fill="{K["water"]}"/><rect {full} fill="url(#chw)"/>')
    if land_d:                                   # a soft ripple along the shore, then the land
        o.append(f'<path d="{land_d}" fill="none" stroke="{K["water_line"]}" stroke-width="9" stroke-opacity=".18" stroke-linejoin="round"/>'
                 f'<path d="{land_d}" fill="{K["paper"]}" fill-rule="evenodd"/>')
    if rock_d:
        o.append(f'<path d="{rock_d}" fill="{K["rock"]}" fill-rule="evenodd"/><path d="{rock_d}" fill="url(#chr)" fill-rule="evenodd"/>')
    o.append(f'<rect {full} fill="{K["paper"]}" filter="url(#cgrain)" opacity=".4"/>')
    if land_d:
        o.append(f'<path d="{land_d}" fill="none" stroke="{K["ink"]}" stroke-width="1.6" stroke-linejoin="round" filter="url(#cwob)"/>')
    if bld_d:
        o.append(lay('buildings', f'<g filter="url(#cwob)"><path d="{wall_d}" fill="{K["ink"]}" fill-opacity=".38" fill-rule="evenodd"/>'
                                  + (''.join(f'<path d="{d_}" fill="{c_}" fill-rule="evenodd"/>' for c_, d_ in bld_parts) if bld_parts else
                                     f'<path d="{bld_d}" fill="{K["building"]}" fill-rule="evenodd"/>')
                                  + f'<path d="{bld_d}" fill="url(#chb)" fill-rule="evenodd"/>'
                                  f'<path d="{bld_d}" fill="none" stroke="{K["ink"]}" stroke-width="1.5" stroke-linejoin="round"/></g>'))
    return ''.join(o)


# ---------------------------------------------------------------- vector helpers

def mask_path(mask, smooth=1.2, tol=0.7, min_len=10):
    f = ndi.gaussian_filter(np.pad(mask, 2).astype(np.float32), smooth)
    parts = []
    for c in measure.find_contours(f, 0.5):
        if len(c) < min_len:
            continue
        pts = list(LineString(c[:, ::-1] - 2).simplify(tol).coords)
        if len(pts) >= 3:
            parts.append('M' + 'L'.join(f'{x:.1f},{y:.1f}' for x, y in pts) + 'Z')
    return ''.join(parts)


def line_path(pts):
    return 'M' + 'L'.join(f'{x:.1f},{y:.1f}' for x, y in pts)


class Boxes:
    def __init__(self, W, H):
        self.W, self.H, self.b = W, H, []

    def free(self, b, pad=2):
        if b[0] < 4 or b[1] < 4 or b[2] > self.W - 4 or b[3] > self.H - 4:
            return False
        return all(b[2] + pad < o[0] or b[0] - pad > o[2] or b[3] + pad < o[1] or b[1] - pad > o[3] for o in self.b)

    def add(self, b):
        self.b.append(b)


def text_block(lines, x, y, anchor):
    """lines: [(text, size, weight, colour)]. (x, y) is the top of the block."""
    out = []
    yy = y
    for t, size, w, col in lines:
        yy += size * 1.02
        out.append(f'<text class="halo" x="{x:.0f}" y="{yy:.0f}" {tattr(size, w)} text-anchor="{anchor}" fill="{col}">{escape(t)}</text>')
        yy += size * 0.24
    return ''.join(out)


def block_size(lines):
    return max(tw(t, s, w) for t, s, w, _ in lines), sum(s * 1.26 for _, s, _, _ in lines)


def place_block(boxes, lines, X, Y, r, prefer=('right', 'left', 'below', 'above'), force=True):
    """Put a label block beside a symbol of radius r at (X, Y) without covering other labels. Returns svg."""
    lines = [(t, round(sz * LS), w, c) for t, sz, w, c in lines]
    bw, bh = block_size(lines)
    first = lines[0][1]
    spots = {'right': (X + r + 6, Y - first * 0.66, 'start'), 'left': (X - r - 6, Y - first * 0.66, 'end'),
             'below': (X, Y + r + 3, 'middle'), 'above': (X, Y - r - 4 - bh, 'middle')}
    choice = None
    for k in prefer:
        tx, ty, anc = spots[k]
        x0 = tx if anc == 'start' else tx - bw if anc == 'end' else tx - bw / 2
        b = (x0, ty, x0 + bw, ty + bh)
        if boxes.free(b):
            choice = (tx, ty, anc, b); break
    if choice is None:                     # crowded: nudge further out before giving up and overlapping
        for d in (1.6, 2.4, 3.4):
            for k in prefer:
                tx, ty, anc = spots[k]
                dx = {'right': (d - 1) * 24, 'left': -(d - 1) * 24}.get(k, 0)
                dy = {'below': (d - 1) * 20, 'above': -(d - 1) * 20}.get(k, 0)
                tx += dx; ty += dy
                x0 = tx if anc == 'start' else tx - bw if anc == 'end' else tx - bw / 2
                b = (x0, ty, x0 + bw, ty + bh)
                if boxes.free(b):
                    choice = (tx, ty, anc, b); break
            if choice:
                break
    if choice is None and not force:
        return None
    if choice is None:
        tx, ty, anc = spots[prefer[0]]
        x0 = tx if anc == 'start' else tx - bw if anc == 'end' else tx - bw / 2
        choice = (tx, ty, anc, (x0, ty, x0 + bw, ty + bh))
    tx, ty, anc, b = choice
    boxes.add(b)
    return text_block(lines, tx, ty, anc)


def callout_block(boxes, lines, X, Y, r, lead, layer='named'):
    """Put a label block off to the side of its marker, joined to it by a light leader line.
    Tries rings further and further out and takes the nearest free spot. Returns svg (the line goes into lead)."""
    lines = [(t, round(sz * LS), w, c) for t, sz, w, c in lines]
    bw, bh = block_size(lines)
    best = None
    for dist in (70, 100, 140, 190, 250, 320, 400):
        for k in range(16):
            ang = math.pi * 2 * k / 16 - math.pi / 4
            cx, cy = X + math.cos(ang) * dist, Y + math.sin(ang) * dist * .8
            anc = 'start' if math.cos(ang) > .3 else 'end' if math.cos(ang) < -.3 else 'middle'
            x0 = cx if anc == 'start' else cx - bw if anc == 'end' else cx - bw / 2
            b = (x0, cy - bh / 2, x0 + bw, cy + bh / 2)
            if boxes.free(b, pad=6):
                best = (cx, cy - bh / 2, anc, b); break
        if best:
            break
    if best is None:                       # nowhere free: fall back to sitting beside the marker
        return place_block(boxes, [(t, sz / LS, w, c) for t, sz, w, c in lines], X, Y, r)
    tx, ty, anc, b = best
    boxes.add(b)
    # leader: from the marker's edge to the nearest point of the label's first line
    fy = b[1] + lines[0][1] * .65
    ex = min(max(X, b[0] - 4), b[2] + 4)
    ey = min(max(Y, b[1]), b[3]) if b[0] - 4 <= X <= b[2] + 4 else fy
    d = math.hypot(ex - X, ey - Y) or 1
    sx, sy = X + (ex - X) / d * (r + 2), Y + (ey - Y) / d * (r + 2)
    lead.append(lay(layer, f'<path d="M{sx:.1f},{sy:.1f}L{ex:.1f},{ey:.1f}" stroke="#5a4e42" stroke-width="1.3" stroke-opacity=".5" fill="none"/>'
                f'<circle cx="{ex:.1f}" cy="{ey:.1f}" r="1.8" fill="#5a4e42" fill-opacity=".5"/>'))
    return text_block(lines, tx, ty, anc)


def smooth_d(pts, tol):
    """A gentle curve through a line: few corners kept (simplify), then rounded off (Chaikin)."""
    q = list(LineString(pts).simplify(tol).coords)
    if len(q) < 2:
        return ''
    for _ in range(4):
        q = [q[0]] + [p_ for a_, b_ in zip(q, q[1:]) for p_ in ((a_[0] * .75 + b_[0] * .25, a_[1] * .75 + b_[1] * .25),
                                                               (a_[0] * .25 + b_[0] * .75, a_[1] * .25 + b_[1] * .75))] + [q[-1]]
    return 'M' + 'L'.join(f'{x:.1f},{y:.1f}' for x, y in q)


def join_roads(segs, snap=28, spur=45):
    """Join traced road pieces end to end into long lines, going straight on at junctions; drop short spurs."""
    segs = [list(s) for s in segs if len(s) >= 2]
    def L(s):
        return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(s, s[1:]))
    def ends_near(p, skip):
        return [(j, e) for j, s in enumerate(segs) if j not in skip for e in (0, -1)
                if math.hypot(s[e][0] - p[0], s[e][1] - p[1]) < snap]
    # spurs: short pieces with one loose end that hang off a junction
    changed = True
    while changed:
        changed = False
        for i, s in enumerate(segs):
            if L(s) >= spur:
                continue
            a_, b_ = ends_near(s[0], {i}), ends_near(s[-1], {i})
            if bool(a_) != bool(b_):
                other_end = a_ or b_
                p = s[0] if a_ else s[-1]
                if len(ends_near(p, {i})) >= 2:      # it hangs off a real junction
                    segs.pop(i); changed = True; break
    def heading(s, at_end):
        a, b = (s[-1], s[max(-6, -len(s))]) if at_end else (s[0], s[min(5, len(s) - 1)])
        return math.atan2(a[1] - b[1], a[0] - b[0])
    lines, used = [], set()
    for i in sorted(range(len(segs)), key=lambda k: -L(segs[k])):
        if i in used:
            continue
        used.add(i)
        line = list(segs[i])
        for at_end in (True, False):
            while True:
                p = line[-1] if at_end else line[0]
                h = heading(line, at_end)
                cand = ends_near(p, used)
                if not cand:
                    break
                def turn(c):
                    j, e = c
                    s = segs[j] if e == 0 else segs[j][::-1]
                    hn = math.atan2(s[min(5, len(s) - 1)][1] - s[0][1], s[min(5, len(s) - 1)][0] - s[0][0])
                    return abs((hn - h + math.pi) % (2 * math.pi) - math.pi)
                j, e = min(cand, key=turn)
                if turn((j, e)) > math.radians(100):
                    break
                used.add(j)
                s = segs[j] if e == 0 else segs[j][::-1]
                line = line + s[1:] if at_end else s[::-1][:-1] + line
        lines.append(line)
    return [l for l in lines if L(l) >= 30]


def zlink(zid, svg):
    """Mark svg as a link to another zone's map (the viewer opens it on click)."""
    return f'<g class="zl" data-zone="{zid}">{svg}</g>' if zid and svg else svg


def lay(name, svg):
    """Wrap svg in a layer group the viewer can switch on and off (class L-<name>)."""
    return f'<g class="L-{name}">{svg}</g>' if svg else ''


# ---------------------------------------------------------------- level colours
# mobs are coloured by level band (the same on every zone), so the map needs no level text
BANDS = [(1, 10, '#2f9e5a'), (11, 20, '#8db23a'), (21, 30, '#e0b10b'), (31, 40, '#ee8a1c'), (41, 50, '#d6452a'), (51, 999, '#8e1f5a')]
NO_LEVEL = '#8a8178'


def band_of(r):
    """(index, colour, label) of the band for a level range (by its middle), or None for no level."""
    if not r:
        return None
    mid = (r[0] + r[1]) / 2
    for i, (lo, hi, col) in enumerate(BANDS):
        if mid <= hi + .5:
            return i, col, (f'{lo}–{hi}' if hi < 999 else f'{lo}+')
    return len(BANDS) - 1, BANDS[-1][2], f'{BANDS[-1][0]}+'


# ---------------------------------------------------------------- symbols

def sym_triangle(x, y, col, r=11):
    return (f'<path d="M{x:.1f},{y - r:.1f}L{x + r * .95:.1f},{y + r * .65:.1f}L{x - r * .95:.1f},{y + r * .65:.1f}Z" '
            f'fill="{col}" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/>')


def sym_diamond(x, y, col, r=8, dashed=False):
    d = ' stroke-dasharray="2 1.5"' if dashed else ''
    return (f'<path d="M{x:.1f},{y - r:.1f}L{x + r:.1f},{y:.1f}L{x:.1f},{y + r:.1f}L{x - r:.1f},{y:.1f}Z" fill="{col}" '
            f'stroke="#fff" stroke-width="1.4"{d}/>')


def sym_landmark(x, y, r=6):
    """A survey-style point for a named landmark: a dark ring with a dot."""
    return (f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r + 1.5}" fill="#fff" fill-opacity=".85"/>'
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="none" stroke="{C["ink"]}" stroke-width="2"/>'
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2" fill="{C["ink"]}"/>')


def sym_square(x, y, col, r=7):
    return f'<rect x="{x - r:.1f}" y="{y - r:.1f}" width="{2 * r}" height="{2 * r}" rx="2" fill="{col}" stroke="#fff" stroke-width="1.4"/>'


def sym_disc(x, y, col, r, glyph='', gsize=None, ring=False):
    s = f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{col}" stroke="#fff" stroke-width="2"/>'
    if ring:
        s += f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r + 5}" fill="none" stroke="{col}" stroke-width="1.5" stroke-dasharray="4 3"/>'
    if glyph:
        gs = gsize or int(r * 1.15)
        s += f'<text x="{x:.1f}" y="{y + gs * .36:.1f}" {tattr(gs, "Bold")} text-anchor="middle" fill="#fff">{escape(glyph)}</text>'
    return s


ARROW = {'north': '↑', 'south': '↓', 'east': '→', 'west': '←', 'up': '↑', 'down': '↓'}


# ---------------------------------------------------------------- the sheet

ROCK_TINTS = {'desert': [(0, (204, 160, 108)), (.5, (184, 138, 90)), (1, (160, 116, 76))],
              'temperate': [(0, (190, 178, 150)), (.5, (166, 154, 128)), (1, (140, 130, 110))]}


def rock_relief(rock, ht, land, biome, seed=0):
    """Colour for ground nobody can reach: there are no heights there, so a made-up relief rises gently from the
    edge of the walkable ground. Kept soft and partly see-through, a darker step of the high-ground wash, so it
    reads as 'not walkable' without looking like solid mountains."""
    H, W = rock.shape
    dist, (ir, ic) = ndi.distance_transform_edt(rock, return_indices=True)
    base = ndi.gaussian_filter(ht[ir, ic], 30)        # nearest-edge height, softened (its seams are straight lines)
    dist = ndi.gaussian_filter(dist, 14)               # and no crease where the edges' distances meet
    rng = np.random.default_rng(seed)
    def noise(sig):
        n = ndi.gaussian_filter(rng.standard_normal((H // 8 + 1, W // 8 + 1)).astype(np.float32), sig / 8)
        n = np.kron(n / (n.std() or 1), np.ones((8, 8), np.float32))[:H, :W]
        return ndi.gaussian_filter(n, 4)
    m_per_px = 1 / PX_PER_M
    rise = 60 * (1 - np.exp(-dist * m_per_px / 45)) + 40 * (1 - np.exp(-dist * m_per_px / 300))
    hr = base + rise * (0.8 + 0.2 * noise(80))          # broad swells only: no crags or fine grain
    t = np.clip(rise / 100 + .06 * noise(60), 0, 1)
    stops = ROCK_TINTS.get(biome, ROCK_TINTS['temperate'])
    rgb = np.zeros((H, W, 3), np.float32)
    for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
        k = ((t >= t0) & (t <= t1))[..., None]
        f = ((t - t0) / (t1 - t0))[..., None]
        rgb = np.where(k, np.array(c0, np.float32) * (1 - f) + np.array(c1, np.float32) * f, rgb)
    gy, gx = np.gradient(ndi.gaussian_filter(hr, 6), m_per_px)
    slope = np.arctan(np.hypot(gx, gy))
    aspect = np.arctan2(-gx, gy)
    alt = math.radians(45)
    sh = np.sin(alt) * np.cos(slope) + np.cos(alt) * np.sin(slope) * np.cos(math.radians(315) - aspect)
    rgb *= np.clip(0.92 + 0.3 * (sh - np.sin(alt)), 0.8, 1.06)[..., None]
    a = np.where(rock, 165 + 45 * np.clip(dist * m_per_px / 120, 0, 1), 0)   # see-through at the edge, firmer inside
    return rgb, a


EXTRAS = Path(__file__).resolve().parent.parent / 'extras'


def topo_extras(zone_id):
    """Hand-drawn additions for a zone (extras/<zone>.topo.json): mob areas, cliffs. Empty if none."""
    f = EXTRAS / f'{zone_id}.topo.json'
    if not f.exists():
        return {}
    import json
    return json.loads(f.read_text(encoding='utf-8'))


def render_topo(site, m, out_dir, city=False):
    global PX_PER_M
    PX_PER_M = CITY_PX_PER_M if city else TOPO_PX_PER_M
    C['rock'], C['hatch'] = ROCK_COL[BIOME.get(m['id'], 'temperate')]
    z = R.Zone(site, m)
    g = z.g
    if g is None or len(z.levels) != 1 or (g['meta'].get('format') != 'raster' and not city):
        return None                                   # single-level zones only (a city may use the vector walk grid)
    meta = g['meta']
    pl = Plan(meta['project'])
    nx, cell, x0g, z0g = meta['nx'], meta['cell'], meta['x0'], meta['z0']
    col, h, swim = g['col'], g['h'], g['swim']
    xi = (col % nx + .5) * cell + x0g
    zi = (col // nx + .5) * cell + z0g
    cu, cv = pl.fwd(xi, zi)                           # plan position of every walk cell

    # markers and labels are in slanted atlas pixels: find the walk cell drawn under each and use its plan position
    tree = cKDTree(np.column_stack([g['px'], g['py']]))

    def to_plan(x, y):
        _, k = tree.query((x, y))
        return cu[k] + (x - g['px'][k]), cv[k] + (y - g['py'][k])

    labels = R.load_labels(site, m.get('labelsFile'))
    items = []
    for mk in z.markers:
        if 'x' in mk:
            items.append(('mk', mk, *to_plan(mk['x'], mk['y'])))
    for lb in labels:
        if 'x' in lb:
            items.append(('lb', lb, *to_plan(lb['x'], lb['y'])))

    # sheet extent: the walk data plus every marker, with a little sea or rock around it
    u0, u1 = np.percentile(cu, [0.02, 99.98]); v0, v1 = np.percentile(cv, [0.02, 99.98])
    for _, _, u, v in items:
        u0, u1, v0, v1 = min(u0, u), max(u1, u), min(v0, v), max(v1, v)
    pad = max(u1 - u0, v1 - v0) * 0.025
    u0 -= pad; v0 -= pad; u1 += pad; v1 += pad
    s = PX_PER_M / pl.per_m                           # sheet px per plan px
    W, H = int((u1 - u0) * s), int((v1 - v0) * s)

    def S(u, v):
        return (u - u0) * s, (v - v0) * s

    # ---- terrain sampled onto the sheet
    cls_g, Hf, _ = classify(meta, col, h, swim)
    uu, vv = np.meshgrid((np.arange(W, dtype=np.float32) + .5) / s + u0, (np.arange(H, dtype=np.float32) + .5) / s + v0)
    wx, wz = pl.inv(uu, vv)
    gc = (wx - x0g) / cell - .5
    gr = (wz - z0g) / cell - .5
    del uu, vv, wx, wz
    cls = ndi.map_coordinates(cls_g, [gr, gc], order=0, mode='nearest')
    hs = ndi.map_coordinates(Hf, [gr, gc], order=1, mode='nearest').astype(np.float32)
    if city:                                  # buildings and walls, sampled smoothly so their outlines are clean lines
        bld_g, wall_g, open_g = city_plan(meta, col, h, swim)
        bmask = ndi.map_coordinates(bld_g.astype(np.float32), [gr, gc], order=1, mode='nearest') > .5
        wmask = ndi.map_coordinates(wall_g.astype(np.float32), [gr, gc], order=1, mode='nearest') > .5
        cls[bmask & (cls == ROCK)] = LAND
    del gr, gc
    ex = topo_extras(m['id'])
    for cf in ex.get('cliffs', []):          # hand-drawn cliffs (see extras/), where other sources disagree with the walk data
        # the outline's edges get a natural wobble (a hand-drawn line across open ground looks false when straight)
        rng = np.random.default_rng(sum(map(ord, cf.get('name', ''))))
        wpts = []
        ring = cf['world'] + cf['world'][:1]
        for (xa, za), (xb, zb) in zip(ring, ring[1:]):
            n_ = max(1, int(math.hypot(xb - xa, zb - za) / 12))
            nxp, nzp = -(zb - za), xb - xa
            ln = math.hypot(nxp, nzp) or 1
            off = ndi.gaussian_filter1d(rng.normal(0, 1, n_ + 8), 3)[4:4 + n_]
            off = off / (np.abs(off).max() or 1) * 28
            for t in range(n_):
                f = t / n_
                wpts.append((xa + (xb - xa) * f + nxp / ln * off[t], za + (zb - za) * f + nzp / ln * off[t]))
        q = np.array([S(*pl.fwd(x_, z_)) for x_, z_ in wpts])
        rr_, cc_ = skdraw.polygon(q[:, 1], q[:, 0], cls.shape)
        inside = np.zeros(cls.shape, bool)
        inside[rr_, cc_] = True
        cm = inside.copy()
        if 'below_m' in cf:                  # only the ground lower than this: the edge then follows the terrain
            cm &= hs < cf['below_m']
        cm = ndi.gaussian_filter(cm.astype(np.float32), 5) > .5   # soften the outline's corners
        cls[cm & (cls == LAND)] = ROCK
        lab_, nlab = ndi.label(cls == LAND)  # specks of ground left stranded inside the cliffs go too
        if nlab:
            sizes = ndi.sum(np.ones_like(lab_), lab_, range(nlab + 1))
            ins = ndi.sum(inside, lab_, range(nlab + 1))
            drop = (sizes < 6000) & (ins >= sizes * .9)
            drop[0] = False
            cls[drop[lab_]] = ROCK
    rock = morphology.remove_small_objects(cls == ROCK, max_size=150)   # stray specks only clutter open ground
    land = (cls == LAND) | ((cls == ROCK) & ~rock)
    ground_m = land | rock
    # shallow water only as a beach fringe; further out (where the walk data's rectangular shelf ends) it is just sea
    near_shore = ndi.distance_transform_edt(~land) < 45 * PX_PER_M
    shallow = (cls == SHALLOW) & near_shore

    # ---- ground colour: a soft wash by height, lightly shaded from the north-west, on reachable ground
    ht = ndi.gaussian_filter(hs, 2.0)
    lo, hi = (float(v) for v in np.percentile(ht[land], [2, 98])) if land.any() else (0.0, 1.0)
    t = np.clip((ht - lo) / max(hi - lo, 1), 0, 1)
    stops = TINTS['city' if city else BIOME.get(m['id'], 'temperate')]
    if m['id'] not in DESERT and not city:               # the zone's theme colour, blended into its low ground (deserts stay sand)
        th = [int(theme(m['id'])[i:i + 2], 16) for i in (1, 3, 5)]
        stops = [(t_, tuple(c * (1 - w_) + tc * w_ for c, tc in zip(col_, th))) for (t_, col_), w_ in zip(stops, (.7, .55, .25, 0))]
    rgb = np.zeros((H, W, 3), np.float32)
    for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
        k = ((t >= t0) & (t <= t1))[..., None]
        f = ((t - t0) / (t1 - t0))[..., None]
        rgb = np.where(k, np.array(c0, np.float32) * (1 - f) + np.array(c1, np.float32) * f, rgb)
    gy, gx = np.gradient(ht, 1 / PX_PER_M)
    slope = np.arctan(np.hypot(gx, gy))
    aspect = np.arctan2(-gx, gy)
    az, alt = math.radians(315), math.radians(50)
    shade = np.sin(alt) * np.cos(slope) + np.cos(alt) * np.sin(slope) * np.cos(az - aspect)
    if not city:                              # (a city's steps and walls would smear into dark bands)
        rgb *= np.clip(0.9 + 0.16 * (shade - np.sin(alt)), 0.84, 1.04)[..., None]
    alpha = ndi.binary_erosion(land, iterations=1).astype(np.uint8) * 255
    if rock.any():                           # unreachable ground: drawn as rugged rock rising from the edge
        rgb_r, a_r = rock_relief(rock, ht, land, BIOME.get(m['id'], 'temperate'), seed=sum(map(ord, m['id'])))
        rgb = np.where(rock[..., None], rgb_r, rgb)
        alpha = np.where(rock, a_r, alpha).astype(np.uint8)
    img = Image.fromarray(np.dstack([np.clip(rgb, 0, 255).astype(np.uint8), alpha]), 'RGBA')
    img = img.resize((max(1, W // 2), max(1, H // 2)), Image.BILINEAR)
    buf = io.BytesIO(); img.save(buf, 'PNG', optimize=True)
    tint_href = 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode()
    del rgb, gy, gx, slope, aspect, shade

    # ---- contours: from a smoothed surface, so small bumps don't turn into rings, and only the ones that read
    hc = ndi.gaussian_filter(hs, 3.2)
    cmask = ndi.binary_erosion(land, iterations=2)
    lo, hi = float(np.nanmin(hc[land])), float(np.nanmax(hc[land]))
    minor, major, index_lines = [], [], []
    for lv in ([] if city else np.arange(math.ceil(lo / CI) * CI, hi, CI)):   # a city plan has no contours
        for c in measure.find_contours(hc, lv, mask=cmask):
            if len(c) < 8:
                continue
            ls = LineString(c[:, ::-1]).simplify(0.9)
            pts = list(ls.coords)
            closed = math.dist(pts[0], pts[-1]) < 2
            if len(pts) < 2 or ls.length < (90 if closed else 40):
                continue
            if lv % INDEX == 0:
                major.append(line_path(pts)); index_lines.append((lv, ls))
            else:
                minor.append(line_path(pts))

    land_d = mask_path(ground_m)
    rock_d = mask_path(rock, 1.4, 0.8, 14)
    shallow_d = mask_path(shallow, 1.2, 0.7, 14)
    canopy = city and m['id'] in TREE_CITY
    bld_d = mask_path(bmask, 1.8, 0.9, 8) if city and not canopy else ''
    bld_parts = []                            # a city's buildings, coloured by the district they stand in
    if bld_d:
        dists = [S(u_, v_) for k_, it, u_, v_ in items if k_ == 'lb' and it.get('kind') == 'district']
        if dists:
            seed = np.zeros((H, W), bool)
            for k_, (X_, Y_) in enumerate(dists):
                seed[int(min(max(Y_, 0), H - 1)), int(min(max(X_, 0), W - 1))] = True
            sl_ = np.zeros((H, W), np.int32)
            for k_, (X_, Y_) in enumerate(dists):
                sl_[int(min(max(Y_, 0), H - 1)), int(min(max(X_, 0), W - 1))] = k_ + 1
            _, (ri_, ci_) = ndi.distance_transform_edt(~seed, return_indices=True)
            near_ = sl_[ri_, ci_]
            del ri_, ci_
            for k_ in range(1, len(dists) + 1):
                d_ = mask_path(bmask & (near_ == k_), 1.8, 0.9, 8)
                if d_:
                    bld_parts.append((DISTRICT_COLS[(k_ - 1) % len(DISTRICT_COLS)], d_))
    wall_d = mask_path(wmask, 1.0, 0.6, 6) if city else ''

    # ---- symbols and labels
    boxes = Boxes(W, H)
    sym, txt, lead = [], [], []
    callouts, beside, named_lab = [], [], []   # labels placed after the place names: mobs on leader lines, the rest beside their marker
    zm = R.ZMETA.get(m['id'], {})
    cap = R.zone_cap(zm, z.markers)
    places = [lb for k, lb, _, _ in items if k == 'lb' and lb.get('kind') in ('district', 'building', 'region')
              and lb['name'].strip().lower() != m['title'].strip().lower()]
    place_names = [p['name'].lower() for p in places]

    def mentions(text):
        t = (text or '').lower()
        return {p for p in place_names if p in t}

    def lv_of(mk):
        return R.lvtext(R.lvrange(mk))

    def is_out(mk):
        r = R.lvrange(mk)
        return bool(cap and r and r[1] > cap)

    def lcol(mk):
        b_ = band_of(R.lvrange(mk))
        return b_[1] if b_ else NO_LEVEL

    pos = {}
    for k, it, u, v in items:
        pos[id(it)] = S(u, v)
    pois = []                                   # every point of interest, for the viewer's hover popup

    def poi(X, Y, name, sub, kind, zone=None):
        pois.append([round(X, 1), round(Y, 1), name, sub, kind] + ([zone] if zone else []))

    # mob areas (where a kind of mob roams) and known patrol paths, from the markers' drawn shapes
    shapes = []
    for mk in z.markers:
        sh = mk.get('shape') or {}
        pts = [S(*to_plan(q[0], q[1])) for q in sh.get('points') or [] if isinstance(q, (list, tuple)) and len(q) >= 2]
        if not pts:
            continue
        grp = R.CAT2GROUP.get(mk.get('category'))
        col = {'camp': C['camp'], 'named': C['out'] if is_out(mk) else C['named'], 'npc': C['npc'], 'service': C['service']}.get(grp, '#6b5a48')
        if sh.get('kind') == 'area':
            if sh.get('form') == 'circle' and sh.get('r'):
                u0, v0 = to_plan(*sh['points'][0][:2])
                rr = math.hypot(*np.subtract(S(u0 + sh['r'], v0), S(u0, v0)))
                el = f'<circle cx="{pts[0][0]:.1f}" cy="{pts[0][1]:.1f}" r="{rr:.1f}"'
            elif len(pts) >= 3:
                el = '<path d="M' + 'L'.join(f'{x:.1f},{y:.1f}' for x, y in pts) + 'Z"'
            else:
                continue
            shapes.append(('areas', el + f' fill="{col}" fill-opacity=".13" stroke="{col}" stroke-width="2.2" stroke-opacity=".7" stroke-dasharray="9 6"/>', mk, pts))
        elif sh.get('kind') == 'path' and len(pts) >= 2:
            ps = pts + [pts[0]] if sh.get('loop') else pts
            d = 'M' + 'L'.join(f'{x:.1f},{y:.1f}' for x, y in ps)
            arrows = ''
            for (ax, ay), (bx, by) in zip(ps, ps[1:]):     # a small chevron mid-leg shows which way it walks
                if math.hypot(bx - ax, by - ay) < 60:
                    continue
                ang = math.degrees(math.atan2(by - ay, bx - ax))
                arrows += (f'<path transform="translate({(ax + bx) / 2:.1f},{(ay + by) / 2:.1f}) rotate({ang:.0f})" d="M-5,-6L4,0L-5,6" '
                           f'fill="none" stroke="{col}" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>')
            shapes.append(('paths', f'<path d="{d}" fill="none" stroke="#fff" stroke-width="6" stroke-opacity=".55" stroke-linecap="round" stroke-linejoin="round"/>'
                                    f'<path d="{d}" fill="none" stroke="{col}" stroke-width="3.2" stroke-dasharray="1 8" stroke-linecap="round" stroke-linejoin="round"/>'
                                    + arrows, mk, pts))

    # roads and trails painted on the atlas map art (tools/roads.py), as lines on the plan
    # roads and trails: traced from the atlas map art (tools/roads.py), joined into long smooth lines; then the
    # likely missing stretches are estimated (gaps between pieces, loose ends and big places led onto the road or
    # to a nearby zone line) along easy walkable ground. Estimated stretches are drawn in their own colour.
    road_d, est_d = '', ''
    walk_r = ndi.binary_dilation(land | shallow, iterations=6)
    biome = BIOME.get(m['id'], 'temperate')
    rls = RD.roads_cached(site, m['id'], out_dir.parent / 'cache', biome) if biome in RD.GROUND and not city else []
    segs = []
    for ln in rls:
        q = [S(*to_plan(x_, y_)) for x_, y_ in ln]
        on = [walk_r[int(min(max(y_, 0), H - 1)), int(min(max(x_, 0), W - 1))] for x_, y_ in q]
        if len(q) >= 2 and np.mean(on) >= .7:     # painted over cliffs or sea: not a road anyone walks
            segs.append(q)
    road_lines, est_lines = join_roads(segs), []
    def wiggly(l):                            # roads are walked: a short piece that winds back on itself is a mark in the art
        L = LineString(l)
        return (not L.is_simple and L.length < 800) or (L.length < 400 and L.length > 1.6 * max(1.0, Point(l[0]).distance(Point(l[-1]))))
    road_lines = [l for l in road_lines if not wiggly(l)]
    if road_lines:                            # a short piece on its own is more likely paving or a mark in the art
        longest = max(LineString(l).length for l in road_lines)
        road_lines = [l for l in road_lines if LineString(l).length >= min(300, longest)
                      or any(LineString(l).distance(LineString(o)) < 12 for o in road_lines if o is not l and LineString(o).length >= 300)]
    if road_lines:
        ds = 4                                       # estimate on a coarser grid: walkable, gentle slopes preferred
        walk_s = (land | shallow)[::ds, ::ds]
        gy_, gx_ = np.gradient(ht[::ds, ::ds], ds / PX_PER_M)
        cost = np.where(walk_s, 1 + 10 * np.hypot(gx_, gy_), np.inf)
        cost[(cls[::ds, ::ds] == SHALLOW)] *= 3
        net = np.zeros(walk_s.shape, bool)
        for ln in road_lines:
            for x_, y_ in LineString(ln).segmentize(ds).coords:
                net[min(int(y_ / ds), net.shape[0] - 1), min(int(x_ / ds), net.shape[1] - 1)] = True
        def snap(x_, y_):
            r0, c0 = int(min(max(y_ / ds, 0), walk_s.shape[0] - 1)), int(min(max(x_ / ds, 0), walk_s.shape[1] - 1))
            if walk_s[r0, c0]:
                return r0, c0
            rr0, cc0 = np.nonzero(walk_s[max(r0 - 15, 0):r0 + 16, max(c0 - 15, 0):c0 + 16])
            if not len(rr0):
                return None
            k0 = np.argmin((rr0 + max(r0 - 15, 0) - r0) ** 2 + (cc0 + max(c0 - 15, 0) - c0) ** 2)
            return int(rr0[k0] + max(r0 - 15, 0)), int(cc0[k0] + max(c0 - 15, 0))
        def link(a_pt, target, max_m):
            """Cheapest gentle way from a_pt to the target mask (or a point), if it is no longer than max_m."""
            st = snap(*a_pt)
            if st is None:
                return None
            mcp = skgraph.MCP_Geometric(cost)
            acc, _ = mcp.find_costs([st])
            if isinstance(target, tuple):
                end = snap(*target)
                if end is None or not np.isfinite(acc[end]):
                    return None
            else:
                cand = target & np.isfinite(acc)
                cand[max(st[0] - 3, 0):st[0] + 4, max(st[1] - 3, 0):st[1] + 4] = False
                if not cand.any():
                    return None
                rr0, cc0 = np.nonzero(cand)
                k0 = np.argmin(acc[rr0, cc0])
                end = (rr0[k0], cc0[k0])
            path = mcp.traceback(end)
            pts_ = [((c_ + .5) * ds, (r_ + .5) * ds) for r_, c_ in path]
            if len(pts_) < 2 or LineString(pts_).length > max_m * PX_PER_M:
                return None
            return pts_
        # pieces on their own: joined once to the rest of the road, from whichever end is nearer
        exit_pts = [pos[id(it)] for k, it, _, _ in items if (k == 'lb' and it.get('kind') == 'exit') or (k == 'mk' and it.get('toMap'))]
        def net_of(lines_):
            n_ = np.zeros_like(net)
            for o in lines_:
                for x_, y_ in LineString(o).segmentize(ds).coords:
                    n_[min(int(y_ / ds), n_.shape[0] - 1), min(int(x_ / ds), n_.shape[1] - 1)] = True
            return n_
        main = max(range(len(road_lines)), key=lambda k_: LineString(road_lines[k_]).length)
        for li, ln in enumerate(road_lines):
            if li == main:
                continue
            others = [o for lj, o in enumerate(road_lines) if lj != li] + est_lines
            if any(LineString(o).distance(LineString(ln)) < 12 for o in others):
                continue
            other_net = net_of(others)
            tries = [p_ for p_ in (link(ln[0], other_net, 600), link(ln[-1], other_net, 600)) if p_]
            if tries:
                est_lines.append(min(tries, key=lambda p_: LineString(p_).length))
        # zone lines and the big places with no road to them: led onto the nearest road if it is not far
        big = [pos[id(p_)] for p_ in places if p_.get('priority', 0) >= 70]
        for tgt in exit_pts + big:
            allr = road_lines + est_lines
            if min(LineString(o).distance(Point(tgt)) for o in allr) < 160:
                continue
            all_net = net.copy()
            for o in est_lines:
                for x_, y_ in LineString(o).segmentize(ds).coords:
                    all_net[min(int(y_ / ds), net.shape[0] - 1), min(int(x_ / ds), net.shape[1] - 1)] = True
            pth = link(tgt, all_net, 1300)
            if pth:
                est_lines.append(pth[::-1])
    for ln in road_lines:
        if os.environ.get('TOPO_DEBUG'):
            L_ = LineString(ln); print('  road', int(L_.length), L_.is_simple, [int(v) for v in ln[0]], [int(v) for v in ln[-1]])
        road_d += smooth_d(ln, 9)
    for ln in est_lines:
        est_d += smooth_d(ln, 14)

    # mob areas drawn from descriptions (extras/): the walkable ground near the places a description names
    named_at = {}
    for k, it, _, _ in items:
        named_at.setdefault(it['name'].strip().lower(), []).append(pos[id(it)])
    walk_m = land | shallow
    yy_, xx_ = np.ogrid[:H, :W]
    for ar in ex.get('areas', []):
        anchors = [p_ for n_ in ar.get('near', []) for p_ in named_at.get(n_.strip().lower(), [])]
        if not anchors:
            print(f"  area {ar['name']!r}: none of {ar.get('near')} found on the map, skipped")
            continue
        rad = ar.get('radius_m', 150) * PX_PER_M
        north = ar.get('extend_north_m', 0)
        pts_ = []
        for ax, ay in anchors:
            if north:                        # north is up on the sheet
                n_ = max(2, int(north * PX_PER_M / (rad / 2)))
                pts_ += [(ax, ay - north * PX_PER_M * t / n_) for t in range(n_ + 1)]
            else:
                pts_.append((ax, ay))
        # spread over walkable ground from the places (so it follows valleys, not a circle), with an uneven edge
        ds = 4
        small = walk_m[::ds, ::ds]
        cost = np.where(small, 1.0, np.inf)
        starts = []
        for ax, ay in pts_:
            r0, c0 = int(min(max(ay / ds, 0), small.shape[0] - 1)), int(min(max(ax / ds, 0), small.shape[1] - 1))
            if not small[r0, c0]:            # nearest walkable cell
                rr0, cc0 = np.nonzero(small[max(r0 - 30, 0):r0 + 31, max(c0 - 30, 0):c0 + 31])
                if not len(rr0):
                    continue
                k0 = np.argmin((rr0 + max(r0 - 30, 0) - r0) ** 2 + (cc0 + max(c0 - 30, 0) - c0) ** 2)
                r0, c0 = rr0[k0] + max(r0 - 30, 0), cc0[k0] + max(c0 - 30, 0)
            starts.append((int(r0), int(c0)))
        if not starts:
            continue
        dist, _ = skgraph.MCP_Geometric(cost).find_costs(starts)
        seed = sum(map(ord, ar['name']))
        ph1, ph2 = seed % 7, seed % 11
        gy_, gx_ = np.mgrid[:small.shape[0], :small.shape[1]]
        mcx, mcy = np.mean([p_[0] for p_ in pts_]) / ds, np.mean([p_[1] for p_ in pts_]) / ds
        th = np.arctan2(gy_ - mcy, gx_ - mcx)
        reff = rad / ds * (1 + .2 * np.sin(3 * th + ph1) + .1 * np.sin(5 * th + ph2))
        ms = np.isfinite(dist) & (dist <= reff)
        mk_ = np.kron(ms, np.ones((ds, ds), bool))[:H, :W]
        mk_ = np.pad(mk_, ((0, H - mk_.shape[0]), (0, W - mk_.shape[1])))
        mk_ = ndi.gaussian_filter(mk_.astype(np.float32), 6) > .5
        mk_ &= walk_m
        mk_ = morphology.remove_small_objects(mk_, max_size=int(rad * rad * .08))
        d_ = mask_path(mk_, 6, 2.0, 30)
        if not d_:
            continue
        col_ = C['camp'] if ar.get('group') == 'camp' else C['named']
        cy_, cx_ = (float(v_.mean()) for v_ in np.nonzero(mk_))
        shapes.append(('areas', f'<path d="{d_}" fill="{col_}" fill-opacity=".11" fill-rule="evenodd" stroke="{col_}" stroke-width="2.2" '
                                f'stroke-opacity=".7" stroke-dasharray="9 6"/>', ar, [(cx_, cy_)]))

    # foul water (a putrid oasis, a swamp, a bog) is drawn green: every pool within 220 m of a place with such a name
    foul_d = ''
    lakes, nl = ndi.label(cls == WATER)
    if nl:
        foul = set()
        rad = 220 * PX_PER_M
        for p_ in places:
            if re.search(r'putrid|swamp|bog|marsh|mire|toxic|poison|blight|fetid|rotting|sludge', p_['name'], re.I):
                X, Y = pos[id(p_)]
                y0_, y1_ = int(max(0, Y - rad)), int(min(H, Y + rad)); x0_, x1_ = int(max(0, X - rad)), int(min(W, X + rad))
                yy_, xx_ = np.ogrid[y0_:y1_, x0_:x1_]
                disc = (yy_ - Y) ** 2 + (xx_ - X) ** 2 < rad ** 2
                foul |= set(np.unique(lakes[y0_:y1_, x0_:x1_][disc]).tolist()) - {0}
        if foul:
            foul_d = mask_path(np.isin(lakes, list(foul)), 1.2, 0.7, 14)

    # exits first: they matter most for finding your way
    exits = [(it, *pos[id(it)]) for k, it, _, _ in items if (k == 'lb' and it.get('kind') == 'exit') or (k == 'mk' and it.get('toMap'))]
    seen = []
    for it, X, Y in exits:
        name, tele = R.exit_label(it)
        dest = re.sub(r'^(to|into)\s+', '', name, flags=re.I)
        if any(dest == d and math.hypot(X - a, Y - b) < 200 for d, a, b in seen):
            continue
        seen.append((dest, X, Y))
        X, Y = min(max(X, 22), W - 22), min(max(Y, 22), H - 22)
        glyph = '★' if tele else ARROW.get(it.get('arrow') or it.get('direction') or '', '→')
        zid = R.exit_zone(it, dest, m['id'])
        sym.append(lay('exits', zlink(zid, sym_disc(X, Y, C['exit'], 13, glyph, 15))))
        poi(X, Y, dest, 'Teleporter' if tele else 'Zone line', 'exit', zid)
        boxes.add((X - 15, Y - 15, X + 15, Y + 15))
        side = ('left', 'below', 'above', 'right') if X > W * .8 else ('right', 'below', 'above', 'left')
        txt.append(lay('exits', zlink(zid, place_block(boxes, [(dest, 17, 'Bold', C['ink']), ('zone line', 12, 'Regular', C['sub'])], X, Y, 14, side))))

    # portals and Exodus spots
    done_p = []
    for k, it, _, _ in items:
        if k != 'mk':
            continue
        pk = portal_kind(it)
        if not pk:
            continue
        X, Y = pos[id(it)]
        if any(p == pk and math.hypot(X - a, Y - b) < 30 for p, a, b in done_p):
            continue
        done_p.append((pk, X, Y))
        colr, letter, label = R.PORTAL[pk]
        sym.append(lay('exits', sym_disc(X, Y, colr, 13, letter, 14, ring=True)))
        poi(X, Y, label.replace('&amp;', '&'), 'Portal spot', 'exit')
        boxes.add((X - 19, Y - 19, X + 19, Y + 19))
        txt.append(lay('exits', place_block(boxes, [(label.replace('&amp;', '&'), 15, 'Bold', colr)], X, Y, 18)))

    # camps, with the named mobs that belong to them listed underneath (no lookup in a legend needed)
    mks = [(it, *pos[id(it)]) for k, it, _, _ in items if k == 'mk' and not portal_kind(it) and not it.get('toMap')]
    camps = [(it, X, Y) for it, X, Y in mks if R.CAT2GROUP.get(it.get('category')) == 'camp']
    named = [(it, X, Y) for it, X, Y in mks if R.CAT2GROUP.get(it.get('category')) == 'named']
    members = {id(c[0]): [] for c in camps}
    loose = []
    near_m = 250 * PX_PER_M        # within 250 m of the camp ...
    far_m = 600 * PX_PER_M         # ... or within 600 m and described as being in the same place
    for it, X, Y in named:
        best = None
        for c, cx, cy in camps:
            d = math.hypot(X - cx, Y - cy)
            same = c['name'].lower() in (it.get('note') or '').lower() or (mentions(it.get('note')) & mentions(c.get('note')))
            if d < near_m or (same and d < far_m):
                if best is None or d < best[0]:
                    best = (d, c)
        if best:
            members[id(best[1])].append((it, X, Y))
        else:
            loose.append((it, X, Y))

    for c, X, Y in camps:                  # small markers for named mobs that sit inside a camp
        for it, mx, my in members[id(c)]:
            sym.append(lay('named', sym_diamond(mx, my, lcol(it), 7, bool(it.get('approximate')))))
            poi(mx, my, it['name'], 'Named mob' + (f' · {lv_of(it)}' if lv_of(it) else '') + f' · {c["name"]}', 'named')
            boxes.add((mx - 8, my - 8, mx + 8, my + 8))
    for c, X, Y in camps:
        sym.append(lay('camps', sym_triangle(X, Y, lcol(c))))
        poi(X, Y, c['name'], 'Mob camp' + (f' · {lv_of(c)}' if lv_of(c) else ''), 'camp')
        boxes.add((X - 11, Y - 11, X + 11, Y + 8))
    for c, X, Y in camps:
        callouts.append(([(c['name'], 17, 'Bold', C['ink'])], X, Y, 12, 'camps'))
        for it, mx, my in members[id(c)]:      # every named mob is named at its own spawn spot
            o = is_out(it)
            named_lab.append(([(it['name'], 14, 'SemiBold', C['out'] if o else C['named'])], mx, my, 8))

    for it, X, Y in loose:
        o = is_out(it)
        sym.append(lay('named', sym_diamond(X, Y, lcol(it), 8, bool(it.get('approximate')))))
        poi(X, Y, it['name'], 'Named mob' + (f' · {lv_of(it)}' if lv_of(it) else ''), 'named')
        boxes.add((X - 9, Y - 9, X + 9, Y + 9))
    for it, X, Y in loose:
        o = is_out(it)
        named_lab.append(([(it['name'], 15, 'Bold', C['out'] if o else C['named'])], X, Y, 9))

    # NPCs, services and the rest
    for it, X, Y in mks:
        grp = R.CAT2GROUP.get(it.get('category'))
        if grp in ('camp', 'named'):
            continue
        cat = it.get('category') or ''
        if city and cat in CITY_ICON:          # a city has hundreds of people: an icon says what each one is
            colr, glyph, _ = CITY_ICON[cat]
            sym.append(lay('npcs', sym_disc(X, Y, colr, 7.5, glyph, 9)))
            nm = it['name']
            boxes.add((X - 8, Y - 8, X + 8, Y + 8))
            poi(X, Y, nm, cat + (f" · {it['note'].splitlines()[0][:80]}" if it.get('note') else ''), 'npc')
            beside.append(([(nm, 12, 'SemiBold', colr)], X, Y, 8.5, cat in CITY_ALWAYS))
            continue
        if grp == 'npc':
            sym.append(lay('npcs', sym_square(X, Y, C['npc']))); lines = [(it['name'], 14, 'SemiBold', C['npc']), (cat.lower(), 12, 'Regular', C['sub'])]
        elif grp == 'service':
            sym.append(lay('npcs', sym_square(X, Y, C['service'], 6)))
            nm = it['name'] if it['name'].lower() != cat.lower() else cat
            lines = [(nm, 13, 'SemiBold', C['service'])] + ([(cat.lower(), 11, 'Regular', C['sub'])] if nm != cat else [])
        elif cat in R.TRAVEL:
            letter = z.letter.get(it.get('id'), '')
            tele = cat == 'Teleporter'
            sym.append(lay('npcs', sym_disc(X, Y, R.TELE_COL if tele else C['travel'], 9, '★' if tele else (letter or '↕'), 11)))
            lines = [(R.tele_label(it) if tele else it['name'], 13, 'SemiBold', R.TELE_COL if tele else C['ink'])]
        else:
            sym.append(lay('npcs', sym_square(X, Y, '#6b6b6b', 6))); lines = [(it['name'], 13, 'SemiBold', '#555')]
        boxes.add((X - 8, Y - 8, X + 8, Y + 8))
        poi(X, Y, lines[0][0], cat or 'Point of interest', 'npc')
        beside.append((lines, X, Y, 8, True))

    # place names: dark, larger, centred on the place; tried at a smaller size and nearby before squeezing in
    for p in sorted(places, key=lambda p: -p.get('priority', 0)):
        X, Y = pos[id(p)]
        nm = p['name']
        italic = '(' in nm
        big = p.get('priority', 0) >= 70
        if not big:                        # a landmark (tower, cave, statues, wreck...): mark the spot it names
            sym.append(lay('places', sym_landmark(X, Y)))
            poi(X, Y, nm, 'Landmark', 'place')
            boxes.add((X - 8, Y - 8, X + 8, Y + 8))
            txt.append(lay('places', place_block(boxes, [(nm, 16, 'Italic' if italic else 'Bold', C['label'])], X, Y, 8,
                                                 ('right', 'left', 'above', 'below'))))
            continue
        poi(X, Y, nm, 'Area', 'place')
        for size in ((28, 24) if big else (23, 20)):
            w = 'Italic' if italic else 'Bold'
            bw = tw(nm, size, w)
            ok = None
            for dy in (0, size + 8, -size - 8, 2 * size + 10, -2 * size - 10):
                b = (X - bw / 2, Y + dy - size, X + bw / 2, Y + dy + 4)
                if boxes.free(b):
                    ok = (dy, b); break
            if ok:
                break
        if not ok:
            ok = (0, (X - bw / 2, Y - size, X + bw / 2, Y + 4))
        dy, b = ok
        boxes.add(b)
        txt.append('<g class="L-places">' + f'<text class="halo" x="{X:.0f}" y="{Y + dy:.0f}" {tattr(size, w)} text-anchor="middle" '
                   f'fill="{C["label"]}" letter-spacing=".3">{escape(nm)}</text></g>')
    for lines, X, Y, r, force in sorted(beside, key=lambda b_: not b_[4]):   # in a city, only where there is room
        b_ = place_block(boxes, lines, X, Y, r, force=force)
        if b_:
            txt.append(lay('npcs', b_))
    late = []
    for lines, X, Y, r in named_lab:       # named mobs: right beside the spawn spot if there is room
        b = place_block(boxes, lines, X, Y, r, force=False)
        if b:
            txt.append(lay('named', b))
        else:
            late.append((lines, X, Y, r, 'named'))
    for k_, _, ar, cpts in shapes:          # names for the hand-drawn mob areas, in italics, inside or near the area
        if k_ != 'areas' or 'radius_m' not in ar:
            continue
        X, Y = cpts[0]
        col_ = C['camp'] if ar.get('group') == 'camp' else C['named']
        txt.append(lay('areas', place_block(boxes, [(ar['name'] + ' roam', 15, 'Italic', col_)], X, Y, 0,
                                            ('below', 'above', 'right', 'left'))))
    for lines, X, Y, r, layer in callouts + late:   # camps, and the named mobs that had no room: off to the side on a leader line
        txt.append(lay(layer, callout_block(boxes, lines, X, Y, r, lead, layer)))

    # the mob list for the key: every camp (with its named mobs) and lone named mob, with levels
    mob_list = []
    for c, X, Y in sorted(camps, key=lambda t: t[0]['name'].lower()):
        mob_list.append(('camp', c['name'], lv_of(c), False, lcol(c)))
        for it, _, _ in sorted(members[id(c)], key=lambda t: t[0]['name'].lower()):
            mob_list.append(('member', it['name'], lv_of(it), is_out(it), lcol(it)))
    for it, X, Y in sorted(loose, key=lambda t: t[0]['name'].lower()):
        mob_list.append(('named', it['name'], lv_of(it), is_out(it), lcol(it)))

    # the same list for the viewer's Mobs panel: one group per name, one entry per camp (colour = level band,
    # labelled by the nearest place), named mobs under their camp; loose named mobs on their own
    place_at = [(p_['name'], pos[id(p_)]) for p_ in places if id(p_) in pos]
    def near_of(X, Y):
        best = min(place_at, key=lambda t: math.hypot(t[1][0] - X, t[1][1] - Y), default=None)
        return best[0] if best and math.hypot(best[1][0] - X, best[1][1] - Y) < 700 else ''
    def ent(mk, X, Y):
        r_ = R.lvrange(mk)
        b_ = band_of(r_)
        return {'lv': lv_of(mk), 'band': b_[0] if b_ else -1, 'col': lcol(mk), 'at': [round(X, 1), round(Y, 1)]}
    leg_mobs, by_name = [], {}
    for c, X, Y in sorted(camps, key=lambda t: t[0]['name'].lower()):
        key_ = c['name'].strip().lower()
        if key_ not in by_name:
            by_name[key_] = {'name': c['name'], 'camps': []}
            leg_mobs.append(by_name[key_])
        e_ = ent(c, X, Y)
        e_['near'] = near_of(X, Y)
        e_['named'] = [dict(ent(it, x_, y_), name=it['name'], bad=bool(is_out(it)))
                       for it, x_, y_ in sorted(members[id(c)], key=lambda t: t[0]['name'].lower())]
        by_name[key_]['camps'].append(e_)
    for g_ in leg_mobs:
        g_['camps'].sort(key=lambda e_: (e_['band'], e_['lv']))
    leg_loose = [dict(ent(it, X, Y), name=it['name'], bad=bool(is_out(it))) for it, X, Y in sorted(loose, key=lambda t: t[0]['name'].lower())]
    used_bands = sorted({e_['band'] for g_ in leg_mobs for e_ in g_['camps']} | {e_['band'] for g_ in leg_mobs for c_ in g_['camps'] for e_ in c_['named']}
                        | {e_['band'] for e_ in leg_loose})
    leg_bands = [{'label': (f'{BANDS[i][0]}–{BANDS[i][1]}' if BANDS[i][1] < 999 else f'{BANDS[i][0]}+') if i >= 0 else 'level unknown',
                  'col': BANDS[i][2] if i >= 0 else NO_LEVEL} for i in sorted(used_bands, key=lambda i: (i < 0, i))]

    # elevation labels along index contours, kept clear of everything else
    clab = []
    for lv, ls in sorted(index_lines, key=lambda t: -t[1].length):
        if ls.length < 160:
            continue
        n_lab = max(1, int(ls.length // 1100))
        for k in range(n_lab):
            d = ls.length * (k + .5) / n_lab
            p = ls.interpolate(d); q = ls.interpolate(min(ls.length, d + 6)); q0 = ls.interpolate(max(0, d - 6))
            ang = math.degrees(math.atan2(q.y - q0.y, q.x - q0.x))
            if ang > 90: ang -= 180
            if ang < -90: ang += 180
            t = f'{lv:g}'
            r = tw(t, 11, 'SemiBold') / 2 + 3
            b = (p.x - r, p.y - r, p.x + r, p.y + r)
            if not boxes.free(b, 1):
                continue
            boxes.add(b)
            clab.append(f'<text class="halo" x="{p.x:.1f}" y="{p.y + 3.8:.1f}" {tattr(11, "SemiBold")} text-anchor="middle" '
                        f'fill="{C["index"]}" transform="rotate({ang:.0f} {p.x:.1f} {p.y:.1f})">{t}</text>')

    # ---- coordinate grid in game metres (world x runs up the page, world z across it)
    grid_lines, grid_txt, grid_ov = [], [], []
    corners = [pl.inv(u0 + a / s, v0 + b / s) for a, b in ((0, 0), (W, 0), (0, H), (W, H))]
    xs = [c[0] for c in corners]; zs = [c[1] for c in corners]
    for axis in ('x', 'z'):
        lo_, hi_ = (min(xs), max(xs)) if axis == 'x' else (min(zs), max(zs))
        olo, ohi = (min(zs), max(zs)) if axis == 'x' else (min(xs), max(xs))
        for val in np.arange(math.ceil(lo_ / GRID_M) * GRID_M, hi_ + 1e-6, GRID_M):
            p0 = S(*pl.fwd(val, olo) if axis == 'x' else pl.fwd(olo, val))
            p1 = S(*pl.fwd(val, ohi) if axis == 'x' else pl.fwd(ohi, val))
            grid_lines.append(f'M{p0[0]:.1f},{p0[1]:.1f}L{p1[0]:.1f},{p1[1]:.1f}')
            t = f'{val:g}'
            ga = f'{tattr(24, "SemiBold")} class="soft gn" fill="{C["gridtxt"]}"'   # numbers sit just inside the map's edge
            if abs(p1[1] - p0[1]) < abs(p1[0] - p0[0]):          # runs across: label at the left and right edges
                y = (p0[1] + p1[1]) / 2
                if 40 < y < H - 40:
                    grid_ov.append(('lr', y, t))
                    grid_txt.append(f'<text x="10" y="{y - 7:.0f}" {ga}>{t}</text>'
                                    f'<text x="{W - 10}" y="{y - 7:.0f}" {ga} text-anchor="end">{t}</text>')
            else:                                                 # runs up and down: label at the top and bottom edges
                x = (p0[0] + p1[0]) / 2
                if 60 < x < W - 60:
                    grid_ov.append(('tb', x, t))
                    grid_txt.append(f'<text x="{x + 7:.0f}" y="30" {ga}>{t}</text>'
                                    f'<text x="{x + 7:.0f}" y="{H - 12}" {ga}>{t}</text>')

    # ---- the zoomed-out view: big names for areas, zone lines and landmarks, kept off every point of interest.
    # The viewer shows these (and hides the small labels) when the small labels would be too small to read.
    k0 = 1000 / max(W, H)                        # roughly the scale the whole map is seen at
    OV = min(max(17 / k0, 22), 80)               # about 17 screen pixels at that scale
    ob = Boxes(W, H)
    pad_ = 7 / k0
    for X, Y, nm_, sub_, kd_, *_ in pois:
        if sub_ != 'Area' and not (city and kd_ == 'npc'):   # an area's name goes on the area itself (and a city's
                                                             # districts over its shops: those are only dots this far out)
            ob.add((X - pad_, Y - pad_, X + pad_, Y + pad_))
    gsz = OV * .7
    ga2 = f'{tattr(round(gsz), "SemiBold")} fill="{C["gridtxt"]}" paint-order="stroke" stroke="#fff" stroke-opacity=".35" stroke-width="{gsz * .06:.1f}"'
    gfar = []
    for kind_, at_, t in grid_ov:
        if kind_ == 'lr' and 2 * gsz < at_ < H - 2 * gsz:
            ob.add((0, at_ - gsz * 1.2, gsz * 3.4, at_)); ob.add((W - gsz * 3.4, at_ - gsz * 1.2, W, at_))
            gfar.append(f'<text x="{gsz * .4:.0f}" y="{at_ - gsz * .25:.0f}" {ga2}>{t}</text>'
                        f'<text x="{W - gsz * .4:.0f}" y="{at_ - gsz * .25:.0f}" {ga2} text-anchor="end">{t}</text>')
        elif kind_ == 'tb' and 3 * gsz < at_ < W - 3 * gsz:
            ob.add((at_, 0, at_ + gsz * 3.4, gsz * 1.5)); ob.add((at_, H - gsz * 1.3, at_ + gsz * 3.4, H))
            gfar.append(f'<text x="{at_ + gsz * .3:.0f}" y="{gsz * 1.2:.0f}" {ga2}>{t}</text>'
                        f'<text x="{at_ + gsz * .3:.0f}" y="{H - gsz * .45:.0f}" {ga2}>{t}</text>')
    over = [lay('grid', ''.join(gfar))]
    big_places = sorted([p_ for p_ in places if p_.get('priority', 0) >= 70], key=lambda p_: -p_.get('priority', 0))
    marks = sorted([p_ for p_ in places if p_.get('priority', 0) < 70], key=lambda p_: -p_.get('priority', 0))
    cands = ([(*pos[id(p_)], p_['name'], 1.2, 'Bold', 'places', True, None) for p_ in big_places]
             + [(q[0], q[1], q[2], .95, 'Bold', 'exits', False, q[5] if len(q) > 5 else None) for q in pois if q[4] == 'exit']
             + [(*pos[id(p_)], p_['name'], .85, 'SemiBold', 'places', False, None) for p_ in marks])
    for X, Y, nm, f_, w_, layer_, centred, zid_ in cands:
      done_ = False
      for sz in (OV * f_, OV * f_ * .85):
        if done_:
            break
        bw = tw(nm, sz, w_)
        gap = 10 / k0
        side_ = [(X + gap, Y + sz * .35, 'start'), (X - gap, Y + sz * .35, 'end'), (X, Y - gap - sz * .25, 'middle'), (X, Y + gap + sz * .85, 'middle')]
        spots = ([(X, Y + sz * .35, 'middle'), (X, Y - sz * .9, 'middle'), (X, Y + sz * 1.6, 'middle'), (X, Y - sz * 1.9, 'middle'),
                  (X, Y + sz * 2.6, 'middle')] + side_ if centred else side_ + [(X + gap, Y - sz * .6, 'start'), (X - gap, Y - sz * .6, 'end'),
                                                                             (X + gap, Y + sz * 1.3, 'start'), (X - gap, Y + sz * 1.3, 'end')])
        for tx, ty, anc in spots:
            x0 = tx if anc == 'start' else tx - bw if anc == 'end' else tx - bw / 2
            b_ = (x0, ty - sz * .8, x0 + bw, ty + sz * .25)
            if ob.free(b_, pad=sz * .15):
                ob.add(b_)
                over.append(lay(layer_, zlink(zid_, f'<text x="{tx:.0f}" y="{ty:.0f}" {tattr(round(sz), w_)} text-anchor="{anc}" fill="{C["label"]}" '
                                        f'paint-order="stroke" stroke="{C["halo"]}" stroke-width="{sz * .16:.1f}" stroke-linejoin="round">{escape(nm)}</text>')))
                done_ = True
                break

    # ---- key along the bottom
    key_items = [('tri', NO_LEVEL, 'Mob camp (colour shows level)'), ('dia', NO_LEVEL, 'Named mob, at its spawn spot (colour shows level)'),
                 ('redname', C['out'], 'Name in red: well above the zone’s level'), ('sq', C['npc'], 'NPC / vendor'),
                 ('sq', C['service'], 'Service (fishing, respawn point...)'), ('exit', C['exit'], 'Zone line'), ('road', C['road'], 'Road or trail (traced from the MnM Atlas map art)'), ('road_est', C['road_est'], 'Road, estimated (gaps, and on to zone lines)'),
                 ('area', C['camp'], 'Where a kind of mob roams'), ('path', C['named'], 'Known patrol path of a named mob or NPC'),
                 ('port', R.PORTAL['wizard'][0], 'Portal or Exodus spot'), ('landmark', C['ink'], 'Landmark (tower, cave, ruin...)'),
                 ('water', C['water'], 'Water (swimmable)'), ('shallow', C['shallow'], 'Shallow water (wade)'), ('foul', C['foul'], 'Foul water (putrid, swamp)'),
                 ('rock', '', 'Cliffs and ground nobody can reach'), ('cont', '', f'Contours every {CI} m, labelled every {INDEX} m')]
    key_base = list(key_items)               # the viewer's key reads these by position
    if city:
        key_items = [k_ for k_ in key_items if k_[0] not in ('road', 'road_est', 'rock', 'cont', 'foul', 'shallow', 'sq')]
        key_items += [('icon', c_ + '|' + g_, l_) for c_, g_, l_ in dict((v_[2], v_) for v_ in CITY_ICON.values()).values()]
        key_items += ([('deck', '', 'Platform or walkway in the trees'), ('canopy', '', 'Forest canopy, far below')] if canopy else
                      [('bld', '', 'Building'), ('wall', '', 'Wall, steps or terrace edge'), ('street', '', 'Street, square or open ground')])
    key_items += [('band', col_, f'Level {lo}–{hi}' if hi < 999 else f'Level {lo}+') for lo, hi, col_ in BANDS]
    KEY_COLS = 3
    colw = (W + 2 * MARGIN - 80) / KEY_COLS
    rows_n = math.ceil(len(key_items) / KEY_COLS)
    key_top = TOP + H + 2 * MARGIN + 10
    MOB_COLS, MOB_ROW = 4, 30
    # pack into columns without splitting a camp from its named mobs
    groups = []
    for e in mob_list:
        if e[0] == 'member' and groups:
            groups[-1].append(e)
        else:
            groups.append([e])
    target = math.ceil(len(mob_list) / MOB_COLS)
    while True:
        cols_ = [[]]
        for g_ in groups:
            if cols_[-1] and len(cols_[-1]) + len(g_) > target:
                cols_.append([])
            cols_[-1].extend(g_)
        if len(cols_) <= MOB_COLS:
            break
        target += 1
    mob_rows = max((len(c_) for c_ in cols_), default=0)
    mob_pos = [(ci, ri, e) for ci, c_ in enumerate(cols_) for ri, e in enumerate(c_)]
    mob_h = (70 + mob_rows * MOB_ROW) if mob_list else 0
    key_h = 80 + rows_n * 40 + 100 + mob_h
    full_w, full_h = W + 2 * MARGIN, key_top + key_h

    def key_sym(kind, colr, x, y):
        if kind == 'icon':
            c_, g_ = colr.split('|')
            return sym_disc(x, y, c_, 8, g_, 10)
        return {'bld': f'<rect x="{x - 14}" y="{y - 8}" width="28" height="16" rx="1" fill="{CITY_C["building"]}" stroke="{CITY_C["ink"]}" stroke-width="1.4"/>',
                'wall': f'<rect x="{x - 14}" y="{y - 2}" width="28" height="4" fill="{CITY_C["ink"]}" fill-opacity=".55"/>',
                'street': f'<rect x="{x - 14}" y="{y - 8}" width="28" height="16" fill="{CITY_C["paper"]}" stroke="{CITY_C["ink"]}"/>',
                'deck': f'<rect x="{x - 14}" y="{y - 8}" width="28" height="16" fill="{CITY_C["deck"]}" stroke="{CITY_C["deck_line"]}" stroke-width="1.6"/>',
                'canopy': f'<rect x="{x - 14}" y="{y - 8}" width="28" height="16" fill="{CITY_C["canopy"]}"/>',
                'redname': f'<text x="{x}" y="{y + 5}" {tattr(14, "Bold")} text-anchor="middle" fill="{colr}">Name</text>',
                'band': f'<rect x="{x - 14}" y="{y - 8}" width="28" height="16" rx="3" fill="{colr}"/>',
                'tri': sym_triangle(x, y, colr, 9), 'landmark': sym_landmark(x, y, 6), 'dia': sym_diamond(x, y, colr, 8), 'dot': sym_diamond(x, y, colr, 5),
                'sq': sym_square(x, y, colr, 7), 'exit': sym_disc(x, y, colr, 10, '→', 12),
                'port': sym_disc(x, y, colr, 9, 'W', 10, ring=True),
                'water': f'<rect x="{x - 14}" y="{y - 8}" width="28" height="16" fill="{C["water"]}" stroke="{C["water_line"]}"/>',
                'foul': f'<rect x="{x - 14}" y="{y - 8}" width="28" height="16" fill="{C["foul"]}" stroke="{C["water_line"]}"/>',
                'shallow': f'<rect x="{x - 14}" y="{y - 8}" width="28" height="16" fill="{C["shallow"]}"/>',
                'rock': f'<rect x="{x - 14}" y="{y - 8}" width="10" height="16" fill="#d6b48a" fill-opacity=".85"/><rect x="{x - 4}" y="{y - 8}" width="9" height="16" fill="#b08660" fill-opacity=".85"/>'
                        f'<rect x="{x + 5}" y="{y - 8}" width="9" height="16" fill="#86603e"/><rect x="{x - 14}" y="{y - 8}" width="28" height="16" fill="none" stroke="{C["cliff"]}" stroke-width="1"/>',
                'road': f'<path d="M{x - 14},{y}H{x + 14}" stroke="#fff" stroke-width="7"/><path d="M{x - 14},{y}H{x + 14}" stroke="{colr}" stroke-width="3.4"/>',
                'road_est': f'<path d="M{x - 14},{y}H{x + 14}" stroke="#fff" stroke-width="7"/><path d="M{x - 14},{y}H{x + 14}" stroke="{colr}" stroke-width="3.4" stroke-dasharray="7 4"/>',
                'area': f'<rect x="{x - 14}" y="{y - 8}" width="28" height="16" rx="5" fill="{colr}" fill-opacity=".13" stroke="{colr}" stroke-width="1.8" stroke-dasharray="5 3"/>',
                'path': f'<path d="M{x - 14},{y}H{x + 14}" stroke="{colr}" stroke-width="3" stroke-dasharray="1 6" stroke-linecap="round"/>',
                'cont': f'<path d="M{x - 14},{y + 4}Q{x},{y - 10} {x + 14},{y + 4}" fill="none" stroke="{C["index"]}" stroke-width=".9" stroke-opacity=".55"/>'
                        f'<path d="M{x - 14},{y + 9}Q{x},{y - 4} {x + 14},{y + 9}" fill="none" stroke="{C["contour"]}" stroke-width=".5" stroke-opacity=".3"/>'}[kind]

    # ---- assemble
    o = []
    a = o.append
    map_view = [MARGIN, TOP + MARGIN, W, H]                    # the map alone (grid numbers sit inside its edge)
    a(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {full_w} {full_h}" width="{full_w}" height="{full_h}" font-family="{FAMILY}" '
      f'data-map-view="{" ".join(f"{v_:g}" for v_ in map_view)}">')
    a(f'<style>{fonts_css()} .halo{{paint-order:stroke;stroke:{C["halo"]};stroke-width:3.2px;stroke-linejoin:round}} .soft{{paint-order:stroke;stroke:#fff;stroke-opacity:.35;stroke-width:1.6px;stroke-linejoin:round}} .T-over{{display:none}}</style>')
    # everything the key says, as data: a viewer shows it in its own panel instead of below the map
    info = []
    if zm.get('mob_min') is not None:
        info.append(['Mob levels', f"{zm['mob_min']}–{zm['mob_max']}"])
    if zm.get('recommended'):
        info.append(['Recommended', f"{zm['recommended']}" + (' (est.)' if (zm.get('rec_source') or '').startswith('est') else '')])
    pk_ = sorted({p['kind'] for p in zm.get('portals', [])}, key=list(R.PORTAL).index)
    if pk_:
        info.append(['Portals', ', '.join(R.PORTAL[k][2] for k in pk_)])
    groups_ = {'Mobs': ['tri', 'dia', 'dia_out', 'area', 'path'], 'People and travel': ['sq', 'sq_svc', 'exit', 'port', 'landmark', 'road', 'road_est'],
               'Terrain': ['water', 'shallow', 'foul', 'rock', 'cont']}
    kinds_ = ['tri', 'dia', 'dia_out', 'sq', 'sq_svc', 'exit', 'road', 'road_est', 'area', 'path', 'port', 'landmark', 'water', 'shallow', 'foul', 'rock', 'cont']
    by_kind = {k_: it_ for k_, it_ in zip(kinds_, key_base)}
    if city:
        groups_ = {'People and services': [], 'Mobs': ['tri', 'dia', 'dia_out', 'area', 'path'],
                   'Travel': ['exit', 'port', 'landmark'], 'The city': ['bld', 'wall', 'street', 'water']}
        for cat_, (colr_, gl_, lab_) in CITY_ICON.items():
            if any(it_.get('category') == cat_ for it_ in z.markers) and ('ic:' + lab_) not in by_kind:
                by_kind['ic:' + lab_] = ('icon', colr_ + '|' + gl_, lab_)
                groups_['People and services'].append('ic:' + lab_)
        by_kind.update({'bld': ('bld', '', 'Building'), 'wall': ('wall', '', 'Wall, steps or terrace edge'),
                        'street': ('street', '', 'Street, square or open ground'),
                        'deck': ('deck', '', 'Platform or walkway in the trees'), 'canopy': ('canopy', '', 'Forest canopy, far below')})
        if canopy:
            groups_['The city'] = ['deck', 'canopy']
    att_ = m.get('attribution') or {}
    credit_ = R.footer_credit().replace('traced from', 'from')
    if att_.get('text'):
        credit_ += f" {att_['text'].rstrip('.')}."
    if ex.get('credit'):
        credit_ += f" {ex['credit'].rstrip('.')}."
    legend = {'id': m['id'], 'title': m['title'], 'info': info,
              'key': [{'group': g_, 'items': [{'svg': key_sym(by_kind[k][0], by_kind[k][1], 0, 0), 'label': by_kind[k][2]}
                                             for k in ks if k in by_kind]} for g_, ks in groups_.items()],
              'mobs': leg_mobs, 'loose': leg_loose, 'bands': leg_bands, 'pois': pois, 'far_label': round(OV, 1), 'offset': [MARGIN, TOP + MARGIN], 'px_per_m': PX_PER_M,
              'notes': ('Platforms and walkways from the MnM Atlas walk data, over the forest canopy. Names show where there is '
                        'room; hover or search for the rest. ' if canopy else
                        'Street plan from the MnM Atlas walk data: walls show where the ground steps up sharply, buildings are the '
                        'rooms they close in. Shop names show where there is room; hover or search for the rest. ' if city else
                        f'Contours every {CI} m, labelled every {INDEX} m. Elevations in metres (world y); sea level about +5 m. ')
                       + f'Grid every {GRID_M} m in world x (north) and z.',
              'credit': credit_ + f' Unofficial fan map, in the spirit of the classic EQ Atlas · data of {R.DRAWN or datetime.date.today().isoformat()}'}
    import json as _json
    a(f'<metadata id="topo-legend">{escape(_json.dumps(legend, ensure_ascii=False), quote=False)}</metadata>')
    a('<defs><pattern id="xh" width="9" height="9" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
      f'<path d="M0,0V9M0,0H9" stroke="{C["hatch"]}" stroke-width=".9" fill="none"/></pattern>'
      '<filter id="soft" x="-5%" y="-5%" width="110%" height="110%"><feGaussianBlur stdDeviation="4"/></filter>'
      f'<clipPath id="mapclip"><rect width="{W}" height="{H}"/></clipPath></defs>')
    a(f'<rect class="sheet-margin" width="{full_w}" height="{full_h}" fill="{C["paper"]}"/>')

    # title block
    a('<g id="sheet-title">')
    title = m['title'].upper()
    a(f'<text x="{full_w - MARGIN}" y="66" {tattr(46, "Bold")} text-anchor="end" fill="{C["ink"]}" letter-spacing="1">{escape(title)}</text>')
    sub = f'Monsters & Memories · {"City street plan" if city else "Topographic zone sheet"} · {GRID_M} m grid'
    a(f'<text x="{full_w - MARGIN}" y="92" {tattr(14, "SemiBold")} text-anchor="end" fill="{C["sub"]}" letter-spacing="1">{escape(sub.upper())}</text>')
    bits = []
    if zm.get('mob_min') is not None:
        bits.append(f"Mob levels {zm['mob_min']}–{zm['mob_max']}")
    if zm.get('recommended'):
        bits.append(f"Recommended {zm['recommended']}" + (' (est.)' if (zm.get('rec_source') or '').startswith('est') else ''))
    pk = sorted({p['kind'] for p in zm.get('portals', [])}, key=list(R.PORTAL).index)
    if pk:
        bits.append('Portals: ' + ', '.join(R.PORTAL[k][2] for k in pk))
    if bits:
        a(f'<text x="{full_w - MARGIN}" y="116" {tattr(15, "SemiBold")} text-anchor="end" fill="{C["out"]}">{escape("   ·   ".join(bits))}</text>')
    a(f'<text x="{MARGIN}" y="40" {tattr(12, "SemiBold")} fill="{C["sub"]}" letter-spacing="1">MNM TITAN · UNOFFICIAL FAN MAP</text>')
    a(f'<text x="{MARGIN}" y="58" {tattr(12, "Regular")} fill="{C["sub"]}">True top-down view · {"streets, buildings and walls" if city else "heights"} from the MnM Atlas walk data</text>')
    a('</g>')

    a(f'<g transform="translate({MARGIN},{TOP + MARGIN})">')
    a(f'<g clip-path="url(#mapclip)">')
    if city:
        decks = []
        walk_d = land_d
        if canopy:
            decks_a, bridges_a, k_a = tree_decks(site, m)
            for X_, Y_, R_, rings_ in decks_a:                # atlas pixels -> sheet
                cxs, cys = S(*to_plan(X_, Y_))
                ex_, _ = S(*to_plan(X_ + R_, Y_))
                sc_ = abs(ex_ - cxs) / R_ if R_ else s
                decks.append((cxs, cys, R_ * sc_, [(*S(*to_plan(a_, b_)), c_ * sc_) for a_, b_, c_ in rings_]))
            dm = np.zeros((H, W), bool)
            for X_, Y_, R_, _ in decks:
                rr_, cc_ = skdraw.disk((Y_, X_), R_ - 3, shape=dm.shape)
                dm[rr_, cc_] = True
            if bridges_a is not None and not any(meta['project']['x'][1:2] + meta['project']['y'][1:2]):
                # the art's bridges, sampled onto the sheet (a tree city's plan is the atlas map itself, unslanted)
                yy_, xx_ = np.mgrid[:H, :W]
                ax_ = ((xx_ + .5) / s + u0) / k_a
                ay_ = ((yy_ + .5) / s + v0) / k_a
                br_ = ndi.map_coordinates(bridges_a.astype(np.float32), [ay_, ax_], order=1, mode='constant') > .5
                del yy_, xx_, ax_, ay_
                walk_d = mask_path(br_, 1.0, 0.6, 8)
            else:
                walk_d = mask_path(land & ~dm, 1.2, 0.7, 10)
        a(city_ground(W, H, canopy, walk_d, rock_d, shallow_d, bld_d, wall_d, bld_parts, decks))
    else:
        a(f'<rect width="{W}" height="{H}" fill="{C["water"]}"/>')
    if city:
        pass
    elif foul_d:
        a(f'<path d="{foul_d}" fill="{C["foul"]}" fill-rule="evenodd"/>')
    if shallow_d and not city:             # soft-edged, so there is no hard line out in the water
        a(f'<path d="{shallow_d}" fill="{C["shallow"]}" fill-rule="evenodd" filter="url(#soft)"/>')
    if land_d and not city:
        a(f'<path d="{land_d}" fill="{C["land"]}" fill-rule="evenodd"/>')
    if not city:
        a(f'<image href="{tint_href}" width="{W}" height="{H}" preserveAspectRatio="none"/>')
    if minor or major:
        a(lay('contours', f'<path d="{"".join(minor)}" fill="none" stroke="{C["contour"]}" stroke-width=".5" stroke-opacity=".3" stroke-linejoin="round"/>'
                          f'<path d="{"".join(major)}" fill="none" stroke="{C["index"]}" stroke-width=".9" stroke-opacity=".55" stroke-linejoin="round"/>'))
    if rock_d and not city:
        a(f'<path d="{rock_d}" fill="none" stroke="{C["cliff"]}" stroke-width="1.4" stroke-opacity=".55" stroke-linejoin="round"/>')
    if land_d and not city:                # the coastline, and lake shores
        a(f'<path d="{land_d}" fill="none" stroke="{C["water_line"]}" stroke-width="1.2" stroke-linejoin="round"/>')
    a(lay('grid', f'<path d="{"".join(grid_lines)}" stroke="{C["grid"]}" stroke-width=".7" fill="none" opacity=".28"/>'))
    a(lay('contours', ''.join(clab)))
    if road_d or est_d:                    # roads stand out on any ground: a white edge, a strong colour
        a(lay('roads', (f'<path d="{est_d}" fill="none" stroke="#fff" stroke-width="7.5" stroke-opacity=".9" stroke-linecap="round" stroke-linejoin="round"/>'
                        f'<path d="{est_d}" fill="none" stroke="{C["road_est"]}" stroke-width="3.4" stroke-dasharray="12 7" stroke-linecap="round" stroke-linejoin="round"/>' if est_d else '')
                       + (f'<path d="{road_d}" fill="none" stroke="#fff" stroke-width="7.5" stroke-opacity=".9" stroke-linecap="round" stroke-linejoin="round"/>'
                          f'<path d="{road_d}" fill="none" stroke="{C["road"]}" stroke-width="3.4" stroke-linecap="round" stroke-linejoin="round"/>' if road_d else '')))
    a(''.join(lay(k, el) for k, el, _, _ in shapes if k == 'areas'))
    a(''.join(lay(k, el) for k, el, _, _ in shapes if k == 'paths'))
    a('<g class="T-lab">' + ''.join(lead) + '</g>')
    a(''.join(sym))
    a('<g class="T-lab">' + ''.join(txt) + '</g>')
    a('</g>')
    a(f'<rect width="{W}" height="{H}" fill="none" stroke="{C["ink"]}" stroke-width="2"/>')
    a(lay('grid', ''.join(grid_txt)))
    a('<g class="T-over">' + ''.join(over) + '</g>')
    a(f'<text class="sheet-margin" transform="translate({-46},{H / 2:.0f}) rotate(-90)" {tattr(16, "Regular")} text-anchor="middle" fill="{C["gridtxt"]}">world x (m) · north ↑</text>')
    a(f'<text class="sheet-margin" x="{W / 2:.0f}" y="-30" {tattr(16, "Regular")} text-anchor="middle" fill="{C["gridtxt"]}">world z (m)</text>')
    a('</g>')

    # bottom: north arrow, scale bar, notes, key, credits
    ky = key_top
    a('<g id="sheet-key">')
    a(f'<g transform="translate({MARGIN + 30},{ky + 40})"><path d="M0,-30L9,6L0,0L-9,6Z" fill="{C["ink"]}"/>'
      f'<text y="24" {tattr(13, "Bold")} text-anchor="middle" fill="{C["ink"]}">N</text></g>')
    sb_m = 500
    sb_w = sb_m * PX_PER_M
    sx = full_w / 2 - sb_w / 2
    a(f'<text x="{full_w / 2:.0f}" y="{ky + 14}" {tattr(18, "Bold")} text-anchor="middle" fill="{C["ink"]}">SCALE</text>')
    for k in range(5):
        a(f'<rect x="{sx + k * sb_w / 5:.1f}" y="{ky + 22}" width="{sb_w / 5:.1f}" height="7" fill="{C["ink"] if k % 2 == 0 else "#fff"}" stroke="{C["ink"]}"/>')
        a(f'<text x="{sx + k * sb_w / 5:.1f}" y="{ky + 48}" {tattr(15, "Regular")} text-anchor="middle" fill="{C["ink"]}">{k * sb_m // 5}</text>')
    a(f'<text x="{sx + sb_w:.1f}" y="{ky + 48}" {tattr(15, "Regular")} text-anchor="middle" fill="{C["ink"]}">{sb_m} m</text>')
    a(f'<text x="{full_w / 2:.0f}" y="{ky + 74}" {tattr(17, "Regular")} text-anchor="middle" fill="{C["sub"]}">'
      + ('Walls show where the ground steps up sharply; buildings are the rooms they close in · shop names where there is room</text>' if city else
         f'Contour interval {CI} m · index contours every {INDEX} m · elevations in metres (world y) · sea level about +5 m</text>'))
    a(f'<text x="{MARGIN}" y="{ky + 110}" {tattr(22, "Bold")} fill="{C["ink"]}">MAP KEY</text>')
    for k, (kind, colr, label) in enumerate(key_items):
        cx_ = MARGIN + 20 + (k % KEY_COLS) * colw
        cy_ = ky + 128 + (k // KEY_COLS) * 40
        a(f'<g transform="translate({cx_:.0f},{cy_:.0f}) scale(1.3)">{key_sym(kind, colr, 0, 0)}</g>')
        a(f'<text x="{cx_ + 30:.0f}" y="{cy_ + 5:.0f}" {tattr(20, "Regular")} fill="{C["ink"]}">{escape(label)}</text>')
    if mob_list:                           # levels live here, not on the map
        my0 = ky + 128 + rows_n * 40 + 30
        a(f'<text x="{MARGIN}" y="{my0}" {tattr(22, "Bold")} fill="{C["ink"]}">MOBS AND LEVELS</text>')
        mcw = (W + 2 * MARGIN - 80) / MOB_COLS
        for ci, ri, (kind, nm, lv, bad, lc) in mob_pos:
            mx = MARGIN + 20 + ci * mcw
            my = my0 + 40 + ri * MOB_ROW
            col = C['out'] if bad else C['ink']
            if kind == 'camp':
                a(sym_triangle(mx, my - 6, lc, 8))
                a(f'<text x="{mx + 16:.0f}" y="{my:.0f}" {tattr(18, "Bold")} fill="{col}">{escape(nm)}'
                  + (f'<tspan font-weight="400" fill="{C["sub"]}">  {escape(lv)}</tspan>' if lv else '') + '</text>')
            else:
                ind = 30 if kind == 'member' else 0
                a(sym_diamond(mx + ind, my - 6, lc, 6 if kind == 'named' else 4))
                a(f'<text x="{mx + ind + 14:.0f}" y="{my:.0f}" {tattr(17, "SemiBold" if kind == "named" else "Regular")} fill="{col}">'
                  f'{escape(nm)}' + (f'<tspan fill="{C["sub"]}" font-weight="400">  {escape(lv)}</tspan>' if lv else '') + '</text>')
    att = m.get('attribution') or {}
    credit = R.footer_credit().replace('traced from', 'from')
    if att.get('text'):
        credit += f" {att['text'].rstrip('.')}."
    if ex.get('credit'):
        credit += f" {ex['credit'].rstrip('.')}."
    stamp = R.DRAWN or datetime.date.today().isoformat()
    a(f'<text x="{MARGIN}" y="{full_h - 26}" {tattr(16, "Regular")} fill="{C["sub"]}">{escape(credit)} '
      f'Unofficial fan map, in the spirit of the classic EQ Atlas · data of {stamp}</text>')
    a('</g>')
    a('</svg>')

    out_dir.mkdir(parents=True, exist_ok=True)
    fn = out_dir / f"{m['id']}.topo.svg"
    svg = '\n'.join(o)
    import xml.etree.ElementTree as ET
    ET.fromstring(svg)
    write_atomic(fn, svg, if_changed=True)
    return fn, W, H, len(minor) + len(major)


def main():
    args = [a_ for a_ in sys.argv[1:] if not a_.startswith('--')]
    site, out = Path(args[0]), Path(args[1])
    import json
    zt = {z_['id']: z_.get('type') for z_ in json.loads((out / 'zones.json').read_text(encoding='utf-8'))['zones']} \
        if (out / 'zones.json').exists() else {}
    if '--site' in sys.argv:                     # the build: every zone this style can draw, into out/topo for site.py
        R.setup(out)
        want = set(args[2:])
        (out / 'topo').mkdir(parents=True, exist_ok=True)
        for m in R.rjson(site / 'data' / 'maps.json')['maps']:
            if want and m['id'] not in want:
                continue
            try:                                 # a city is drawn as a street plan (buildings, walls, shops)
                r = render_topo(site, m, out / 'topo', city=zt.get(m['id']) == 'city')
            except Exception as e:               # one zone's trouble must not stop the build; it keeps the classic map
                print(f"{m['id']}: topographic sheet failed ({e.__class__.__name__}: {e})")
                continue
            if r:
                print(f"{m['id']}: topographic sheet {r[1]}x{r[2]} px")
            else:                                # nothing this style can draw (several floors): the classic map only
                (out / 'topo' / f"{m['id']}.topo.svg").unlink(missing_ok=True)
        return
    want = set(args[2:]) or {'vale-of-zintar'}
    R.setup(out)
    import json, shutil
    pv = out / 'trial' / 'preview'               # a ready-to-serve viewer: the page, every sheet, and the zone list
    pv.mkdir(parents=True, exist_ok=True)
    zl = pv / 'zones.json'
    zones = {z['id']: z for z in (json.loads(zl.read_text(encoding='utf-8')) if zl.exists() else [])}
    for m in R.rjson(site / 'data' / 'maps.json')['maps']:
        if m['id'] in want:
            r = render_topo(site, m, out / 'trial', city=zt.get(m['id']) == 'city')
            print(f"{m['id']}: " + (f'{r[0].name} map {r[1]}x{r[2]} px, {r[3]} contour lines' if r else 'skipped (trial covers single-level outdoor zones)'))
            if r:
                shutil.copyfile(r[0], pv / f"{m['id']}.svg")
                zones[m['id']] = {'id': m['id'], 'title': m['title']}
    zl.write_text(json.dumps(sorted(zones.values(), key=lambda z: z['title']), indent=1), encoding='utf-8')
    page = (Path(__file__).resolve().parent / 'topo-preview' / 'index.html').read_text(encoding='utf-8')
    (pv / 'index.html').write_text(page, encoding='utf-8')
    # and one file with every sheet inside, which opens straight from disk (no web server needed)
    zs = sorted(zones.values(), key=lambda z: z['title'])
    embed = {'zones': zs, 'svg': {z['id']: (pv / f"{z['id']}.svg").read_text(encoding='utf-8') for z in zs if (pv / f"{z['id']}.svg").exists()}}
    js = json.dumps(embed, ensure_ascii=False).replace('</', '<\\/')
    (out / 'trial' / 'topo-maps.html').write_text(page.replace('<script>{', f'<script>window.TOPO_EMBED={js};</script>\n<script>{{', 1), encoding='utf-8')


if __name__ == '__main__':
    main()
