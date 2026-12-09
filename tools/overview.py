"""Hand-drawn zone connection map: every zone as a card (levels, portals), every zone line as a pencil link.

Surface zones sit where the MnM Atlas world map puts them; dungeons and unmapped zones are placed next to the zones
they connect to. The Deep is drawn as a second panel below.  Usage: python overview.py <mnmatlas dir> <out dir>
"""
import json, math, random, sys, base64, datetime
from pathlib import Path
from html import escape
import numpy as np

from render import PAL, FONTS, tw, PORTAL
import rough

CW, CH = 250, 84            # card size
TYPE_COL = {'city': '#ead9b5', 'outdoor': '#d3e4b9', 'dungeon': '#d6cfc2'}
TYPE_EDGE = {'city': '#8a6a35', 'outdoor': '#5d7d3c', 'dungeon': '#5d5446'}
PANEL_W = 2300


def centroid(poly):
    a = np.asarray(poly, float)
    return a[:, 0].mean(), a[:, 1].mean()


def main(site, out):
    site, out = Path(site), Path(out)
    meta = json.loads((out / 'zones.json').read_text(encoding='utf8'))
    zones = {z['id']: z for z in meta['zones']}
    edges = meta['edges']
    anchor = {}
    for f, region in (('zones.json', 'surface'), ('deep-zones.json', 'deep')):
        d = json.loads((site / 'data/world' / f).read_text(encoding='utf8'))
        for z in d['zones']:
            zid = z.get('toMap') or z['id']
            if zid in zones and z.get('polygon'):
                anchor[zid] = centroid(z['polygon'])
    labels = json.loads((site / 'data/world/labels.json').read_text(encoding='utf8'))
    for l in (labels['labels'] if isinstance(labels, dict) else labels):
        zid = l.get('toMap') or l.get('id')
        if zid in zones and zid not in anchor and 'x' in l:
            anchor[zid] = (l['x'], l['y'])

    # ---- layout per region
    pos = {}
    panels = {}
    y_off = 150
    for region in ('surface', 'deep'):
        ids = [z for z in zones if zones[z]['region'] == region]
        anc = {z: anchor[z] for z in ids if z in anchor}
        ax = np.array(list(anc.values()))
        lo, hi = ax.min(0), ax.max(0)
        span = max(hi[0] - lo[0], 1)
        sc = (PANEL_W - 900) / span if region == 'surface' else min((PANEL_W - 1100) / span, 650 / max(hi[1] - lo[1], 1))
        P = {z: np.array([(v[0] - lo[0]) * sc + 450, (v[1] - lo[1]) * sc + 200], float) for z, v in anc.items()}
        A = {z: p.copy() for z, p in P.items()}
        rnd = random.Random(7)
        nbr = {z: [b for b in zones[z]['links'] if zones.get(b, {}).get('region') == region] for z in ids}
        free = [z for z in ids if z not in P]
        for _ in range(3):
            for z in free:
                if z in P:
                    continue
                ks = [P[b] for b in nbr[z] if b in P]
                if ks:
                    c = np.mean(ks, 0)
                    P[z] = c + np.array([rnd.uniform(-1, 1), rnd.uniform(-1, 1)]) * 180
        for z in free:
            P.setdefault(z, np.array([PANEL_W / 2, 400.]))
        for it in range(700):
            F = {z: np.zeros(2) for z in ids}
            for z in ids:
                if z in A:
                    F[z] += (A[z] - P[z]) * 0.08
                for b in nbr[z]:
                    d = P[b] - P[z]; L = np.linalg.norm(d) + 1e-6
                    F[z] += d / L * (L - 330) * 0.02
            for i, a in enumerate(ids):
                for b in ids[i + 1:]:
                    d = P[a] - P[b]
                    ox, oy = CW + 60 - abs(d[0]), CH + 70 - abs(d[1])
                    if ox > 0 and oy > 0:
                        push = np.array([math.copysign(ox, d[0] or 1), 0]) if ox < oy else np.array([0, math.copysign(oy, d[1] or 1)])
                        F[a] += push * 0.25; F[b] -= push * 0.25
            for z in ids:
                P[z] += np.clip(F[z], -40, 40)
        arr = np.array(list(P.values()))
        mn, mx = arr.min(0), arr.max(0)
        h = mx[1] - mn[1] + CH + 200
        for z in ids:
            pos[z] = (P[z][0] - mn[0] + (PANEL_W - (mx[0] - mn[0])) / 2, P[z][1] - mn[1] + y_off + 110)
        panels[region] = (y_off, h + 60)
        y_off += h + 120

    W, H = PANEL_W + 560, y_off + 40
    o = []
    a = o.append
    fonts_css = ''.join(
        f"@font-face{{font-family:'Kalam';font-weight:{wt};src:url(data:font/woff2;base64,"
        f"{base64.b64encode((FONTS / f).read_bytes()).decode()}) format('woff2');}}"
        for f, wt in (('Kalam-Regular.sub.woff2', 400), ('Kalam-Bold.sub.woff2', 700)))
    a(f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 {W:.0f} {H:.0f}" '
      f'width="{W:.0f}" height="{H:.0f}" font-family="Kalam, \'Segoe Print\', cursive">')
    a(f'<style>{fonts_css} a:hover rect.card{{stroke-width:4}}</style><defs>'
      '<filter id="paper"><feTurbulence type="fractalNoise" baseFrequency="0.8" numOctaves="3" seed="2"/>'
      '<feColorMatrix values="0 0 0 0 0.35  0 0 0 0 0.28  0 0 0 0 0.15  0 0 0 -0.9 0.62"/><feComposite in2="SourceGraphic" operator="in"/></filter>'
      '</defs>')
    a(f'<rect width="100%" height="100%" fill="{PAL["paper"]}"/><rect width="100%" height="100%" fill="{PAL["paper"]}" class="paper-tex" filter="url(#paper)" opacity=".5"/>')
    a(f'<text x="50" y="76" font-size="54" font-weight="700" fill="{PAL["ink"]}">Monsters &amp; Memories — Zone Connections</text>')
    a(f'<text x="52" y="116" font-size="22" fill="{PAL["label"]}">How the zones join up, with recommended levels and where wizards and druids can port in. '
      f'Surface zones sit roughly where they lie in the world; dungeons hang off their entrances.</text>')
    for region, (y0, h) in panels.items():
        title = 'The Surface' if region == 'surface' else 'The Deep (underground)'
        a(f'<path d="{rough.rect(30, y0 + 20, PANEL_W - 20, h, 18, seed=7, amp=3)}" fill="{"#efe5cd" if region == "surface" else "#e4dccd"}" '
          f'stroke="{PAL["ink"]}" stroke-width="2" opacity=".9"/>')
        a(f'<text x="60" y="{y0 + 70:.0f}" font-size="34" font-weight="700" font-style="italic" fill="{PAL["label"]}">{title}</text>')

    # edges
    for e in edges:
        if e['a'] not in pos or e['b'] not in pos:
            continue
        (x1, y1), (x2, y2) = pos[e['a']], pos[e['b']]
        cross = zones[e['a']]['region'] != zones[e['b']]['region']
        if cross:
            continue
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2
        dx, dy = x2 - x1, y2 - y1; L = math.hypot(dx, dy) + 1e-6
        bend = 0 if cross else 0.08 * L
        cx, cy = mx - dy / L * bend, my + dx / L * bend
        if e.get('planned'):
            sty = 'stroke="#9a9184" stroke-width="3" stroke-dasharray="3 7" stroke-linecap="round"'
        elif e.get('boat'):
            sty = 'stroke="#3f7fa0" stroke-width="4" stroke-dasharray="14 9"'
        elif cross:
            sty = 'stroke="#6a4f8a" stroke-width="4" stroke-dasharray="4 8" stroke-linecap="round"'
        else:
            sty = f'stroke="{PAL["ink"]}" stroke-width="3.4"'
        a(f'<path d="{rough.curve((x1, y1), (cx, cy), (x2, y2), seed=hash(e["a"] + e["b"]) % 97 + 1)}" fill="none" {sty} opacity=".85"/>')
        if e.get('boat') or cross:
            tag = 'by boat' if e.get('boat') else 'down to the Deep'
            a(f'<text x="{(mx + cx) / 2:.0f}" y="{(my + cy) / 2 - 8:.0f}" font-size="18" font-weight="700" text-anchor="middle" '
              f'fill="{"#3f7fa0" if e.get("boat") else "#6a4f8a"}" style="paint-order:stroke;stroke:{PAL["paper"]};stroke-width:5px">{tag}</text>')

    # cards
    for zid, (x, y) in pos.items():
        z = zones[zid]
        typ = z['type']
        x0, y0 = x - CW / 2, y - CH / 2
        link_open = f'<a xlink:href="{zid}.html" href="{zid}.html">' if z['mapped'] else '<g>'
        link_close = '</a>' if z['mapped'] else '</g>'
        a(link_open)
        dash = '' if z['mapped'] else ' stroke-dasharray="8 5"'
        if z.get('planned'):
            a('<g opacity=".55">')
        a(f'<path class="card" d="{rough.rect(x0, y0, CW, CH, 10, seed=sum(map(ord, zid)) % 97 + 1, amp=1.8)}" fill="{TYPE_COL[typ]}" '
          f'stroke="{TYPE_EDGE[typ]}" stroke-width="2.6"{dash}/>')
        name = z['title']
        fs = 23 if tw(name, 23, True) < CW - 20 else 19
        a(f'<text x="{x:.0f}" y="{y0 + 30:.0f}" font-size="{fs}" font-weight="700" text-anchor="middle" fill="{PAL["ink"]}">{escape(name)}</text>')
        rec = z.get('recommended')
        if z.get('planned'):
            a(f'<text x="{x:.0f}" y="{y0 + 62:.0f}" font-size="18" font-weight="700" font-style="italic" text-anchor="middle" fill="{PAL["gridtxt"]}">not in game yet</text>')
            a(link_close); a('</g>')
            continue
        lvl = f"Lv {rec}" + ('*' if (z.get('rec_source') or '').startswith('est') else '') if rec else 'Lv ?'
        mob = f"mobs {z['mob_min']}–{z['mob_max']}" if z.get('mob_min') is not None else ''
        a(f'<text x="{x0 + 14:.0f}" y="{y0 + 58:.0f}" font-size="19" font-weight="700" fill="{PAL["exit_ink"]}">{escape(lvl)}</text>')
        a(f'<text x="{x0 + 14:.0f}" y="{y0 + 77:.0f}" font-size="14" fill="{PAL["gridtxt"]}">{escape(typ + ("  ·  " + mob if mob else ""))}</text>')
        kinds = [k for k in PORTAL if any(p['kind'] == k for p in z['portals'])]
        for i, k in enumerate(reversed(kinds)):
            col, letter, _ = PORTAL[k]
            cx = x0 + CW - 22 - i * 34
            r = 15 if k != 'exodus' else 12
            a(f'<circle cx="{cx:.0f}" cy="{y0 + 60:.0f}" r="{r}" fill="{col}" stroke="#fff" stroke-width="2.5"/>'
              f'<text x="{cx:.0f}" y="{y0 + 60 + r * .42:.0f}" font-size="{r + 3}" font-weight="700" text-anchor="middle" fill="#fff">{letter}</text>')
        a(link_close)
        others = [b for b in z['links'] if b in zones and zones[b]['region'] != z['region']]
        for i, b in enumerate(sorted(others)):
            arrow = '↓' if z['region'] == 'surface' else '↑'
            t = f"{arrow} {zones[b]['title']}"
            w = tw(t, 16, True) + 18
            ty = y0 + CH + 6 + i * 27
            a(f'<rect x="{x - w / 2:.0f}" y="{ty:.0f}" width="{w:.0f}" height="24" rx="12" fill="#6a4f8a"/>'
              f'<text x="{x:.0f}" y="{ty + 17:.0f}" font-size="16" font-weight="700" text-anchor="middle" fill="#fff">{escape(t)}</text>')

    # legend + portal table
    lx, ly = PANEL_W + 40, 170
    a(f'<text x="{lx}" y="{ly}" font-size="30" font-weight="700" fill="{PAL["ink"]}">Key</text>')
    rows = [('card', TYPE_COL['city'], TYPE_EDGE['city'], 'City'), ('card', TYPE_COL['outdoor'], TYPE_EDGE['outdoor'], 'Outdoor zone'),
            ('card', TYPE_COL['dungeon'], TYPE_EDGE['dungeon'], 'Dungeon'), ('dash', '', '', 'In game, not mapped yet'), ('planned', '', '', 'Announced, not in game yet'),
            ('line', PAL['ink'], '', 'Zone line'), ('boat', '#3f7fa0', '', 'Boat route'), ('deeptag', '#6a4f8a', '', 'Way down/up to the other layer')]
    for k, (kind, f, s, t) in enumerate(rows):
        yy = ly + 40 + k * 36
        if kind == 'card':
            a(f'<rect x="{lx}" y="{yy - 18}" width="44" height="26" rx="5" fill="{f}" stroke="{s}" stroke-width="2"/>')
        elif kind == 'dash':
            a(f'<rect x="{lx}" y="{yy - 18}" width="44" height="26" rx="5" fill="none" stroke="{PAL["ink"]}" stroke-width="2" stroke-dasharray="6 4"/>')
        elif kind == 'planned':
            a(f'<line x1="{lx}" y1="{yy - 5}" x2="{lx + 44}" y2="{yy - 5}" stroke="#9a9184" stroke-width="3" stroke-dasharray="3 7" stroke-linecap="round"/>')
        elif kind == 'deeptag':
            a(f'<rect x="{lx}" y="{yy - 17}" width="44" height="22" rx="11" fill="{f}"/><text x="{lx + 22}" y="{yy}" font-size="15" font-weight="700" text-anchor="middle" fill="#fff">↓</text>')
        else:
            da = {'line': '', 'boat': ' stroke-dasharray="12 7"', 'deep': ' stroke-dasharray="3 6" stroke-linecap="round"'}[kind]
            a(f'<line x1="{lx}" y1="{yy - 5}" x2="{lx + 44}" y2="{yy - 5}" stroke="{f}" stroke-width="4"{da}/>')
        a(f'<text x="{lx + 60}" y="{yy + 2}" font-size="20" fill="{PAL["ink"]}">{t}</text>')
    yy = ly + 40 + len(rows) * 36 + 10
    for k in PORTAL:
        col, letter, lab = PORTAL[k]
        a(f'<circle cx="{lx + 22}" cy="{yy - 7}" r="14" fill="{col}"/><text x="{lx + 22}" y="{yy}" font-size="17" font-weight="700" text-anchor="middle" fill="#fff">{letter}</text>'
          f'<text x="{lx + 60}" y="{yy + 2}" font-size="20" fill="{PAL["ink"]}">{lab}</text>')
        yy += 36
    a(f'<text x="{lx}" y="{yy + 6}" font-size="16" fill="{PAL["gridtxt"]}">Lv = recommended level (wiki); * = estimated from mob levels</text>')

    yy += 70
    a(f'<text x="{lx}" y="{yy}" font-size="30" font-weight="700" fill="{PAL["ink"]}">Port destinations</text>')
    for k, head in (('wizard', 'Wizard portals'), ('druid', 'Druid rings')):
        col = PORTAL[k][0]
        yy += 44
        a(f'<text x="{lx}" y="{yy}" font-size="23" font-weight="700" fill="{col}">{head}</text>')
        for z in sorted((z for z in zones.values() if any(p['kind'] == k for p in z['portals'])), key=lambda z: z['title']):
            yy += 30
            rec = z.get('recommended') or '?'
            a(f'<text x="{lx + 16}" y="{yy}" font-size="20" fill="{PAL["ink"]}">{escape(z["title"])}</text>'
              f'<text x="{lx + 480}" y="{yy}" font-size="18" text-anchor="end" fill="{PAL["exit_ink"]}">Lv {escape(rec)}</text>')
    yy += 44
    a(f'<text x="{lx}" y="{yy}" font-size="23" font-weight="700" fill="{PAL["exodus" if False else "ink"]}">Wizard Exodus lands in</text>')
    ex = sorted(z['title'] for z in zones.values() if any(p['kind'] == 'exodus' for p in z['portals']))
    line = ''
    for t in ex:
        if tw(line + t + ', ', 18) > 480:
            yy += 26; a(f'<text x="{lx + 16}" y="{yy}" font-size="18" fill="{PAL["ink"]}">{escape(line.rstrip(", "))}</text>'); line = ''
        line += t + ', '
    yy += 26; a(f'<text x="{lx + 16}" y="{yy}" font-size="18" fill="{PAL["ink"]}">{escape(line.rstrip(", "))}</text>')
    a(f'<text x="50" y="{H - 16:.0f}" font-size="16" fill="{PAL["gridtxt"]}">Connections from MnM Atlas zone exits, the Monsters and Memories Wiki and cogm.app; '
      f'portal spots from MnM Atlas community markers. Unofficial fan map · drawn {datetime.date.today().isoformat()}</text>')
    a('</svg>')
    import xml.etree.ElementTree as ET
    ET.fromstring('\n'.join(o))   # must be strict XML to load as an <img>
    (out / 'overview.svg').write_text('\n'.join(o), encoding='utf8')
    print('overview.svg', int(W), int(H))


if __name__ == '__main__':
    main(*sys.argv[1:3])
