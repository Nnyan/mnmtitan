"""Decide which drops are worth listing: gear with stats (or magic / an effect) and hard-to-get crafting materials.
Vendor fodder, quest items and food are left out. One function per kind of source data."""
import re

from wiki import template_fields, links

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
NOT_MATERIAL_TEXT = ('snack', 'drink', 'meal', 'turn in', 'turn this in', 'quest', 'unlock')


def num(v):
    m = re.match(r'\s*([+-]?\d+(\.\d+)?)', str(v or ''))
    return float(m.group(1)) if m else 0.0


def yes(v):
    return str(v or '').strip().lower() in ('true', 'yes', '1', 'y')


def stat_text(stats):
    return ' '.join(f"{LABEL.get(k, k.upper())}{'+' if v > 0 and k != 'ac' else ' ' if k == 'ac' else ''}{v:g}"
                    for k, v in stats.items())


def material(name, sold, n_sources, text=''):
    if sold or QUESTY.search(name) or not MATERIAL.search(name) or any(w in text.lower() for w in NOT_MATERIAL_TEXT):
        return False
    return 0 < n_sources <= 8


def classify_wikitext(text, zone_titles, title='', templates=None):
    """MediaWiki item page (ItemBox / Itempage templates). Returns (kind, summary, flags) or None."""
    t = templates or {}
    ib = template_fields(text, t.get('item', 'ItemBox'))
    ip = template_fields(text, t.get('item_page', 'Itempage'))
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
        bits.append(stat_text(stats))
        if effect:
            bits.append('Effect: ' + effect[:40])
        return 'gear', ' · '.join(b for b in bits if b), flags
    name = title or ib.get('item_name') or ''
    sold = links(ip.get('soldby', '')) or ip.get('soldby', '').strip()
    sources = [l for l in links(ip.get('dropsfrom', '')) if l not in zone_titles]
    if ib.get('container') or not material(name, sold, len(sources), ib.get('item_stats', '') + ' ' + ip.get('notes', '')):
        return None
    used = any(ip.get(k, '').strip() for k in ('recipes', 'crafting_recipe'))
    return 'material', ('Crafting material' if used else 'Rare material') + \
        f' · drops from {len(sources)} mob' + ('s' if len(sources) > 1 else ''), flags


NUM_KEY = {'damage': 'dmg', 'dmg': 'dmg', 'delay': 'delay', 'hp regen': 'hp_regen', 'mana regen': 'mana_regen',
           'spell haste': 'spell_haste', 'ranged haste': 'ranged_haste', 'magic': 'mr', 'fire': 'fr', 'cold': 'cr',
           'disease': 'dr', 'poison': 'pr', 'electric': 'er', 'corruption': 'cor'}


def classify_partner(item):
    """monstersandmemories.wiki Partner API /item record. Returns (kind, summary, flags) or None."""
    if not item:
        return None
    flags = [f.upper() for f in item.get('flags') or []]
    nums = {}
    for k, v in (item.get('numbers') or {}).items():
        key = NUM_KEY.get(k.strip().lower(), k.strip().lower())
        if isinstance(v, (int, float)) and v:
            nums[key] = float(v)
    dmg, delay = nums.pop('dmg', 0), nums.pop('delay', 0)
    stats = {k: nums[k] for k in STATS if k in nums} | {k: v for k, v in nums.items() if k not in STATS}
    slot = ' '.join(s.title() for s in (item.get('slot') or []) if s)
    effects = [e for e in item.get('effects') or [] if e]
    magic = 'MAGIC' in flags
    if slot or item.get('gear'):
        if not (stats or dmg or magic or effects):
            return None
        bits = [slot.replace('Primary Secondary', 'Primary/Secondary') or 'Gear']
        if dmg:
            sk = SKILL.get((item.get('skill') or '').upper(), item.get('skill') or '')
            bits.append(f'{sk} {dmg:g}/{delay:g}'.strip())
        bits.append(stat_text(stats))
        if effects:
            bits.append('Effect: ' + effects[0][:40])
        return 'gear', ' · '.join(b for b in bits if b), flags
    sources = item.get('droppedBy') or []
    if not material(item.get('name', ''), item.get('soldBy'), len(sources), (item.get('description') or '') + ' ' + (item.get('stats') or '')):
        return None
    if any(q.get('relation') in ('needed', 'reward') for q in item.get('quests') or []):
        return None
    return 'material', f'Rare material · drops from {len(sources)} mob' + ('s' if len(sources) > 1 else ''), flags
