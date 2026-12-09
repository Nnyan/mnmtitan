"""Data sources: which sites MnM Titan reads, and one small adapter per kind of site.

The list lives in sources.json (defaults) and atlas.config.json "sources" (yours: add new ones, switch them on/off,
set keys). An entry whose id matches a default changes that default. Kinds:

  mnmatlas-git     map data (walk grids, markers, world map) from a git repository in the MnM Atlas format
  mediawiki        any MediaWiki wiki whose mob/item pages use infobox templates (names set in "templates")
  mnmwiki-partner  the monstersandmemories.wiki Partner API (needs a key from a wiki Site Admin)
  markers-url      extra map markers: a JSON file {"<zone-id>": [markers like extras/*.json]} at a URL or path

Roles: "map" (one is used), "drops" (all are merged, in list order), "markers" (all are added).
"""
import json, os, re, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

from wiki import Wiki, template_fields, links, page_url, UA, MAX_AGE
from classify import classify_wikitext, classify_partner

ROOT = Path(__file__).resolve().parent.parent
KINDS = {'mnmatlas-git': 'map', 'mediawiki': 'drops', 'mnmwiki-partner': 'drops', 'markers-url': 'markers'}


def _json(p, default):
    try:
        return json.loads(Path(p).read_text(encoding='utf-8-sig'))
    except Exception:
        return default


def load_sources(enabled_only=True):
    """Defaults from sources.json, changed/extended by atlas.config.json "sources"."""
    base = _json(ROOT / 'sources.json', {}).get('sources', [])
    mine = _json(ROOT / 'atlas.config.json', {}).get('sources', [])
    out = {s['id']: dict(s) for s in base if s.get('id')}
    order = [s['id'] for s in base if s.get('id')]
    for s in mine:
        if not s.get('id'):
            continue
        if s['id'] in out:
            out[s['id']].update(s)
        else:
            out[s['id']] = dict({'enabled': True}, **s); order.append(s['id'])
    res = []
    for i in order:
        s = out[i]
        s.setdefault('role', KINDS.get(s.get('kind'), ''))
        if s.get('kind') not in KINDS:
            s['problem'] = f"unknown kind '{s.get('kind')}'"
        if not enabled_only or (s.get('enabled', True) and 'problem' not in s):
            res.append(s)
    return res


def by_role(role, enabled_only=True):
    return [s for s in load_sources(enabled_only) if s.get('role') == role]


def cache_dir(s):
    # the Miraheze cache keeps its old place, which the server sync (build.py --wiki-sync) sends
    return ROOT / 'src' / 'wiki-cache' if s['id'] == 'miraheze' else ROOT / 'src' / 'sources' / s['id']


def credit(s):
    """One line of attribution, as HTML."""
    from html import escape
    name = escape(s.get('credit') or s.get('name') or s['id'])
    lic = escape(s.get('license') or '')
    if s.get('license_url'):
        lic = f'<a href="{escape(s["license_url"])}">{lic}</a>'
    return f'<a href="{escape(s.get("home") or s.get("url") or "#")}">{name}</a>' + (f' ({lic})' if lic else '')


# ---------------------------------------------------------------------------------------------- drops adapters
class MediaWikiDrops:
    """Named-mob loot and item infoboxes from a MediaWiki wiki."""

    def __init__(self, s, offline=False):
        self.s, self.t = s, s.get('templates') or {}
        self.w = Wiki(cache_dir(s), offline=offline or bool(s.get('offline')), api=s['api'], pages=s['pages'])

    def loot(self, mobs):
        """{mob name: {'url': page, 'items': [item names]}} for the mobs this wiki knows."""
        res = {}
        keys = self.t.get('mob_loot') or ['known_loot', 'rare_loot', 'loot']
        for n, pg in self.w.fetch(mobs).items():
            if not pg:
                continue
            f = template_fields(pg['text'], self.t.get('mob', 'Namedmobpage'))
            items = list(dict.fromkeys(l for k in keys for l in links(f.get(k, ''))))
            if items:
                res[n] = dict(url=page_url(pg['title'], self.s['pages']), items=items)
        return res

    def items(self, names, zone_titles):
        """{item name: {'name', 'url', 'kind' (None = not worth listing), 'summary', 'flags'}} for pages it has."""
        res = {}
        for n, pg in self.w.fetch(names).items():
            if not pg:
                continue
            c = classify_wikitext(pg['text'], zone_titles, pg['title'], self.t)
            kind, summary, flags = c if c else (None, '', [])
            res[n] = dict(name=pg['title'], url=page_url(pg['title'], self.s['pages']), kind=kind, summary=summary, flags=flags)
        return res


class PartnerDrops:
    """The monstersandmemories.wiki Partner API (https://monstersandmemories.wiki/api/partner/v1/docs)."""

    def __init__(self, s, offline=False):
        self.s = s
        self.key = s.get('key') or os.environ.get(s.get('key_env') or 'MNMWIKI_KEY', '')
        if not self.key:
            raise RuntimeError(f"no key (set \"key\" for source '{s['id']}' in atlas.config.json, "
                               f"or the {s.get('key_env') or 'MNMWIKI_KEY'} environment variable)")
        self.offline = offline or bool(s.get('offline'))
        self.dir = cache_dir(s); self.dir.mkdir(parents=True, exist_ok=True)
        self.file = self.dir / 'cache.json'
        self.cache = _json(self.file, {})
        self._last = 0

    def _get(self, path):
        now = time.time()
        hit = self.cache.get(path)
        if hit and (self.offline or now - hit['at'] < MAX_AGE):
            return hit['data']
        if self.offline:
            return None
        wait = 0.6 - (now - self._last)                    # the API allows 120 calls a minute
        if wait > 0:
            time.sleep(wait)
        req = urllib.request.Request(self.s['api'].rstrip('/') + '/' + path,
                                     headers={'Authorization': 'Bearer ' + self.key, 'User-Agent': UA, 'Accept': 'application/json'})
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    data = json.loads(r.read().decode('utf8'))
                break
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    data = None; break
                if e.code == 429:
                    time.sleep(int(e.headers.get('Retry-After', '10')) + 1); continue
                if e.code in (401, 403):
                    raise RuntimeError(f'key refused ({e.code})')
                time.sleep(3 * (attempt + 1))
            except Exception:
                time.sleep(3 * (attempt + 1))
        else:
            raise RuntimeError('API unreachable')
        self._last = time.time()
        self.cache[path] = dict(at=time.time(), data=data)
        return data

    def _save(self):
        self.file.write_text(json.dumps(self.cache, ensure_ascii=False), encoding='utf8')

    def loot(self, mobs):
        res = {}
        try:
            for n in mobs:
                d = self._get('npc/' + urllib.parse.quote(n, safe=''))
                if not d:
                    continue
                items = [l['name'] for l in d.get('loot') or [] if l.get('name') and l.get('lootType') != 'quest']
                if items:
                    res[n] = dict(url=d.get('url'), items=list(dict.fromkeys(items)))
        finally:
            self._save()
        return res

    def items(self, names, zone_titles):
        res = {}
        try:
            for n in names:
                d = self._get('item/' + urllib.parse.quote(n, safe=''))
                if not d:
                    continue
                c = classify_partner(d)
                kind, summary, flags = c if c else (None, '', [])
                res[n] = dict(name=d.get('name') or n, url=d.get('url'), kind=kind, summary=summary, flags=flags)
        finally:
            self._save()
        return res


DROPS = {'mediawiki': MediaWikiDrops, 'mnmwiki-partner': PartnerDrops}


def drop_adapters(offline=False, wiki_online=True, log=print):
    """Ready-to-use adapters for every enabled drops source; sources that can't start are reported and skipped."""
    res = []
    for s in by_role('drops'):
        try:
            off = offline or (s['kind'] == 'mediawiki' and not wiki_online)
            res.append((s, DROPS[s['kind']](s, off)))
        except Exception as e:
            log(f"  source '{s['id']}' skipped: {e}")
    return res


# ---------------------------------------------------------------------------------------------- markers
def fetch_markers(offline=False, log=print):
    """Download every markers-url source into src/sources/<id>/markers/<zone>.json. Returns the folders to merge."""
    dirs = []
    for s in by_role('markers'):
        d = cache_dir(s) / 'markers'
        src = s.get('url') or s.get('path') or ''
        if not offline and src:
            try:
                if re.match(r'https?://', src):
                    req = urllib.request.Request(src, headers={'User-Agent': UA})
                    with urllib.request.urlopen(req, timeout=60) as r:
                        data = json.loads(r.read().decode('utf-8-sig'))
                else:
                    data = _json((ROOT / src) if not Path(src).is_absolute() else src, None)
                if not isinstance(data, dict):
                    raise ValueError('expected {"<zone-id>": [markers]}')
                d.mkdir(parents=True, exist_ok=True)
                for old in d.glob('*.json'):
                    old.unlink()
                n = 0
                for zone, ms in data.items():
                    if re.fullmatch(r'[a-z0-9-]+', zone or '') and isinstance(ms, list):
                        good = [m for m in ms if isinstance(m, dict) and 'x' in m and 'y' in m]
                        for m in good:
                            m.setdefault('note', ''); m['note'] = (m['note'] + f' (from {s.get("name") or s["id"]})').strip()
                        (d / f'{zone}.json').write_text(json.dumps(good, ensure_ascii=False), encoding='utf8')
                        n += len(good)
                log(f"  markers from '{s['id']}': {n}")
            except Exception as e:
                log(f"  markers from '{s['id']}' not updated: {e}")
        if d.exists():
            dirs.append(d)
    return dirs


def marker_dirs():
    return [cache_dir(s) / 'markers' for s in by_role('markers') if (cache_dir(s) / 'markers').exists()]


def describe():
    """Human-readable list for build.py --sources."""
    lines = []
    for s in load_sources(enabled_only=False):
        state = 'problem: ' + s['problem'] if 'problem' in s else ('on' if s.get('enabled', True) else 'off')
        if s.get('kind') == 'mnmwiki-partner' and s.get('enabled', True) and not (s.get('key') or os.environ.get(s.get('key_env') or 'MNMWIKI_KEY')):
            state += ' (no key yet)'
        lines.append(f"  {s['id']:<12} {s.get('role', ''):<8} {s.get('kind', ''):<16} {state:<16} {s.get('name', '')}")
    return '\n'.join(lines)
