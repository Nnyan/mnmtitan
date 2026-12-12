"""Render Monsters & Memories zones as hand-drawn, colour-blocked navigation maps (SVG).

Terrain comes from each zone's walk grid (ground.bin), markers/labels from the MnM Atlas data files.
Usage: python render.py <mnmatlas dir> <out dir> [zone ...]
"""
import base64, json, math, os, re, sys, datetime
from pathlib import Path
from html import escape

import numpy as np
from scipy import ndimage as ndi
from skimage import measure, morphology
from shapely.geometry import LineString
from PIL import ImageFont

import ground
import xml.etree.ElementTree as ET
import rough
import sources
from fsutil import write_atomic
from zones_meta import portal_kind

ZMETA = {}
PORTAL = {'wizard': ('#2d3a9e', 'W', 'Wizard portal'), 'druid': ('#2f7d32', 'D', 'Druid ring'),
          'exodus': ('#b8860b', 'E', 'Exodus spot')}

HERE = Path(__file__).resolve().parent
FONTS = HERE.parent / 'fonts'
TARGET = 2000          # long side of the map area, px
LEGEND_W = 560
HEADER_H = 96
MARGIN = 46            # space around the map for grid labels
FOOT_H = 34
BADGE_R = 12

# Bright, clear colour blocks in the spirit of the EQ Atlas: pale washes, one crisp ink outline, no busy fill hatching.
PAL = dict(
    paper='#f8f3e4', ink='#3a3128', grid='#b9ae94', gridtxt='#857858',
    land=['#dcedc4', '#c7e2a6', '#ead9a6'],    # low, mid, high ground
    water='#acd7ec', water_line='#4f88a6',
    floor='#f7ecd2', rock='#9b9283', town='#f1e4c6',
    label='#55432e', exit_fill='#fffcf3', exit_ink='#7a2a1a',
)
# Optional grid in game coordinates, for if the game ever shows players their position. Off unless
# atlas.config.json has e.g. "grid": {"game_coords": true, "step": 500}. Positions come from the MnM Atlas
# projection without its fine warp, so treat them as approximate.
GRID = {}
DRAWN = ''          # date printed on the sheets (the map data's date, so unchanged zones stay byte-identical)

GROUPS = {   # group: (badge fill, legend heading, categories)
    'camp':    ('#c0392b', 'Mob camps', {'Mob camp'}),
    'named':   ('#7d3c98', 'Named mobs', {'Named mob'}),
    'danger':  ('#d35400', 'Hazards', {'Ambush', 'Trap'}),
    'npc':     ('#2e5f9e', 'NPCs &amp; quests', {'Vendor', 'Quest NPC', 'Notable NPC', 'Class trainer', 'Quest', 'Guild'}),
    'service': ('#2e7d4f', 'Services', {'Bank', 'Inn', 'Forge', 'Tradeskill', 'Stable', 'Fishing spot', 'Respawn point'}),
    'misc':    ('#6b6b6b', 'Secrets &amp; other', {'Secret'}),
}
CAT2GROUP = {c: g for g, (_, _, cs) in GROUPS.items() for c in cs}
TRAVEL = {'Stairs': '↕', 'Ladder': '↕', 'Lift': '↕', 'Teleporter': '★', 'Passage': '→',
          'Level connection': '↕', 'Exit': '→', 'Dungeon': '→'}
OUTDOOR_LEVELS = {'ground', 'outside', 'canyon', 'surface'}
TOWN_LEVELS = {'city', 'platforms'}

_font_cache = {}


def font(size, bold=False):
    k = (size, bold)
    if k not in _font_cache:
        _font_cache[k] = ImageFont.truetype(str(FONTS / ('Inter-Bold.sub.otf' if bold else 'Inter-Regular.sub.otf')), size,
                                            layout_engine=ImageFont.Layout.BASIC)  # raqm fails on some Linux builds
    return _font_cache[k]


def tw(text, size, bold=False):
    return font(size, bold).getlength(text)


def fit(text, size, width, bold=False):
    if tw(text, size, bold) <= width:
        return text
    while text and tw(text + '…', size, bold) > width:
        text = text[:-1]
    return text.rstrip() + '…'


def exit_name(n):
    return n if re.match(r'(to|from|into|up|down|exit)(?![a-z])', n, re.I) else 'to ' + n


def exit_zone(it, dest, self_id):
    """The zone a zone line or teleporter leads to (its id), from the marker's target or the zone named in its text."""
    if it.get('toMap') in ZMETA and it['toMap'] != self_id:
        return it['toMap']
    norm = lambda t: ' ' + re.sub(r'[^a-z0-9]+', ' ', re.sub(r"['’]", '', t.lower())).strip() + ' '
    d, best = norm(dest), ''
    for zid, zm in ZMETA.items():
        title = norm(re.sub(r'^the\s+', '', zm.get('title') or '', flags=re.I))
        if zid != self_id and zm.get('mapped', True) and title.strip() and title in d and len(title) > len(norm(ZMETA.get(best, {}).get('title') or '')):
            best = zid
    return best or None


def exit_label(src):
    """(text, is_teleporter) for an exit marker/label. Teleporter NPCs and pads say where they send you."""
    nm = src['name'].strip()
    dest = ZMETA.get(src.get('toMap') or '', {}).get('title') or ''
    tele = 'teleport' in (src.get('travel') or src.get('category') or '').lower() or nm.lower().startswith(('portal master', 'teleporter'))
    if tele:
        return (f'{nm} → {dest}' if dest and dest.lower() not in nm.lower() else nm), True
    return exit_name(nm), False


def rjson(p):
    return json.loads(Path(p).read_text(encoding='utf-8-sig'))   # extras/*.json may be saved with a BOM


def short_level(title_or_id):
    m = re.match(r'(floor|level)-(\d+)$', title_or_id or '')
    return f'{m.group(1).title()} {m.group(2)}' if m else (title_or_id or '').replace('-', ' ').title()


# ---------------------------------------------------------------- geometry

def contours_path(mask, smooth=1.4, tol=0.8, min_len=12, seed=4, amp=2.2):
    f = ndi.gaussian_filter(np.pad(mask, 2).astype(np.float32), smooth)
    parts = []
    for c in measure.find_contours(f, 0.5):
        if len(c) < min_len:
            continue
        ls = LineString(c[:, ::-1] - 2).simplify(tol)
        pts = list(ls.coords)
        if len(pts) < 4:
            continue
        parts.append(rough.path(rough.jitter(pts, seed, amp, 55, 9) if amp else pts))
    return ''.join(parts)


def game_grid(pr, hmed, x0, y0, s, W, H, step):
    """Lines and edge labels for a grid in game units: [(svg path, label, (lx, ly, anchor))]."""
    ax, bx, cx, dx = pr['x']; ay, by, cy, dy = pr['y']
    det = ax * cy - cx * ay
    if abs(det) < 1e-9:
        return []

    def world(u, v):                      # map pixel -> game (X, Z), at the zone's typical height
        u2, v2 = u - bx * hmed - dx, v - by * hmed - dy
        return (cy * u2 - cx * v2) / det, (ax * v2 - ay * u2) / det

    def mappx(X, Z):                      # game -> sheet pixel
        return (ax * X + cx * Z + bx * hmed + dx - x0) * s, (ay * X + cy * Z + by * hmed + dy - y0) * s
    corners = [world(x0 + u / s, y0 + v / s) for u, v in ((0, 0), (W, 0), (0, H), (W, H))]
    Xs, Zs = [c[0] for c in corners], [c[1] for c in corners]
    out = []
    for axis, lo, hi, olo, ohi in (('X', min(Xs), max(Xs), min(Zs), max(Zs)), ('Z', min(Zs), max(Zs), min(Xs), max(Xs))):
        k = math.ceil(lo / step)
        while k * step <= hi and len(out) < 80:
            val = k * step
            a_ = mappx(val, olo) if axis == 'X' else mappx(olo, val)
            b_ = mappx(val, ohi) if axis == 'X' else mappx(ohi, val)
            du, dv = b_[0] - a_[0], b_[1] - a_[1]
            if abs(dv) >= abs(du) and abs(dv) > 1e-6:         # runs top to bottom: label it along the top
                tpar = (0 - a_[1]) / dv; lab = (a_[0] + du * tpar + 4, 16, 'start')
            elif abs(du) > 1e-6:                               # runs across: label it on the left
                tpar = (0 - a_[0]) / du; lab = (6, a_[1] + dv * tpar - 4, 'start')
            else:
                k += 1; continue
            if 0 <= lab[0] <= W - 40 and 12 <= lab[1] <= H - 4:
                out.append((f'M{a_[0]:.1f},{a_[1]:.1f}L{b_[0]:.1f},{b_[1]:.1f}', f'{axis} {val:g}', lab))
            k += 1
    return out


def clean(mask, min_obj, min_hole):
    mask = morphology.remove_small_objects(mask, max_size=max(1, min_obj - 1))
    return morphology.remove_small_holes(mask, max_size=max(1, min_hole - 1))


# ---------------------------------------------------------------- data selection

def level_list(m):
    lv = m.get('levels') or []
    return [l for l in lv] if lv else [{'id': None, 'title': m['title']}]


def items_for_level(items, lvl_id, default_id, own_file):
    if own_file or lvl_id is None:
        return items
    return [i for i in items if i.get('level', default_id) == lvl_id]


def load_labels(site, path):
    if not path or not (site / path).exists():
        return []
    d = rjson(site / path)
    return d['labels'] if isinstance(d, dict) else d


# ---------------------------------------------------------------- rendering

def letters(n):
    s = ''
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


TELE_COL = '#1f7a7a'


def tele_label(mk):
    nm = mk['name'].strip()
    low = nm.lower()
    for pre in ('teleporter pad', 'teleporter', 'teleport'):
        if low.startswith(pre):
            rest = nm[len(pre):].strip(' -—:')
            if rest:
                return rest if rest.lower().startswith(('to ', 'from ')) else rest
            note = (mk.get('note') or '').strip().rstrip('.')
            return fit(note, 15, 260, True) if note else 'Teleporter'
    return nm


def short_tag(z, lid):
    if re.match(r'(floor|level)-\d+$', lid or ''):
        return short_level(lid)
    t = z.titles.get(lid, lid) or ''
    return t if len(t) <= 18 else short_level(lid)


class Zone:
    def __init__(self, site, m):
        self.site, self.m = site, m
        self.g = ground.load(site, m['id']) if m.get('routes') or (site / 'data' / m['id'] / 'routes.json').exists() else None
        mk = m.get('markersFile')
        self.markers = rjson(site / mk) if mk and (site / mk).exists() else []
        self.levels = level_list(m)
        self.default = m.get('defaultLevel') or self.levels[0]['id']
        self.titles = {l['id']: l.get('title') or short_level(l['id']) for l in self.levels}
        # your own extras/ first, then every community "markers" source (see sources.json)
        import sources
        for d in [HERE.parent / 'extras', *sources.marker_dirs()]:
            extra = d / f"{m['id']}.json"
            if extra.exists():
                self.markers = self.markers + [x for x in rjson(extra) if not str(x.get('id', '')).startswith('_')]
        # stairs/ladders/lifts that join two floors share one letter on both sheets
        order = {l['id']: k for k, l in enumerate(self.levels)}
        byid = {x['id']: x for x in self.markers if 'id' in x}
        self.letter = {}
        n = 0
        for x in sorted((x for x in self.markers if x.get('category') in TRAVEL and x.get('toMarker')),
                        key=lambda x: (order.get(x.get('level', self.default), 0), x.get('y', 0), x.get('x', 0))):
            if x['id'] in self.letter:
                continue
            lab = letters(n); n += 1
            self.letter[x['id']] = lab
            if x['toMarker'] in byid:
                self.letter[x['toMarker']] = lab


def wet_grid(meta, col, h, swim):
    """Height, swimmable, known and shallow grids for a raster walk grid (rows = world z, columns = world x).
    Walkable ground below the surface of the water next to it is shallow water, not land: the grid only flags water
    as swimmable once it is 2.5 m deep, so beaches, sandbars and lake edges otherwise come out as dry land."""
    nx, nz = meta['nx'], meta['nz']
    Hg = np.full((nz, nx), np.nan, np.float32)
    Hg[col // nx, col % nx] = h
    Sg = np.zeros((nz, nx), bool)
    Sg[col[swim] // nx, col[swim] % nx] = True
    Dg = ~np.isnan(Hg)
    # each body of water has its own surface level (the sea, a lake, the oasis)
    lab, n = ndi.label(Sg)
    if not n:
        return Hg, Sg, Dg, np.zeros_like(Sg)
    lvl = np.full(n + 1, np.nan, np.float32)
    lvl[1:] = ndi.labeled_comprehension(Hg, lab, np.arange(1, n + 1), lambda v: np.percentile(v, 90), np.float32, np.nan)
    _, (ri, ci) = ndi.distance_transform_edt(~Sg, return_indices=True)
    near = lvl[lab[ri, ci]]
    cand = Dg & ~Sg & (Hg < near - 0.1)
    cl, _ = ndi.label(cand)
    touch = np.unique(cl[ndi.binary_dilation(Sg) & cand])
    return Hg, Sg, Dg, np.isin(cl, touch[touch > 0])


def render_level(z: Zone, lvl, out_dir: Path):
    m, site = z.m, z.site
    lid = lvl['id']
    own_labels = 'labelsFile' in lvl
    labels = items_for_level(load_labels(site, lvl.get('labelsFile', m.get('labelsFile'))), lid, z.default, own_labels)
    markers = items_for_level(z.markers, lid, z.default, False)

    # ---- ground cells for this level
    g = z.g
    if g is None:
        return None
    names = g['meta']['levels']
    if lid is None or len(names) == 1:
        sel = np.ones(len(g['px']), bool)
    elif lid in names:
        sel = g['lv'] == names.index(lid)
    else:
        return None
    if sel.sum() < 50:
        return None
    meta = g['meta']
    swim_all = g['swim']
    if meta.get('format') == 'raster' and 'col' in g:      # shallows count as water (see wet_grid)
        shallow = wet_grid(meta, g['col'], g['h'], g['swim'])[3]
        swim_all = swim_all | shallow[g['col'] // meta['nx'], g['col'] % meta['nx']]
    px, py, h, swim = g['px'][sel], g['py'][sel], g['h'][sel], swim_all[sel]
    pr = (meta.get('projects') or [meta['project']])[names.index(lid) if meta.get('projects') and lid in names else 0]
    cellpx = meta['cell'] * max(math.hypot(pr['x'][0], pr['x'][2]), math.hypot(pr['y'][0], pr['y'][2]))

    kind = 'outdoor' if (lid in OUTDOOR_LEVELS or meta.get('format') == 'raster') else \
           'town' if lid in TOWN_LEVELS else 'indoor'

    # bbox: ground (robust) plus markers that sit on this sheet
    x0, x1 = np.percentile(px, [0.05, 99.95]); y0, y1 = np.percentile(py, [0.05, 99.95])
    pts = [(i['x'], i['y']) for i in markers + labels if 'x' in i]
    for (x, y) in pts:
        if x0 - 400 < x < x1 + 400 and y0 - 400 < y < y1 + 400:
            x0, x1, y0, y1 = min(x0, x), max(x1, x), min(y0, y), max(y1, y)
    pad_a = max(x1 - x0, y1 - y0) * 0.03
    x0 -= pad_a; y0 -= pad_a; x1 += pad_a; y1 += pad_a
    s = TARGET / max(x1 - x0, y1 - y0)
    s = min(s, 14 / max(cellpx, 0.1))      # don't blow tiny sheets up absurdly
    W, H = int((x1 - x0) * s) + 1, int((y1 - y0) * s) + 1

    def T(x, y):
        return (x - x0) * s, (y - y0) * s

    ix = np.clip(((px - x0) * s).astype(int), 0, W - 1)
    iy = np.clip(((py - y0) * s).astype(int), 0, H - 1)
    r = max(1, int(math.ceil(cellpx * s * 0.6)))
    disk = morphology.disk(r)

    land = np.zeros((H, W), bool); land[iy, ix] = True
    land = ndi.binary_dilation(land, disk)
    land = ndi.binary_closing(land, morphology.disk(2))
    area_unit = max(25, (cellpx * s) ** 2 * 6)
    land = clean(land, int(area_unit), int(area_unit * 0.8))

    wat = np.zeros((H, W), bool); wat[iy[swim], ix[swim]] = True
    wat = ndi.binary_dilation(wat, disk) & land
    wat = clean(wat, int(area_unit * 2), int(area_unit))

    layers = []   # (path, fill, hatch?)
    band_paths = []
    if kind == 'outdoor':
        hg = np.full((H, W), np.nan, np.float32)
        order = np.argsort(h)
        hg[iy[order], ix[order]] = h[order]          # highest wins
        idx = ndi.distance_transform_edt(np.isnan(hg), return_distances=False, return_indices=True)
        hg = ndi.gaussian_filter(hg[tuple(idx)], 3)
        dry = land & ~wat
        if dry.sum() > 100:
            t1, t2 = np.percentile(hg[dry], [45, 82])
            if t2 - t1 > 8:     # only band genuinely hilly zones
                for t, col in ((t1, PAL['land'][1]), (t2, PAL['land'][2])):
                    b = clean(dry & (hg >= t), int(area_unit * 6), int(area_unit * 4))
                    band_paths.append((contours_path(b, 2.5, 1.2), col))
        base = PAL['land'][0]
    elif kind == 'town':
        base = PAL['town']
    else:
        base = PAL['floor']

    land_d = contours_path(land)
    wat_d = contours_path(wat, 1.6)
    rock_d = ''
    cliff_d = ''
    if kind == 'outdoor':
        filled = ndi.binary_fill_holes(land)
        cliff = clean(filled & ~land, int(area_unit * 3), 1)
        cliff_d = contours_path(cliff, 1.4)
    if kind != 'outdoor':
        rock = ndi.binary_dilation(land, morphology.disk(10)) & ~land
        rock_d = contours_path(rock | land, 2) + land_d

    # ---- grid
    target = max(160, max(W, H) / 8)
    ncol, nrow = max(1, round(W / target)), max(1, round(H / target))
    gx, gy = W / ncol, H / nrow
    gstep = (gx + gy) / 2

    def gridref(x, y):
        c, rr = int(min(ncol - 1, max(0, x // gx))), int(min(nrow - 1, max(0, y // gy)))
        return f'{chr(65 + c)}{rr + 1}'

    # ---- markers -> clusters
    numbered, travel, exits, portals = [], [], [], []
    for mk in markers:
        if 'x' not in mk:
            continue
        cat = mk.get('category')
        X, Y = T(mk['x'], mk['y'])
        if not (-20 <= X <= W + 20 and -20 <= Y <= H + 20):
            continue
        X, Y = min(max(X, 0), W), min(max(Y, 0), H)
        pk = portal_kind(mk)
        if pk:
            if not any(p['kind'] == pk and math.hypot(p['x'] - X, p['y'] - Y) < 30 for p in portals):
                portals.append(dict(mk=mk, kind=pk, x=X, y=Y))
            continue
        if cat in CAT2GROUP:
            numbered.append(dict(mk=mk, g=CAT2GROUP[cat], x=X, y=Y))
        elif cat in TRAVEL:
            (exits if mk.get('toMap') else travel).append(dict(mk=mk, x=X, y=Y))
    for lb in labels:
        if lb.get('kind') == 'exit' and 'x' in lb:
            X, Y = T(lb['x'], lb['y'])
            if -50 <= X <= W + 50 and -50 <= Y <= H + 50:
                exits.append(dict(lb=lb, x=min(max(X, 0), W), y=min(max(Y, 0), H)))

    CL_R = 26
    clusters = []
    for it in sorted(numbered, key=lambda i: list(GROUPS).index(i['g'])):
        for c in clusters:
            if c['g'] == it['g'] and math.hypot(c['x'] - it['x'], c['y'] - it['y']) < CL_R:
                c['items'].append(it)
                n = len(c['items']); c['x'] += (it['x'] - c['x']) / n; c['y'] += (it['y'] - c['y']) / n
                break
        else:
            clusters.append(dict(g=it['g'], x=it['x'], y=it['y'], items=[it]))
    band = gstep / 2
    clusters.sort(key=lambda c: (int(c['y'] // band), c['x']))
    for n, c in enumerate(clusters, 1):
        c['n'] = n
        c['ref'] = gridref(c['x'], c['y'])

    # place badges avoiding overlap
    placed = [(p['x'], p['y'], 24) for p in portals]

    def free(x, y, rad):
        return all(math.hypot(x - a, y - b) >= rad + rr + 2 for a, b, rr in placed)

    for c in clusters:
        rad = BADGE_R + (3 if c['n'] >= 100 else 0)
        bx, by = c['x'], c['y']
        if not free(bx, by, rad):
            done = False
            for ring in range(1, 7):
                d = ring * rad * 1.9
                for k in range(12):
                    a = k * math.pi / 6 + ring * 0.3
                    tx, ty = c['x'] + d * math.cos(a), c['y'] + d * math.sin(a)
                    if 0 <= tx <= W and 0 <= ty <= H and free(tx, ty, rad):
                        bx, by, done = tx, ty, True
                        break
                if done:
                    break
        c['bx'], c['by'], c['rad'] = bx, by, rad
        placed.append((bx, by, rad))

    # outliers: mobs well above what the zone is meant for
    zm0 = ZMETA.get(m['id'], {})
    cap = zone_cap(zm0, z.markers)
    outliers = []
    for c in clusters:
        c['out'] = False
        if c['g'] in ('camp', 'named') and cap:
            for it in c['items']:
                r = lvrange(it['mk'])
                if r and r[1] > cap:
                    c['out'] = True
                    outliers.append((c['n'], it['mk'], c['ref']))

    # ---- SVG assembly
    out = []
    a = out.append
    fonts_css = ''.join(
        f"@font-face{{font-family:'Inter';font-weight:{wt};font-style:{st};src:url(data:font/woff2;base64,"
        f"{base64.b64encode((FONTS / f).read_bytes()).decode()}) format('woff2');}}"
        for f, wt, st in (('Inter-Regular.sub.woff2', 400, 'normal'), ('Inter-Bold.sub.woff2', 700, 'normal'),
                          ('Inter-Italic.sub.woff2', 400, 'italic')))

    # legend: flows into extra columns rather than growing taller than the map
    map_h = H + MARGIN * 2
    travel_legend = precompute_travel_legend(travel, z, gridref)
    rows = legend_rows(clusters, exits, z, gridref, portals, LEGEND_W - 40, outliers, travel_legend)
    leg, ncols, leg_h = flow_legend(rows, MARGIN * 2 + W, HEADER_H, max(map_h, 1100))
    full_w = MARGIN * 2 + W + ncols * LEGEND_W
    full_h = HEADER_H + max(map_h, leg_h) + FOOT_H

    a(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {full_w} {full_h}" width="{full_w}" height="{full_h}" '
      f'font-family="Inter, \'Segoe UI\', Helvetica, Arial, sans-serif">')
    a(f'<style>{fonts_css} .halo{{paint-order:stroke;stroke:{PAL["paper"]};stroke-width:4px;stroke-linejoin:round}}</style>')
    a('<defs>')
    a('<filter id="paper"><feTurbulence type="fractalNoise" baseFrequency="0.8" numOctaves="3" seed="2"/>'
      '<feColorMatrix values="0 0 0 0 0.35  0 0 0 0 0.28  0 0 0 0 0.15  0 0 0 -0.9 0.62"/><feComposite in2="SourceGraphic" operator="in"/></filter>')
    for name, col, ang, sp, sw, op in (('hl', '#6f8f4a', 38, 7, 1.1, .35), ('hw', PAL['water_line'], 0, 9, 1, .45),
                                       ('hr', '#5d5446', 45, 6, 1.4, .55), ('hh', '#9a7f4c', -40, 6, 1, .35)):
        a(f'<pattern id="{name}" width="{sp}" height="{sp}" patternUnits="userSpaceOnUse" patternTransform="rotate({ang})">'
          f'<line x1="0" y1="{sp/2}" x2="{sp}" y2="{sp/2}" stroke="{col}" stroke-width="{sw}" opacity="{op}"/></pattern>')
    a('</defs>')
    a(f'<rect width="100%" height="100%" fill="{PAL["paper"]}"/>')
    a(f'<rect width="100%" height="100%" fill="{PAL["paper"]}" filter="url(#paper)" opacity=".5" class="paper-tex"/>')

    # header
    title = m['title']
    sub = z.titles.get(lid) if lid and len(z.levels) > 1 else (m.get('subtitle') or '')
    a(f'<text x="{MARGIN}" y="58" font-size="46" font-weight="700" fill="{PAL["ink"]}">{escape(title)}</text>')
    if sub:
        a(f'<text x="{MARGIN + tw(title, 46, True) + 22}" y="58" font-size="26" fill="{PAL["label"]}">— {escape(sub)}</text>')
    zm = ZMETA.get(m['id'], {})
    bits = []
    if zm.get('mob_min') is not None:
        bits.append(f"Mob levels {zm['mob_min']}–{zm['mob_max']}")
    if zm.get('recommended'):
        bits.append(f"Recommended level {zm['recommended']}" + (' (est.)' if zm.get('rec_source', '').startswith('est') else ''))
    pk = sorted({p['kind'] for p in zm.get('portals', [])}, key=list(PORTAL).index)
    if pk:
        bits.append('Portals: ' + ', '.join(PORTAL[k][2] for k in pk))
    if bits:
        txt = '   ·   '.join(bits)
        a(f'<text x="{full_w - MARGIN}" y="40" font-size="21" font-weight="700" text-anchor="end" fill="{PAL["exit_ink"]}">{escape(txt)}</text>')
    if len(z.levels) > 1:
        others = '  ·  '.join(('▸ ' if l['id'] == lid else '') + short_level(l.get('title') or l['id']) for l in z.levels)
        a(f'<text x="{MARGIN}" y="86" font-size="17" fill="{PAL["gridtxt"]}">Floors: {escape(others)}</text>')
    a(f'<line x1="{MARGIN}" y1="{HEADER_H - 4}" x2="{full_w - MARGIN}" y2="{HEADER_H - 4}" stroke="{PAL["ink"]}" stroke-width="1.5"/>')

    # map group
    a(f'<g transform="translate({MARGIN},{HEADER_H + MARGIN})">')
    # grid (behind terrain is fine but we want it visible on top faintly: draw both)
    grid = []
    for c in range(ncol + 1):
        grid.append(f'M{c * gx:.0f},0V{H}')
    for rr in range(nrow + 1):
        grid.append(f'M0,{rr * gy:.0f}H{W}')
    gpath = ''.join(grid)
    a('<g class="L-grid">')
    a(f'<path d="{gpath}" stroke="{PAL["grid"]}" stroke-width="1" fill="none" opacity=".7"/>')
    for c in range(ncol):
        X = (c + .5) * gx
        a(f'<text x="{X:.0f}" y="-14" font-size="20" text-anchor="middle" fill="{PAL["gridtxt"]}">{chr(65 + c)}</text>')
        a(f'<text x="{X:.0f}" y="{H + 32}" font-size="20" text-anchor="middle" fill="{PAL["gridtxt"]}">{chr(65 + c)}</text>')
    for rr in range(nrow):
        Y = (rr + .5) * gy + 7
        a(f'<text x="-16" y="{Y:.0f}" font-size="20" text-anchor="end" fill="{PAL["gridtxt"]}">{rr + 1}</text>')
        a(f'<text x="{W + 16}" y="{Y:.0f}" font-size="20" fill="{PAL["gridtxt"]}">{rr + 1}</text>')
    a('</g>')

    # terrain
    a('<g class="L-terrain">')
    if rock_d:
        a(f'<path d="{rock_d}" fill="#d8d0bf" fill-rule="evenodd"/>')
        a(f'<path d="{rock_d}" fill="url(#hr)" fill-rule="evenodd"/>')
    a(f'<path d="{land_d}" fill="{base}" fill-rule="evenodd"/>')
    for d, col in band_paths:
        a(f'<path d="{d}" fill="{col}" fill-rule="evenodd"/>')
        a(f'<path d="{d}" fill="url(#hh)" fill-rule="evenodd" opacity=".45"/>')
        a(f'<path d="{d}" fill="none" stroke="#8c7a55" stroke-width="1" stroke-dasharray="6 4" opacity=".6"/>')
    if cliff_d:
        a(f'<path d="{cliff_d}" fill="#cfc4ad" fill-rule="evenodd"/>')
        a(f'<path d="{cliff_d}" fill="url(#hr)" fill-rule="evenodd" opacity=".8"/>')
    if wat_d:
        a(f'<path d="{wat_d}" fill="{PAL["water"]}" fill-rule="evenodd"/>')
        a(f'<path d="{wat_d}" fill="url(#hw)" fill-rule="evenodd"/>')
        a(f'<path d="{wat_d}" fill="none" stroke="{PAL["water_line"]}" stroke-width="1.4"/>')
    a(f'<path d="{land_d}" fill="none" stroke="{PAL["ink"]}" stroke-width="{2.6 if kind != "outdoor" else 2.2}" stroke-linejoin="round"/>')
    a('</g>')
    a(f'<path class="L-grid" d="{gpath}" stroke="{PAL["grid"]}" stroke-width=".8" fill="none" opacity=".35"/>')
    if GRID.get('game_coords'):
        gl = game_grid(pr, float(np.median(h)), x0, y0, s, W, H, float(GRID.get('step') or 500))
        if gl:
            a(f'<clipPath id="mapclip"><rect width="{W}" height="{H}"/></clipPath><g class="L-coords">')
            a(f'<path d="{"".join(g[0] for g in gl)}" clip-path="url(#mapclip)" stroke="#2b6f8f" stroke-width="1.1" '
              f'stroke-dasharray="2 5" fill="none" opacity=".75"/>')
            for _, txt, (lx, ly, anc) in gl:
                a(f'<text class="halo" x="{lx:.0f}" y="{ly:.0f}" font-size="12" font-family="Arial, Helvetica, sans-serif" '
                  f'text-anchor="{anc}" fill="#2b6f8f">{escape(txt)}</text>')
            a('</g>')

    # camp areas and patrol routes from the markers' shapes (a camp that sprawls; a named mob that roams)
    for c in clusters:
        col = GROUPS[c['g']][0]
        for it in c['items']:
            sh = it['mk'].get('shape') or {}
            ptsw = [T(*q) for q in sh.get('points') or [] if isinstance(q, (list, tuple)) and len(q) >= 2]
            if not ptsw:
                continue
            if sh.get('kind') == 'area':
                if sh.get('form') == 'circle' and sh.get('r'):
                    (cxp, cyp), rp = ptsw[0], sh['r'] * s
                    a(f'<circle class="L-{c["g"]}" cx="{cxp:.1f}" cy="{cyp:.1f}" r="{rp:.1f}" fill="{col}" fill-opacity=".1" '
                      f'stroke="{col}" stroke-width="2" stroke-dasharray="7 5" stroke-opacity=".75"/>')
                elif len(ptsw) >= 3:
                    a(f'<path class="L-{c["g"]}" d="{rough.path(rough.jitter(ptsw, 7, 1.4, 40, 10))}" fill="{col}" fill-opacity=".1" '
                      f'stroke="{col}" stroke-width="2" stroke-dasharray="7 5" stroke-opacity=".75"/>')
            elif sh.get('kind') == 'path' and len(ptsw) >= 2:
                d = rough.path(ptsw, close=bool(sh.get('loop')))
                a(f'<path class="L-{c["g"]}" d="{d}" fill="none" stroke="{col}" stroke-width="3" stroke-dasharray="1 7" '
                  f'stroke-linecap="round" opacity=".85"/>')
                ex_, ey_ = ptsw[-1]
                a(f'<circle class="L-{c["g"]} lbl" style="transform-origin:{ex_:.0f}px {ey_:.0f}px" cx="{ex_:.1f}" cy="{ey_:.1f}" r="4" fill="{col}" opacity=".85"/>')

    # place labels (districts/buildings), priority order with collision
    boxes = [(c['bx'] - c['rad'], c['by'] - c['rad'], c['bx'] + c['rad'], c['by'] + c['rad']) for c in clusters]

    def hit(b):
        return any(not (b[2] < o[0] or b[0] > o[2] or b[3] < o[1] or b[1] > o[3]) for o in boxes)

    finds = []
    tag_svg = []
    for c in clusters:
        if c['g'] not in ('camp', 'named'):
            continue
        bx, by, rad = c['bx'], c['by'], c['rad']
        if c['g'] == 'named':
            first = c['items'][0]['mk']
            nm = fit(first['name'], 16, 230, True) + (f' +{len(c["items"]) - 1}' if len(c['items']) > 1 else '')
            lv = lvtext(lvrange(first))
            text = f'{nm} {lv}'.strip(); size = 16; colr = GROUPS['named'][0]
        else:
            rs = [r for r in (lvrange(i['mk']) for i in c['items']) if r]
            if not rs:
                continue
            text = lvtext((min(r[0] for r in rs), max(r[1] for r in rs))); size = 14; colr = GROUPS['camp'][0]
        wdt = tw(text, size, True) + 6
        for tx, ty, anc in ((bx + rad + 5, by + 5, 'start'), (bx - rad - 5, by + 5, 'end'),
                            (bx, by + rad + size + 2, 'middle'), (bx, by - rad - 6, 'middle')):
            lx0 = tx if anc == 'start' else tx - wdt if anc == 'end' else tx - wdt / 2   # not x0: T() uses that
            b = (lx0, ty - size, lx0 + wdt, ty + 3)
            if 0 <= b[0] and b[2] <= W and not hit(b):
                boxes.append(b)
                lay = 'L-names' if c['g'] == 'named' else 'L-levels'
                # the web viewer shrinks the tag towards its badge as you zoom in, so it stays beside it
                tag_svg.append(f'<text class="halo lbl {lay}" style="transform-origin:{bx:.0f}px {by:.0f}px" x="{tx:.0f}" y="{ty:.0f}" font-size="{size}" font-weight="700" text-anchor="{anc}" fill="{colr}">{escape(text)}</text>')
                break

    ex_svg = []
    # portals: big lettered medallions with a boxed callout
    for p in portals:
        col, letter, label = PORTAL[p['kind']]
        X, Y = p['x'], p['y']
        R = 20 if p['kind'] != 'exodus' else 16
        boxes.append((X - R, Y - R, X + R, Y + R))
        finds.append(dict(name=label, kind='Portal', x=X, y=Y, ref=gridref(X, Y), layer='portals'))
        ex_svg.append('<g class="L-portals">')
        ex_svg.append(f'<g class="bdg"><circle cx="{X:.0f}" cy="{Y:.0f}" r="{R + 7}" fill="none" stroke="{col}" stroke-width="2" stroke-dasharray="5 3"/>'
                      f'<circle cx="{X:.0f}" cy="{Y:.0f}" r="{R}" fill="{col}" stroke="#fff" stroke-width="3"/>'
                      f'<text x="{X:.0f}" y="{Y + R * .42:.0f}" font-size="{R + 4}" font-weight="700" text-anchor="middle" fill="#fff">{letter}</text></g>')
        size = 17; wdt = tw(label, size, True) + 14
        for bx, by in ((X + R + 10, Y - 13), (X - R - 10 - wdt, Y - 13), (X - wdt / 2, Y + R + 10), (X - wdt / 2, Y - R - 36)):
            bx = min(max(bx, 2), W - wdt - 2); by = min(max(by, 2), H - 28)
            if not hit((bx, by, bx + wdt, by + 26)):
                break
        boxes.append((bx, by, bx + wdt, by + 26))
        ex_svg.append(f'<rect x="{bx:.0f}" y="{by:.0f}" width="{wdt:.0f}" height="26" rx="13" fill="{col}"/>'
                      f'<text x="{bx + wdt / 2:.0f}" y="{by + 19:.0f}" font-size="{size}" font-weight="700" text-anchor="middle" fill="#fff">{label}</text>')
        ex_svg.append('</g>')

    # exit callouts
    ARROW = {'north': '↑', 'south': '↓', 'east': '→', 'west': '←', 'up': '↑', 'down': '↓'}
    seen = []
    for e in exits:
        src = e.get('lb') or e['mk']
        name, tele = exit_label(src)
        if any(name == n and math.hypot(e['x'] - x, e['y'] - y) < 200 for n, x, y in seen):
            continue
        seen.append((name, e['x'], e['y']))
        arrow = '★' if tele else ARROW.get(src.get('arrow') or src.get('direction') or '', '→')
        text = f'{arrow} {name}'
        size = 19
        wdt = tw(text, size, True) + 18
        hgt = 30
        bx = min(max(e['x'] - wdt / 2, 2), W - wdt - 2)
        by0 = min(max(e['y'] - hgt / 2, 2), H - hgt - 2)
        for dy in (0, -36, 36, -72, 72, -108, 108):
            by = min(max(by0 + dy, 2), H - hgt - 2)
            if not hit((bx, by, bx + wdt, by + hgt)):
                break
        else:
            by = by0
        boxes.append((bx, by, bx + wdt, by + hgt))
        finds.append(dict(name=name, kind='Exit', x=e['x'], y=e['y'], ref=gridref(e['x'], e['y']), layer='exits'))
        ink = TELE_COL if tele else PAL['exit_ink']
        zid = exit_zone(src, re.sub(r"^(to|into)\s+", "", name, flags=re.I), z.m["id"])
        if zid:                                   # the callout opens the map of the zone it leads to
            ex_svg.append(f'<a class="zl" href="{zid}.html"><title>Open the {escape(ZMETA[zid]["title"])} map</title>')
        ex_svg.append(f'<path class="L-exits" d="{rough.rect(bx, by, wdt, hgt, 6, seed=int(bx + by) % 50 + 1, amp=1.2)}" fill="{PAL["exit_fill"]}" '
          f'stroke="{ink}" stroke-width="2.2"/>')
        ex_svg.append(f'<text class="L-exits" x="{bx + wdt / 2:.0f}" y="{by + 21:.0f}" font-size="{size}" font-weight="700" text-anchor="middle" fill="{ink}">{escape(text)}</text>')
        if zid:
            ex_svg.append('</a>')

    # getting around: teleporters (teal star) and floor links (lettered, same letter on both floors)
    tr_svg = []
    trav_rows = []
    for t in travel:
        mk = t['mk']; X, Y = t['x'], t['y']
        tele = mk['category'] == 'Teleporter'
        lab = z.letter.get(mk.get('id'))
        if tele:
            col, sym, R = TELE_COL, '★', 15
            tag = tele_label(mk)
        else:
            col, sym, R = PAL['ink'], lab or TRAVEL.get(mk['category'], '•'), 14
            tgt = mk.get('toLevel')
            arrow = '↑' if mk.get('direction') == 'up' else '↓' if mk.get('direction') == 'down' else '↕'
            kindw = mk['category'] if mk['category'] not in ('Level connection',) else 'Way'
            tag = f"{kindw} {arrow} {short_tag(z, tgt)}" if tgt else (fit(mk['name'], 15, 220, True) if mk['category'] == 'Passage' else '')
            if one_way(mk) and tag and 'one way' not in tag.lower():
                tag += ' (one way)'
        boxes.append((X - R, Y - R, X + R, Y + R))
        finds.append(dict(id=mk.get('id'), name=(tag or mk['name']) if tele else mk['name'], kind=mk['category'], x=X, y=Y,
                          ref=gridref(X, Y), layer='travel', note=mk.get('note', '')))
        tr_svg.append('<g class="L-travel">')
        fs = 15 if len(sym) == 1 else 12
        tr_svg.append(f'<g class="bdg"><circle cx="{X:.0f}" cy="{Y:.0f}" r="{R}" fill="{col if tele else "#fff"}" stroke="{col}" stroke-width="3"/>'
                      f'<text x="{X:.0f}" y="{Y + fs * .36:.0f}" font-size="{fs}" font-weight="700" text-anchor="middle" fill="{"#fff" if tele else col}">{escape(sym)}</text></g>')
        if tag:
            size = 15; wdt = tw(tag, size, True) + 16
            for bx, by in ((X + R + 6, Y - 11), (X - R - 6 - wdt, Y - 11), (X - wdt / 2, Y + R + 5), (X - wdt / 2, Y - R - 27)):
                bx = min(max(bx, 2), W - wdt - 2); by = min(max(by, 2), H - 24)
                if not hit((bx, by, bx + wdt, by + 22)):
                    boxes.append((bx, by, bx + wdt, by + 22))
                    tr_svg.append(f'<g class="lbl" style="transform-origin:{X:.0f}px {Y:.0f}px"><rect x="{bx:.0f}" y="{by:.0f}" width="{wdt:.0f}" height="22" rx="11" fill="{col}" opacity=".92"/>'
                                  f'<text x="{bx + wdt / 2:.0f}" y="{by + 16:.0f}" font-size="{size}" font-weight="700" text-anchor="middle" fill="#fff">{escape(tag)}</text></g>')
                    break
        tr_svg.append('</g>')
        trav_rows.append((0 if tele else 1, lab or '', sym, col, tele, tag or mk['name'], gridref(X, Y)))
    travel_legend = sorted(trav_rows, key=lambda r: (r[0], len(r[1]), r[1]))

    for lb in sorted([l for l in labels if l.get('kind') in ('district', 'building', 'zone', 'region') and 'x' in l],
                     key=lambda l: -l.get('priority', 0)):
        X, Y = T(lb['x'], lb['y'])
        if not (0 <= X <= W and 0 <= Y <= H):
            continue
        finds.append(dict(name=lb['name'], kind='Place', x=X, y=Y, ref=gridref(X, Y), layer='places'))
        big = lb['kind'] in ('district', 'zone', 'region') and lb.get('priority', 0) >= 60
        text = lb['name']
        # landmarks matter for finding your way: try nearby spots and a smaller size before squeezing it in anyway
        cands = [(size, X, Y + dy) for size in ((24, 19) if big else (17, 14)) for dy in (0, size + 6, -size - 6)]
        for size, lx, ly in cands:
            wdt = tw(text, size)
            b = (lx - wdt / 2, ly - size, lx + wdt / 2, ly + 4)
            if not hit(b):
                break
        else:
            size, lx, ly = (19 if big else 14), X, Y
            wdt = tw(text, size); b = (lx - wdt / 2, ly - size, lx + wdt / 2, ly + 4)
        boxes.append(b)
        style = 'font-style="italic" letter-spacing="1"' if big else ''
        a(f'<text class="halo L-places" x="{lx:.0f}" y="{ly:.0f}" font-size="{size}" text-anchor="middle" fill="{PAL["label"]}" {style}>{escape(text)}</text>')

    # numbered badges
    for c in clusters:
        col = GROUPS[c['g']][0]
        X, Y, bx, by, rad = c['x'], c['y'], c['bx'], c['by'], c['rad']
        for it in c['items']:
            mk = it['mk']
            finds.append(dict(id=mk.get('id'), name=mk['name'], kind=mk.get('category'), x=it['x'], y=it['y'], ref=c['ref'],
                              n=c['n'], levels=lvtext(lvrange(mk)), layer=c['g'], note=mk.get('note', ''),
                              sells=mk.get('sells') or mk.get('vendor') or None))
        a(f'<g class="L-{c["g"]}">')
        if (bx, by) != (X, Y):
            a(f'<line x1="{X:.1f}" y1="{Y:.1f}" x2="{bx:.1f}" y2="{by:.1f}" stroke="{col}" stroke-width="1.6"/>')
            a(f'<circle class="lbl" style="transform-origin:{X:.0f}px {Y:.0f}px" cx="{X:.1f}" cy="{Y:.1f}" r="3.2" fill="{col}"/>')
        dash = ' stroke-dasharray="3 2"' if all(i['mk'].get('approximate') for i in c['items']) else ''
        a('<g class="bdg">')        # the web viewer keeps badges a steady size on screen (site.py, --bs)
        if c['g'] in ('npc', 'service'):
            a(f'<rect x="{bx - rad:.1f}" y="{by - rad:.1f}" width="{2 * rad}" height="{2 * rad}" rx="4" fill="{col}" stroke="#fff" stroke-width="2"/>')
        elif c['g'] == 'named':
            q = rad + 6
            a(f'<path d="M{bx:.1f},{by - q:.1f}L{bx + q:.1f},{by:.1f}L{bx:.1f},{by + q:.1f}L{bx - q:.1f},{by:.1f}Z" fill="{col}" stroke="#fff" stroke-width="2.5"/>'
              f'<path d="M{bx:.1f},{by - q - 4:.1f}L{bx + q + 4:.1f},{by:.1f}L{bx:.1f},{by + q + 4:.1f}L{bx - q - 4:.1f},{by:.1f}Z" fill="none" stroke="{col}" stroke-width="1.5"/>')
        else:
            a(f'<circle cx="{bx:.1f}" cy="{by:.1f}" r="{rad}" fill="{col}" stroke="#fff" stroke-width="2"/>')
        if dash:
            a(f'<circle cx="{bx:.1f}" cy="{by:.1f}" r="{rad + 4}" fill="none" stroke="{col}" stroke-width="1.2"{dash}/>')
        fs = 14 if c['n'] < 100 else 12
        a(f'<text x="{bx:.1f}" y="{by + fs * .36:.1f}" font-size="{fs}" font-weight="700" text-anchor="middle" fill="#fff">{c["n"]}</text>')
        if c.get('out'):
            a(f'<g class="L-outliers"><circle cx="{bx + rad:.1f}" cy="{by - rad:.1f}" r="8" fill="#b03a2e" stroke="#fff" stroke-width="1.5"/>'
              f'<text x="{bx + rad:.1f}" y="{by - rad + 5:.1f}" font-size="13" font-weight="700" text-anchor="middle" fill="#fff">!</text></g>')
        a('</g></g>')
    a(''.join(tag_svg))

    a(''.join(tr_svg))
    a(''.join(ex_svg))

    # compass
    cx, cy = W - 46, 50
    a(f'<g class="L-compass" transform="translate({cx},{cy})"><circle r="26" fill="{PAL["paper"]}" stroke="{PAL["ink"]}" stroke-width="1.5"/>'
      f'<path d="M0,-22L7,0L0,22L-7,0Z" fill="{PAL["ink"]}" opacity=".85"/><path d="M0,-22L7,0L-7,0Z" fill="{PAL["exit_ink"]}"/></g>'
      f'<text class="L-compass" x="{cx}" y="{cy - 32}" font-size="18" font-weight="700" text-anchor="middle" fill="{PAL["ink"]}">N</text>')
    a('</g>')

    a('<g class="L-legend">'); a(leg); a('</g>')
    stamp = DRAWN or datetime.date.today().isoformat()
    a(f'<text x="{MARGIN}" y="{full_h - 12}" font-size="14" fill="{PAL["gridtxt"]}">'
      f'{escape(footer_credit())} In the spirit of the classic EQ Atlas maps. Unofficial fan map · data of {stamp}</text>')
    a('</svg>')

    out_dir.mkdir(parents=True, exist_ok=True)
    fn = out_dir / f"{m['id']}{'--' + lid if lid and len(z.levels) > 1 else ''}.svg"
    svg_text = '\n'.join(out)
    ET.fromstring(svg_text)   # browsers only load strictly valid SVG as an image: fail loudly here instead
    write_atomic(fn, svg_text, if_changed=True)   # unchanged sheets keep their date, so their PNG/PDF are skipped
    ox, oy = MARGIN, HEADER_H + MARGIN
    for f in finds:
        f['x'] = round(f['x'] + ox, 1); f['y'] = round(f['y'] + oy, 1)
    return dict(file=fn.name, zone=m['id'], title=m['title'], level=lid, level_title=sub,
                camps=sum(1 for c in clusters if c['g'] == 'camp'), entries=len(clusters), w=full_w, h=full_h,
                map_box=[ox, oy, W, H], crop=[0, HEADER_H, MARGIN * 2 + W, H + MARGIN * 2], finds=finds,
                legend=legend_data(clusters, exits, z, gridref, portals, outliers, travel_legend, ox, oy))


def legend_data(clusters, exits, z, gridref, portals, outliers, travel_legend, ox=0, oy=0):
    """The legend as plain data, so the website can show it as a page section below the map."""
    secs = []
    if portals:
        secs.append(dict(title='Portals & Exodus', kind='portal', items=[
            dict(sym=PORTAL[p['kind']][1], color=PORTAL[p['kind']][0], name=PORTAL[p['kind']][2], ref=gridref(p['x'], p['y']),
                 x=round(p['x'] + ox), y=round(p['y'] + oy), layer='portals')
            for p in sorted(portals, key=lambda p: list(PORTAL).index(p['kind']))]))
    rows, seen = [], set()
    for e in exits:
        nm, ref = exit_label(e.get('lb') or e['mk'])[0], gridref(e['x'], e['y'])
        if (nm, ref) not in seen:
            seen.add((nm, ref))
            rows.append(dict(sym='→', color=PAL['exit_ink'], name=nm, ref=ref, x=round(e['x'] + ox), y=round(e['y'] + oy), layer='exits'))
    rows += [dict(sym=sym, color=col, name=tag, ref=ref, tele=tele) for _, _, sym, col, tele, tag, ref in travel_legend]
    if rows:
        secs.append(dict(title='Getting around', kind='travel', items=rows))
    if outliers:
        secs.append(dict(title='Outliers: well above zone level', kind='outlier', color='#b03a2e', items=[
            dict(n=n, name=mk['name'], lv=lvtext(lvrange(mk)), ref=ref) for n, mk, ref in outliers]))
    for g, (col, heading, _) in GROUPS.items():
        items = []
        for c in (c for c in clusters if c['g'] == g):
            for k, it in enumerate(c['items']):
                mk = it['mk']
                items.append(dict(n=c['n'] if k == 0 else '', name=mk['name'], lv=lvtext(lvrange(mk)),
                                  tag='' if g in ('camp', 'named') else mk.get('category', ''), ref=c['ref'] if k == 0 else '',
                                  note=(mk.get('note') or '').strip() if g in ('camp', 'named', 'danger', 'misc') else '',
                                  approx=bool(mk.get('approximate')), out=bool(c.get('out')),
                                  x=round(c['bx'] + ox), y=round(c['by'] + oy), layer=g))
        if items:
            secs.append(dict(title=heading.replace('&amp;', '&'), kind=g, color=col, items=items))
    return secs


def footer_credit():
    maps = sources.by_role('map')
    marks = [s.get('name') or s['id'] for s in sources.by_role('markers') if (sources.cache_dir(s) / 'markers').exists()]
    base = f"Terrain traced from {maps[0].get('name', 'MnM Atlas')} walk data; markers from its community" if maps else 'Fan-made terrain'
    return base + (f' and {", ".join(marks)}' if marks else '') + '.'


def one_way(mk):
    return bool(mk.get('way')) or 'one way' in (mk.get('name', '') + ' ' + mk.get('note', '')).lower()


def lvrange(mk):
    lv = mk.get('levels')
    lv = [v for v in lv if isinstance(v, (int, float))] if isinstance(lv, list) else []
    return (int(min(lv)), int(max(lv))) if lv else None


def lvtext(r):
    return '' if not r else (f'L{r[0]}' if r[0] == r[1] else f'L{r[0]}–{r[1]}')


def zone_cap(zm, markers):
    """Level above which a mob counts as an outlier for this zone."""
    rec = zm.get('recommended') or ''
    m = re.match(r'(\d+)\s*[–-]\s*(\d+)', rec)
    if m and not (zm.get('rec_source') or '').startswith('est'):
        return int(m.group(2)) + 4
    lv = sorted(r[1] for r in (lvrange(x) for x in markers if x.get('category') in ('Mob camp', 'Named mob')) if r)
    if not lv:
        return None
    return lv[int(len(lv) * .85)] + 6


def precompute_travel_legend(travel, z, gridref):
    rows = []
    for t in travel:
        mk = t['mk']; tele = mk['category'] == 'Teleporter'
        lab = z.letter.get(mk.get('id'))
        if tele:
            tag = tele_label(mk); sym, col = '★', TELE_COL
        else:
            tgt = mk.get('toLevel')
            arrow = '↑' if mk.get('direction') == 'up' else '↓' if mk.get('direction') == 'down' else '↕'
            kindw = mk['category'] if mk['category'] != 'Level connection' else 'Way'
            tag = f"{kindw} {arrow} {short_tag(z, tgt)}" if tgt else mk['name']
            if one_way(mk) and 'one way' not in tag.lower():
                tag += ' (one way)'
            sym, col = lab or TRAVEL.get(mk['category'], '•'), PAL['ink']
        rows.append((0 if tele else 1, lab or '', sym, col, tele, tag, gridref(t['x'], t['y'])))
    return sorted(rows, key=lambda r: (r[0], len(r[1]), r[1], r[6]))


def legend_rows(clusters, exits, z, gridref, portals, colw, outliers, travel_legend=()):
    """Rows for the legend: list of (height, keep_with_next, fn(x, y_top) -> svg)."""
    R = []
    def head(t, col, size=20):
        R.append((34, True, lambda x, y, t=t, col=col, size=size:
                  f'<text x="{x}" y="{y + 26}" font-size="{size}" font-weight="700" fill="{col}">{t}</text>'))
    if portals:
        head('Portals &amp; Exodus', PAL['ink'])
        for p in sorted(portals, key=lambda p: list(PORTAL).index(p['kind'])):
            col, letter, label = PORTAL[p['kind']]; ref = gridref(p['x'], p['y'])
            R.append((25, False, lambda x, y, col=col, letter=letter, label=label, ref=ref:
                      f'<circle cx="{x + 18}" cy="{y + 13}" r="10" fill="{col}"/><text x="{x + 18}" y="{y + 18}" font-size="13" font-weight="700" text-anchor="middle" fill="#fff">{letter}</text>'
                      f'<text x="{x + 38}" y="{y + 18}" font-size="15" font-weight="700" fill="{col}">{label}</text>'
                      f'<text x="{x + colw}" y="{y + 18}" font-size="14" text-anchor="end" fill="{PAL["gridtxt"]}">{ref}</text>'))
    if exits or travel_legend:
        head('Getting around', PAL['ink'])
        for nm, ref in dict.fromkeys((exit_label(e.get('lb') or e['mk'])[0], gridref(e['x'], e['y'])) for e in exits):
            t = escape(fit(nm, 15, colw - 90))
            R.append((22, False, lambda x, y, t=t, ref=ref:
                      f'<rect x="{x + 6}" y="{y + 3}" width="26" height="17" rx="3" fill="{PAL["exit_fill"]}" stroke="{PAL["exit_ink"]}" stroke-width="1.8"/>'
                      f'<text x="{x + 19}" y="{y + 16}" font-size="12" font-weight="700" text-anchor="middle" fill="{PAL["exit_ink"]}">→</text>'
                      f'<text x="{x + 38}" y="{y + 16}" font-size="15" font-weight="700" fill="{PAL["exit_ink"]}">{t}</text>'
                      f'<text x="{x + colw}" y="{y + 16}" font-size="14" text-anchor="end" fill="{PAL["gridtxt"]}">{ref}</text>'))
        for _, lab, sym, col, tele, tag, ref in travel_legend:
            t = escape(fit(tag, 15, colw - 90)); fs = 12 if len(sym) == 1 else 10
            R.append((22, False, lambda x, y, sym=sym, col=col, tele=tele, t=t, ref=ref, fs=fs:
                      f'<circle cx="{x + 19}" cy="{y + 11}" r="10" fill="{col if tele else "#fff"}" stroke="{col}" stroke-width="2"/>'
                      f'<text x="{x + 19}" y="{y + 15}" font-size="{fs}" font-weight="700" text-anchor="middle" fill="{"#fff" if tele else col}">{escape(sym)}</text>'
                      f'<text x="{x + 38}" y="{y + 16}" font-size="15" fill="{PAL["ink"]}">{t}</text>'
                      f'<text x="{x + colw}" y="{y + 16}" font-size="14" text-anchor="end" fill="{PAL["gridtxt"]}">{ref}</text>'))
    if outliers:
        head('⚠ Outliers — well above zone level', '#b03a2e', 19)
        for n, mk, ref in outliers:
            t = escape(fit(mk['name'], 15, colw - 150)); lv = lvtext(lvrange(mk))
            R.append((22, False, lambda x, y, n=n, t=t, lv=lv, ref=ref:
                      f'<text x="{x + 30}" y="{y + 17}" font-size="15" font-weight="700" text-anchor="end" fill="#b03a2e">{n}</text>'
                      f'<text x="{x + 38}" y="{y + 17}" font-size="15" fill="{PAL["ink"]}">{t} <tspan font-weight="700" fill="#b03a2e">{lv}</tspan></text>'
                      f'<text x="{x + colw}" y="{y + 17}" font-size="14" text-anchor="end" fill="{PAL["gridtxt"]}">{ref}</text>'))
    for g, (col, heading, _) in GROUPS.items():
        cs = [c for c in clusters if c['g'] == g]
        if not cs:
            continue
        head(heading, col)
        for c in cs:
            for k, it in enumerate(c['items']):
                mk = it['mk']
                lvs = lvtext(lvrange(mk))
                tag = '' if g in ('camp', 'named') else mk.get('category', '')
                name = escape(('~' if mk.get('approximate') else '') + fit(mk['name'], 15, colw - 100 - tw(lvs + tag, 14)))
                num = c['n'] if k == 0 else ''
                ref = c['ref'] if k == 0 else ''
                bold = ' font-weight="700"' if g == 'named' else ''
                R.append((21, False, lambda x, y, num=num, ref=ref, name=name, lvs=lvs, tag=tag, col=col, bold=bold:
                          (f'<text x="{x + 30}" y="{y + 16}" font-size="15" font-weight="700" text-anchor="end" fill="{col}">{num}</text>' if num != '' else '')
                          + f'<text x="{x + 38}" y="{y + 16}" font-size="15" fill="{PAL["ink"]}"{bold}>{name} '
                          f'<tspan fill="{PAL["exit_ink"]}" font-weight="700" font-size="14">{lvs}</tspan>'
                          f'<tspan fill="{PAL["label"]}" font-size="13">{(" · " + escape(tag)) if tag else ""}</tspan></text>'
                          + (f'<text x="{x + colw}" y="{y + 16}" font-size="14" text-anchor="end" fill="{PAL["gridtxt"]}">{ref}</text>' if ref else '')))
                note = (mk.get('note') or '').strip()
                if note and g in ('camp', 'named', 'danger', 'misc'):
                    nt = escape(fit(note, 13, colw - 60))
                    R.append((17, False, lambda x, y, nt=nt:
                              f'<text x="{x + 46}" y="{y + 13}" font-size="13" fill="{PAL["gridtxt"]}" font-style="italic">{nt}</text>'))
    head('Key', PAL['ink'])
    keys = [('circle', GROUPS['camp'][0], 'Mob camp (with level range)'), ('diamond', GROUPS['named'][0], 'Named mob (name on map)'),
            ('out', '#b03a2e', 'Outlier: well above zone level'),
            ('square', GROUPS['npc'][0], 'NPC / vendor / trainer'), ('square', GROUPS['service'][0], 'Service (bank, inn, craft)'),
            ('travel', '', 'Stairs/ladder/lift (same letter on both floors)'), ('tele', TELE_COL, 'Teleporter'), ('water', PAL['water'], 'Water (swimmable)'),
            ('rock', '', 'Cliffs / impassable'), ('approx', '', 'Dashed ring: approximate spot'),
            ('area', GROUPS['camp'][0], 'Camp area (where it spreads)'), ('route', GROUPS['named'][0], 'Patrol route (roams)')]
    for shape, col, txt in keys:
        def f(x, y, shape=shape, col=col, txt=txt):
            cx, cy = x + 16, y + 12
            g = {'circle': f'<circle cx="{cx}" cy="{cy}" r="9" fill="{col}"/>',
                 'diamond': f'<path d="M{cx},{cy - 12}L{cx + 12},{cy}L{cx},{cy + 12}L{cx - 12},{cy}Z" fill="{col}"/>',
                 'out': f'<circle cx="{cx}" cy="{cy}" r="9" fill="{col}"/><text x="{cx}" y="{cy + 5}" font-size="14" font-weight="700" text-anchor="middle" fill="#fff">!</text>',
                 'square': f'<rect x="{cx - 9}" y="{cy - 9}" width="18" height="18" rx="3" fill="{col}"/>',
                 'travel': f'<circle cx="{cx}" cy="{cy}" r="9" fill="#fff" stroke="{PAL["ink"]}" stroke-width="2"/><text x="{cx}" y="{cy + 5}" font-size="12" font-weight="700" text-anchor="middle">A</text>',
                 'tele': f'<circle cx="{cx}" cy="{cy}" r="9" fill="{col}"/><text x="{cx}" y="{cy + 5}" font-size="12" font-weight="700" text-anchor="middle" fill="#fff">★</text>',
                 'water': f'<rect x="{cx - 12}" y="{cy - 8}" width="24" height="16" fill="{col}" stroke="{PAL["water_line"]}"/>',
                 'rock': f'<rect x="{cx - 12}" y="{cy - 8}" width="24" height="16" fill="#cfc4ad" stroke="{PAL["ink"]}"/><rect x="{cx - 12}" y="{cy - 8}" width="24" height="16" fill="url(#hr)"/>',
                 'approx': f'<circle cx="{cx}" cy="{cy}" r="10" fill="none" stroke="{PAL["ink"]}" stroke-dasharray="3 2"/>',
                 'area': f'<rect x="{cx - 12}" y="{cy - 8}" width="24" height="16" rx="5" fill="{col}" fill-opacity=".12" stroke="{col}" stroke-width="1.6" stroke-dasharray="5 3"/>',
                 'route': f'<path d="M{cx - 13},{cy + 4}Q{cx},{cy - 10} {cx + 13},{cy + 4}" fill="none" stroke="{col}" stroke-width="3" stroke-dasharray="1 5" stroke-linecap="round"/>'}[shape]
            return g + f'<text x="{x + 38}" y="{y + 17}" font-size="15" fill="{PAL["ink"]}">{txt}</text>'
        R.append((26, False, f))
    return R


def flow_legend(rows, left, top, max_h):
    """Lay rows into as many columns as needed; returns (svg, ncols, used_height)."""
    colw = LEGEND_W - 40
    total = sum(h for h, _, _ in rows) + 60
    if total < max_h * 1.3:          # one slightly taller column beats a near-empty second one
        max_h = total
    else:                            # balance columns instead of filling one and leaving a stub
        ncol = math.ceil(total / max_h)
        max_h = max(max_h * .6, total / ncol + 60)
    out = [f'<text x="{left + 10}" y="{top + 34}" font-size="26" font-weight="700" fill="{PAL["ink"]}">Legend</text>']
    y0 = top + 50
    x = left + 10; y = y0; col = 0; used = 0
    for i, (h, keep, fn) in enumerate(rows):
        need = h + (rows[i + 1][0] if keep and i + 1 < len(rows) else 0)
        if y + need > top + max_h and y > y0:
            col += 1; x = left + 10 + col * LEGEND_W; y = y0
        out.append(fn(x, y)); y += h; used = max(used, y - top)
    ncols = col + 1
    out.insert(1, f'<line x1="{left + 10}" y1="{top + 46}" x2="{left + 10 + ncols * LEGEND_W - 40}" y2="{top + 46}" stroke="{PAL["ink"]}" stroke-width="1.2"/>')
    return '\n'.join(out), ncols, used + 20


def setup(out):
    """Per-process settings (each worker process loads them too)."""
    global DRAWN
    zj = Path(out) / 'zones.json'
    if zj.exists():
        ZMETA.update({z['id']: z for z in rjson(zj)['zones']})
    cfg = sources._json(HERE.parent / 'atlas.config.json', {})
    GRID.update(cfg.get('grid') or {})
    DRAWN = os.environ.get('MNM_DATA_DATE', '')[:10]


def render_zone(site, out, m):
    res, log = [], []
    z = Zone(site, m)
    for lvl in z.levels:
        try:
            r = render_level(z, lvl, out)
        except Exception as e:  # keep going on one bad sheet
            log.append(f"FAIL {m['id']} {lvl['id']} {e!r}"); continue
        if r:
            res.append(r)
            log.append(f"ok  {r['file']:45s} {r['entries']:4d} entries  {r['w']}x{r['h']}")
        else:
            log.append(f"skip {m['id']} {lvl['id']}")
    return res, log


def main():
    site, out = Path(sys.argv[1]), Path(sys.argv[2])
    want = set(sys.argv[3:])
    maps = rjson(site / 'data' / 'maps.json')['maps']
    setup(out)
    todo = [m for m in maps if m['id'] != 'world' and (not want or m['id'] in want)]
    workers = max(1, min(len(todo), (os.cpu_count() or 2) - 1, 6))
    if workers > 1:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(workers, initializer=setup, initargs=(out,)) as ex:
            done = list(ex.map(render_zone, [site] * len(todo), [out] * len(todo), todo))
    else:
        done = [render_zone(site, out, m) for m in todo]
    fresh = {}
    for m, (res, log) in zip(todo, done):
        print('\n'.join(log))
        fresh[m['id']] = res
    # a partial redraw (--zones) keeps every other zone's entry, so search and the item list stay complete
    old = rjson(out / 'index.json') if want and (out / 'index.json').exists() else []
    keep = {}
    for r in old:
        keep.setdefault(r['zone'], []).append(r)
    keep.update(fresh)
    index = [r for m in maps for r in keep.get(m['id'], [])]
    write_atomic(out / 'index.json', json.dumps(index, indent=1, ensure_ascii=False))


if __name__ == '__main__':
    main()
