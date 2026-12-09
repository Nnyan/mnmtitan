"""Polite, cached reader for any MediaWiki wiki (by default the Monsters and Memories Wiki on Miraheze).

Content from the Miraheze wiki is licensed CC BY-SA 4.0 — https://monstersandmemories.miraheze.org
"""
import json, re, time, urllib.parse, urllib.request
from pathlib import Path

API = 'https://monstersandmemories.miraheze.org/w/api.php'
PAGE_URL = 'https://monstersandmemories.miraheze.org/wiki/'
UA = 'mnmtitan/0.3 (+https://github.com/Nnyan/mnmtitan; fan map builder, runs locally)'
MAX_AGE = 7 * 86400          # refetch cached pages older than a week


def page_url(title, base=PAGE_URL):
    return base + urllib.parse.quote(title.replace(' ', '_'), safe="_'(),")


class Wiki:
    def __init__(self, cache_dir: Path, offline=False, api=API, pages=PAGE_URL):
        self.api, self.page_base = api, pages
        self.dir = Path(cache_dir); self.dir.mkdir(parents=True, exist_ok=True)
        self.file = self.dir / 'pages.json'
        self.pages = json.loads(self.file.read_text(encoding='utf8')) if self.file.exists() else {}
        self.offline = offline
        self._last = 0

    def save(self):
        self.file.write_text(json.dumps(self.pages, ensure_ascii=False), encoding='utf8')

    def _get(self, params):
        wait = 1.0 - (time.time() - self._last)        # at most one request a second
        if wait > 0:
            time.sleep(wait)
        q = urllib.parse.urlencode({**params, 'format': 'json', 'formatversion': 2, 'maxlag': 5})
        for attempt in range(4):
            try:
                req = urllib.request.Request(f'{self.api}?{q}', headers={'User-Agent': UA})
                with urllib.request.urlopen(req, timeout=60) as r:
                    self._last = time.time()
                    d = json.loads(r.read().decode('utf8'))
                if d.get('error', {}).get('code') == 'maxlag':
                    time.sleep(5 * (attempt + 1)); continue
                return d
            except Exception:
                time.sleep(3 * (attempt + 1))
        raise RuntimeError(f'wiki API unreachable: {self.api}')

    def fetch(self, titles):
        """Return {requested title: {'title': canonical, 'text': wikitext} or None}. Uses and fills the cache."""
        now = time.time()
        want = [t for t in dict.fromkeys(titles)
                if t and (t not in self.pages or (not self.offline and now - self.pages[t].get('at', 0) > MAX_AGE))]
        if not self.offline:
            for i in range(0, len(want), 50):
                chunk = want[i:i + 50]
                try:
                    d = self._get({'action': 'query', 'prop': 'revisions', 'rvprop': 'content', 'rvslots': 'main',
                                   'redirects': 1, 'titles': '|'.join(chunk)})
                except RuntimeError:
                    # Some hosts (e.g. datacenter IPs) get a bot challenge instead of the API. Keep going with
                    # whatever is cached rather than failing the build; the next run tries again.
                    print(f'  wiki: unreachable from this machine; using cached pages '
                          f'({len(self.pages)} cached, {len(want) - i} not refreshed)', flush=True)
                    self.offline = True
                    break
                q = d.get('query', {})
                alias = {}
                for k in ('normalized', 'redirects'):
                    for n in q.get(k, []):
                        alias[n['from']] = n['to']
                found = {}
                for p in q.get('pages', []):
                    if p.get('missing') or p.get('invalid'):
                        continue
                    found[p['title']] = p['revisions'][0]['slots']['main']['content']
                for t in chunk:
                    c = t
                    for _ in range(3):
                        c = alias.get(c, c)
                    self.pages[t] = {'title': c, 'text': found.get(c), 'at': now}
                print(f'  wiki: fetched {min(i + 50, len(want))}/{len(want)}', flush=True)
            if want:
                self.save()
        return {t: (self.pages[t] if self.pages.get(t, {}).get('text') else None) for t in titles}


# ---------------------------------------------------------------- wikitext helpers

def template_fields(text, name):
    """Fields of the first {{name ...}} template (top-level | splits only)."""
    m = re.search(r'\{\{\s*' + re.escape(name) + r'\b', text or '', re.I)
    if not m:
        return {}
    i, depth, start = m.end(), 1, m.end()
    while i < len(text) and depth:
        if text.startswith('{{', i):
            depth += 1; i += 2; continue
        if text.startswith('}}', i):
            depth -= 1; i += 2; continue
        i += 1
    body = text[start:i - 2]
    parts, cur, d = [], '', 0
    j = 0
    while j < len(body):
        two = body[j:j + 2]
        if two in ('{{', '[['):
            d += 1; cur += two; j += 2; continue
        if two in ('}}', ']]'):
            d -= 1; cur += two; j += 2; continue
        if body[j] == '|' and d == 0:
            parts.append(cur); cur = ''; j += 1; continue
        cur += body[j]; j += 1
    parts.append(cur)
    out = {}
    for p in parts[1:]:
        if '=' in p:
            k, v = p.split('=', 1)
            out[k.strip().lower()] = v.strip()
    return out


def links(text):
    return [l.split('|')[0].strip() for l in re.findall(r'\[\[([^\]]+)\]\]', text or '')
            if not re.match(r'(File|Image|Category):', l, re.I)]
