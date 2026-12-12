"""Build the browsable atlas: the zone connection map as the home page, a zone page per map sheet (pan and zoom,
layer menu, legend below the map), search and the item list.

Everything is static and works from disk (file://) or any web server.  Usage: python site.py <out dir>
"""
import json, re, time
from urllib.parse import quote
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
    ('portals', 'Portals & Exodus', True), ('grid', 'Grid', True), ('coords', 'Game coordinates', True), ('compass', 'Compass', True),
]
PRESETS = {
    'All': [l for l, _, _ in LAYERS],
    'Clean': ['exits', 'grid', 'coords', 'compass'],
    'Hunting': ['camp', 'levels', 'named', 'names', 'outliers', 'danger', 'exits', 'portals', 'grid', 'compass'],
    'Town': ['places', 'npc', 'service', 'travel', 'exits', 'portals', 'grid', 'compass'],
}
TYPE_LABEL = {'city': 'Cities', 'outdoor': 'Outdoor zones', 'dungeon': 'Dungeons'}

FONTS = """
@font-face{font-family:Inter;font-weight:400;src:url(fonts/Inter-Regular.sub.woff2) format('woff2')}
@font-face{font-family:Inter;font-weight:600;src:url(fonts/Inter-SemiBold.sub.woff2) format('woff2')}
@font-face{font-family:Inter;font-weight:700;src:url(fonts/Inter-Bold.sub.woff2) format('woff2')}
@font-face{font-family:Inter;font-style:italic;src:url(fonts/Inter-Italic.sub.woff2) format('woff2')}
"""
# the header and the zone title bar: the same on every page (the topographic pages use this too, so switching map
# style doesn't move anything)
HEAD_CSS = """header{position:sticky;top:0;z-index:30;background:var(--card);border-bottom:1px solid var(--line);
 display:flex;align-items:center;gap:6px 14px;padding:8px 16px;flex-wrap:wrap}
.brand{font-weight:700;font-size:18px;color:var(--ink);margin-right:6px;white-space:nowrap}
.brand:hover{text-decoration:none}
.spacer{flex:1}
.navlink{color:var(--ink);font-weight:600}
.menu{position:relative}
.menu>summary{list-style:none;cursor:pointer;font-weight:600;padding:5px 10px;border:1px solid var(--line);border-radius:8px;
 background:var(--card);user-select:none;white-space:nowrap}
.menu>summary::-webkit-details-marker{display:none}
.menu>summary::after{content:' ▾';color:var(--sub)}
.menu[open]>summary{background:#f1ede6}
.panel{position:absolute;top:calc(100% + 6px);left:0;background:var(--card);border:1px solid var(--line);border-radius:10px;
 box-shadow:0 10px 30px #0002;padding:12px 14px;z-index:40;max-height:calc(100vh - 80px);overflow:auto}
.menu.right .panel{left:auto;right:0}
.zones-panel{width:min(760px,calc(100vw - 24px))}
.zones-panel input{width:100%;font:inherit;padding:6px 10px;border:1px solid var(--line);border-radius:8px;margin-bottom:10px}
.zgrid{display:grid;grid-template-columns:repeat(3,1fr);gap:4px 22px}
.zgrid h4{margin:2px 0 4px;font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:var(--sub)}
.zgrid a{display:flex;justify-content:space-between;gap:8px;padding:2px 6px;margin:0 -6px;border-radius:6px;color:var(--ink)}
.zgrid a:hover{background:#f1ede6;text-decoration:none}
.zgrid a.on{font-weight:700}
.zgrid small{color:var(--sub);white-space:nowrap}
.layers-panel{width:250px}
.layers-panel label{display:flex;gap:8px;align-items:center;padding:2px 0;white-space:nowrap;cursor:pointer}
.layers-panel .pre{display:flex;flex-wrap:wrap;gap:4px;margin-bottom:8px;padding-bottom:8px;border-bottom:1px solid var(--line)}
.dl-panel{width:200px}.dl-panel a,.dl-panel button{display:block;padding:3px 0;background:none;border:0;font:inherit;color:var(--accent);cursor:pointer;text-align:left}
.btn{font:inherit;font-weight:600;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink);padding:4px 10px;cursor:pointer;line-height:1.2}
.btn:hover{background:#f1ede6}.btn[aria-expanded=true],.btn[aria-expanded=true]:hover{background:var(--ink);color:#fff;border-color:var(--ink)}.btn.sm{padding:1px 8px;font-size:13px}
.zoom{display:flex;gap:4px}
.pagebtns{display:flex;gap:8px;justify-content:flex-end;flex:none;width:236px}   /* the same width on every page, so headers wrap alike */
.pagebtns:empty{visibility:hidden}
.pagebtns :is(.btn,summary){height:34px;display:flex;align-items:center}
.search{position:relative}
.search input{font:inherit;padding:6px 12px;width:300px;border:1px solid var(--line);border-radius:8px;background:#fbfaf8}
.results{position:absolute;top:40px;left:0;width:520px;max-height:70vh;overflow:auto;background:var(--card);border:1px solid var(--line);
 border-radius:10px;box-shadow:0 10px 30px #0002;display:none;z-index:40}
.results a{display:block;padding:6px 12px;color:var(--ink);border-bottom:1px solid #f0ece5}
.results a:hover,.results a.sel{background:#f4efe7;text-decoration:none}
.results .k{display:inline-block;min-width:88px;font-size:12px;font-weight:700;color:#fff;border-radius:6px;padding:0 6px;margin-right:6px;text-align:center}
.results .s{font-size:13px;color:var(--sub);display:block;margin-left:98px}
.results .drop{font-size:13px;padding:2px 12px 2px 110px}
.bar{display:flex;align-items:baseline;gap:6px 14px;flex-wrap:wrap;padding:8px 16px;background:var(--card);border-bottom:1px solid var(--line)}
.bar h1{margin:0;font-size:22px}
.meta{color:var(--sub);font-weight:600}
.tabs a{display:inline-block;padding:2px 10px;margin-right:4px;border:1px solid var(--line);border-radius:14px;color:var(--ink);font-size:14px}
.tabs a.on{background:var(--ink);border-color:var(--ink);color:#fff}
.pill{display:inline-block;color:#fff;border-radius:10px;padding:0 7px;margin-left:3px;font-size:12px;font-weight:700}
.W{background:#2d3a9e}.D{background:#2f7d32}.E{background:#b8860b}
.hint{color:var(--sub);font-size:13px}
.seg{margin-left:auto;display:inline-flex;align-self:center;border:1px solid var(--line);border-radius:8px;overflow:hidden;white-space:nowrap}
.seg a{padding:3px 12px;font-size:14px;font-weight:600;color:var(--ink)}.seg a+a{border-left:1px solid var(--line)}
.seg a.on{background:var(--ink);color:#fff}.seg a:hover{text-decoration:none}.seg a:not(.on):hover{background:#f1ede6}
@media (max-width:860px){
 header{padding:6px 10px;gap:6px 8px}.search{order:9;flex:1 1 100%}.search input{width:100%}.results{width:calc(100vw - 20px)}
 .zgrid{grid-template-columns:1fr 1fr}.bar{padding:6px 10px}.bar h1{font-size:19px}
 .panel{position:fixed;left:8px!important;right:8px!important;top:56px;width:auto!important}
}
@media (max-width:520px){.zgrid{grid-template-columns:1fr}}
"""
CSS = FONTS + """*{box-sizing:border-box}
:root{--ink:#22201c;--sub:#6b6359;--line:#e3ded5;--bg:#f6f4f0;--card:#fff;--accent:#9a3a1e}
html,body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 Inter,'Segoe UI',Helvetica,Arial,sans-serif}
a{color:var(--accent);text-decoration:none} a:hover{text-decoration:underline}
"""+HEAD_CSS+"""#view{position:relative;overflow:hidden;background:#e9e6e0;cursor:grab;touch-action:none;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none;border-bottom:1px solid var(--line)}
#view.grabbing{cursor:grabbing}
#view>svg{display:block;width:100%;height:100%;user-select:none}
#view .zone{cursor:pointer}#view a:hover .zone{filter:brightness(.93)}
#view.split :is(#sheet-title,#sheet-key,.sheet-margin){display:none}
#view .bdg{transform-box:fill-box;transform-origin:center;transform:scale(var(--bs,1))}
#view .lbl{transform-box:view-box;transform:scale(var(--ls,1))}   /* origin: the marker it belongs to (set on each tag) */   /* level tags: grow with the map to 1.4x, then hold */
@keyframes here{50%{stroke-opacity:.35}}
#view .here :is(path.zone,path.card){stroke:#d92d20;stroke-width:8;animation:here 1.6s ease-in-out 4}
.world{display:flex;position:relative}.world #view{flex:1;min-width:0;border-bottom:0}
.wkey{width:310px;flex:none;overflow:auto;background:var(--card);border-left:1px solid var(--line);padding:14px 16px 18px;font-size:14px}
.wkey h2{font-size:16px;margin:0 0 8px}.wkey h3{font-size:13px;margin:14px 0 4px}
.wkey .kr{display:flex;align-items:center;gap:10px;padding:2px 0}.wkey .kr svg{width:38px;height:23px;flex:none;overflow:visible}
.wkey ul{list-style:none;margin:0;padding:0}.wkey li{display:flex;justify-content:space-between;gap:8px;padding:1px 0}
.wkey li small{color:var(--accent);font-weight:600}.wkey .credit{margin:16px 0 0;padding:0}
.keybtn{display:none}
#wchip{position:absolute;left:14px;bottom:14px;z-index:4;background:var(--ink);color:#fff;font-weight:600;
 padding:7px 16px;border-radius:20px;box-shadow:0 4px 14px #0004;white-space:nowrap}#wchip:hover{text-decoration:none;background:#000}#wchip[hidden]{display:none}
@media (max-width:860px){.keybtn{display:inline-block;margin-left:auto}.wkey{display:none;position:absolute;right:0;top:0;width:min(320px,92vw);z-index:5;box-shadow:-8px 0 24px #0003}
 .world.keyopen .wkey{display:block}}
.legend{max-width:1500px;margin:0 auto;padding:18px 16px 8px}
.legend h2{margin:0 0 10px;font-size:18px}
.lcols{columns:330px;column-gap:28px}
.sec{break-inside:avoid-column;margin:0 0 16px}
.sec h3{margin:0 0 4px;font-size:15px}
.sec ol{list-style:none;margin:0;padding:0}
.sec li{display:grid;grid-template-columns:30px 1fr auto;gap:0 6px;padding:2px 4px;margin:0 -4px;border-radius:6px}
.sec li.go{cursor:pointer}.sec li.go:hover{background:#efe9df}
.sec .n{font-weight:700;text-align:right}
.sec .lv{font-weight:700;color:var(--accent);font-size:13px;margin-left:4px}
.sec .tag{color:var(--sub);font-size:13px}
.sec .ref{color:var(--sub);font-size:13px}
.sec .note{grid-column:2/4;color:var(--sub);font-size:13px;font-style:italic}
.sec .out .nm{color:#b03a2e}
.sym{display:inline-flex;align-items:center;justify-content:center;width:20px;height:20px;border-radius:50%;color:#fff;font-size:11px;font-weight:700}
.key{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:4px 20px;margin-top:4px}
.key div{display:flex;align-items:center;gap:8px}
.page{max-width:1500px;margin:0 auto;padding:12px 16px}
table{border-collapse:collapse;width:100%;font-size:14px;background:var(--card)}
td,th{padding:5px 10px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{font-size:12px;letter-spacing:.04em;text-transform:uppercase;color:var(--sub);position:sticky;top:52px;background:var(--card)}
.credit{font-size:12px;color:var(--sub);max-width:1500px;margin:6px auto 24px;padding:0 16px}
@keyframes pulse{0%{r:18;opacity:1}100%{r:70;opacity:0}}
.findring{fill:none;stroke:#e0251b;stroke-width:6;animation:pulse 1.2s ease-out 6}
.finddot{fill:none;stroke:#e0251b;stroke-width:4}
@page{margin:8mm}
@media print{
 html,body{background:#fff;-webkit-print-color-adjust:exact;print-color-adjust:exact}
 header,.noprint{display:none!important}
 #view{height:auto!important;border:0}#view>svg{height:auto}
 .legend{page-break-before:always}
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

# header menus: one open at a time, close on outside click or Escape; the zone list filters as you type
MENU_JS = r"""
(function(){
const ms=[...document.querySelectorAll('details.menu')];
ms.forEach(m=>m.addEventListener('toggle',()=>{if(m.open){ms.forEach(o=>{if(o!==m)o.open=false});const i=m.querySelector('input[type=search]');i&&i.focus()}}));
document.addEventListener('click',e=>{ms.forEach(m=>{if(m.open&&!m.contains(e.target))m.open=false})});
document.addEventListener('keydown',e=>{if(e.key==='Escape')ms.forEach(m=>m.open=false)});
const f=document.querySelector('.zones-panel input');
if(f)f.addEventListener('input',()=>{const q=f.value.trim().toLowerCase();
 document.querySelectorAll('.zgrid a').forEach(a=>a.style.display=!q||a.textContent.toLowerCase().includes(q)?'':'none');
 document.querySelectorAll('.zgrid>div').forEach(d=>d.style.display=[...d.querySelectorAll('a')].some(a=>a.style.display!=='none')?'':'none')});
})();
"""

# Map viewer. The map fills the window below the header and resizes with it. Zooming (wheel, pinch, double-click,
# + and -) zooms towards the pointer, so the spot under it stays put; dragging pans. Only the map moves: the legend
# is a normal page section below it. Works by changing the SVG's viewBox, so the map stays sharp at any zoom.
VIEWER_JS = r"""
(function(){
const v=document.getElementById('view');if(!v)return;const sv=v.querySelector('svg');if(!sv)return;
const b0=sv.viewBox.baseVal,mv=(sv.getAttribute('data-map-view')||'').split(/\s+/).map(Number),cover=(v.dataset.fit||'').startsWith('cover'),fromTop=v.dataset.fit==='cover-top';
const home=mv.length===4?{x:mv[0],y:mv[1],w:mv[2],h:mv[3]}:{x:b0.x,y:b0.y,w:b0.width,h:b0.height};if(mv.length===4)v.classList.add('split');
const chip=document.getElementById('wchip');
sv.removeAttribute('width');sv.removeAttribute('height');sv.setAttribute('preserveAspectRatio','xMidYMid meet');
let vb={...home},cw=1,ch=1,fitW=home.w;
function maxW(){return cover?Math.max(home.w,home.h*cw/ch):fitW*1.5}
// markers keep a steady size on screen: they shrink back as you zoom in instead of growing over the map
function set(){sv.setAttribute('viewBox',vb.x+' '+vb.y+' '+vb.w+' '+vb.h);sv.style.setProperty('--bs',Math.min(.75,.75*vb.w/cw));sv.style.setProperty('--ls',Math.min(1,1.4*vb.w/cw));if(chip)chip.hidden=vb.w<maxW()*.98}
function clamp(){const minW=Math.max(120,home.w/14),maxW=cover?Math.max(home.w,home.h*cw/ch):fitW*1.5;
 if(vb.w<minW){const k=minW/vb.w,cx=vb.x+vb.w/2,cy=vb.y+vb.h/2;vb.w*=k;vb.h*=k;vb.x=cx-vb.w/2;vb.y=cy-vb.h/2}
 if(vb.w>maxW){const k=maxW/vb.w,cx=vb.x+vb.w/2,cy=vb.y+vb.h/2;vb.w*=k;vb.h*=k;vb.x=cx-vb.w/2;vb.y=cy-vb.h/2}
 // keep some of the map in view: the view's centre stays over the map
 if(cover){vb.h=vb.w*ch/cw;   // the map always fills the view: never pan or zoom past its edges
  vb.x=vb.w>=home.w?home.x+(home.w-vb.w)/2:Math.min(Math.max(vb.x,home.x),home.x+home.w-vb.w);
  vb.y=vb.h>=home.h?home.y+(home.h-vb.h)/2:Math.min(Math.max(vb.y,home.y),home.y+home.h-vb.h);return}
 const cx=Math.min(Math.max(vb.x+vb.w/2,home.x),home.x+home.w),cy=Math.min(Math.max(vb.y+vb.h/2,home.y),home.y+home.h);
 vb.x=cx-vb.w/2;vb.y=cy-vb.h/2}
function fit(){const ar=cw/ch;let {x,y,w,h}=home;
 if(cover){if(w/h>ar){w=h*ar}else{h=w/ar}vb={x:home.x+(home.w-w)/2,y:fromTop?home.y:home.y+(home.h-h)/2,w,h};fitW=w;set();return}   // filled (the world map from the top)if(w/h>ar){const n=w/ar;y-=(n-h)/2;h=n}else{const n=h*ar;x-=(n-w)/2;w=n}
 const p=.02;vb={x:x-w*p,y:y-h*p,w:w*(1+2*p),h:h*(1+2*p)};fitW=vb.w;set()}
function size(){const top=v.getBoundingClientRect().top+scrollY;const h=Math.max(300,innerHeight-top-(v.dataset.legend?26:0));
 v.style.height=h+'px';const side=document.querySelector('.wkey');if(side)side.style.height=h+'px';const ow=cw;cw=v.clientWidth;ch=v.clientHeight;
 if(ow===1){fit()}else{const cx=vb.x+vb.w/2,cy=vb.y+vb.h/2,k=cw/ow;vb.w*=k;fitW*=k;vb.h=vb.w*ch/cw;vb.x=cx-vb.w/2;vb.y=cy-vb.h/2;clamp();set()}}
function pt(clientX,clientY){const r=v.getBoundingClientRect();return [vb.x+(clientX-r.left)/cw*vb.w,vb.y+(clientY-r.top)/ch*vb.h]}
function zoomAt(px,py,k){vb.x=px-(px-vb.x)*k;vb.y=py-(py-vb.y)*k;vb.w*=k;vb.h*=k;clamp();set()}
size();addEventListener('resize',size);
v.addEventListener('wheel',e=>{e.preventDefault();const [px,py]=pt(e.clientX,e.clientY);
 const d=e.deltaMode===1?e.deltaY*30:e.deltaY;zoomAt(px,py,Math.exp(Math.max(-1,Math.min(1,d/300))*.5))},{passive:false});
// drag to pan, pinch to zoom; a press that doesn't move still clicks (zone shapes and labels are links)
const P=new Map();let drag=null,pinch=null,moved=false;
function mid(){const [a,b]=[...P.values()];return [(a[0]+b[0])/2,(a[1]+b[1])/2,Math.hypot(a[0]-b[0],a[1]-b[1])]}
v.addEventListener('pointerdown',e=>{if(e.button>0)return;P.set(e.pointerId,[e.clientX,e.clientY]);moved=false;
 if(P.size===2){pinch=mid();drag=null}else{drag=[e.clientX,e.clientY,vb.x,vb.y]}});
v.addEventListener('pointermove',e=>{if(!P.has(e.pointerId))return;P.set(e.pointerId,[e.clientX,e.clientY]);
 if(pinch&&P.size===2){const m=mid();vb.x-=(m[0]-pinch[0])/cw*vb.w;vb.y-=(m[1]-pinch[1])/ch*vb.h;
  const [px,py]=pt(m[0],m[1]);zoomAt(px,py,(pinch[2]||1)/(m[2]||1));pinch=m;moved=true}
 else if(drag){const dx=e.clientX-drag[0],dy=e.clientY-drag[1];
  if(!moved&&Math.hypot(dx,dy)>5){moved=true;v.setPointerCapture(e.pointerId);v.classList.add('grabbing')}
  if(moved){vb.x=drag[2]-dx/cw*vb.w;vb.y=drag[3]-dy/ch*vb.h;clamp();set()}}});
function up(e){P.delete(e.pointerId);pinch=null;v.classList.remove('grabbing');
 if(P.size===1){const p=[...P.values()][0];drag=[p[0],p[1],vb.x,vb.y]}else drag=null}
v.addEventListener('pointerup',up);v.addEventListener('pointercancel',up);
v.addEventListener('click',e=>{if(moved){e.preventDefault();e.stopPropagation();moved=false}},true);
v.addEventListener('dblclick',e=>{e.preventDefault();const [px,py]=pt(e.clientX,e.clientY);zoomAt(px,py,e.shiftKey?1.6:.6)});
document.querySelectorAll('[data-zoom]').forEach(b=>b.onclick=()=>{const k=+b.dataset.zoom;if(!k)return fit();
 zoomAt(vb.x+vb.w/2,vb.y+vb.h/2,k)});
addEventListener('keydown',e=>{if(e.target.closest('input'))return;if(e.key==='+'||e.key==='=')zoomAt(vb.x+vb.w/2,vb.y+vb.h/2,.75);
 if(e.key==='-')zoomAt(vb.x+vb.w/2,vb.y+vb.h/2,1.33);if(e.key==='0')fit()});
// layers (remembered between pages)
const key='mnm-layers';let hidden=new Set(JSON.parse(localStorage.getItem(key)||'[]'));
function applyLayers(){[...sv.classList].filter(c=>c.startsWith('hide-')).forEach(c=>sv.classList.remove(c));
 hidden.forEach(l=>sv.classList.add('hide-'+l));localStorage.setItem(key,JSON.stringify([...hidden]));
 document.querySelectorAll('input[data-layer]').forEach(i=>i.checked=!hidden.has(i.dataset.layer))}
document.querySelectorAll('input[data-layer]').forEach(i=>i.onchange=()=>{i.checked?hidden.delete(i.dataset.layer):hidden.add(i.dataset.layer);applyLayers()});
document.querySelectorAll('[data-preset]').forEach(b=>b.onclick=()=>{const on=new Set(b.dataset.preset.split(','));
 hidden=new Set(%ALL%.filter(l=>!on.has(l)));applyLayers()});
applyLayers();
// jump to a spot: #find=x,y,layer (search results and legend entries)
function mark(fx,fy){sv.querySelectorAll('.findmark').forEach(n=>n.remove());
 const ns='http://www.w3.org/2000/svg',g=document.createElementNS(ns,'g');g.setAttribute('class','findmark');
 for(const [c,r] of [['findring',18],['finddot',26]]){const k=document.createElementNS(ns,'circle');k.setAttribute('cx',fx);k.setAttribute('cy',fy);k.setAttribute('r',r);k.setAttribute('class',c);g.appendChild(k)}
 sv.appendChild(g)}
function go(fx,fy,layer){if(layer&&hidden.has(layer)){hidden.delete(layer);applyLayers()}
 const w=Math.min(vb.w,Math.max(1000,home.w/3));vb.h=vb.h*w/vb.w;vb.w=w;vb.x=fx-vb.w/2;vb.y=fy-vb.h/2;clamp();set();mark(fx,fy)}
function jump(){const m=location.hash.match(/find=([\d.]+),([\d.]+)(?:,(\w+))?/);if(!m)return;go(+m[1],+m[2],m[3])}
addEventListener('hashchange',jump);jump();
// #from=<zone>: the zone you came from is outlined, and the view centres on it
function from(){const m=location.hash.match(/from=([\w-]+)/);sv.querySelectorAll('.here').forEach(e=>e.classList.remove('here'));if(!m)return;
 const els=[...sv.querySelectorAll(`[data-zone="${m[1]}"]`)];if(!els.length)return;els.forEach(e=>e.classList.add('here'));
 const r=els[0].getBBox();vb.x=r.x+r.width/2-vb.w/2;vb.y=r.y+r.height/2-vb.h/2;clamp();set()}
addEventListener('hashchange',from);from();
document.querySelectorAll('li[data-x]').forEach(li=>li.onclick=()=>{go(+li.dataset.x,+li.dataset.y,li.dataset.layer);
 v.scrollIntoView({behavior:'smooth',block:'end'})});
addEventListener('beforeprint',fit);
})();
""".replace('%ALL%', json.dumps([l for l, _, _ in LAYERS]))


FONT_FACE = re.compile(r"@font-face\{[^}]*\}")
LEGEND_G = re.compile(r'<g class="L-legend">.*?</g>', re.S)


def inline_svg(p, crop=None):
    """The sheet for the page: no embedded font (the page loads it), and for zone sheets only the map itself, since
    the page shows the title above it and the legend below it."""
    t = FONT_FACE.sub('', p.read_text(encoding='utf8'))
    # backgrounds sized "100%" follow the viewBox, which the viewer changes as you zoom: pin them to the sheet's size
    vw, vh = re.search(r'viewBox="[\d.\-]+ [\d.\-]+ ([\d.]+) ([\d.]+)"', t).groups()
    t = t.replace('width="100%" height="100%"', f'width="{vw}" height="{vh}"')
    if crop:
        t = LEGEND_G.sub('', t, count=1)
        x, y, w, h = (round(c) for c in crop)
        t = re.sub(r'viewBox="[^"]*"', f'viewBox="{x} {y} {w} {h}"', t, count=1)
        # clip to the map, so a window wider or taller than the map shows a plain background, not the sheet's edges
        head_end = t.index('>', t.index('<svg')) + 1
        tail = t.rindex('</svg>')
        t = (t[:head_end] + f'<clipPath id="mapcrop"><rect x="{x}" y="{y}" width="{w}" height="{h}"/></clipPath>'
             f'<g clip-path="url(#mapcrop)">' + t[head_end:tail] + '</g>' + t[tail:])
    return t


def pills(z):
    ks = sorted({p['kind'] for p in z.get('portals', [])}, key=['wizard', 'druid', 'exodus'].index)
    lab = {'wizard': ('W', 'Wizard portal'), 'druid': ('D', 'Druid ring'), 'exodus': ('E', 'Exodus')}
    return ''.join(f'<span class="pill {lab[k][0]}" title="{lab[k][1]}">{lab[k][0]}</span>' for k in ks)


SEARCHBOX = ('<div class="search noprint"><input type="search" placeholder="Search mobs, NPCs, items, places…  ( / )" '
             'autocomplete="off" aria-label="Search the atlas"><div class="results"></div></div>')

PAPERS = (('letter', 'Letter'), ('a4', 'A4'), ('tabloid', '11×17'), ('a3', 'A3'))
OUT_DIR = Path('.')
ZONES_MENU = ''


def zones_menu(zones, by_zone, current=''):
    groups = {}
    for z in sorted(zones.values(), key=lambda z: z['title']):
        if z['id'] in by_zone:
            groups.setdefault(z.get('type') or 'outdoor', []).append(z)
    cols = []
    for t in ('city', 'outdoor', 'dungeon', *sorted(set(groups) - set(TYPE_LABEL))):
        if t not in groups:
            continue
        links = ''.join(f'<a href="{z["id"]}.html"{" class=on" if z["id"] == current else ""}>{escape(z["title"])}'
                        f'<small>{escape(z.get("recommended") or "")}</small></a>' for z in groups[t])
        cols.append(f'<div><h4>{TYPE_LABEL.get(t, t.title())}</h4>{links}</div>')
    return ('<details class="menu noprint"><summary>Zones</summary><div class="panel zones-panel">'
            '<input type="search" placeholder="Find a zone…" aria-label="Find a zone">'
            f'<div class="zgrid">{"".join(cols)}</div></div></details>')


def layers_menu(svg_text):
    present = set(re.findall(r'L-([a-z]+)', svg_text))
    rows = ''.join(f'<label><input type="checkbox" data-layer="{l}" checked> {escape(lab)}</label>'
                   for l, lab, _ in LAYERS if l in present)
    pre = ''.join(f'<button class="btn sm" data-preset="{",".join(v)}">{k}</button>' for k, v in PRESETS.items())
    return f'<details class="menu right noprint"><summary>Layers</summary><div class="panel layers-panel"><div class="pre">{pre}</div>{rows}</div></details>'


def pdf_links(stem):
    """Links to the print PDFs that actually exist (a build with PDFs switched off has none)."""
    return [(k, lab) for k, lab in PAPERS if (OUT_DIR / 'print' / f'{stem}.{k}.pdf').exists()]


def map_tools(stem):
    dl = ''.join(f'<a href="print/{stem}.{k}.pdf">PDF ({lab})</a>' for k, lab in pdf_links(stem))
    if (OUT_DIR / f'{stem}.png').exists():
        dl += f'<a href="{stem}.png">PNG image</a>'
    dl += f'<a href="{stem}.svg">SVG (full sheet)</a><button onclick="print()">Print</button>'
    return ('<div class="zoom noprint"><button class="btn" data-zoom="0.7" title="Zoom in (+)">+</button>'
            '<button class="btn" data-zoom="1.43" title="Zoom out (−)">−</button><button class="btn" data-zoom="0" title="Fit (0)">Fit</button></div>'
            f'<details class="menu right noprint"><summary>Download</summary><div class="panel dl-panel">{dl}</div></details>')


def header_html(head_right, zid='', page_btns=''):
    return (f'<header><a class="brand" href="index.html">MnM Titan</a>{ZONES_MENU}'
            f'<a class="navlink noprint" href="index.html{"#from=" + zid if zid else ""}">World map</a><a class="navlink noprint" href="items.html">Items</a>'
            f'{SEARCHBOX}<span class="spacer"></span><div class="pagebtns noprint">{page_btns}</div>{head_right}</header>')


def zone_bar(title, z, zid, style=None, tabs=''):
    """The title bar of a zone page. style is 'topo' or 'classic' when the zone has both kinds of map: the switch
    between them sits in the same place on both pages."""
    meta = []
    if z.get('recommended'):
        meta.append(f"Recommended {z['recommended']}{'*' if (z.get('rec_source') or '').startswith('est') else ''}")
    if z.get('mob_min') is not None:
        meta.append(f"mobs {z['mob_min']}–{z['mob_max']}")
    seg = ''
    if style:
        new = 'City plan' if z.get('type') == 'city' else 'Topographic'        # a city's new map is a plan of it
        seg = (f'<span class="seg noprint"><a href="{zid}.html"{" class=on" if style == "topo" else ""}>{new}</a>'
               f'<a href="{zid}-classic.html"{" class=on" if style == "classic" else ""}>Classic</a></span>')
    return (f'<div class="bar"><h1>{escape(title)}</h1><span class="meta">{" · ".join(meta)} {pills(z)}</span>'
            + (f'<span class="tabs">{tabs}</span>' if tabs else '') + seg + '</div>')


def page(title, head_right, body, viewer=False, zid='', page_btns=''):
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{escape(title)}</title><style>{CSS}</style></head><body>{header_html(head_right, zid, page_btns)}{body}'
            f'<script src="search-index.js?v={STAMP}"></script><script>{SEARCH_JS}{MENU_JS}</script>'
            f'{"<script>" + VIEWER_JS + "</script>" if viewer else ""}</body></html>')


def legend_html(secs):
    """The legend as a page section: entries with a spot on the map jump to it when clicked."""
    out = []
    for sec in secs:
        col = sec.get('color') or 'var(--ink)'
        rows = []
        for it in sec['items']:
            go = f' class="go{" out" if it.get("out") else ""}" data-x="{it["x"]}" data-y="{it["y"]}" data-layer="{it.get("layer", "")}"' \
                if 'x' in it else (' class="out"' if it.get('out') else '')
            if 'sym' in it:
                n = f'<span class="sym" style="background:{it["color"]}">{escape(str(it["sym"]))}</span>'
            else:
                n = f'<span class="n" style="color:{col}">{it.get("n", "")}</span>'
            name = ('~' if it.get('approx') else '') + it['name']
            lv = f'<span class="lv">{escape(it["lv"])}</span>' if it.get('lv') else ''
            tag = f' <span class="tag">· {escape(it["tag"])}</span>' if it.get('tag') else ''
            note = f'<span class="note">{escape(it["note"])}</span>' if it.get('note') else ''
            rows.append(f'<li{go}>{n}<span><span class="nm">{escape(name)}</span>{lv}{tag}</span>'
                        f'<span class="ref">{escape(it.get("ref", ""))}</span>{note}</li>')
        out.append(f'<div class="sec"><h3 style="color:{col}">{escape(sec["title"])}</h3><ol>{"".join(rows)}</ol></div>')
    key = [('<span class="sym" style="background:#c0392b">&nbsp;</span>', 'Mob camp (with level range)'),
           ('<span class="sym" style="background:#7d3c98;border-radius:3px;transform:rotate(45deg) scale(.8)">&nbsp;</span>', 'Named mob'),
           ('<span class="sym" style="background:#b03a2e">!</span>', 'Outlier: well above zone level'),
           ('<span class="sym" style="background:#2e5f9e;border-radius:4px">&nbsp;</span>', 'NPC / vendor / trainer'),
           ('<span class="sym" style="background:#2e7d4f;border-radius:4px">&nbsp;</span>', 'Service (bank, inn, craft, fishing)'),
           ('<span class="sym" style="background:#fff;color:#3a3128;border:2px solid #3a3128">A</span>', 'Stairs / ladder / lift (same letter on both floors)'),
           ('<span class="sym" style="background:#1f7a7a">★</span>', 'Teleporter'),
           ('<span class="sym" style="background:#acd7ec;border-radius:3px"></span>', 'Water (swimmable)'),
           ('<span class="sym" style="background:#cfc4ad;border-radius:3px"></span>', 'Cliffs / impassable'),
           ('<span class="sym" style="background:none;border:1.5px dashed #3a3128"></span>', 'Dashed ring or ~: approximate spot')]
    keyh = ''.join(f'<div>{s}<span>{escape(t)}</span></div>' for s, t in key)
    return (f'<section class="legend"><h2>Legend</h2><p class="hint noprint">Click an entry to find it on the map.</p>'
            f'<div class="lcols">{"".join(out)}</div><h3>Key</h3><div class="key">{keyh}</div></section>')


_FIND = {}


def find_xy(idx, d):
    if not _FIND:
        for r in idx:
            for f in r.get('finds', []):
                if f.get('id'):
                    _FIND[(Path(r['file']).stem, f['id'])] = f
    f = _FIND.get((d.get('sheet'), d.get('id')))
    return f"{f['x']},{f['y']},named" if f else ''


TOPO_TEMPLATE = Path(__file__).resolve().parent / 'topo-preview' / 'index.html'


def topo_page(out, zid, zones, by_zone, sheets):
    """A zone page in the topographic style: the topo viewer with this zone's sheet inside (works from disk too),
    under the same header and title bar as every other page, with a switch to the classic map (prints, PDFs)."""
    svg = (out / 'topo' / f'{zid}.topo.svg').read_text(encoding='utf8')
    zl = sorted(({'id': k, 'title': zones.get(k, {}).get('title', k)} for k in by_zone), key=lambda z: z['title'])
    site_ = {'zone': zid, 'zones': zl, 'classic': f'{zid}-classic.html'}
    embed = {'zones': zl, 'svg': {zid: svg}}
    js = lambda o: json.dumps(o, ensure_ascii=False).replace('</', '<\\/')
    z = zones.get(zid, {})
    title = z.get('title', zid)
    stem = Path(sheets[0]['file']).stem
    dl = f'<a href="topo/{zid}.topo.svg">SVG ({"city plan" if z.get("type") == "city" else "topographic sheet"})</a>' + ''.join(
        f'<a href="print/{stem}.{k}.pdf">PDF, classic ({lab})</a>' for k, lab in pdf_links(stem))
    cards = ''.join(f'<button class="btn noprint" data-card="{c}" aria-expanded="false" aria-controls="{c}">{lab}</button>'
                    for c, lab in (('lay', 'Layers'), ('leg', 'Legend'), ('mob', 'Mobs')))
    right = ('<div class="zoom noprint"><button class="btn" id="zi" title="Zoom in (+)">+</button>'
               '<button class="btn" id="zo" title="Zoom out (−)">−</button><button class="btn" id="zf" title="Fit (0)">Fit</button></div>'
             f'<details class="menu right noprint"><summary>Download</summary><div class="panel dl-panel">{dl}</div></details>')
    html = TOPO_TEMPLATE.read_text(encoding='utf8').replace('<title>Topographic zone maps</title>', f'<title>{escape(title)} · MnM Titan</title>', 1)
    # the site's header and title bar in place of the trial header, styled exactly as on the other pages
    html = re.sub(r'<header class="tp">.*?</header>', lambda _: header_html(right, zid, cards) + zone_bar(title, z, zid, 'topo'), html, count=1, flags=re.S)
    css = (FONTS + 'header,.bar{--ink:#22201c;--sub:#6b6359;--line:#e3ded5;--card:#fff;--accent:#9a3a1e;'
           "font:15px/1.45 Inter,'Segoe UI',Helvetica,Arial,sans-serif;color:var(--ink)}"
           'header a,.bar a{color:var(--accent);text-decoration:none}' + HEAD_CSS
           + 'body{font-family:Inter,"Segoe UI",Helvetica,Arial,sans-serif}header{position:relative}')
    html = html.replace('</head>', f'<style>{css}</style></head>', 1)
    html = html.replace('<script>{', f'<script>window.TOPO_SITE={js(site_)};window.TOPO_EMBED={js(embed)};</script>\n'
                        f'<script src="search-index.js?v={STAMP}"></script>\n<script>{{', 1)
    return html.replace('</body>', f'<script>{SEARCH_JS}{MENU_JS}</script></body>', 1)


def main(out):
    global OUT_DIR, ZONES_MENU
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
    # zones with a topographic sheet (tools/topo.py --site): that sheet is the zone's page, the classic map stays one click away
    TOPO = {zid for zid, sheets in by_zone.items() if len(sheets) == 1 and (out / 'topo' / f'{zid}.topo.svg').exists()}

    def poi_link(zid, name):
        return f'{zid}.html#poi={quote(name)}'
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
                S.append([f['kind'], f['name'], f"{r['title']}{floor}" + ('' if zid in TOPO else f" · {f['ref']}") + lv,
                          poi_link(zid, f['name']) if zid in TOPO else f"{pg}.html#find={f['x']},{f['y']},{f.get('layer', '')}",
                          ((f.get('note') or '')[:120] + ' ' + sells).strip()])
    for e in drops:
        where = []
        for d in e['droppers']:
            xy = find_xy(idx, d) if d.get('sheet') else ''
            if d.get('zone') in TOPO:
                where.append([f"{d['mob']} — {d['zone_title']}{(' · ' + d['levels']) if d.get('levels') else ''}", poi_link(d['zone'], d['mob'])])
            elif xy:
                where.append([f"{d['mob']} — {d['zone_title']} {d['ref']}{(' · ' + d['levels']) if d.get('levels') else ''}",
                              f"{page_of.get(d['sheet'], d['zone'])}.html#find={xy}"])
        kind = 'Item' if e['kind'] == 'gear' else 'Material'
        S.append([kind, e['name'], e['summary'] + (' · ' + ' '.join(e['flags']) if e['flags'] else ''), safe_url(e['url']),
                  ' '.join(d['mob'] for d in e['droppers']), where[:4]])
    write_atomic(out / 'search-index.js', 'window.MNM_SEARCH=' + json.dumps(S, ensure_ascii=False, separators=(',', ':')) + ';')

    st = {}
    try:
        st = json.loads((out / '.build-state.json').read_text(encoding='utf8'))
    except Exception:
        pass
    fresh = ''
    if st.get('data_date'):
        fresh = (f'Map data from {escape(st["data_date"][:10])} · built {escape(st.get("built_at", "")[:16].replace("T", " "))}'
                 f' · last checked {escape(st.get("checked_at", st.get("built_at", ""))[:16].replace("T", " "))}. ')
    atlas = ' · '.join(f'<a href="print/atlas.{k}.pdf">whole atlas PDF ({lab})</a>' for k, lab in pdf_links('atlas'))

    # ---- home page: the zone connection map (every zone shape opens that zone's map)
    ZONES_MENU = zones_menu(zones, by_zone)
    bar = ('<div class="bar"><h1>Zone connections</h1><span class="hint">Click a zone to open its map · scroll or pinch to zoom · '
           'drag to move</span><button class="btn keybtn noprint" onclick="document.querySelector(\'.world\').classList.toggle(\'keyopen\')">Key</button></div>')
    key = json.loads((out / 'overview-key.json').read_text(encoding='utf8')) if (out / 'overview-key.json').exists() else {}
    zlink = lambda i, t, mapped: f'<a href="{i}.html">{escape(t)}</a>' if mapped else escape(t)
    side = ['<h2>Key</h2>'] + [f'<div class="kr"><svg viewBox="0 0 44 26">{ic}</svg><span>{escape(t)}</span></div>' for ic, t in key.get('rows', [])]
    if key.get('note'):
        side.append(f'<p class="hint">{escape(key["note"])}</p>')
    if key.get('ports'):
        side.append('<h2 style="margin-top:16px">Port destinations</h2>')
        for head, col, lst in key['ports']:
            side.append(f'<h3 style="color:{col}">{escape(head)}</h3><ul>'
                        + ''.join(f'<li>{zlink(i, t, mp)}<small>Lv {escape(lv)}</small></li>' for i, t, lv, mp in lst) + '</ul>')
        side.append('<h3>Wizard Exodus lands in</h3><p style="margin:0">' + ', '.join(zlink(i, t, mp) for i, t, mp in key.get('exodus', [])) + '</p>')
    side.append(f'<p class="credit">{fresh}{atlas + ". " if atlas else ""}{WIKI_CREDIT} Unofficial fan maps.</p>')
    home = page('MnM Titan: Monsters & Memories atlas', map_tools('overview'),
                bar + f'<div class="world"><div id="view" data-fit="cover-top">{inline_svg(out / "overview.svg")}</div>'
                f'<aside class="wkey">{"".join(side)}</aside></div>', viewer=True)
    write_atomic(out / 'index.html', home)
    write_atomic(out / 'overview.html', home)            # older links

    # ---- zone pages
    for zid, sheets in by_zone.items():
        z = zones.get(zid, {})
        ZONES_MENU = zones_menu(zones, by_zone, zid)
        for r in sheets:
            name = page_of[Path(r['file']).stem]
            if zid in TOPO:
                name = f'{zid}-classic'
            tabs = ''.join(f'<a class="{"on" if t is r else ""}" href="{page_of[Path(t["file"]).stem]}.html">'
                           f'{escape(t["level_title"] or t["level"] or "Map")}</a>' for t in sheets) if len(sheets) > 1 else ''
            svg_text = inline_svg(out / r['file'], r.get('crop'))
            bar = zone_bar(r['title'], z, zid, 'classic' if zid in TOPO else None, tabs)
            legend = legend_html(r['legend']) if r.get('legend') else ''
            body = (bar + f'<div id="view" data-fit="cover"{" data-legend=1" if legend else ""}>{svg_text}<a id="wchip" class="noprint" href="index.html#from={zid}" hidden>↗ World map</a></div>'
                    + (f'<p class="hint noprint" style="text-align:center;margin:4px">Legend below ↓</p>' if legend else '')
                    + legend + f'<p class="credit">{WIKI_CREDIT} Unofficial fan map.</p>')
            write_atomic(out / f'{name}.html', page(r['title'], map_tools(Path(r['file']).stem), body, viewer=True, zid=zid, page_btns=layers_menu(svg_text)))
        if zid in TOPO:
            write_atomic(out / f'{zid}.html', topo_page(out, zid, zones, by_zone, sheets))

    # ---- items page
    ZONES_MENU = zones_menu(zones, by_zone)
    rows = []
    for e in drops:
        ds = '<br>'.join(f'<a href="{poi_link(d["zone"], d["mob"]) if d.get("zone") in TOPO else page_of.get(d["sheet"], d["zone"]) + ".html#find=" + find_xy(idx, d)}">{escape(d["mob"])}</a> '
                         f'<span class="hint">{escape(d["zone_title"])} {d["ref"]}</span>' for d in e['droppers'] if d.get('sheet'))
        also = ' '.join(f'<a class="hint" href="{escape(safe_url(l["url"]))}" title="{escape(l.get("name") or l["source"])}">[{escape(l["source"])}]</a>'
                        for l in e.get('links', [])[1:])
        rows.append(f'<tr data-k="{e["kind"]}"><td><a href="{escape(safe_url(e["url"]))}">{escape(e["name"])}</a> {also}</td><td>{"Gear" if e["kind"] == "gear" else "Material"}</td>'
                    f'<td>{escape(e["summary"])}</td><td>{escape(" ".join(e["flags"]))}</td><td>{ds}</td></tr>')
    filt = ('<p><button class="btn" data-f="">All</button> <button class="btn" data-f="gear">Gear</button> '
            '<button class="btn" data-f="material">Materials</button> <span class="hint">Item names link to the wiki (other sources that have it in [brackets]); mob names jump to the spot on the map.</span></p>'
            '<script>document.querySelectorAll("[data-f]").forEach(b=>b.onclick=()=>{'
            'document.querySelectorAll("tr[data-k]").forEach(r=>r.style.display=!b.dataset.f||r.dataset.k===b.dataset.f?"":"none")})</script>')
    empty = '' if drops else '<p class="hint">No item data yet: the wiki couldn\'t be reached when this was built.</p>'
    body = (f'<div class="bar"><h1>Notable drops</h1><span class="meta">{sum(1 for e in drops if e["kind"] == "gear")} gear · '
            f'{sum(1 for e in drops if e["kind"] != "gear")} materials</span></div><div class="page">' + filt + empty
            + '<table><tr><th>Item</th><th>Type</th><th>Stats</th><th>Flags</th><th>Dropped by</th></tr>' + ''.join(rows) + '</table></div>'
            f'<p class="credit">{WIKI_CREDIT}</p>')
    write_atomic(out / 'items.html', page('Notable drops', '', body))
    print('site pages:', len(list(out.glob('*.html'))), '· search entries:', len(S))


if __name__ == '__main__':
    main(sys.argv[1])
