"""Rasterise rendered SVGs to PNG with headless Microsoft Edge or Chrome.

Only sheets whose SVG changed since their PNG was made are redone (pass --all to redo every one). Each PNG is
written under a temporary name and swapped in, so the live site never serves a missing or half-written image.
Usage: python topng.py <out dir> [file.svg ...] [--all]
"""
import json, os, re, subprocess, sys, tempfile, shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from topdf import BROWSER, wait_for_file


def shoot(svg: Path, scale=1):
    png = svg.with_suffix('.png')
    tmp = svg.with_name(f'.{svg.stem}.shot.png')
    text = svg.read_text(encoding='utf8')
    w, h = map(int, re.search(r'width="(\d+)" height="(\d+)"', text[:600]).groups())
    html = svg.with_name(f'.{svg.stem}.shot.html')
    html.write_text(f'<html><head><meta charset="utf-8"></head><body style="margin:0">{text}</body></html>', encoding='utf8')
    try:
        for attempt in range(2):
            prof = tempfile.mkdtemp(prefix='mnm-edge-')
            tmp.unlink(missing_ok=True)
            try:
                subprocess.run([BROWSER, '--headless=new', '--disable-gpu', '--hide-scrollbars', f'--user-data-dir={prof}',
                                f'--window-size={w},{h}', f'--force-device-scale-factor={scale}',
                                f'--screenshot={tmp}', html.as_uri()], capture_output=True, timeout=180)
                if wait_for_file(tmp, 120):
                    os.replace(tmp, png)
                    return True
            except subprocess.TimeoutExpired:
                pass
            finally:
                shutil.rmtree(prof, ignore_errors=True)
        return False
    finally:
        for f in (html, tmp):
            try:
                f.unlink(missing_ok=True)
            except OSError:            # the browser can hold it a moment longer on Windows
                pass


def stale(svg: Path):
    png = svg.with_suffix('.png')
    return not png.exists() or png.stat().st_mtime < svg.stat().st_mtime


def main(out, args):
    if not BROWSER:
        print('PNG export skipped: no Edge/Chrome/Chromium found.'); return
    out = Path(out).resolve()
    every = '--all' in args
    files = [a for a in args if not a.startswith('--')]
    files = files or [i['file'] for i in json.loads((out / 'index.json').read_text(encoding='utf8'))]
    svgs = [out / f for f in files if (out / f).exists()]
    todo = [s for s in svgs if every or stale(s)]
    workers = max(1, min(5, (os.cpu_count() or 2) - 1))
    with ThreadPoolExecutor(workers) as ex:
        ok = list(ex.map(shoot, todo))
    bad = [s.name for s, k in zip(todo, ok) if not k]
    print(f'{sum(ok)} PNGs written, {len(svgs) - len(todo)} unchanged' + (f'; failed: {bad}' if bad else ''))


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2:])
