"""Build the browsable atlas: index, zone pages (inline SVG, layer toggles, pan/zoom, jump-to), search and item list.

Everything is static and works from disk (file://) or any web server.  Usage: python site.py <out dir>
"""
import json, re, time
import sys
from pathlib import Path
from html import escape

STAMP = time.strftime('%Y%m%d%H%M%S')
import sources as data_sources
from fsutil import write_atomic, safe_url


def credits(drop_sources):
    """Attribution for every source the atlas was built from, generated from sources.json + atlas.config.json."""
    maps = data_sources.by_role('map')
    marks = [s for s in data_sources.by_role('markers') if (data_sources.cache_dir(s) / 'markers').exists()]
    bits = []
    if maps:
        bits.append('Terrain and markers: ' + data_sources.credit(maps[0]) + '.')
    if marks:
        bits.append('Extra markers: ' + ', '.join(data_sources.credit(s) for s in marks) + '.')
    if drop_sources:
        bits.append('Item and drop data: ' + ', '.join(data_sources.credit(s) for s in drop_sources)
                    + ', filtered to stat gear and rare materials.')
    return ' '.join(bits)

# layer id -> (label, on by default)
LAYERS = [
    ('places', 'Place names', True), ('camp', 'Mob camps', True), ('levels', 'Camp levels', True),
    ('named', 'Named mobs', True), ('names', 'Named labels', True), ('outliers', 'Outlier flags', True),
    ('danger', 'Hazards', True), ('npc', 'NPCs & vendors', True), ('service', 'Services', True),
    ('misc', 'Secrets', True), ('travel', 'Teleporters & stairs', True), ('exits', 'Exits', True),
    ('portals', 'Portals & Exodus', True), ('grid', 'Grid', True), ('coords', 'Game coordinates', True), ('compass', 'Compass', True), ('legend', 'Legend', True),
]
PRESETS = {
    'All': [l for l, _, _ in LAYERS],
    'Clean': ['exits', 'grid', 'coords', 'compass'],
    'Hunting': ['camp', 'levels', 'named', 'names', 'outliers', 'danger', 'exits', 'portals', 'grid', 'compass', 'legend'],
    'Town': ['places', 'npc', 'service', 'travel', 'exits', 'portals', 'grid', 'compass', 'legend'],
}

CSS = """
@font-face{font-family:Kalam;src:url(fonts/Kalam-Regular.sub.woff2) format('woff2')}
@font-face{font-family:Kalam;font-weight:700;src:url(fonts/Kalam-Bold.sub.woff2) format('woff2')}
*{box-sizing:border-box}
body{margin:0;background:#f4ecd6;color:#3f362b;font-family:Kalam,'Segoe Print',cursive}
header{padding:10px 20px;border-bottom:2px solid #3f362b;display:flex;gap:16px;align-items:center;flex-wrap:wrap;position:relative;z-index:5}
h1{margin:0;font-size:30px} a{color:#7a2a1a}
.tabs a{display:inline-block;padding:2px 12px;margin:2px 4px 2px 0;border:2px solid #7a2a1a;border-radius:16px;text-decoration:none}
.tabs a.on{background:#7a2a1a;color:#fff}
.meta{font-weight:700;color:#7a2a1a}
.pill{display:inline-block;color:#fff;border-radius:12px;padding:0 9px;margin-left:4px;font-size:14px;font-weight:700}
.W{background:#2d3a9e}.D{background:#2f7d32}.E{background:#b8860b}
.btn{border:2px solid #7a2a1a;border-radius:16px;padding:1px 11px;background:#fffaf0;color:#7a2a1a;font:inherit;cursor:pointer}
.btn.on{background:#7a2a1a;color:#fff}
#view{overflow:hidden;height:calc(100vh - 110px);cursor:grab;position:relative;touch-action:none}
#view>svg{position:absolute;left:0;top:0;user-select:none}
.hint{font-size:14px;color:#8a7d62}
.search{position:relative}
.search input{font:inherit;font-size:17px;padding:3px 12px;width:330px;border:2px solid #3f362b;border-radius:18px;background:#fffaf0}
.results{position:absolute;top:38px;left:0;width:560px;max-height:70vh;overflow:auto;background:#fffaf0;border:2px solid #3f362b;
 border-radius:10px;box-shadow:0 6px 20px #0003;display:none;z-index:20}
.results a{display:block;padding:5px 12px;text-decoration:none;color:#3f362b;border-bottom:1px solid #e7dcc1}
.results a:hover,.results a.sel{background:#efe2c2}
.results .k{display:inline-block;min-width:92px;font-size:13px;font-weight:700;color:#fff;border-radius:9px;padding:0 7px;margin-right:6px;text-align:center}
.results .s{font-size:13px;color:#8a7d62;display:block;margin-left:104px}
.results .drop{font-size:13px;padding:2px 12px 2px 116px}
.layers{position:absolute;right:14px;top:120px;z-index:6;background:#fffaf0ee;border:2px solid #3f362b;border-radius:10px;padding:8px 12px;
 font-size:15px;max-height:calc(100vh - 140px);overflow:auto}
.layers h3{margin:0 0 4px;font-size:17px;cursor:pointer}
.layers label{display:block;white-space:nowrap}
.layers.closed .body{display:none}
.layers .pre{margin:4px 0 6px}
table{border-collapse:collapse;margin:16px 20px;font-size:17px}
td,th{padding:4px 12px;border-bottom:1px solid #cfc3a6;text-align:left;vertical-align:top}
th{font-size:15px;color:#8a7d62;position:sticky;top:0;background:#f4ecd6}
.ov{display:inline-block;margin:16px 20px 0;font-size:21px;font-weight:700}
.credit{font-size:13px;color:#8a7d62;margin:6px 20px 24px}
@keyframes pulse{0%{r:18;opacity:1}100%{r:70;opacity:0}}
.findring{fill:none;stroke:#e0251b;stroke-width:6;animation:pulse 1.2s ease-out 6}
.finddot{fill:none;stroke:#e0251b;stroke-width:4}
@media (max-width:760px){
 header{padding:6px 10px;gap:6px 10px} h1{font-size:21px} h1 small{display:block;font-size:13px}
 .meta,.hint,header>a{font-size:14px} .tabs a{padding:0 8px;font-size:14px} .btn{padding:0 9px}
 .search{flex:1 1 100%} .search input{width:100%} .results{width:calc(100vw - 20px)}
 .layers{top:auto;bottom:10px;right:10px;max-height:60vh} table{font-size:15px;margin:10px 8px} td,th{padding:3px 6px}
}
@page{margin:0}
@media print{
 html,body{background:#f4ecd6;-webkit-print-color-adjust:exact;print-color-adjust:exact}
 header,.noprint,.layers{display:none!important}
 #view{height:100vh;width:100vw;overflow:hidden;position:static}
 #view>svg{position:static!important;width:100vw!important;height:100vh!important}
}
"""
CSS += ''.join(f'.hide-{l} .L-{l}{{display:none}}' for l, _, _ in LAYERS)

KIND_COL = {'Mob camp': '#c0392b', 'Named mob': '#7d3c98', 'Item': '#9a6b12', 'Material': '#4f7f73', 'Zone': '#3f362b',
            'Place': '#5a4630', 'Exit': '#7a2a1a', 'Portal': '#2d3a9e', 'Teleporter': '#1f7a7a'}

SEARCH_JS = r"""
(function(){
const D=window.MNM_SEARCH||[],box=document.querySelector('.search input'),res=document.querySelector('.results');
if(!box)return;
const col=%COL%,norm=s=>s.toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g,'');
D.forEach(e=>e.h=norm(e[1]+' '+(e[4]||'')+' '+e[0]));
let sel=-1;
function esc(s){return String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
function run(){
 const q=norm(box.value.trim());if(q.length<2){res.style.display='none';return}
 const words=q.split(/\s+/),hits=[];
 for(const e of D){if(words.every(w=>e.h.includes(w))){const n=norm(e[1]);hits.push([n===q?0:n.startsWith(q)?1:n.includes(q)?2:3,e]);if(hits.length>600)break}}
 hits.sort((a,b)=>a[0]-b[0]||a[1][1].localeCompare(b[1][1]));
 res.innerHTML=hits.slice(0,40).map(([_,e])=>{
  const c=col[e[0]]||'#6b6b6b',drops=(e[5]||[]).map(d=>`<a class="drop" href="${esc(d[1])}">↳ dropped by ${esc(d[0])}</a>`).join('');
  return `<a href="${esc(e[3])}"><span class="k" style="background:${c}">${esc(e[0])}</span>${esc(e[1])}<span class="s">${esc(e[2])}</span></a>${drops}`}).join('')
  ||'<a>No matches</a>';
 res.style.display='block';sel=-1}
box.addEventListener('input',run);box.addEventListener('focus',run);
box.addEventListener('keydown',ev=>{const L=[...res.querySelectorAll('a[href]')];
 if(ev.key==='ArrowDown'||ev.key==='ArrowUp'){ev.preventDefault();sel=Math.max(0,Math.min(L.length-1,sel+(ev.key==='ArrowDown'?1:-1)));
  L.forEach((a,i)=>a.classList.toggle('sel',i===sel));L[sel]&&L[sel].scrollIntoView({block:'nearest'})}
 if(ev.key==='Enter'){const a=L[Math.max(sel,0)];if(a)location.href=a.href}
 if(ev.key==='Escape'){res.style.display='none';box.blur()}});
res.addEventListener('click',ev=>{const a=ev.target.closest('a[href]');if(a){res.style.display='none'}});
document.addEventListener('click',ev=>{if(!ev.target.closest('.search'))res.style.display='none'});
document.addEventListener('keydown',ev=>{if(ev.key==='/'&&document.activeElement!==box){ev.preventDefault();box.focus()}});
})();
""".replace('%COL%', json.dumps(KIND_COL))

VIEWER_JS = r"""
(function(){
const v=document.getElementById('view'),sv=v.querySelector('svg');if(!sv)return;
const vb=sv.viewBox.baseVal,NW=vb.width,NH=vb.height;let s=1,x=0,y=0,drag=null;
sv.removeAttribute('width');sv.removeAttribute('height');
// the map fills whatever is left below the header (which wraps to more lines on a phone)
function size(){v.style.height=Math.max(240,innerHeight-v.getBoundingClientRect().top-2)+'px'}
size();addEventListener('resize',size);
function fitScale(){return Math.min(v.clientWidth/NW,v.clientHeight/NH)}
function ap(){sv.style.width=(NW*s)+'px';sv.style.height=(NH*s)+'px';sv.style.left=x+'px';sv.style.top=y+'px'}
const box=(v.dataset.box||'').split(',').map(Number);
function fitv(){const cw=v.clientWidth,ch=v.clientHeight;
 if(innerWidth<760&&box.length===4&&box[2]){       // phone: fill the screen with the map itself, legend to the right
  const pad=50;s=Math.min(cw/(box[2]+2*pad),ch/(box[3]+2*pad));x=(cw-box[2]*s)/2-box[0]*s;y=Math.max(4,(ch-box[3]*s)/2)-box[1]*s;return ap()}
 s=fitScale();x=(cw-NW*s)/2;y=0;ap()}
function zoomAt(mx,my,k){const n=Math.min(8,Math.max(fitScale()*.5,s*k));k=n/s;x=mx-(mx-x)*k;y=my-(my-y)*k;s=n;ap()}
v.addEventListener('wheel',e=>{e.preventDefault();const r=v.getBoundingClientRect();zoomAt(e.clientX-r.left,e.clientY-r.top,e.deltaY<0?1.15:1/1.15)},{passive:false});
// one finger / mouse drags; two fingers pinch-zoom
const pts=new Map();let pinch=null;
function mid(){const [a,b]=[...pts.values()],r=v.getBoundingClientRect();return [(a[0]+b[0])/2-r.left,(a[1]+b[1])/2-r.top,Math.hypot(a[0]-b[0],a[1]-b[1])]}
v.addEventListener('pointerdown',e=>{if(e.target.closest('a'))return;pts.set(e.pointerId,[e.clientX,e.clientY]);v.setPointerCapture(e.pointerId);
 if(pts.size===2){pinch=mid();drag=null}else{drag=[e.clientX-x,e.clientY-y];v.style.cursor='grabbing'}});
v.addEventListener('pointermove',e=>{if(!pts.has(e.pointerId))return;pts.set(e.pointerId,[e.clientX,e.clientY]);
 if(pinch&&pts.size===2){const m=mid();x+=m[0]-pinch[0];y+=m[1]-pinch[1];zoomAt(m[0],m[1],m[2]/(pinch[2]||1));pinch=m}
 else if(drag){x=e.clientX-drag[0];y=e.clientY-drag[1];ap()}});
function up(e){pts.delete(e.pointerId);pinch=null;if(pts.size===1){const p=[...pts.values()][0];drag=[p[0]-x,p[1]-y]}else drag=null;v.style.cursor=''}
v.addEventListener('pointerup',up);v.addEventListener('pointercancel',up);v.addEventListener('dblclick',fitv);
document.querySelectorAll('[data-zoom]').forEach(b=>b.onclick=()=>{const k=+b.dataset.zoom;if(!k)return fitv();zoomAt(v.clientWidth/2,v.clientHeight/2,k)});
// layers (remembered between pages)
const key='mnm-layers',LP=document.querySelector('.layers');
let hidden=new Set(JSON.parse(localStorage.getItem(key)||'[]'));
function applyLayers(){[...sv.classList].filter(c=>c.startsWith('hide-')).forEach(c=>sv.classList.remove(c));
 hidden.forEach(l=>sv.classList.add('hide-'+l));localStorage.setItem(key,JSON.stringify([...hidden]));
 LP&&LP.querySelectorAll('input[data-layer]').forEach(i=>i.checked=!hidden.has(i.dataset.layer))}
if(LP){LP.querySelectorAll('input[data-layer]').forEach(i=>i.onchange=()=>{i.checked?hidden.delete(i.dataset.layer):hidden.add(i.dataset.layer);applyLayers()});
 LP.querySelectorAll('[data-preset]').forEach(b=>b.onclick=()=>{const on=new Set(b.dataset.preset.split(','));
  hidden=new Set(%ALL%.filter(l=>!on.has(l)));applyLayers()});
 LP.querySelector('h3').onclick=()=>LP.classList.toggle('closed');
 if(innerWidth<1100)LP.classList.add('closed')}
applyLayers();
// jump to a spot: #find=x,y,layer
function jump(){const m=location.hash.match(/find=([\d.]+),([\d.]+)(?:,(\w+))?/);fitv();if(!m)return;
 const fx=+m[1],fy=+m[2];if(m[3]&&hidden.has(m[3])){hidden.delete(m[3]);applyLayers()}
 s=Math.max(s,Math.min(1.3,v.clientWidth/700));x=v.clientWidth/2-fx*s;y=v.clientHeight/2-fy*s;ap();
 sv.querySelectorAll('.findmark').forEach(n=>n.remove());
 const ns='http://www.w3.org/2000/svg',g=document.createElementNS(ns,'g');g.setAttribute('class','findmark');
 for(const [c,r] of [['findring',18],['finddot',26]]){const k=document.createElementNS(ns,'circle');k.setAttribute('cx',fx);k.setAttribute('cy',fy);k.setAttribute('r',r);k.setAttribute('class',c);g.appendChild(k)}
 sv.appendChild(g)}
addEventListener('hashchange',jump);jump();
addEventListener('beforeprint',()=>{sv.style.cssText=''});addEventListener('afterprint',ap);
})();
""".replace('%ALL%', json.dumps([l for l, _, _ in LAYERS]))


FONT_FACE = re.compile(r"@font-face\{[^}]*\}")


def inline_svg(p):
    # the page's own CSS loads the font; the copy embedded for stand-alone SVG/PNG/PDF use is dead weight here
    return FONT_FACE.sub('', p.read_text(encoding='utf8'))


def pills(z):
    ks = sorted({p['kind'] for p in z.get('portals', [])}, key=['wizard', 'druid', 'exodus'].index)
    lab = {'wizard': ('W', 'Wizard portal'), 'druid': ('D', 'Druid ring'), 'exodus': ('E', 'Exodus')}
    return ''.join(f'<span class="pill {lab[k][0]}" title="{lab[k][1]}">{lab[k][0]}</span>' for k in ks)


SEARCHBOX = ('<div class="search noprint"><input type="search" placeholder="Search mobs, NPCs, vendors, items, places…  ( / )" '
             'autocomplete="off" aria-label="Search the atlas"><div class="results"></div></div>')


def page(title, head, body, viewer=False):
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{escape(title)}</title><style>{CSS}</style></head><body><header>{head}{SEARCHBOX}</header>{body}'
            f'<script src="search-index.js?v={STAMP}"></script><script>{SEARCH_JS}</script>'
            f'{"<script>" + VIEWER_JS + "</script>" if viewer else ""}</body></html>')


PAPERS = (('letter', 'Letter'), ('a4', 'A4'), ('tabloid', '11×17'), ('a3', 'A3'))
OUT_DIR = Path('.')


def pdf_links(stem):
    """Links to the print PDFs that actually exist (a build with PDFs switched off has none)."""
    return [(k, lab) for k, lab in PAPERS if (OUT_DIR / 'print' / f'{stem}.{k}.pdf').exists()]


def tools_bar(stem):
    pdfs = ''.join(f'<a href="print/{stem}.{k}.pdf">{lab}</a>' for k, lab in pdf_links(stem))
    png = f' <a href="{stem}.png">PNG</a>' if (OUT_DIR / f'{stem}.png').exists() else ''
    return ('<span class="noprint"><button class="btn" data-zoom="1.4">+</button> <button class="btn" data-zoom="0.7">−</button> '
            '<button class="btn" data-zoom="0">fit</button> <button class="btn" onclick="print()">print</button></span>'
            + (f'<span class="tabs">PDF: {pdfs}</span>' if pdfs else '') + f'<a href="{stem}.svg">SVG</a>{png}')


def atlas_pdfs():
    ks = pdf_links('atlas')
    if not ks:
        return ''
    (k0, lab0), rest = ks[0], ks[1:]
    more = ' · '.join(f'<a href="print/atlas.{k}.pdf">{lab}</a>' for k, lab in rest)
    return (f'<a class="ov" href="print/atlas.{k0}.pdf">⎙ Whole atlas PDF ({lab0})</a>'
            + (f' <span class="hint">also {more}</span>' if more else ''))


def layer_panel(svg_text):
    present = set(re.findall(r'L-([a-z]+)', svg_text))
    rows = ''.join(f'<label><input type="checkbox" data-layer="{l}" checked> {escape(lab)}</label>'
                   for l, lab, _ in LAYERS if l in present)
    pre = ' '.join(f'<button class="btn" data-preset="{",".join(v)}">{k}</button>' for k, v in PRESETS.items())
    return f'<div class="layers noprint"><h3>☰ Layers</h3><div class="body"><div class="pre">{pre}</div>{rows}</div></div>'


_FIND = {}


def find_xy(idx, d):
    if not _FIND:
        for r in idx:
            for f in r.get('finds', []):
                if f.get('id'):
                    _FIND[(Path(r['file']).stem, f['id'])] = f
    f = _FIND.get((d.get('sheet'), d.get('id')))
    return f"{f['x']},{f['y']},named" if f else ''


def main(out):
    global OUT_DIR
    out = OUT_DIR = Path(out)
    idx = json.loads((out / 'index.json').read_text(encoding='utf8'))
    zones = {z['id']: z for z in json.loads((out / 'zones.json').read_text(encoding='utf8'))['zones']}
    dj = out / 'drops.json'
    dmeta = json.loads(dj.read_text(encoding='utf8')) if dj.exists() else {}
    drops = dmeta.get('items', [])
    # older drops.json files only knew the Miraheze wiki
    drop_srcs = dmeta.get('sources') or ([s for s in data_sources.load_sources(False) if s['id'] == 'miraheze'] if drops else [])
    WIKI_CREDIT = credits(drop_srcs)
    by_zone = {}
    for r in idx:
        by_zone.setdefault(r['zone'], []).append(r)
    page_of = {}
    for zid, sheets in by_zone.items():
        for i, r in enumerate(sheets):
            page_of[Path(r['file']).stem] = zid if i == 0 else Path(r['file']).stem

    # ---- search index: [kind, name, detail, link, extra search text, (drop links)]
    S = []
    for zid, sheets in by_zone.items():
        z = zones.get(zid, {})
        S.append(['Zone', z.get('title', zid), f"{z.get('type', '')} · Lv {z.get('recommended') or '?'}", f'{zid}.html',
                  ' '.join(zones[l]['title'] for l in z.get('links', []) if l in zones)])
        for r in sheets:
            pg = page_of[Path(r['file']).stem]
            floor = f" · {r['level_title']}" if r.get('level_title') and len(sheets) > 1 else ''
            for f in r.get('finds', []):
                if f['kind'] in ('Stairs', 'Ladder', 'Lift', 'Passage', 'Level connection'):
                    continue
                lv = f" · {f['levels']}" if f.get('levels') else ''
                sells = f.get('sells')
                sells = ' '.join(sells) if isinstance(sells, list) else (sells or '')
                S.append([f['kind'], f['name'], f"{r['title']}{floor} · {f['ref']}{lv}",
                          f"{pg}.html#find={f['x']},{f['y']},{f.get('layer', '')}",
                          ((f.get('note') or '')[:120] + ' ' + sells).strip()])
    for e in drops:
        where = []
        for d in e['droppers']:
            xy = find_xy(idx, d) if d.get('sheet') else ''
            if xy:
                where.append([f"{d['mob']} — {d['zone_title']} {d['ref']}{(' · ' + d['levels']) if d.get('levels') else ''}",
                              f"{page_of.get(d['sheet'], d['zone'])}.html#find={xy}"])
        kind = 'Item' if e['kind'] == 'gear' else 'Material'
        S.append([kind, e['name'], e['summary'] + (' · ' + ' '.join(e['flags']) if e['flags'] else ''), safe_url(e['url']),
                  ' '.join(d['mob'] for d in e['droppers']), where[:4]])
    write_atomic(out / 'search-index.js', 'window.MNM_SEARCH=' + json.dumps(S, ensure_ascii=False, separators=(',', ':')) + ';')

    # ---- overview page (inline so zone cards are clickable)
    head = '<h1>Zone connections</h1><a href="index.html">all zones</a> <a href="items.html">items</a>' + tools_bar('overview')
    write_atomic(out / 'overview.html', page('Zone connections', head, f'<div id="view">{inline_svg(out / "overview.svg")}</div>', viewer=True))

    # ---- zone pages
    for zid, sheets in by_zone.items():
        z = zones.get(zid, {})
        for r in sheets:
            name = page_of[Path(r['file']).stem]
            tabs = ''.join(f'<a class="{"on" if t is r else ""}" href="{page_of[Path(t["file"]).stem]}.html">'
                           f'{escape(t["level_title"] or t["level"] or "Map")}</a>' for t in sheets) if len(sheets) > 1 else ''
            meta = []
            if z.get('recommended'):
                meta.append(f"Lv {z['recommended']}{'*' if (z.get('rec_source') or '').startswith('est') else ''}")
            if z.get('mob_min') is not None:
                meta.append(f"mobs {z['mob_min']}–{z['mob_max']}")
            svg_text = inline_svg(out / r['file'])
            head = (f'<h1>{escape(r["title"])}</h1><span class="meta">{" · ".join(meta)} {pills(z)}</span>'
                    f'<span class="tabs">{tabs}</span><a href="index.html">all zones</a> <a href="overview.html">connections</a> '
                    f'<a href="items.html">items</a> ' + tools_bar(Path(r['file']).stem))
            mb = ','.join(str(round(v)) for v in r.get('map_box') or [])
            body = f'{layer_panel(svg_text)}<div id="view" data-box="{mb}">{svg_text}</div>'
            write_atomic(out / f'{name}.html', page(r['title'], head, body, viewer=True))

    # ---- items page
    rows = []
    for e in drops:
        ds = '<br>'.join(f'<a href="{page_of.get(d["sheet"], d["zone"])}.html#find={find_xy(idx, d)}">{escape(d["mob"])}</a> '
                         f'<span class="hint">{escape(d["zone_title"])} {d["ref"]}</span>' for d in e['droppers'] if d.get('sheet'))
        also = ' '.join(f'<a class="hint" href="{escape(safe_url(l["url"]))}" title="{escape(l.get("name") or l["source"])}">[{escape(l["source"])}]</a>'
                        for l in e.get('links', [])[1:])
        rows.append(f'<tr data-k="{e["kind"]}"><td><a href="{escape(safe_url(e["url"]))}">{escape(e["name"])}</a> {also}</td><td>{"Gear" if e["kind"] == "gear" else "Material"}</td>'
                    f'<td>{escape(e["summary"])}</td><td>{escape(" ".join(e["flags"]))}</td><td>{ds}</td></tr>')
    filt = ('<p style="margin:12px 20px 0"><button class="btn on" data-f="">All</button> <button class="btn" data-f="gear">Gear</button> '
            '<button class="btn" data-f="material">Materials</button> <span class="hint">Item names link to the wiki (other sources that have it in [brackets]); mob names jump to the spot on the map.</span></p>'
            '<script>document.querySelectorAll("[data-f]").forEach(b=>b.onclick=()=>{document.querySelectorAll("[data-f]").forEach(x=>x.classList.toggle("on",x===b));'
            'document.querySelectorAll("tr[data-k]").forEach(r=>r.style.display=!b.dataset.f||r.dataset.k===b.dataset.f?"":"none")})</script>')
    body = (filt + '<table><tr><th>Item</th><th>Type</th><th>Stats</th><th>Flags</th><th>Dropped by</th></tr>' + ''.join(rows) + '</table>'
            f'<p class="credit">{WIKI_CREDIT}</p>')
    head = (f'<h1>Notable drops</h1><span class="meta">{sum(1 for e in drops if e["kind"] == "gear")} gear · '
            f'{sum(1 for e in drops if e["kind"] != "gear")} materials</span><a href="index.html">all zones</a>')
    write_atomic(out / 'items.html', page('Notable drops', head, body))

    # ---- index
    rows = []
    for z in sorted(zones.values(), key=lambda z: z['title']):
        if z['id'] not in by_zone:
            continue
        floors = len(by_zone[z['id']])
        rows.append(f'<tr><td><a href="{z["id"]}.html">{escape(z["title"])}</a></td><td>{z["type"]}</td>'
                    f'<td>{escape(z.get("recommended") or "?")}{"*" if (z.get("rec_source") or "").startswith("est") else ""}</td>'
                    f'<td>{"" if z.get("mob_min") is None else str(z["mob_min"]) + "–" + str(z["mob_max"])}</td><td>{pills(z)}</td>'
                    f'<td>{floors if floors > 1 else ""}</td><td>{escape(", ".join(zones[l]["title"] for l in z["links"] if l in zones))}</td></tr>')
    body = ('<a class="ov" href="overview.html">→ Zone connection map</a> <a class="ov" href="items.html">→ Notable drops</a> '
            + atlas_pdfs() +
            '<table><tr><th>Zone</th><th>Type</th><th>Recommended Lv</th><th>Mob levels</th><th>Ports</th><th>Floors</th><th>Connects to</th></tr>'
            + ''.join(rows) + '</table><p class="credit">W = wizard portal · D = druid ring · E = wizard Exodus spot · '
            '* = estimated from mob levels. '
            f'{WIKI_CREDIT} Unofficial fan maps.</p>')
    st = {}
    try:
        st = json.loads((out / '.build-state.json').read_text(encoding='utf8'))
    except Exception:
        pass
    fresh = ''
    if st.get('data_date'):
        fresh = (f'<span class="hint">map data from {escape(st["data_date"][:10])} · built {escape(st.get("built_at", "")[:16].replace("T", " "))}'
                 f' · last checked {escape(st.get("checked_at", st.get("built_at", ""))[:16].replace("T", " "))}</span>')
    write_atomic(out / 'index.html', page('MnM Titan: Monsters & Memories hand-drawn atlas', '<h1>MnM Titan <small>Monsters &amp; Memories hand-drawn atlas</small></h1>' + fresh, body))
    print('site pages:', len(list(out.glob('*.html'))), '· search entries:', len(S))


if __name__ == '__main__':
    main(sys.argv[1])
