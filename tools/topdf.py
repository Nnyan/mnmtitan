"""Print-ready vector PDFs: every sheet edge to edge on Letter / A4 / 11x17 / A3, plus one atlas PDF per paper size.

Uses headless Microsoft Edge or Chrome (already on most machines).  Usage: python topdf.py <out dir> [paper ...]
"""
import json, os, re, subprocess, sys, shutil, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PAPERS = {'letter': (8.5, 11), 'a4': (8.27, 11.69), 'tabloid': (11, 17), 'a3': (11.69, 16.54)}
BROWSER = next((p for p in [r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
                            r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',
                            r'C:\Program Files\Google\Chrome\Application\chrome.exe',
                            '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
                            '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
                            shutil.which('google-chrome'), shutil.which('chromium'), shutil.which('chromium-browser'),
                            shutil.which('msedge')] if p and Path(p).exists()), None)



def wait_for_file(path, timeout):
    """Newer Edge builds hand the job to a background process and return at once, so the file shows up a little
    later. Wait until it exists and its size has stopped changing."""
    end, last = time.time() + timeout, -1
    while time.time() < end:
        size = path.stat().st_size if path.exists() else 0
        if size > 0 and size == last:
            return True
        last = size
        time.sleep(1)
    return False


CSS = """html,body{margin:0;padding:0;background:#f4ecd6;-webkit-print-color-adjust:exact;print-color-adjust:exact}
.sheet{width:100vw;height:100vh;display:flex;align-items:center;justify-content:center;overflow:hidden;break-after:page}
.sheet:last-child{break-after:auto}
.sheet svg{width:100%;height:100%}
.paper-tex{display:none}"""


def inline_svg(path):
    s = path.read_text(encoding='utf8')
    w, h = map(int, re.search(r'width="(\d+)" height="(\d+)"', s[:600]).groups())
    s = re.sub(r'<svg ([^>]*?)width="\d+" height="\d+"', r'<svg \1preserveAspectRatio="xMidYMid meet"', s, count=1)
    return s, w, h


def orient(paper, w, h):
    a, b = PAPERS[paper]
    return (max(a, b), min(a, b)) if w >= h else (min(a, b), max(a, b))


def html_for(sheets, paper):
    """sheets: list of svg Paths. Each gets its own page, turned to suit its shape."""
    css, body = [CSS], []
    for i, p in enumerate(sheets):
        svg, w, h = inline_svg(p)
        pw, ph = orient(paper, w, h)
        name = 'land' if w >= h else 'port'
        body.append(f'<div class="sheet" style="page:{name}">{svg}</div>')
    css.append('@page land{size:%gin %gin;margin:0}@page port{size:%gin %gin;margin:0}' % (*orient(paper, 2, 1), *orient(paper, 1, 2)))
    return f'<!DOCTYPE html><html><head><meta charset="utf-8"><style>{"".join(css)}</style></head><body>{"".join(body)}</body></html>'


def print_pdf(html_path, pdf_path):
    import tempfile
    for attempt in range(2):
        prof = tempfile.mkdtemp(prefix='mnm-edge-')
        tmp = Path(pdf_path).with_name('.' + Path(pdf_path).name + '.tmp.pdf')   # swapped in when complete
        tmp.unlink(missing_ok=True)
        try:
            t0 = time.time()
            subprocess.run([BROWSER, '--headless=new', '--disable-gpu', '--no-pdf-header-footer', '--print-to-pdf-no-header',
                            f'--user-data-dir={prof}', f'--print-to-pdf={tmp}', '--run-all-compositor-stages-before-draw',
                            '--virtual-time-budget=20000', html_path.as_uri()], capture_output=True, timeout=900)
            if wait_for_file(tmp, max(60, 900 - (time.time() - t0))):
                os.replace(tmp, pdf_path)
                return True
        except subprocess.TimeoutExpired:
            pass
        finally:
            shutil.rmtree(prof, ignore_errors=True)
    return False


def main(out, papers):
    if not BROWSER:
        sys.exit('PDF export needs Microsoft Edge, Google Chrome or Chromium installed.')
    out = Path(out).resolve(); pdir = out / 'print'; tmp = pdir / '_html'
    tmp.mkdir(parents=True, exist_ok=True)
    idx = json.loads((out / 'index.json').read_text(encoding='utf8'))
    sheets = [out / 'overview.svg'] + [out / r['file'] for r in sorted(idx, key=lambda r: (r['title'], r['file']))]
    every = '--all' in sys.argv

    def stale(pdf, svgs):           # only redo PDFs whose sheets changed since they were made
        return every or not pdf.exists() or any(pdf.stat().st_mtime < s.stat().st_mtime for s in svgs)
    jobs, skipped = [], 0
    for paper in papers:
        for sv in sheets:
            pdf = pdir / f'{sv.stem}.{paper}.pdf'
            if not stale(pdf, [sv]):
                skipped += 1; continue
            h = tmp / f'{sv.stem}.{paper}.html'
            h.write_text(html_for([sv], paper), encoding='utf8')
            jobs.append((h, pdf))
        pdf = pdir / f'atlas.{paper}.pdf'
        if stale(pdf, sheets):
            h = tmp / f'atlas.{paper}.html'
            h.write_text(html_for(sheets, paper), encoding='utf8')
            jobs.append((h, pdf))
        else:
            skipped += 1
    with ThreadPoolExecutor(3) as ex:
        ok = list(ex.map(lambda j: print_pdf(*j), jobs))
    shutil.rmtree(tmp, ignore_errors=True)
    bad = [j[1].name for j, k in zip(jobs, ok) if not k]
    print(f'{sum(ok)} PDFs written to {pdir}, {skipped} unchanged' + (f'; failed: {bad}' if bad else ''))


if __name__ == '__main__':
    main(sys.argv[1], [a for a in sys.argv[2:] if not a.startswith('--')] or list(PAPERS))
