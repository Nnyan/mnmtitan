"""Notable drops of named mobs, from the Monsters and Memories Wiki (CC BY-SA 4.0).

Keeps gear with stats (or magic) and rare crafting materials; drops vendor fodder.  Writes out/drops.json.
Usage: python drops.py <mnmatlas dir> <out dir> [--offline]
"""
import json, re, sys
from pathlib import Path

from wiki import Wiki, template_fields, links, page_url

STATS = ['ac', 'hp', 'mana', 'str', 'sta', 'agi', 'dex', 'wis', 'int', 'cha',
         'mr', 'fr', 'cr', 'dr', 'pr', 'er', 'cor', 'hp_regen', 'mana_regen', 'haste', 'spell_haste', 'ranged_haste']
LABEL = {'ac': 'AC', 'hp': 'HP', 'mana': 'MANA', 'mr': 'MR', 'fr': 'FR', 'cr': 'CR', 'dr': 'DR', 'pr': 'PR', 'er': 'ER',
         'cor': 'COR', 'hp_regen': 'HP regen', 'mana_regen': 'Mana regen', 'haste': 'Haste', 'spell_haste': 'Spell haste',
         'ranged_haste': 'Ranged haste'}
SKILL = {'1HS': '1H slash', '2HS': '2H slash', '1HB': '1H blunt', '2HB': '2H blunt', 'BLG': 'blunt', 'PIE': 'pierce',
         'SLA': 'slash', 'H2H': 'hand to hand', 'ARC': 'archery', 'THR': 'throwing', 'STA': 'pierce', '1HP': 'pierce',
         'BOW': 'bow', 'POL': 'polearm'}
# quest items, keys, books and trophies: not crafting materials
QUESTY = re.compile(r"\bheads?\b|corpse|\bkey\b|journal|scroll|\bnote\b|letter|\bpage\b|fragment|sigil|document|design doc"
                    r"|\bbook\b|deck of|\border\b|orders|\bmap\b|tome|grimoire|\biou\b|banner|headband|arrows|\burn\b|censer"
                    r"|knife|hook|hilt|\bstone\b|artifact|whisper|jerkin|holy water|\bpack\b|\bjar\b|:", re.I)
# words that mark a genuine crafting material
MATERIAL = re.compile(r"pelt|hide|\bfur\b|scales?\b|tooth|teeth|fang|odon|carapace|pearl|scraps|silk|essence|mote|shard"
                      r"|\bore\b|gem|duct|herbs?|mushroom|\bwing\b|horn|\btail\b|claw|chips|glimmer|ichor|venom|sinew"
                      r"|feather|bone\b|marrow|spore|brain|meat|egg", re.I)


def clean_name(n):
    return re.sub(r'\s*\((level|lvl)[^)]*\)', '', n, flags=re.I).strip(' ~')


def num(v):
    m = re.match(r'\s*([+-]?\d+(\.\d+)?)', v or '')
    return float(m.group(1)) if m else 0.0


def yes(v):
    return (v or '').strip().lower() in ('true', 'yes', '1', 'y')


def classify(text, zone_titles, title=""):
    """Return (kind, summary, flags) or None if the item is not worth listing."""
    ib = template_fields(text, 'ItemBox')
    ip = template_fields(text, 'Itempage')
    if not ib:
        return None
    slot = (ib.get('slot') or '').strip().title()
    stats = {k: num(ib.get(k)) for k in STATS if num(ib.get(k))}
    effect = ' '.join(ib.get(k, '') for k in ('effect', 'effect1', 'effect2', 'effect3')).strip()
    effect = re.sub(r'\[\[(?:[^|\]]*\|)?([^\]]+)\]\]', r'\1', effect)
    magic = yes(ib.get('magic'))
    flags = [f for f, k in (('MAGIC', 'magic'), ('LORE', 'lore'), ('NO DROP', 'nodrop'), ('UNIQUE', 'unique')) if yes(ib.get(k))]
    if not slot and magic and (stats or num(ib.get('dmg'))):
        slot = 'Gear'                                     # wiki page is missing its slot
    if slot:
        if not (stats or magic or effect):
            return None                                   # plain gear: vendor fodder
        bits = [slot.replace('Primary Secondary', 'Primary/Secondary')]
        if num(ib.get('dmg')):
            sk = SKILL.get((ib.get('skill') or '').upper(), ib.get('skill') or '')
            hand = '2H ' if 'two' in (ib.get('handed') or '').lower() else ''
            bits.append(f"{hand}{sk} {num(ib.get('dmg')):g}/{num(ib.get('delay')):g}".strip())
        bits.append(' '.join(f"{LABEL.get(k, k.upper())}{'+' if v > 0 and k != 'ac' else ' ' if k == 'ac' else ''}{v:g}"
                             for k, v in stats.items()))
        if effect:
            bits.append('Effect: ' + effect[:40])
        return 'gear', ' · '.join(b for b in bits if b), flags
    # no slot: keep only crafting materials that are hard to come by
    name = title or ib.get('item_name') or ''
    desc = (ib.get('item_stats', '') + ' ' + ip.get('notes', '')).lower()
    sold = links(ip.get('soldby', '')) or ip.get('soldby', '').strip()
    sources = [l for l in links(ip.get('dropsfrom', '')) if l not in zone_titles]
    if (sold or ib.get('container') or QUESTY.search(name) or not MATERIAL.search(name)
            or any(w in desc for w in ('snack', 'drink', 'meal', 'turn in', 'turn this in', 'quest', 'unlock'))
            or not (0 < len(sources) <= 8)):
        return None
    used = any(ip.get(k, '').strip() for k in ('recipes', 'crafting_recipe'))
    return 'material', ('Crafting material' if used else 'Rare material') +         f' · drops from {len(sources)} mob' + ('s' if len(sources) > 1 else ''), flags


def main(site, out, offline=False):
    site, out = Path(site), Path(out)
    idx = json.loads((out / 'index.json').read_text(encoding='utf8'))
    zones = {z['id']: z for z in json.loads((out / 'zones.json').read_text(encoding='utf8'))['zones']}
    zone_titles = {z['title'] for z in zones.values()} | {z['title'].replace('’', "'") for z in zones.values()}
    # where each named mob sits on the drawn sheets
    spots = {}
    for r in idx:
        for f in r.get('finds', []):
            if f.get('kind') == 'Named mob':
                spots.setdefault(clean_name(f['name']).lower(), []).append(
                    dict(zone=r['zone'], zone_title=r['title'], sheet=Path(r['file']).stem, id=f.get('id'), ref=f['ref'],
                         levels=f.get('levels', '')))
    w = Wiki(site.parent / 'wiki-cache', offline=offline)
    names = sorted({clean_name(f['name']) for r in idx for f in r.get('finds', []) if f.get('kind') == 'Named mob'})
    mobs = w.fetch(names)
    loot_of = {}
    for n, pg in mobs.items():
        if not pg:
            continue
        f = template_fields(pg['text'], 'Namedmobpage')
        loot = [l for k in ('known_loot', 'rare_loot', 'loot') for l in links(f.get(k, ''))]
        if loot:
            loot_of[n] = dict(page=pg['title'], loot=list(dict.fromkeys(loot)))
    items = w.fetch(sorted({i for v in loot_of.values() for i in v['loot']}))
    table = {}
    for mob, v in loot_of.items():
        for it in v['loot']:
            pg = items.get(it)
            if not pg:
                continue
            c = classify(pg["text"], zone_titles, pg["title"])
            if not c:
                continue
            kind, summary, flags = c
            e = table.setdefault(pg['title'], dict(name=pg['title'], url=page_url(pg['title']), kind=kind,
                                                   summary=summary, flags=flags, droppers=[]))
            for sp in spots.get(mob.lower(), [None]):
                e['droppers'].append(dict(mob=mob, mob_url=page_url(v['page']), **(sp or {})))
    res = sorted(table.values(), key=lambda e: e['name'].lower())
    (out / 'drops.json').write_text(json.dumps(dict(
        source='Monsters and Memories Wiki (https://monstersandmemories.miraheze.org), CC BY-SA 4.0',
        items=res), ensure_ascii=False, indent=0), encoding='utf8')
    g = sum(1 for e in res if e['kind'] == 'gear'); mt = len(res) - g
    print(f'drops: {len(loot_of)} named with loot · kept {g} gear + {mt} materials of '
          f'{len({i for v in loot_of.values() for i in v["loot"]})} items')


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2], '--offline' in sys.argv)
