#!/usr/bin/env python3
"""Server side of `build.py --wiki-sync`: receives a wiki cache on stdin and refreshes drops and search.

Meant to be the forced command of a restricted SSH key, so the key can do nothing else:

    command="/path/.venv/bin/python /path/tools/receive_wiki_cache.py",restrict ssh-ed25519 AAAA... wiki-sync
"""
import json, os, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / 'src' / 'wiki-cache' / 'pages.json'
LIMIT = 64 * 1024 * 1024

data = sys.stdin.buffer.read(LIMIT + 1)
if len(data) > LIMIT:
    sys.exit('rejected: larger than 64 MB')
try:
    pages = json.loads(data.decode('utf8'))
    assert isinstance(pages, dict) and len(pages) >= 100
    assert all(isinstance(v, dict) and 'at' in v for v in pages.values())
except Exception:
    sys.exit('rejected: not a wiki cache')
old = json.loads(CACHE.read_text(encoding='utf8')) if CACHE.exists() else {}
if old and max(v.get('at', 0) for v in pages.values()) < max(v.get('at', 0) for v in old.values()):
    sys.exit('rejected: older than the cache already here')
CACHE.parent.mkdir(parents=True, exist_ok=True)
tmp = CACHE.with_suffix('.tmp')
tmp.write_bytes(data)
os.replace(tmp, CACHE)
print(f'received {len(pages)} wiki pages; refreshing drops and search')
r = subprocess.run([sys.executable, str(ROOT / 'build.py'), '--update', '--log'], cwd=ROOT)
sys.exit(r.returncode)
