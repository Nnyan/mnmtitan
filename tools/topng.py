"""Rasterise rendered SVGs to PNG with headless Microsoft Edge or Chrome.  Usage: python topng.py <out dir> [file.svg ...]"""
import json, re, subprocess, sys, tempfile, shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from topdf import BROWSER, wait_for_file


def shoot(svg: Path, scale=1):
    png = svg.with_suffix('.png')
    text = svg.read_text(encoding='utf8')
    w, h = map(int, re.search(r'width="(\d+)" height="(\d+)"', text[:600]).groups())
    html = svg.with_suffix('.shot.html')
    html.write_text(f'<html><head><meta charset="utf-8"></head><body style="margin:0">{text}</body></html>', encoding='utf8')
    try:
        for attempt in range(2):
            prof = tempfile.mkdtemp(prefix='mnm-edge-')
            png.unlink(missing_ok=True)        # so an old PNG can't pass for a new one
            try:
                subprocess.run([BROWSER, '--headless=new', '--disable-gpu', '--hide-scrollbars', f'--user-data-dir={prof}',
                                f'--window-size={w},{h}', f'--force-device-scale-factor={scale}',
                                f'--screenshot={png}', html.as_uri()], capture_output=True, timeout=180)
                if wait_for_file(png, 120):
                    return True
            except subprocess.TimeoutExpired:
                pass
            finally:
                shutil.rmtree(prof, ignore_errors=True)
        return False
    finally:
        try:
            html.unlink(missing_ok=True)
        except OSError:            # the browser can hold it a moment longer on Windows
            pass


def main(out, files):
    if not BROWSER:
        print('PNG export skipped: no Edge/Chrome/Chromium found.'); return
    out = Path(out).resolve()
    files = files or [i['file'] for i in json.loads((out / 'index.json').read_text(encoding='utf8'))]
    svgs = [out / f for f in files]
    with ThreadPoolExecutor(3) as ex:
        ok = list(ex.map(shoot, svgs))
    bad = [s.name for s, k in zip(svgs, ok) if not k]
    print(f'{sum(ok)} PNGs written' + (f'; failed: {bad}' if bad else ''))


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2:])
