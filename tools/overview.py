"""Hand-drawn zone connection map laid out like the real world map.

Every charted zone is drawn as its true outline from the MnM Atlas world map (with its name, recommended level and
port spots inside), zone lines sit on the borders where you cross, dungeons hang off a door at their real entrance,
and boat routes run along the coast. The Deep is drawn as a second panel below.

    python overview.py <mnmatlas dir> <out dir>
"""
import json, math, os, sys, base64, datetime
from pathlib import Path
from html import escape
import numpy as np
from shapely.geometry import Polygon, Point, box
from shapely.ops import unary_union, nearest_points, polylabel

from render import PAL, FONTS, tw, PORTAL
import rough
from fsutil import write_atomic
from zones_meta import theme, shade

TYPE_COL = {'city': '#ead9b5', 'outdoor': '#d3e4b9', 'dungeon': '#d6cfc2'}
TYPE_EDGE = {'city': '#8a6a35', 'outdoor': '#5d7d3c', 'dungeon': '#5d5446'}
SEA = '#c6dde8'
PANEL_W = 2300
MARGIN = 70
CW, CH = 236, 68                       # dungeon / small-zone card
BOAT_COL, DEEP_COL, ZL_COL = '#3f7fa0', '#6a4f8a', '#7a3b22'

# Provinces, after the wiki's Zone Connection Map (everything else on the surface is Szuur)
CALAFREY = {'evershade-weald', 'faelindral', 'keepers-bight', 'scarwood', 'fields-of-the-lost', 'glinting-hollow',
            'ashenhold', 'blacktide-bay', 'sunken-resort'}
# Boat stops on the wiki's Zone Connection Map: links between these that don't share a border are sailed
BOAT_STOPS = {'keepers-bight', 'shallow-shoals', 'night-harbor'}
# Zones the world map has no outline or entrance for: (zone they hang off, preferred direction in degrees, 0 = east)
NO_GEOMETRY = {'fields-of-the-lost': ('scarwood', 0), 'undead-keep': ('glass-flats', 20),
               'night-harbor-sewers': ('night-harbor', 90)}


def seed_of(s):
    return sum(map(ord, s)) % 97 + 1


def poly_path(poly, tf, seed, amp=2.2):
    pts = [tf(x, y) for x, y in poly.exterior.coords]
    return rough.path(rough.jitter(pts, seed, amp, 60, 9))


def main(site, out):
    site, out = Path(site), Path(out)
    meta = json.loads((out / 'zones.json').read_text(encoding='utf8'))
    zones = {z['id']: z for z in meta['zones']}
    edges = meta['edges']
    W_ = site / 'data/world'

    def load(f):
        return json.loads((W_ / f).read_text(encoding='utf8'))

    polys, doors, labels = {}, {}, {}
    for f in ('zones.json', 'deep-zones.json'):
        for q in load(f)['zones']:
            zid = q.get('toMap') or q['id']
            if zid in zones and q.get('polygon') and len(q['polygon']) >= 3:
                p = Polygon(q['polygon']).buffer(0)
                if p.geom_type == 'MultiPolygon':
                    p = max(p.geoms, key=lambda g: g.area)
                polys[zid] = p
    for f in ('markers.json', 'deep-markers.json'):
        d = load(f)
        for m in (d if isinstance(d, list) else d.get('markers', [])):
            if m.get('toMap') in zones and 'x' in m and m['toMap'] not in polys:
                doors[m['toMap']] = (m['x'], m['y'])
    for f in ('labels.json', 'deep-labels.json'):
        d = load(f)
        for l in (d['labels'] if isinstance(d, dict) else d):
            zid = l.get('toMap') or l.get('id')
            if zid in zones and 'x' in l:
                labels[zid] = (l['x'], l['y'])

    o = []
    a = o.append
    later = []                                    # drawn on top of everything (tags)
    panels = []
    y_off = 150
    for region in ('surface', 'deep'):
        ids = [z for z in zones if zones[z]['region'] == region]
        rp = {z: polys[z] for z in ids if z in polys}
        geo = [p.bounds for p in rp.values()] + [(x, y, x, y) for z, (x, y) in doors.items() if z in ids]
        lo = np.array([min(b[0] for b in geo), min(b[1] for b in geo)])
        hi = np.array([max(b[2] for b in geo), max(b[3] for b in geo)])
        pad = 330                                  # room for cards around the land
        s = min((PANEL_W - 2 * pad) / (hi[0] - lo[0]), (1900 if region == 'surface' else 720) / (hi[1] - lo[1]))
        mw, mh = (hi - lo) * s
        ox = MARGIN + (PANEL_W - mw) / 2 - lo[0] * s
        top = pad * (.45 if region == 'surface' else .3)
        oy = y_off + 120 + top - lo[1] * s

        def tf(x, y, s=s, ox=ox, oy=oy):
            return x * s + ox, y * s + oy
        P = {z: Polygon([tf(x, y) for x, y in p.exterior.coords]) for z, p in rp.items()}
        h = mh + top * 2 + 150
        panel = box(MARGIN - 30, y_off + 20, MARGIN + PANEL_W - 10, y_off + 20 + h)
        panels.append((region, y_off, h))
        a(f'<path d="{rough.rect(MARGIN - 30, y_off + 20, PANEL_W + 20, h, 18, seed=7 if region == "surface" else 9, amp=3)}" '
          f'fill="{SEA if region == "surface" else "#d9d2c4"}" stroke="{PAL["ink"]}" stroke-width="2.4"/>')
        a(f'<text x="{MARGIN}" y="{y_off + 74:.0f}" font-size="38" font-weight="700" font-style="italic" fill="{PAL["label"]}">'
          f'{"The Surface" if region == "surface" else "The Deep (underground)"}</text>')

        # ---- provinces (surface): soft tinted outline round each group of zones
        if region == 'surface':
            for name, members, tint in (('Calafrey', CALAFREY, '#e3ecd0'), ('Szuur', None, '#f1e2c4')):
                ps = [P[z] for z in P if (z in CALAFREY) == (members is not None)]
                if not ps:
                    continue
                u = unary_union([p.buffer(28) for p in ps]).buffer(-6)
                for g in (u.geoms if u.geom_type == 'MultiPolygon' else [u]):
                    a(f'<path d="{poly_path(g, lambda x, y: (x, y), seed_of(name), 3)}" fill="{tint}" stroke="{PAL["label"]}" '
                      f'stroke-width="2.5" stroke-dasharray="14 8" opacity=".95"/>')
                bx = u.bounds
                # province name out in the open water beside it
                lx, ly, anc = (bx[0] - 30, (bx[1] + bx[3]) / 2 - 60, 'end') if name == 'Calafrey' else (bx[0] - 30, bx[3] - 120, 'end')
                later.append(f'<text x="{lx:.0f}" y="{ly:.0f}" font-size="44" font-weight="700" font-style="italic" letter-spacing="6" text-anchor="{anc}" '
                             f'fill="{PAL["label"]}" opacity=".8">{name.upper()}</text>')

        # ---- zone shapes
        for z, p in sorted(P.items(), key=lambda kv: -kv[1].area):
            t = zones[z]['type']
            d = poly_path(p, lambda x, y: (x, y), seed_of(z))
            shape = (f'<path class="zone" d="{d}" fill="{theme(z)}" stroke="{shade(theme(z), .5)}" '
                     f'stroke-width="{4.5 if t == "city" else 3}"/>')
            # the whole shape opens the zone's map, not just its name
            a(f'<a xlink:href="{z}.html" href="{z}.html" data-zone="{z}"><title>{escape(zones[z]["title"])}</title>{shape}</a>'
              if zones[z]['mapped'] else f'<g data-zone="{z}">{shape}</g>')

        # boat links are shown as tags at each stop, so know them before laying anything out
        boats = {}
        for e in edges:
            if e['a'] in ids and e['b'] in ids and (e.get('boat') or (e['a'] in BOAT_STOPS and e['b'] in BOAT_STOPS)):
                boats.setdefault(e['a'], set()).add(e['b']); boats.setdefault(e['b'], set()).add(e['a'])

        def ntags(z):
            return sum(1 for b in zones[z]['links'] if b in zones and zones[b]['region'] != region) + len(boats.get(z, ()))

        # ---- what has to stay clear: zone labels (and their tags), then cards
        obst = []
        lab_at = {}
        for z, p in P.items():
            c = polylabel(p, 2) if p.area > 4000 else p.centroid
            lab_at[z] = (c.x, c.y)
            bw = max(tw(zones[z]['title'], 25, True), 150) + 16
            tagw = max([tw(f"boat → {zones[b]['title']}", 16, True) + 18 for b in boats.get(z, ())] + [0])
            bw = max(bw, tagw)
            obst.append(box(c.x - bw / 2, c.y - 34, c.x + bw / 2, c.y + 46 + ntags(z) * 27))
        anchor, has_door = {}, set()
        for z in ids:
            if z in P:
                continue
            if z in doors:
                anchor[z] = tf(*doors[z]); has_door.add(z)
            elif z in labels:
                anchor[z] = tf(*labels[z])
            elif z in NO_GEOMETRY and NO_GEOMETRY[z][0] in P:
                anchor[z] = lab_at[NO_GEOMETRY[z][0]]
            else:
                nb = [lab_at[b] for b in zones[z]['links'] if b in lab_at]
                anchor[z] = tuple(np.mean(nb, 0)) if nb else (panel.centroid.x, panel.centroid.y)
        for z in sorted(has_door):
            x, y = anchor[z]
            obst.append(box(x - 12, y - 12, x + 12, y + 12))
        land = unary_union(list(P.values())) if P else Point(0, 0).buffer(1)

        # ---- place cards: near the anchor, off the labels and other cards, preferring open water
        cards = {}
        order = sorted(anchor, key=lambda z: (z not in has_door, -len(zones[z]['links'])))
        for z in order:
            ax_, ay_ = anchor[z]
            pref = NO_GEOMETRY.get(z, (None, None))[1]
            best = None
            for r in (90, 130, 175, 230, 300, 380, 470):
                for k in range(24):
                    ang = k * 15
                    cx, cy = ax_ + r * math.cos(math.radians(ang)), ay_ + r * math.sin(math.radians(ang)) * .8
                    rect = box(cx - CW / 2, cy - CH / 2, cx + CW / 2, cy + CH / 2)
                    if not panel.buffer(-20).contains(rect):
                        continue
                    full = box(cx - CW / 2, cy - CH / 2, cx + CW / 2, cy + CH / 2 + ntags(z) * 27)
                    hit = sum(full.intersection(ob).area for ob in obst)
                    wet = rect.intersection(land).area / rect.area
                    score = hit * 4 + wet * 900 + r * 1.2
                    if pref is not None:
                        score += abs((ang - pref + 180) % 360 - 180) * 2
                    if best is None or score < best[0]:
                        best = (score, cx, cy, rect)
                if best and best[0] < r * 1.2 + 120:
                    break
            _, cx, cy, rect = best
            cards[z] = (cx, cy)
            obst.append(box(rect.bounds[0], rect.bounds[1], rect.bounds[2], rect.bounds[3] + ntags(z) * 27).buffer(14))
        at = {**lab_at, **cards}

        # ---- connections
        def touching(p, q):
            return p.distance(q) < 40 * s
        drawn = set()
        for e in edges:
            za, zb = e['a'], e['b']
            if za not in at or zb not in at or zones[za]['region'] != region or zones[zb]['region'] != region:
                continue
            key = frozenset((za, zb))
            if za in P and zb in P and touching(P[za], P[zb]) and not e.get('planned'):
                # zone line where the borders meet
                sh = P[za].buffer(10 * s).intersection(P[zb].buffer(10 * s))
                c = sh.representative_point() if not sh.is_empty else Point(*np.mean([at[za], at[zb]], 0))
                later.append(f'<g class="zl"><circle cx="{c.x:.0f}" cy="{c.y:.0f}" r="13" fill="{ZL_COL}" stroke="#fff" stroke-width="3"/>'
                             f'<path d="M{c.x - 6:.0f},{c.y:.0f}h12M{c.x + 2:.0f},{c.y - 4:.0f}l4,4l-4,4M{c.x - 2:.0f},{c.y - 4:.0f}l-4,4l4,4" '
                             f'stroke="#fff" stroke-width="2.2" fill="none"/></g>')
                drawn.add(key)
                continue
            # a dungeon whose door is inside this zone is already tied to it by its leader line
            for d, zz in ((za, zb), (zb, za)):
                if d in has_door and zz in P and P[zz].buffer(6).contains(Point(*anchor[d])):
                    drawn.add(key)
            if key in drawn:
                continue
            boat = bool(e.get('boat')) or (za in BOAT_STOPS and zb in BOAT_STOPS)
            if boat:                      # shown as tags at each stop
                drawn.add(key)
                continue
            p1 = Point(*at[za]); p2 = Point(*at[zb])
            if za in P:
                p1 = nearest_points(P[za].exterior, p2)[0]
            if zb in P:
                p2 = nearest_points(P[zb].exterior, p1)[0]
            (x1, y1), (x2, y2) = (p1.x, p1.y), (p2.x, p2.y)
            dx, dy = x2 - x1, y2 - y1; L = math.hypot(dx, dy) + 1e-6
            bend = (0.25 if boat else 0.12) * L
            if boat:                      # boats bow out to sea, away from the middle of the land
                lc = land.centroid
                if ((x1 + x2) / 2 - dy / L - lc.x) ** 2 + ((y1 + y2) / 2 + dx / L - lc.y) ** 2 < \
                        ((x1 + x2) / 2 + dy / L - lc.x) ** 2 + ((y1 + y2) / 2 - dx / L - lc.y) ** 2:
                    bend = -bend
            cx, cy = (x1 + x2) / 2 - dy / L * bend, (y1 + y2) / 2 + dx / L * bend
            if e.get('planned'):
                sty = 'stroke="#9a9184" stroke-width="3" stroke-dasharray="3 7" stroke-linecap="round"'
            elif boat:
                sty = f'stroke="{BOAT_COL}" stroke-width="4" stroke-dasharray="14 9"'
            else:
                sty = f'stroke="{PAL["ink"]}" stroke-width="3"'
            a(f'<path d="{rough.curve((x1, y1), (cx, cy), (x2, y2), seed=seed_of(za + zb))}" fill="none" {sty} opacity=".9"/>')
            if boat:
                later.append(f'<text x="{(x1 + x2) / 2 * .5 + cx * .5:.0f}" y="{(y1 + y2) / 2 * .5 + cy * .5 - 10:.0f}" font-size="19" '
                             f'font-weight="700" font-style="italic" text-anchor="middle" fill="{BOAT_COL}" '
                             f'style="paint-order:stroke;stroke:{SEA};stroke-width:6px">boat</text>')
            drawn.add(key)

        # ---- leader lines from doors / parents to cards
        for z, (cx, cy) in cards.items():
            ax_, ay_ = anchor[z]
            rect = box(cx - CW / 2, cy - CH / 2, cx + CW / 2, cy + CH / 2)
            q = nearest_points(rect.exterior, Point(ax_, ay_))[0]
            if not rect.contains(Point(ax_, ay_)):
                a(f'<path d="{rough.curve((ax_, ay_), ((ax_ + q.x) / 2, (ay_ + q.y) / 2), (q.x, q.y), seed=seed_of(z), amp=1.2)}" '
                  f'fill="none" stroke="{PAL["ink"]}" stroke-width="2.2" stroke-dasharray="7 5" opacity=".8"/>')
            if z in has_door:
                later.append(f'<path d="M{ax_ - 9:.0f},{ay_ + 10:.0f}v-10a9,9 0 0 1 18,0v10z" fill="{TYPE_EDGE["dungeon"]}" stroke="#fff" stroke-width="2.4"/>')

        # ---- zone labels inside the shapes
        for z, (x, y) in lab_at.items():
            zz = zones[z]
            a(f'<a xlink:href="{z}.html" href="{z}.html" data-zone="{z}">' if zz['mapped'] else '<g>')
            fs = 27 if tw(zz['title'], 27, True) < 300 else 22
            a(f'<text x="{x:.0f}" y="{y - 6:.0f}" font-size="{fs}" font-weight="700" text-anchor="middle" fill="{PAL["ink"]}" '
              f'style="paint-order:stroke;stroke:{theme(z)};stroke-width:6px">{escape(zz["title"])}</text>')
            info_line(a, zz, x, y + 24, 'middle')
            a('</a>' if zz['mapped'] else '</g>')
            cross_tags(later, zones, zz, x, y + 44, boats.get(z, ()))

        # ---- cards
        for z, (x, y) in cards.items():
            zz = zones[z]
            typ = zz['type']
            x0, y0 = x - CW / 2, y - CH / 2
            a(f'<a xlink:href="{z}.html" href="{z}.html" data-zone="{z}">' if zz['mapped'] else f'<g data-zone="{z}">')
            if zz.get('planned'):
                a('<g opacity=".55">')
            dash = '' if zz['mapped'] else ' stroke-dasharray="8 5"'
            a(f'<path class="card" d="{rough.rect(x0, y0, CW, CH, 10, seed=seed_of(z), amp=1.6)}" fill="{theme(z)}" '
              f'stroke="{shade(theme(z), .5)}" stroke-width="2.6"{dash}/>')
            fs = 21 if tw(zz['title'], 21, True) < CW - 18 else 17
            a(f'<text x="{x:.0f}" y="{y0 + 27:.0f}" font-size="{fs}" font-weight="700" text-anchor="middle" fill="{PAL["ink"]}">{escape(zz["title"])}</text>')
            if zz.get('planned'):
                a(f'<text x="{x:.0f}" y="{y0 + 54:.0f}" font-size="17" font-weight="700" font-style="italic" text-anchor="middle" '
                  f'fill="{PAL["gridtxt"]}">not in game yet</text></g>')
            else:
                info_line(a, zz, x0 + 12, y0 + 54, 'start', CW - 24)
            a('</a>' if zz['mapped'] else '</g>')
            cross_tags(later, zones, zz, x, y0 + CH + 4, boats.get(z, ()))
        y_off += h + 70

    o_main = o
    W, H = PANEL_W + 620, y_off + 50
    head = []
    fonts_css = ''.join(
        f"@font-face{{font-family:'Inter';font-weight:{wt};font-style:{st};src:url(data:font/woff2;base64,"
        f"{base64.b64encode((FONTS / f).read_bytes()).decode()}) format('woff2');}}"
        for f, wt, st in (('Inter-Regular.sub.woff2', 400, 'normal'), ('Inter-Bold.sub.woff2', 700, 'normal'),
                          ('Inter-Italic.sub.woff2', 400, 'italic')))
    head.append(f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 {W:.0f} {H:.0f}" '
                f'width="{W:.0f}" height="{H:.0f}" data-map-view="{MARGIN - 30} {panels[0][1] + 20} {PANEL_W + 20} {y_off - 70 - panels[0][1] - 20:.0f}" font-family="Inter, \'Segoe UI\', Helvetica, Arial, sans-serif">')
    head.append(f'<style>{fonts_css} a:hover path.card{{stroke-width:4}} a:hover text{{text-decoration:underline}}</style><defs>'
                '<filter id="paper"><feTurbulence type="fractalNoise" baseFrequency="0.8" numOctaves="3" seed="2"/>'
                '<feColorMatrix values="0 0 0 0 0.35  0 0 0 0 0.28  0 0 0 0 0.15  0 0 0 -0.9 0.62"/><feComposite in2="SourceGraphic" operator="in"/></filter>'
                '</defs>')
    head.append(f'<rect width="100%" height="100%" fill="{PAL["paper"]}"/><rect width="100%" height="100%" fill="{PAL["paper"]}" class="paper-tex" filter="url(#paper)" opacity=".5"/>')
    head.append('<g id="sheet-title">')
    head.append(f'<text x="{MARGIN - 20}" y="76" font-size="54" font-weight="700" fill="{PAL["ink"]}">Monsters &amp; Memories — Zone Connections</text>')
    head.append(f'<text x="{MARGIN - 18}" y="116" font-size="22" fill="{PAL["label"]}">Zones drawn where they lie on the world map, with recommended '
                f'levels and wizard / druid port spots. Dungeons hang off a door at their entrance; click any zone to open its map.</text></g>')
    o = head + o_main + later
    a = o.append
    compass(a, MARGIN + PANEL_W - 120, panels[0][1] + 140)
    a('<g id="sheet-key">')
    key = legend(a, zones, PANEL_W + 90, 190)
    a('</g>')
    a(f'<text class="sheet-margin" x="{MARGIN - 20}" y="{H - 18:.0f}" font-size="16" fill="{PAL["gridtxt"]}">Zone outlines and entrances from the MnM Atlas world map; '
      f'connections from MnM Atlas zone exits, the Monsters and Memories Wiki and cogm.app; portal spots from MnM Atlas community markers. '
      f'In the spirit of the classic EQ Atlas. Unofficial fan map · data of {(os.environ.get("MNM_DATA_DATE") or datetime.date.today().isoformat())[:10]}</text>')
    a('</svg>')
    import xml.etree.ElementTree as ET
    ET.fromstring('\n'.join(o))   # must be strict XML to load as an <img>
    write_atomic(out / 'overview.svg', '\n'.join(o), if_changed=True)
    write_atomic(out / 'overview-key.json', json.dumps(key, ensure_ascii=False), if_changed=True)
    print('overview.svg', int(W), int(H))


def info_line(a, z, x, y, anchor, width=None):
    """'Lv 10-20' plus portal chips, centred under a label or left-aligned in a card."""
    rec = z.get('recommended')
    lvl = (f"Lv {rec}" + ('*' if (z.get('rec_source') or '').startswith('est') else '')) if rec else 'Lv ?'
    kinds = [k for k in PORTAL if any(p['kind'] == k for p in z['portals'])]
    lw = tw(lvl, 20, True)
    total = lw + len(kinds) * 32 + (8 if kinds else 0)
    x0 = x - total / 2 if anchor == 'middle' else x
    a(f'<text x="{x0:.0f}" y="{y:.0f}" font-size="20" font-weight="700" fill="{PAL["exit_ink"]}" '
      f'style="paint-order:stroke;stroke:{theme(z["id"])};stroke-width:5px">{escape(lvl)}</text>')
    cx = (x0 + total - 14) if anchor == 'middle' else (x + width - 14)
    for k in reversed(kinds):
        col, letter, _ = PORTAL[k]
        r = 14 if k != 'exodus' else 11
        a(f'<circle cx="{cx:.0f}" cy="{y - 7:.0f}" r="{r}" fill="{col}" stroke="#fff" stroke-width="2.4"/>'
          f'<text x="{cx:.0f}" y="{y - 7 + r * .42:.0f}" font-size="{r + 3}" font-weight="700" text-anchor="middle" fill="#fff">{letter}</text>')
        cx -= 32


def cross_tags(later, zones, z, x, y, boats=()):
    """Pills under a zone: purple for ways down/up to the other layer, blue for boats."""
    tags = [(f"{'↓' if z['region'] == 'surface' else '↑'} {zones[b]['title']}", b, DEEP_COL)
            for b in sorted(b for b in z['links'] if b in zones and zones[b]['region'] != z['region'])]
    tags += [(f"boat → {zones[b]['title']}", b, BOAT_COL) for b in sorted(boats, key=lambda b: zones[b]['title'])]
    for i, (t, b, col) in enumerate(tags):
        w = tw(t, 16, True) + 18
        ty = y + i * 27
        later.append(f'<a xlink:href="{b}.html" href="{b}.html"><rect x="{x - w / 2:.0f}" y="{ty:.0f}" width="{w:.0f}" height="24" rx="12" fill="{col}"/>'
                     f'<text x="{x:.0f}" y="{ty + 17:.0f}" font-size="16" font-weight="700" text-anchor="middle" fill="#fff">{escape(t)}</text></a>')


def compass(a, x, y):
    a(f'<g transform="translate({x},{y})" opacity=".85"><circle r="46" fill="none" stroke="{PAL["ink"]}" stroke-width="2"/>'
      f'<path d="M0,-42L10,0L0,42L-10,0Z" fill="{PAL["paper"]}" stroke="{PAL["ink"]}" stroke-width="2"/>'
      f'<path d="M0,-42L10,0L-10,0Z" fill="{PAL["ink"]}"/>'
      f'<text y="-54" font-size="26" font-weight="700" text-anchor="middle" fill="{PAL["ink"]}">N</text></g>')


def key_icon(kind, t=''):
    """A key symbol in a 44x26 box."""
    if kind == 'zone':
        return (f'<path d="M3,5L22,2L41,6L40,22L20,25L4,21Z" fill="{theme("keepers-bight")}" stroke="{shade(theme("keepers-bight"), .5)}" stroke-width="2"/>'
                f'<path d="M24,3L41,6L40,22L26,24Z" fill="{theme("glinting-hollow")}" stroke="{shade(theme("glinting-hollow"), .5)}" stroke-width="2"/>')
    if kind == 'city':
        return f'<path d="M3,5L22,2L41,6L40,22L20,25L4,21Z" fill="{theme("night-harbor")}" stroke="{shade(theme("night-harbor"), .5)}" stroke-width="3.5"/>'
    if kind == 'card':
        return f'<rect x="1" y="1" width="42" height="24" rx="5" fill="{theme("ancient-crypt")}" stroke="{shade(theme("ancient-crypt"), .5)}" stroke-width="2"/>'
    if kind == 'dash':
        return f'<rect x="1" y="1" width="42" height="24" rx="5" fill="none" stroke="{PAL["ink"]}" stroke-width="2" stroke-dasharray="6 4"/>'
    if kind == 'planned':
        return '<line x1="0" y1="13" x2="44" y2="13" stroke="#9a9184" stroke-width="3" stroke-dasharray="3 7" stroke-linecap="round"/>'
    if kind == 'zl':
        return (f'<circle cx="22" cy="13" r="12" fill="{ZL_COL}" stroke="#fff" stroke-width="3"/>'
                '<path d="M16,13h12M24,9l4,4l-4,4M20,9l-4,4l4,4" stroke="#fff" stroke-width="2.2" fill="none"/>')
    if kind == 'door':
        return '<path d="M13,23v-10a9,9 0 0 1 18,0v10z" fill="#5d5446" stroke="#fff" stroke-width="2.4"/>'
    if kind in ('boattag', 'deeptag'):
        return (f'<rect x="0" y="2" width="44" height="22" rx="11" fill="{BOAT_COL if kind == "boattag" else DEEP_COL}"/>'
                f'<text x="22" y="19" font-size="15" font-weight="700" text-anchor="middle" fill="#fff">{"→" if kind == "boattag" else "↓"}</text>')
    if kind == 'prov':
        return f'<rect x="1" y="1" width="42" height="24" rx="8" fill="#e3ecd0" stroke="{PAL["label"]}" stroke-width="2" stroke-dasharray="7 4"/>'
    if kind == 'portal':
        col, letter, _ = PORTAL[t]
        return f'<circle cx="22" cy="13" r="13" fill="{col}"/><text x="22" y="19" font-size="16" font-weight="700" text-anchor="middle" fill="#fff">{letter}</text>'
    return f'<line x1="0" y1="13" x2="44" y2="13" stroke="{PAL["ink"]}" stroke-width="4"/>'


KEY_ROWS = [('zone', '', 'Zone (each has its own colour)'), ('city', '', 'City (heavier outline)'),
            ('card', '', 'Dungeon or zone with no outline (card)'), ('dash', '', 'In game, not mapped yet'),
            ('planned', '', 'Announced, not in game yet'), ('zl', '', 'Zone line (cross here)'), ('door', '', 'Dungeon entrance'),
            ('line', '', 'Connection'), ('boattag', '', 'Boat from here'), ('deeptag', '', 'Way down/up to the other layer'),
            ('prov', '', 'Province')] + [('portal', k, PORTAL[k][2]) for k in PORTAL]


def legend(a, zones, lx, ly):
    """Draw the key and port lists on the sheet; returns the same as data for the web page's side panel."""
    a(f'<text x="{lx}" y="{ly}" font-size="30" font-weight="700" fill="{PAL["ink"]}">Key</text>')
    rows = []
    for k, (kind, t, txt) in enumerate(KEY_ROWS):
        yy = ly + 44 + k * 38
        icon = key_icon(kind, t)
        rows.append([icon, txt])
        a(f'<g transform="translate({lx},{yy - 18})">{icon}</g><text x="{lx + 60}" y="{yy + 2}" font-size="20" fill="{PAL["ink"]}">{txt}</text>')
    yy = ly + 44 + len(KEY_ROWS) * 38 - 32
    note = 'Lv = recommended level (wiki); * = estimated from mob levels'
    a(f'<text x="{lx}" y="{yy + 4}" font-size="16" fill="{PAL["gridtxt"]}">{note}</text>')
    ports = []
    yy += 70
    a(f'<text x="{lx}" y="{yy}" font-size="30" font-weight="700" fill="{PAL["ink"]}">Port destinations</text>')
    for k, head in (('wizard', 'Wizard portals'), ('druid', 'Druid rings')):
        yy += 44
        a(f'<text x="{lx}" y="{yy}" font-size="23" font-weight="700" fill="{PORTAL[k][0]}">{head}</text>')
        lst = []
        for z in sorted((z for z in zones.values() if any(p['kind'] == k for p in z['portals'])), key=lambda z: z['title']):
            yy += 30
            lst.append([z['id'], z['title'], z.get('recommended') or '?', z['mapped']])
            a(f'<text x="{lx + 16}" y="{yy}" font-size="20" fill="{PAL["ink"]}">{escape(z["title"])}</text>'
              f'<text x="{lx + 480}" y="{yy}" font-size="18" text-anchor="end" fill="{PAL["exit_ink"]}">Lv {escape(z.get("recommended") or "?")}</text>')
        ports.append([head, PORTAL[k][0], lst])
    yy += 44
    a(f'<text x="{lx}" y="{yy}" font-size="23" font-weight="700" fill="{PAL["ink"]}">Wizard Exodus lands in</text>')
    ex = sorted(((z['title'], z['id'], z['mapped']) for z in zones.values() if any(p['kind'] == 'exodus' for p in z['portals'])))
    line = ''
    for t, _, _ in ex:
        if tw(line + t + ', ', 18) > 480:
            yy += 26; a(f'<text x="{lx + 16}" y="{yy}" font-size="18" fill="{PAL["ink"]}">{escape(line.rstrip(", "))}</text>'); line = ''
        line += t + ', '
    yy += 26; a(f'<text x="{lx + 16}" y="{yy}" font-size="18" fill="{PAL["ink"]}">{escape(line.rstrip(", "))}</text>')
    return {'rows': rows, 'note': note, 'ports': ports, 'exodus': [[i, t, m] for t, i, m in ex]}


if __name__ == '__main__':
    main(*sys.argv[1:3])
