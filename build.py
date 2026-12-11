#!/usr/bin/env python3
"""Monsters & Memories hand-drawn atlas: one command to fetch data, draw every map and open the viewer.

    python build.py                  # update data, draw all maps, PNGs + PDFs, build the site
    python build.py --serve          # ...then open it in your browser at http://localhost:8000
    python build.py --update         # only rebuild if the online sources (or this project) changed
    python build.py --zones scarwood night-harbor --no-pdf    # quick redraw of a few zones
    python build.py --papers letter a4                        # only some PDF paper sizes
    python build.py --wiki-sync      # refresh the wiki cache here and push it to a server (see wiki_push)
    python build.py --sources        # list the data sources (sources.json + yours in atlas.config.json)

Output lands in ./out (open out/index.html directly, or use --serve).
Defaults can be set in atlas.config.json (written by the installer).
"""
import argparse, datetime, functools, hashlib, http.server, json, os, shutil, subprocess, sys, time, webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TOOLS = ROOT / 'tools'
sys.path.insert(0, str(TOOLS))
import sources                                # noqa: E402  (data source registry)
SRC = ROOT / 'src' / 'mnmatlas'
OUT = ROOT / 'out'
STATE = OUT / '.build-state.json'
CONFIG = ROOT / 'atlas.config.json'
LOGS = ROOT / 'logs'
WIKI_CACHE = ROOT / 'src' / 'wiki-cache' / 'pages.json'
WIKI_MAX_AGE = 7 * 86400
DEFAULTS = {'pdf': True, 'png': True, 'papers': ['letter', 'a4', 'tabloid', 'a3'], 'drops': True,
            # False on hosts the wiki won't answer (it shows datacenter IPs a bot check); they use a pushed cache
            'wiki_online': True,
            # {"target": "user@host", "key": "~/.ssh/keyfile"}: after refreshing the wiki cache, send it there
            'wiki_push': None}

LOG = None                                   # set when running unattended (--update --log)
NO_WINDOW = 0x08000000 if os.name == 'nt' else 0


def say(*a):
    msg = ' '.join(str(x) for x in a)
    stamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    if LOG:
        LOG.write(f'[{stamp}] {msg}\n'); LOG.flush()
    elif sys.stdout:
        print(msg, flush=True)


def run(*args, check=True, capture=False, **kw):
    say('>', ' '.join(str(a) for a in args))
    out = subprocess.PIPE if capture else (LOG or None)
    r = subprocess.run([str(a) for a in args], check=False, stdout=out, stderr=subprocess.STDOUT if (LOG or capture) else None,
                       text=True, creationflags=NO_WINDOW if LOG else 0, **kw)
    if check and r.returncode:
        raise SystemExit(f'Command failed ({r.returncode}): {" ".join(str(a) for a in args)}'
                         + (f'\n{r.stdout}' if capture and r.stdout else ''))
    return r


def git(*args, capture=True, check=True):
    return run('git', *args, capture=capture, check=check)


def py(script, *args):
    # the map data's date goes on the sheets, so a rebuild leaves unchanged zones byte-identical (and skips their PNGs)
    env = dict(os.environ, MNM_DATA_DATE=data_date())
    run(sys.executable, '-X', 'utf8', TOOLS / script, *args, cwd=TOOLS, env=env)


class Lock:
    """Only one build/update at a time (the daily job and an incoming wiki sync can otherwise overlap)."""
    def __init__(self):
        self.path = ROOT / '.build.lock'

    def __enter__(self):
        for _ in range(2):
            try:
                self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(self.fd, str(os.getpid()).encode())
                return self
            except FileExistsError:
                age = time.time() - self.path.stat().st_mtime
                if age > 4 * 3600:                     # left behind by a crash
                    self.path.unlink(missing_ok=True); continue
                raise SystemExit(f'Another build is running (lock {self.path}, {age / 60:.0f} min old). Try again later.')
        raise SystemExit('Could not take the build lock.')

    def __exit__(self, *a):
        self.release()

    def release(self):
        if getattr(self, 'fd', None) is not None:
            os.close(self.fd); self.fd = None
            self.path.unlink(missing_ok=True)


LOCK = Lock()


def load_json(p, default):
    try:
        return json.loads(Path(p).read_text(encoding='utf-8-sig'))   # -sig: Windows PowerShell/Notepad add a BOM
    except Exception:
        return default


def fetch_data(offline):
    if offline:
        if not SRC.exists():
            raise SystemExit(f'No data at {SRC}; run once without --offline.')
        return
    if not shutil.which('git'):
        raise SystemExit('git is needed to download the map data (https://git-scm.com/downloads).')
    maps = sources.by_role('map')
    if not maps or maps[0].get('kind') != 'mnmatlas-git':
        raise SystemExit('No map source is enabled (sources.json / atlas.config.json "sources").')
    repo = maps[0]['url']
    if (SRC / '.git').exists():
        cur = git('-C', SRC, 'remote', 'get-url', 'origin', check=False).stdout.strip()
        if cur and cur != repo:
            say(f'Map source changed to {repo}: downloading it fresh.')
            shutil.rmtree(SRC, ignore_errors=True)
    if not (SRC / '.git').exists():
        if SRC.exists():
            shutil.rmtree(SRC)
        SRC.parent.mkdir(parents=True, exist_ok=True)
        # only the data folder is needed (the painted tiles are ~900 MB and are not used)
        git('clone', '--depth', '1', '--filter=blob:none', '--sparse', repo, SRC)
        git('-C', SRC, 'sparse-checkout', 'set', 'data')
    else:
        # always match the latest published data exactly (shallow clone: fetch + hard reset is the reliable way)
        git('-C', SRC, 'fetch', '--depth', '1', 'origin')
        git('-C', SRC, 'reset', '--hard', 'FETCH_HEAD')


def markers_hash():
    h = hashlib.sha256()
    for d in sources.marker_dirs():
        for p in sorted(d.glob('*.json')):
            h.update(str(p.relative_to(ROOT)).encode()); h.update(p.read_bytes())
    return h.hexdigest()[:16]


_DATE = {}


def data_date():
    if 'd' not in _DATE:
        _DATE['d'] = data_commit()[1] if (SRC / '.git').exists() else ''
    return _DATE['d']


def data_commit():
    r = git('-C', SRC, 'log', '-1', '--format=%H %cI', check=False)
    parts = (r.stdout or '').split()
    return (parts + ['', ''])[:2]


def code_hash():
    h = hashlib.sha256()
    # everything that shapes the output: scripts, page templates (tools/topo-preview/), hand data and fonts
    files = [ROOT / 'build.py', ROOT / 'sources.json', *(ROOT / 'extras').glob('*.json'), *(ROOT / 'fonts').glob('*'),
             *(p for p in TOOLS.rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.pyc')]
    for p in sorted(files):
        h.update(p.relative_to(ROOT).as_posix().encode()); h.update(p.read_bytes())
    return h.hexdigest()[:16]


def wiki_stale():
    pages = load_json(WIKI_CACHE, {})
    if not pages:
        return True
    now = time.time()
    return any(now - v.get('at', 0) > WIKI_MAX_AGE for v in pages.values())


def drops_flags(a, cfg):
    return (['--offline'] if getattr(a, 'offline', False) else []) + ([] if cfg['wiki_online'] else ['--wiki-offline'])


def wiki_needs_refresh(cfg):
    if cfg['wiki_online']:
        return wiki_stale()
    # offline host: refresh when a newer cache has been pushed in than the drop table was built from
    drops = OUT / 'drops.json'
    return WIKI_CACHE.exists() and (not drops.exists() or WIKI_CACHE.stat().st_mtime > drops.stat().st_mtime)


def push_wiki(cfg):
    p = cfg.get('wiki_push')
    if not p or not WIKI_CACHE.exists():
        return
    key = os.path.expanduser(p.get('key', ''))
    say(f'Sending the wiki cache to {p["target"]}.')
    with open(WIKI_CACHE, 'rb') as f:
        r = run('ssh', *(['-i', key] if key else []), '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
                '-o', 'ConnectTimeout=30', '-o', 'StrictHostKeyChecking=accept-new', p['target'], check=False, stdin=f)
    say('Wiki cache sent.' if r.returncode == 0 else f'Sending the wiki cache failed ({r.returncode}).')
    return r.returncode == 0


def self_update():
    """If this project was installed from a git repository, pull its latest code."""
    if not (ROOT / '.git').exists() or not shutil.which('git'):
        return False
    before = git('-C', ROOT, 'rev-parse', 'HEAD', check=False).stdout.strip()
    r = git('-C', ROOT, 'pull', '--ff-only', check=False)
    if r.returncode:
        say('Could not update the project code (local changes?):', (r.stdout or '').strip()[:300])
        return False
    after = git('-C', ROOT, 'rev-parse', 'HEAD', check=False).stdout.strip()
    if before != after:
        say(f'Project code updated {before[:7]} -> {after[:7]}')
    return before != after


def upgrade_packages():
    req = ROOT / 'requirements.txt'
    r = run(sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check', '-q', '--upgrade', '-r', req, check=False)
    if r.returncode:
        say('Package upgrade failed; keeping the installed versions.')


def build(a, cfg):
    if not getattr(a, 'fetched', False):
        fetch_data(a.offline)
    OUT.mkdir(exist_ok=True)
    (OUT / 'fonts').mkdir(exist_ok=True)
    for f in (ROOT / 'fonts').glob('*.sub.woff2'):
        shutil.copy(f, OUT / 'fonts' / f.name)
    for lic in ('OFL-Kalam.txt', 'OFL-Inter.txt'):
        shutil.copy(ROOT / 'fonts' / lic, OUT / 'fonts')
    if not getattr(a, 'fetched', False):
        sources.fetch_markers(offline=a.offline, log=say)
    py('zones_meta.py', SRC, OUT)
    py('render.py', SRC, OUT, *a.zones)
    py('topo.py', SRC, OUT, '--site', *a.zones)   # topographic sheets: the zone pages of every zone this style can draw
    py('overview.py', SRC, OUT)
    if cfg['drops']:
        py('drops.py', SRC, OUT, *drops_flags(a, cfg))
    if cfg['png']:
        py('topng.py', OUT)
        py('topng.py', OUT, 'overview.svg')
    if cfg['pdf']:
        py('topdf.py', OUT, *cfg['papers'])
    write_state()
    py('site.py', OUT)


def write_state(built=True, **extra):
    """Record what the atlas was built from. built=False only notes that a check ran."""
    now = datetime.datetime.now().isoformat(timespec='seconds')
    st = load_json(STATE, {})
    if built:
        commit, date = data_commit()
        st.update(data_commit=commit, data_date=date, code=code_hash(), markers=markers_hash(), built_at=now)
    st.update(checked_at=now, **extra)
    OUT.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(st, indent=1), encoding='utf8')


def update(a, cfg):
    """Check every online source; rebuild only what changed."""
    say('Checking for updates...')
    code_changed = self_update()
    if code_changed and not a.no_restart:
        # restart with the new code so the rest of the check uses it
        say('Restarting with the updated code.')
        LOCK.release()                      # the restarted process takes it again
        os.execv(sys.executable, [sys.executable, str(ROOT / 'build.py'), *sys.argv[1:], '--no-restart'])
    st = load_json(STATE, {})
    if not st.get('last_pip') or time.time() - st.get('last_pip', 0) > 7 * 86400:
        upgrade_packages()
        write_state(built=False, last_pip=time.time())
    old = st.get('data_commit')
    fetch_data(False)
    _DATE.clear()                           # the data may have just changed
    sources.fetch_markers(log=say)
    new, date = data_commit()
    changed = (not STATE.exists() or new != old or st.get('code') != code_hash()
               or st.get('markers', markers_hash()) != markers_hash() or not (OUT / 'index.html').exists())
    if changed:
        say(f'New map data ({(old or "none")[:7]} -> {new[:7]}, published {date}) or new code: full rebuild.')
        a.fetched = True                    # data already fetched above; wiki cache refreshes itself if stale
        build(a, cfg)
        push_wiki(cfg)
        say('Update finished: atlas rebuilt.')
        return
    if cfg['drops'] and wiki_needs_refresh(cfg):
        say('Wiki pages are over a week old: refreshing drops and search.' if cfg['wiki_online']
            else 'A newer wiki cache was received: refreshing drops and search.')
        py('drops.py', SRC, OUT, *drops_flags(a, cfg))
        write_state()
        py('site.py', OUT)
        push_wiki(cfg)
        say('Update finished: drops and search refreshed.')
        return
    write_state(built=False)
    py('site.py', OUT)                      # cheap: refreshes the "last checked" note on the index page
    say(f'Up to date (map data {new[:7]}, published {date}).')


def serve(port):
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(OUT))
    httpd = http.server.ThreadingHTTPServer(('127.0.0.1', port), handler)
    url = f'http://localhost:{port}/index.html'
    print(f'Serving the atlas at {url}  (Ctrl+C to stop)')
    webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


def main():
    global LOG
    cfg = {**DEFAULTS, **load_json(CONFIG, {})}
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--zones', nargs='*', default=[], help='only redraw these zone ids')
    ap.add_argument('--papers', nargs='*', help='PDF paper sizes (letter a4 tabloid a3)')
    ap.add_argument('--no-pdf', action='store_true', help='skip PDF export')
    ap.add_argument('--no-png', action='store_true', help='skip PNG export')
    ap.add_argument('--no-drops', action='store_true', help='skip the wiki drop table (item search)')
    ap.add_argument('--offline', action='store_true', help="don't update the map data or wiki cache")
    ap.add_argument('--update', action='store_true', help='check the online sources and rebuild only if something changed')
    ap.add_argument('--log', action='store_true', help='write output to logs/update.log (used by the scheduled task)')
    ap.add_argument('--sources', action='store_true', help='list the data sources and exit')
    ap.add_argument('--wiki-sync', action='store_true', help='refresh the wiki cache (if a week old) and push it (wiki_push)')
    ap.add_argument('--no-restart', action='store_true', help=argparse.SUPPRESS)
    ap.add_argument('--serve', action='store_true', help='open the atlas in a browser when done')
    ap.add_argument('--serve-only', action='store_true', help="just serve what's already built")
    ap.add_argument('--port', type=int, default=8000)
    a = ap.parse_args()
    if a.sources:
        print('Data sources (sources.json, changed/extended by "sources" in atlas.config.json):')
        print(sources.describe())
        return
    if a.serve_only:
        return serve(a.port)
    if a.no_pdf: cfg['pdf'] = False
    if a.no_png: cfg['png'] = False
    if a.no_drops: cfg['drops'] = False
    if a.papers: cfg['papers'] = a.papers
    if a.log or sys.stdout is None:          # pythonw / scheduled task: no console
        LOGS.mkdir(exist_ok=True)
        lf = LOGS / 'update.log'
        if lf.exists() and lf.stat().st_size > 2_000_000:
            lf.replace(LOGS / 'update.old.log')
        LOG = open(lf, 'a', encoding='utf8')
    try:
        with LOCK:
            if a.wiki_sync:
                if not cfg.get('wiki_push'):
                    raise SystemExit('Set "wiki_push" in atlas.config.json first.')
                if wiki_stale():
                    say('Refreshing the wiki cache.')
                    py('drops.py', SRC, OUT)
                    py('site.py', OUT)
                if not push_wiki(cfg):
                    raise SystemExit(1)
            elif a.update:
                update(a, cfg)
            else:
                build(a, cfg)
                say(f'\nDone. Open {OUT / "index.html"}')
        if a.serve and not (a.update or a.wiki_sync):
            serve(a.port)        # outside the lock: serving runs until you stop it
    except SystemExit as e:
        if LOG and e.code not in (0, None):
            say('ERROR:', e.code)
        raise
    except Exception as e:
        say('ERROR:', repr(e))
        raise


if __name__ == '__main__':
    main()
