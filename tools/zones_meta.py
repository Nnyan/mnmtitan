"""Build out/zones.json: per-zone type, level ranges, connections and portal spots.

Recommended levels: Monsters and Memories Wiki zone index (cross-checked with cogm.app), Dec 2026.
Mob levels: computed from MnM Atlas camp / named markers. Connections: atlas exit labels + wiki/cogm lists.
"""
import json, re, os, glob, sys
from fsutil import write_atomic
from pathlib import Path

# id: (type, recommended range or None, region)   type: city | outdoor | dungeon
WIKI = {
    'night-harbor': ('city', '1–50', 'surface'), 'faelindral': ('city', '1+', 'surface'),
    'sungreet-strand': ('outdoor', None, 'surface'), 'shaded-dunes': ('outdoor', None, 'surface'),
    'fallen-pass': ('outdoor', '19–44', 'surface'), 'glass-flats': ('outdoor', '20+', 'surface'),
    'vale-of-zintar': ('outdoor', '18–50', 'surface'), 'shallow-shoals': ('outdoor', '25–50', 'surface'),
    'evershade-weald': ('outdoor', '1+', 'surface'), 'keepers-bight': ('outdoor', '5+', 'surface'),
    'scarwood': ('outdoor', '24–50', 'surface'), 'glinting-hollow': ('outdoor', '38+', 'surface'),
    'tel-ekir': ('dungeon', '10–35', 'surface'), 'wyrmsbane-tomb': ('dungeon', '3–15', 'surface'),
    'ancient-crypt': ('dungeon', '12–22', 'surface'), 'infested-crypt': ('dungeon', '8–16', 'surface'),
    'grain-cellar': ('dungeon', '32–36', 'surface'), 'fallen-watch': ('dungeon', '50+', 'surface'),
    'grimtide-sanctum': ('dungeon', '48+', 'surface'), 'sunken-resort': ('dungeon', '29–38', 'surface'),
    'blacktide-bay': ('dungeon', '10–30', 'surface'), 'ashenhold': ('dungeon', '15–40', 'surface'),
    'undead-keep': ('dungeon', None, 'surface'),
    'underdocks': ('city', '1–50', 'deep'), 'ail-vorith': ('city', '1–50', 'deep'),
    'caves-of-irem': ('outdoor', None, 'deep'), 'great-cavern-sea': ('outdoor', None, 'deep'),
    'rothold': ('dungeon', '30–45', 'deep'), 'blind-midden': ('dungeon', '3–16', 'deep'),
    # zones with no atlas map yet
    'night-harbor-sewers': ('dungeon', None, 'surface'), 'fields-of-the-lost': ('outdoor', None, 'surface'),
}
TITLES = {'night-harbor-sewers': 'Night Harbor Sewers', 'fields-of-the-lost': 'Fields of the Lost'}
EXTRA_LINKS = [('night-harbor', 'night-harbor-sewers'), ('night-harbor-sewers', 'underdocks'),
               ('scarwood', 'fields-of-the-lost'), ('rothold', 'fields-of-the-lost'),
               ('evershade-weald', 'faelindral')]
# Each zone's theme colour: a light, quiet tint used for its shape on the world map and blended into the low ground
# of its topographic map. Desert zones keep sand (on their maps the sand palette stays as it is).
THEME = {
    # surface
    'keepers-bight': '#d6e7b4', 'evershade-weald': '#b9d8b6', 'sungreet-strand': '#e8e3a9', 'shallow-shoals': '#bfe2d8',
    'scarwood': '#e4c8bc', 'glinting-hollow': '#d8cfe9', 'fallen-pass': '#cfd8c4', 'fields-of-the-lost': '#d9d6cc',
    'vale-of-zintar': '#f0d6a0', 'glass-flats': '#ecdcb8', 'shaded-dunes': '#f2dcaa',
    'night-harbor': '#cdd5ea', 'faelindral': '#e3e6c0',
    'tel-ekir': '#e6d6b0', 'wyrmsbane-tomb': '#d7cbe0', 'ancient-crypt': '#d9d3c4', 'infested-crypt': '#d3dcc0',
    'grain-cellar': '#ead8b8', 'fallen-watch': '#cfd0d8', 'grimtide-sanctum': '#c3dcd8', 'sunken-resort': '#c7dde8',
    'blacktide-bay': '#c4ccd8', 'ashenhold': '#e3c4b4', 'undead-keep': '#d0cbd8', 'night-harbor-sewers': '#cdd3c4',
    # the deep
    'underdocks': '#c9d3d9', 'ail-vorith': '#e2cfe0', 'caves-of-irem': '#e2d1b8', 'great-cavern-sea': '#c3d3e8',
    'rothold': '#d6cbbd', 'blind-midden': '#d8d0c0',
}
DESERT = {'vale-of-zintar', 'glass-flats', 'shaded-dunes'}


def theme(zid):
    """A zone's theme colour (hex). Zones not listed get a quiet colour of their own from their id."""
    if zid in THEME:
        return THEME[zid]
    import colorsys
    h = (sum(ord(c) * (i + 1) for i, c in enumerate(zid)) % 360) / 360
    r, g, b = colorsys.hls_to_rgb(h, .83, .32)
    return '#%02x%02x%02x' % (round(r * 255), round(g * 255), round(b * 255))


def shade(hexcol, k):
    """The colour darkened (k < 1) or lightened towards white (k > 1)."""
    c = [int(hexcol[i:i + 2], 16) for i in (1, 3, 5)]
    c = [v * k for v in c] if k < 1 else [v + (255 - v) * (k - 1) for v in c]
    return '#%02x%02x%02x' % tuple(max(0, min(255, round(v))) for v in c)


PLANNED = {'night-harbor-sewers'}   # announced but not in the game yet
BOAT = {frozenset(('night-harbor', 'shaded-dunes'))}
NAME_TO_ID = {'to fields of the lost': 'fields-of-the-lost'}


def portal_kind(m):
    t = (m['name'] + ' ' + m.get('note', '')).lower()
    if 'druid portal' in t or ('druid' in t and 'ring' in t and m['category'] == 'Teleporter'):
        return 'druid'
    if re.search(r'wizard\w*.{0,10}(portal|port\b|spire|landing)', t) and m['category'] == 'Teleporter':
        return 'wizard'
    if 'exodus' in t and m['category'] in ('Respawn point', 'Teleporter'):
        return 'exodus'
    return None


def main(site, out):
    site, out = Path(site), Path(out)
    maps = {m['id']: m for m in json.loads((site / 'data/maps.json').read_text(encoding='utf8'))['maps']}
    zones = {}
    for zid, (typ, rec, region) in WIKI.items():
        m = maps.get(zid)
        zones[zid] = dict(id=zid, title=(m['title'] if m else TITLES[zid]), type=typ, region=region,
                          recommended=rec, mapped=bool(m), planned=zid in PLANNED, links=set(), portals=[], mob_min=None, mob_max=None)
    links = set()
    for zid, m in maps.items():
        if zid not in zones:
            continue
        files = {m.get('labelsFile')} | {l.get('labelsFile') for l in m.get('levels', [])}
        for f in filter(None, files):
            p = site / f
            if not p.exists():
                continue
            d = json.loads(p.read_text(encoding='utf8'))
            for l in (d['labels'] if isinstance(d, dict) else d):
                if l.get('kind') != 'exit':
                    continue
                to = l.get('toMap') or NAME_TO_ID.get(l['name'].lower())
                if to in zones and to != zid:
                    links.add(frozenset((zid, to)))
        mk = m.get('markersFile')
        if mk and (site / mk).exists():
            lv = []
            for x in json.loads((site / mk).read_text(encoding='utf8')):
                k = portal_kind(x)
                if k:
                    zones[zid]['portals'].append(dict(kind=k, name=x['name'], level=x.get('level'), x=x['x'], y=x['y']))
                if x['category'] in ('Mob camp', 'Named mob') and isinstance(x.get('levels'), list):
                    lv += [v for v in x['levels'] if isinstance(v, (int, float))]
                if x.get('toMap') in zones and x['toMap'] != zid:
                    links.add(frozenset((zid, x['toMap'])))
            zones[zid]['_lv'] = [int(v) for v in lv]
            if lv:
                zones[zid]['mob_min'], zones[zid]['mob_max'] = int(min(lv)), int(max(lv))
    for a, b in EXTRA_LINKS:
        links.add(frozenset((a, b)))
    for z in zones.values():
        if not z['recommended'] and z['mob_min'] is not None:
            lv = sorted(z['_lv']); lo = lv[int(len(lv) * .15)]; hi = lv[min(len(lv) - 1, int(len(lv) * .85))]
            z['recommended'] = f"{lo}–{hi}"
            z['rec_source'] = 'estimated from mob levels'
        else:
            z['rec_source'] = 'wiki' if z['recommended'] else None
        z['links'] = sorted(next(iter(l - {z['id']})) for l in links if z['id'] in l)
    for z in zones.values():
        z.pop('_lv', None)
    edges = [dict(a=sorted(l)[0], b=sorted(l)[1], boat=l in BOAT, planned=bool(l & PLANNED))
             for l in sorted(links, key=sorted)]  # a fixed order, so unchanged data gives an identical overview
    out.mkdir(parents=True, exist_ok=True)
    write_atomic(out / 'zones.json', json.dumps(dict(zones=list(zones.values()), edges=edges), indent=1, ensure_ascii=False))
    for z in zones.values():
        pk = ','.join(sorted({p['kind'] for p in z['portals']}))
        print(f"{z['id']:22s} {z['type']:8s} rec {str(z['recommended']):7s} mobs {z['mob_min']}-{z['mob_max']}  portals[{pk}]  -> {len(z['links'])}")


if __name__ == '__main__':
    main(*sys.argv[1:3])
