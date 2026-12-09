"""Notable drops of the named mobs on the maps, merged from every enabled "drops" source (see sources.json).

Keeps gear with stats (or magic) and rare crafting materials; drops vendor fodder. Each item links to every source
that has a page for it; the first source (in list order) that can describe it supplies the summary.
Writes out/drops.json.   Usage: python drops.py <mnmatlas dir> <out dir> [--offline] [--wiki-offline]
"""
import json, re, sys
from pathlib import Path

from sources import drop_adapters
from fsutil import write_atomic, safe_url


def clean_name(n):
    return re.sub(r'\s*\((level|lvl)[^)]*\)', '', n, flags=re.I).strip(' ~')


def norm(n):
    return re.sub(r'\s+', ' ', n.replace('’', "'").replace('`', "'")).strip().lower()


def main(site, out, offline=False, wiki_online=True):
    site, out = Path(site), Path(out)
    idx = json.loads((out / 'index.json').read_text(encoding='utf8'))
    zones = {z['id']: z for z in json.loads((out / 'zones.json').read_text(encoding='utf8'))['zones']}
    zone_titles = {z['title'] for z in zones.values()} | {z['title'].replace('’', "'") for z in zones.values()}
    # where each named mob sits on the drawn sheets
    spots = {}
    for r in idx:
        for f in r.get('finds', []):
            if f.get('kind') == 'Named mob':
                spots.setdefault(norm(clean_name(f['name'])), []).append(
                    dict(zone=r['zone'], zone_title=r['title'], sheet=Path(r['file']).stem, id=f.get('id'), ref=f['ref'],
                         levels=f.get('levels', '')))
    names = sorted({clean_name(f['name']) for r in idx for f in r.get('finds', []) if f.get('kind') == 'Named mob'})

    adapters = drop_adapters(offline=offline, wiki_online=wiki_online)
    used, loot = [], {}                                 # loot: mob -> {'urls': [(src, url)], 'items': {norm: name}}
    for s, ad in adapters:
        try:
            got = ad.loot(names)
        except Exception as e:
            print(f"  source '{s['id']}' failed on mob pages: {e}"); continue
        for mob, v in got.items():
            e = loot.setdefault(mob, dict(urls=[], items={}))
            e['urls'].append((s['id'], v['url']))
            for it in v['items']:
                e['items'].setdefault(norm(it), it)
        print(f"  {s['id']}: loot for {len(got)} named mobs")
        used.append(s)

    want = {}
    for v in loot.values():
        want.update(v['items'])
    info = {}                                           # norm item -> [(source, record)]
    for s, ad in adapters:
        if s not in used:
            continue
        try:
            got = ad.items(sorted(set(want.values())), zone_titles)
        except Exception as e:
            print(f"  source '{s['id']}' failed on item pages: {e}"); continue
        for n, rec in got.items():
            info.setdefault(norm(n), []).append((s, rec))

    table = {}
    for mob, v in loot.items():
        mob_url = next((safe_url(u) for _, u in v['urls'] if safe_url(u)), '')
        for key in v['items']:
            recs = info.get(key) or []
            best = next((r for _, r in recs if r['kind']), None)
            if not best:
                continue
            e = table.get(key)
            if not e:
                links = [dict(source=s['id'], name=s.get('name'), url=safe_url(r.get('url'))) for s, r in recs if safe_url(r.get('url'))]
                e = table[key] = dict(name=best['name'], url=safe_url(best['url']) or (links[0]['url'] if links else ''),
                                      kind=best['kind'], summary=best['summary'], flags=best['flags'], links=links, droppers=[])
            for sp in spots.get(norm(mob), [None]):
                e['droppers'].append(dict(mob=mob, mob_url=mob_url, **(sp or {})))
    res = sorted(table.values(), key=lambda e: e['name'].lower())
    srcs = [dict(id=s['id'], name=s.get('name'), home=s.get('home'), license=s.get('license'),
                 license_url=s.get('license_url'), credit=s.get('credit')) for s in used]
    write_atomic(out / 'drops.json', json.dumps(dict(
        source='; '.join(f"{s['name']} ({s.get('license') or 'see site'})" for s in srcs),
        sources=srcs, items=res), ensure_ascii=False, indent=0))
    g = sum(1 for e in res if e['kind'] == 'gear')
    print(f'drops: {len(loot)} named with loot · kept {g} gear + {len(res) - g} materials of {len(want)} items '
          f'· sources: {", ".join(s["id"] for s in used) or "none"}')


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2], '--offline' in sys.argv, '--wiki-offline' not in sys.argv)
