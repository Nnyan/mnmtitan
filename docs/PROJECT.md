# MnM Titan: project notes for whoever picks this up next

Read this first, then `README.md`, which is the user guide: install, build commands, data sources and the map
reading guide. This file covers what the README doesn't: the goals, what has been done and why, how the parts fit
together, what the owner likes and dislikes, the rules to keep, and what is still open.

Last updated 2026-12-10.

---

## 1. What the project is and what it is for

MnM Titan is a static fan atlas of **Monsters & Memories** (an MMO in the style of classic EverQuest). It works in the
spirit of the old **EQ Atlas maps on EQTitan**, which gave it its name. It has:

* one navigation map per zone and floor, with zone lines, mob camps and their levels, named mobs, NPCs, vendors,
  teleporters, stairs, and wizard and druid portal spots;
* a zone connection map, which is the home page;
* search, which also finds the notable drops of named mobs (taken from the wiki);
* print-ready PDFs and PNGs.

Goals, in the owner's words and as shown by their feedback:

1. **Everything is drawn from data, not by hand.** A rebuild picks up new community markers. Hand additions are
   allowed only in `extras/`, and each one names its source.
2. **No reliance on a single source.** The owner has said this explicitly. Cross-check the MnM Atlas, both wikis,
   cogm.app and community maps. `sources.json` makes the sources pluggable, and the README lists them.
3. **Easy to read at a glance.** Roads and paths must be easy to spot. Labels must not overlap. Text must be big
   enough to read. Nothing should be visually "busy".
4. **Runs by itself.** There is a daily update check (`build.py --update`). It installs on Windows, macOS and Linux,
   and can be hosted on a server. The public site is **mnmtitan.com**.

It is an unofficial fan project, not affiliated with the game's makers (Niche Worlds Cult), the MnM Atlas or the
wikis.

## 2. Hard rules (do not break these)

* **Don't extract or reverse-engineer game client files.** The game's terms forbid it. All map data comes from the
  MnM Atlas's published data. Don't suggest datamining.
* **Respect each site's terms.**
  * **monstersandmemories.wiki** says programs that copy it page by page aren't allowed. Automated access needs a
    Partner API key from a Site Admin (the `mnmwiki` source, `MNMWIKI_KEY`). **Don't scrape it.** One zone page
    (Vale of Zintar) was read once by hand for its location notes; that is the source of
    `extras/vale-of-zintar.topo.json`.
  * **The Miraheze wiki** (CC BY-SA 4.0) is read through its API at no more than one request a second, and cached
    for a week. It shows datacentre IPs, including cloud sandboxes, a bot check (403). That is why the README
    describes a "wiki sync" from a home PC.
  * **The MnM Atlas** repository states no licence. The README tells users to ask its maintainer before publishing
    the maps.
* **Credit every source** on the sheet or page that uses it: CC BY-SA content keeps its licence.
* Keep secrets (API keys) in `atlas.config.json`, which is never committed, or in environment variables.
* Development happens on a feature branch with a draft PR to `main` (at the time of writing, branch
  `claude/gifted-pascal-efk7ic`, PR https://github.com/Nnyan/mnmtitan/pull/1). Don't push to `main` directly.

## 3. Repository layout

```
build.py                 one command: fetch data, draw everything, export, build the site (see README)
install.sh / .ps1 / .cmd installers (venv, deps, schedule, shortcuts, wiki sync)
sources.json             default data sources (users override in atlas.config.json)
requirements.txt         numpy, scipy, scikit-image, shapely, pillow
extras/                  hand additions per zone, each with a source
  <zone>.json            extra markers (camps, passages...) for the main maps; see extras/README.md
  <zone>.topo.json       topographic-trial additions: mob areas from descriptions, cliff overrides
fonts/                   Inter (UI and topo sheets) and Kalam (hand-drawn maps), subset, OFL
tools/
  ground.py              decodes MnM Atlas ground.bin walk grids
  render.py, rough.py    the main hand-drawn, colour-blocked zone sheets (SVG)
  overview.py            the zone connection map
  zones_meta.py          out/zones.json: zone type, levels, connections, portals
  sources.py, wiki.py, drops.py, classify.py   drop data from the wikis
  site.py                the static HTML viewer (pan and zoom, layers, legend, search)
  topng.py, topdf.py     export through headless Edge or Chrome
  receive_wiki_cache.py  server side of the wiki sync
  topo.py, roads.py      topographic trial style (section 6)
  topo-preview/index.html  stand-alone viewer for topo sheets
docs/PROJECT.md          this file
src/   (ignored)         downloaded data: src/mnmatlas (a git clone of the atlas), src/wiki-cache
out/   (ignored)         everything built: zone pages, SVG, PNG, PDF, out/trial (topo), out/cache
```

## 4. How the main build works

`build.py` does the following, in order:

1. Clones or updates `src/mnmatlas` from github.com/ocombe/mnmatlas. **Tile images are not checked out.** Code
   that needs map art reads it with `git show HEAD:<path>` (see `roads.stitch`).
2. Builds the zone table (`zones_meta.py`).
3. Draws each zone and floor (`render.py`):
   * terrain from the walk grid;
   * markers from `data/<zone>/markers.json` plus `extras/<zone>.json`;
   * labels placed so they don't collide.
4. Draws the connection map (`overview.py`).
5. Builds the drops and search data (`drops.py`), from every enabled "drops" source.
6. Writes the site pages (`site.py`).
7. Exports PNGs and PDFs (`topng.py`, `topdf.py`).

**Site pages share one header and zone title bar** (`site.header_html`, `site.zone_bar`, styles in
`site.HEAD_CSS`): brand, Zones menu, World map, Items, search, then the page's own buttons, zoom and Download. Zone
pages with both styles carry a Topographic / Classic switch at the right of the title bar, so switching moves
nothing. `topo_page` swaps the topo template's own header (`header.tp`, kept for the standalone trial) for these.

**World map (home page).** `overview.py` marks the map area (`data-map-view`, the two panels) and the sheet's title
and key (`#sheet-title`, `#sheet-key`, `.sheet-margin`), which the page hides. The key and port lists are written to
`out/overview-key.json` and shown in a steady side panel (`aside.wkey`; a Key button opens it on phones). The site
viewer's cover mode (`#view data-fit="cover"`, or `"cover-top"` for the world map, which starts at the top) fills
the window, zooms out no further than the whole map and never pans off it. Classic zone pages use it too, so every
map fills the window the same way. On classic sheets the numbered badges, travel and portal
medallions (`.bdg`) keep a steady size on screen (CSS scale `--bs` = min(.75, .75 × sheet units per screen pixel),
set by the viewer), and level/name tags, travel pills and leader dots (`.lbl`, `--ls`) grow with the map only to
1.4×, shrinking towards their own marker (`transform-origin` on each). Prints and PDFs are unchanged. `index.html#from=<zone>` outlines that zone in red and centres on it: the header's World
map link and the "World map" button that appears on a fully zoomed-out zone map both go there.

**Zone theme colours.** `zones_meta.THEME` gives each zone a light colour (`theme(zid)`; unlisted zones get one from
their id). The world map fills each zone shape and card with it (edge: `shade(colour, .5)`); topo sheets blend it
into the low ground tints (70/55/25 % on the first three stops). Desert zones (`DESERT`) keep their sand palette.

**Shallows.** `render.wet_grid` is shared by both styles: walkable ground below the surface of the water next to it
is shallow water, not land (the walk grid only flags water as swimmable once it's 2.5 m deep).

Only what changed is redrawn. Files are swapped in whole. `.build.lock` stops two builds running at once.

Atlas data in brief:

* **Zones.** There are about 31 zones in `src/mnmatlas/data/`. Each zone folder has `ground.bin` (walk grid),
  `markers.json`, `routes.json` (only exit-to-exit distance metadata) and its map-art tiles
  (`assets/tiles/<zone>/<z>/<x>/<y>.webp`, with `coordinateZoom` 6; a zoom-5 tile pixel is 2 map pixels).
* **Walk grid.** `ground.load(site, zone)` returns `meta`, `col`, `px`, `py`, `h`, `lv` and `swim`:
  * raster cells are 3 m across;
  * there are heights only where a player can walk;
  * `meta['project']` holds the atlas's slanted projection.
* **Marker shapes.** Some markers carry a `shape`. It is either an `area` (circle, rect or outline) or a `path`
  (a patrol route, optionally a loop). 13 zones have them; Vale of Zintar has none.
* **Missing data.** There are relief heightmaps only for grimtide-sanctum and sunken-resort.

## 5. Data sources and what each one is good for

| Source | Gives | Status / notes |
|---|---|---|
| MnM Atlas (mnmatlas.com, github ocombe/mnmatlas) | Walk grids, markers, map art, world map | Main map source. Markers are community-made. |
| Monsters and Memories Wiki, Miraheze (CC BY-SA 4.0) | Named-mob loot, item stats | Default drops source, read through its API. Blocked (403) from cloud machines. |
| monstersandmemories.wiki | Zone pages with location notes, loot | Partner API only, with a key (`mnmwiki`, off by default). Don't scrape. |
| cogm.app (Monsters and Memories map) | Zone connections, level ranges | Used to cross-check levels and connections. |
| Ganderdot's Vale of Zintar map (CC BY-SA 4.0) | Hand-made map | Used for the Keeper's Bight valley walls. Its coloured dots are unexplained, so they aren't used. |
| Maggot's Shaded Dunes map (CC BY-SA 4.0) | Place names | Credited on the Shaded Dunes topo sheet. |

When you find a new source, add it to this table and to the README. If it can be read by a program and its terms
allow it, add it to `sources.json` as well.

## 6. The topographic trial (current focus)

`tools/topo.py` is a second map style. It is a true top-down survey-sheet plan in game metres, with contours every
5 m (labelled every 25 m), soft hill shading, a real coastline and shallow water, labels without boxes, and
switchable layers.

**Status.** It is **the live zone page** for every zone it can draw: the single-floor outdoor zones whose walk grid
is a raster, except cities. That is 9 zones as of 2026-12-10: Evershade Weald, Glass Flats, Great Cavern Sea,
Keeper's Bight, Scarwood, Shaded Dunes, Shallow Shoals, Sungreet Strand and Vale of Zintar.
* It was tuned on Vale of Zintar (desert).
* **Cities** (zone type `city` in `out/zones.json`) with one floor get a **city plan** instead (`render_topo(...,
  city=True)`, since 2026-12-12): Night Harbor (vector walk grid) and Faelindral. See "City plans" below.
* Dungeons, multi-floor zones and multi-floor cities (Underdocks, Ail Vorith) keep the classic hand-drawn page.

### City plans

The owner wants cities to look like cities, with streets to find your way along, in the spirit of the EQ Atlas:
clean, colourful and hand-drawn rather than a strict survey sheet.
* **Drawn at `CITY_PX_PER_M` (3 px per metre)** instead of 0.8, so streets read and shops have room for names.
* **Buildings from the walk grid** (`city_plan()`): the grid covers streets and floors inside buildings alike, but a
  wall is a sudden step in height (> 1 m) between neighbouring cells. Both sides of a step split the ground into
  pieces; pieces over 5600 m² are open ground (streets, squares, parks), smaller ones are building floors;
  unwalkable ground closed in by the city (under 20000 m²) is a solid building. Only the top of each step is drawn
  as a wall. Piers come out as buildings; some buildings open to the street show as outlines only.
* **Look** (`city_ground()`, colours in `CITY_C`): parchment streets with a paper grain, the sea hatched with a
  ripple along the shore, buildings inked with a slight wobble and a light hatch, and **coloured by district**
  (`DISTRICT_COLS`; each building takes the colour of the nearest district label). No contours, no traced roads.
* **Tree cities** (`TREE_CITY`, Faelindral): each platform is drawn as its own round deck over a mottled forest
  canopy, stacked and shadowed, joined by its bridges. The atlas walk grid of Faelindral is **flat** (every cell at
  height 0), so the platforms' levels come from the atlas map art instead (`tree_decks()`): decks are found as
  circles on their dark rims (Hough transform), trunk rings as pale blobs, bridges as the art's woodwork outside
  the decks, and where two decks overlap, the one whose rim is drawn across the other is above it. The art gives
  that order only, not heights, so no tier numbers are shown. The owner noted most platforms are their own level.
* **People and services** get a lettered icon by category (`CITY_ICON`: V vendor, ! quest, • notable, G class
  trainer, T tradeskill, F forge, B bank, Z inn, S stable, ~ fishing). Bank, inn, stable, trainer, forge and respawn
  are always named; the rest only where there is room (hover, search and `#poi=` reach them all). Zoomed out, the
  district names win over shop dots.
* The page's switch reads **City plan / Classic**; the Layers card lists only the layers a sheet has (Buildings and
  walls for a city, no Contours).

How it fits into the build and site:
* `build.py` runs `topo.py SRC OUT --site [zones]` right after `render.py`, which writes `out/topo/<zone>.topo.svg`.
  A zone that fails is reported and keeps its classic page; the build goes on.
* `site.py` then writes `<zone>.html` as the topographic viewer, using `topo_page()` with
  `tools/topo-preview/index.html` as the template. The sheet is embedded, so the page works from disk too. The
  template has:
  * `window.TOPO_SITE`, which gives the zone list of every zone, a home link and a "Classic map" link;
  * the site search box, which reads `search-index.js`.
* The classic page moves to `<zone>-classic.html`, which keeps the PNG, PDF and print downloads and links back.
* Search results and the item list link to topo zones as `<zone>.html#poi=<name>`. The viewer opens at that point
  of interest and shows its popup.

### Running it

```
.venv/bin/python tools/topo.py src/mnmatlas out vale-of-zintar shaded-dunes
```

The second argument is the **site output folder `out`**, not `out/trial`:

* the sheets are written to `out/trial/<zone>.topo.svg`;
* zone level data is read from `out/zones.json`. If you pass the wrong folder, named mobs lose their red
  "above the zone's level" colour without any error.

`tools/roads.py` caches its traced roads in `out/cache/<zone>.roads.json`. The cache is keyed to the git revision
of the tile folder, and tracing takes about 30 seconds.

**Preview.** Each run also writes a ready-to-serve viewer to `out/trial/preview/`:
* `index.html`, copied from `tools/topo-preview/index.html`;
* each sheet, saved as `<zone>.svg`;
* `zones.json`, listing every zone rendered so far.

Serve it with `python3 -m http.server` from that folder. Each run also writes `out/trial/topo-maps.html`, a
single file with every sheet embedded (`window.TOPO_EMBED`). It opens straight from disk with no server, and is the
file to hand the owner. The viewer has:
* a zone picker, which remembers the last zone and supports `#zone` hash links;
* a **map that fills the window**, edge to edge. **Fit** fills the window and may crop the long side. You can zoom
  out until the whole map shows, but no further. The map can't be panned off the screen. Outside the map there is
  only the plain background: the sheet's white margins, title and drawn key are hidden.
* three **compact cards**, opened from buttons in the bar, one at a time. Each card floats over the top-right
  corner, about 300 px wide, and becomes a bottom sheet on phones. The open card and the text size are remembered.
  Esc closes a card.
  * **Layers:** check boxes for each layer, remembered in localStorage (`topo-layers-off`).
  * **Legend:**
    * the zone's levels and portals;
    * the **mob level colours** used on this zone;
    * a scale bar that follows the zoom;
    * the map key in groups;
    * notes and credits.
    It has its own text size (A−/A+, or ctrl+wheel).
  * **Mobs:**
    * a filter box;
    * one entry per mob name. A name with one camp is a single row. A name with several camps is a heading with
      one row per camp, labelled "near <nearest place>" and sorted by level.
    * named mobs listed under their camp, and loose named mobs at the end;
    * no level text: the colour shows the level, and hovering shows the exact range.
    Clicking a row zooms there and flashes a ring.

**Level colours (`BANDS` in topo.py, the same on every zone):**

| Levels | Colour |
|---|---|
| 1–10 | green |
| 11–20 | yellow-green |
| 21–30 | gold |
| 31–40 | orange |
| 41–50 | red |
| 51+ | plum |
| no level in the data | grey |

The colour is picked from the middle of the mob's level range. It fills the camp triangles and named-mob diamonds
on the map, and the Mobs list. Named mobs well above the zone's level keep a red name. Many Vale of Zintar camps
have no levels in the atlas data, so they are grey.

**Grid numbers** sit just inside the map's edge (`L-grid` layer), not in the margin. They have only a faint light
edge, not a white box (the `.soft` class).

**Zoomed-out view.**
* When the normal labels would be too small to read (under 0.9 screen pixels per sheet unit, so crowded small zones switch over too), the viewer adds class
  `far`. This hides the small labels (`.T-lab`, the normal grid numbers `.gn`) and shows the `.T-over` group.
* `.T-over` holds big names for areas, zone lines and landmarks, plus big grid numbers. These are sized for the
  whole map seen at about 1000 px (`OV` in topo.py) and placed so they cover no point of interest.
* The `.T-over` group is hidden in the plain SVG, so prints are unchanged.

**Hover popup.** The legend data has `pois` (x, y, name, description, kind) for every point of interest. Hovering
(or tapping, on a touch screen) near one shows a small popup with its name and type.

**Zone-line links.** Clicking (or tapping) a zone line's symbol or name opens the map of the zone it leads to, at
every zoom. `render.exit_zone()` finds the zone: the marker's `toMap`, else the mapped zone whose title is in the
exit's text (longest match). On topo sheets the symbol and both labels are wrapped in `<g class="zl"
data-zone="<id>">`, exit entries in `pois` carry the id as a sixth field, and the viewer navigates on a click that
didn't move (a drag never does). Classic sheets wrap the exit callout in `<a class="zl" href="<id>.html">`, which
the classic viewer already follows. Portals, boat routes and exits to unmapped zones stay plain.

**Landmarks.**
* Place names with atlas priority under 70 (towers, caves, statues, wrecks, the Wizard Pyramid Chamber...) get a
  survey-point marker (a ring with a dot) at their spot, with the name beside it, so the name points at something.
* Names with priority 70 or more are areas, with the name centred and no marker.

Nothing needs setting up per zone:
* `render_topo` writes the legend content as JSON into each sheet, in `<metadata id="topo-legend">`:
  * key symbols, as SVG snippets;
  * level bands;
  * mobs grouped by name, then by camp, with their positions in map-local pixels, plus `offset`.
* The sheet carries `data-map-view` (the map rectangle).
* The title block and drawn key are in `<g id="sheet-title">` and `<g id="sheet-key">`, and the margins are marked
  `.sheet-margin`. The viewer hides all of these, but they stay in the file, so PNG and print exports are still the
  full sheet with its key.
* Any new zone rendered by topo.py gets the same viewer.

**Visual checks.** The owner wants every visual change checked before it is shown. Do it with Playwright (Chromium
is preinstalled on the cloud sandbox), taking screenshots of the whole sheet and of close-ups. While iterating,
the owner has been sent a private claude.ai artifact holding the preview page and both SVGs.

### How a sheet is made (render_topo, in order)

1. **Projection.** The atlas draws terrain at a slant: each point is lifted up the page by its height.
   * `Plan(meta['project']).fwd(x, z)` removes the slant.
   * `S(u, v)` maps the plan to sheet pixels, at `PX_PER_M = 0.8`.
   * North (+x) is up and east (−z) is right.
   * `to_plan(x, y)` moves any atlas-pixel marker to the sheet, through the nearest walk cell (a cKDTree).
2. **Terrain classes.** Each cell is classed as land, shallow water, swimmable water or rock (unreachable).
   * Rock overrides from `extras/<zone>.topo.json` `cliffs` are applied here. A cliff is a world-coordinate
     polygon, optionally `below_m` (only cells under that height become rock). Its edges are wobbled and
     softened so they don't look drawn with a ruler.
3. **Ground tint.** A raster (an embedded PNG) colours land by height (`TINTS` per biome) with light hill shading.
   * Rock gets `rock_relief()`, a **made-up** relief: there are no real heights there. It is a soft,
     **partly see-through** brown, a darker step of the high-ground colour, with alpha about 165 at the edge
     and 210 inside, and broad smooth shading.
   * The owner asked for it smooth, not busy, and not solid-looking (see section 7).
4. **Contours.** Drawn from a smoothed height surface, only on reachable ground.
5. **Mob areas and patrol paths.**
   * From atlas marker shapes: areas are dashed tinted outlines, and paths are dotted lines with a white edge and
     chevrons.
   * From `extras` `areas`: each area is anchored on markers or labels named in `near`. It spreads over walkable
     ground by geodesic distance (`radius_m`, optionally `extend_north_m`) and is given an irregular outline.
     The label reads "<name> roam".
6. **Roads (layer `L-roads`).**
   * **Known roads.** `roads.find_roads()` traces the pale road lines in the atlas map art, using a ridge filter on
     colour saturation over sandy ground. **It is tuned for desert art only**: `GROUND['desert']`; other biomes need
     their own ground colour range.
   * **Cleanup.** In topo.py, a known road is kept only where at least 70% of it is walkable. Pieces are joined end
     to end (`join_roads`). Short, winding or self-crossing pieces are dropped, as are short isolated pieces.
   * **Estimated roads.** Gaps, and links from zone lines and big places (priority ≥ 70) more than 160 px from a
     road, follow the cheapest walkable path. The cost is 1 + 10 × slope, ×3 in shallow water, on a ds=4 grid
     with skimage `MCP_Geometric`.
   * **Drawing.** Known roads are **solid teal `#0f766e`** and estimated roads **dashed amber `#e08a00`**. Both get
     a white edge, and both are smoothed with Chaikin curves so they bend gently, as walked roads do.
7. **Symbols.**
   * **Exits and portals.**
   * **Camps.** A red triangle, with the name off to the side on a thin leader line, and no level on the map.
   * **Named mobs.** A diamond at the spawn spot, named beside it when there is room, otherwise on a leader line.
     A named mob that is well above the zone's level is drawn **red, with no "!"**.
   * **NPCs, services and place names.**
8. **Label placement.**
   * Place names go first, then labels beside their symbol, then named mobs, then area names, then callouts.
   * `place_block` and `callout_block` search outward for free space, so nothing overlaps.
   * `LS = 1.35` scales all map labels.
9. **Key, below the map.**
   * Symbol key: road and estimated road, areas, paths, rock and the others.
   * **"Mobs and levels" list**, in four columns: camps with their named mobs nested under them. Levels appear
     only here.
   * Credits, built from the sources actually used, including `extras` `credit`.

Every map element is wrapped in `<g class="L-<name>">`:

```
areas, paths, roads, camps, named, npcs, exits, places, contours, grid
```

`site.py` and the preview hide layers by these class names.

Set `TOPO_DEBUG=1` to print each known road piece (length, whether it crosses itself, its ends) during a render.

### extras/<zone>.topo.json format

```json
{
 "_about": "free text",
 "credit": "goes on the sheet",
 "areas": [{"name": "Sand giants", "near": ["Sand Giant City", "Sand giants"], "radius_m": 330,
            "extend_north_m": 0, "source": "wiki location notes"}],
 "cliffs": [{"name": "West wall of the Keeper's Bight valley", "world": [[x, z], ...], "below_m": 52,
             "source": "Ganderdot's map and the atlas art"}]
}
```

`near` names are matched, without regard to case, against marker and label names on that zone. An area whose names
are all missing is skipped, and a message is printed.

## 7. What the owner has asked for (design preferences)

This feedback came from several rounds on the Vale of Zintar topo sheet. Keep to it on every zone:

* **Text.** Clicking or dragging the map must never select its text (`user-select:none`; done in `site.py` and in
  the preview). The legend and zone text must be big enough to read.
* **No cross-hatching.** Unreachable ground used to be white, then hatched, then solid. Now it is a **soft,
  smooth, partly see-through darker brown**, like the high ground just south of the Glass Flats zone line but a bit
  darker. It must not be busy or look solid.
* **Labels.** Labels must not overlap: crowded areas such as Sand Giant City put mob names off to the side on
  light leader lines. Named mobs are named **near their own spawn spot**, not in a column.
* **Levels.** Numeric mob levels stay **off the map**. They go in the key's list. Higher-level mobs stay **red**,
  with no "!".
* **Feature layers.** Mob roaming areas, plus patrol paths of named mobs and NPCs as coloured dotted lines, each
  switchable.
* **Roads must stand out on every map.**
  * They should be smooth and gentle with few sharp turns, because people and horses made them.
  * Guessing where a road logically goes is fine, as long as **estimated parts look different** (a contrasting
    colour or dash).
  * Most zones have roads; find them even where the atlas art makes them faint.
* **Valleys should read as valleys.** Example: the way to the Keeper's Bight zone line is a narrow valley, like the
  way to Glass Flats.
* **Viewer layout.**
  * The map fills the browser area, with no page or white margins around it.
  * Grid numbers sit on the inside edge of the map.
  * Legend and Mobs each open by clicking, as compact panels (not wide columns).
  * Mob levels are shown by a colour code, not as text. A mob name with several camps lists each camp separately
    under that name.
  * Zoomed all the way out, the main area and landmark names must be big enough to read without covering points of
    interest. Hovering a point of interest shows its name in a small popup.
  * Every name must point at something on the map (hence the landmark markers).
  * These settings are the template for every map: no per-zone tweaking.
* **Consistent pages.** Switching between the topographic and classic map of a zone must not move the header or
  title bar. Every page uses the same header.
* **World map.** Fills the window like the zone maps (zooming out stops at the whole map), with the key in a steady
  side panel. Colourful: each zone has a subtle theme colour, also used on its own map (deserts stay sand).
* **Zooming out of a zone map does not jump to the world map** (too easy to trigger by accident); a World map button
  appears instead, and the world map highlights the zone you came from.
* Clicking an adjoining zone's name on a map opens that zone's map.
* **The point of the project:** a homage to the hand-drawn EQ Atlas maps, done as a modern take: clean, colourful,
  and a great way to navigate and find points of interest. Don't lose that in the survey-sheet detail.
* **Cities should look like cities** (buildings, streets, shops) and let you navigate the streets. They need not be
  strict topo maps: lean on the hand-drawn theme. Faelindral is a wood-elf city on platforms in the trees, not a
  street town like Night Harbor.
* The owner once asked for "paths", and an attempt that drew walking routes from the wizard portal to every zone
  line was **wrong**. They meant terrain (the valley) and real roads. Ask, or show a draft, when a request is open
  to more than one reading.

## 8. History (git log, newest first)

| Commit | What |
|---|---|
| (next) | City plans for single-floor cities (Night Harbor, Faelindral): buildings and walls from the walk grid, district colours, service icons |
| 30aee30 | Classic zone maps fill the window like the topographic ones; their markers keep a steady size on screen |
| a8213e2 | World map fills the window with a steady key panel, zone theme colours (world and topo maps), World map link and button, zone highlight |
| 368132e | Same header and title bar on both map styles; shallows drawn as water on classic maps |
| e423d08 | Zone-line names on every map open the zone they lead to |
| 24f35c7 | Topo: big names and grid numbers when zoomed out, hover popups for points of interest, landmark markers, no white box behind grid numbers |
| 13ba8db | Topo viewer: map fills the window, grid numbers inside the edge, Layers/Legend/Mobs as compact cards, mobs coloured by level band, camps listed per camp under their name |
| 54fc4f3 | Topo: one self-contained HTML file (`out/trial/topo-maps.html`) |
| 0ba4d42 | Topo viewer: legend in its own panel, embedded legend data, preview folder written by topo.py |
| ec922bc | Topo: soft see-through rock; project notes (this file); topo preview page in the repo |
| 627ba7c | Topo: rock relief, smoother roads, estimated road links (amber), winding pieces dropped |
| e218a1e | Topo: roads traced from atlas art, wiki-based mob areas for Vale, Keeper's Bight valley walls |
| ba47ba3 | Topo: switchable layers, mob areas and patrol paths from atlas shapes |
| 1b42304 | Topo: mob labels on leader lines, levels moved to the key, no hatch |
| 5bab704 | Site viewer: no text selection when clicking or dragging the map |
| 199d9ab | Topo: larger labels and key, coloured unreachable ground |
| a01e6bf | Site redesign: connection map as home page, header menus (Zones, Layers), legend below the map, Inter font |
| 9eeaefd, 413e70e | Topographic trial started on Vale of Zintar |
| 4dd911e and earlier | Main atlas: installers, daily updates, wiki sync for servers, pluggable sources, world-geography connection map, drops and search |

## 9. Open work and ideas (roughly in priority order)

1. **Roads on non-desert zones.**
   * `roads.py` has only `GROUND['desert']`. Add ground colour ranges for temperate and other art and test them
     zone by zone.
   * On Shaded Dunes it currently finds only false lines over rock. These are filtered out, so that zone has no
     roads yet.
2. **More zones in the topo style.**
   * Add biomes to `BIOME` and `TINTS`/`ROCK_TINTS`.
   * Try every single-floor outdoor zone.
   * Multi-floor zones and dungeons aren't supported.
3. **Done (2026-12-10): the topo style is the zone page for the 9 zones it can draw.** Next steps:
   * **Multi-floor cities and dungeons** (Underdocks, Ail Vorith, dungeons). Bring the same viewer to them: either a
     sheet per floor (needs multi-level support in `render_topo`), or legend metadata added to the classic sheets.
   * **Vector-format zones.** Caves of Irem and Glinting Hollow have one floor but a vector walk grid (Night Harbor
     is drawn as a city plan since 2026-12-12).
   * **City plans:** tell piers apart from buildings; guild names from the atlas' `trainers` list on their buildings.
   * **PNG/PDF exports** of the topo sheets.
   * **Known rough spots:**
     * Great Cavern Sea draws some unreachable rock as straight-edged wedges.
     * Glass Flats has a rectangular block of rock along its south-west edge, from the walk grid's bounds.
     * Evershade Weald is crowded when zoomed in; its labels overlap there.

   Earlier note: **Bring the topo style into the build and site** (for example as a style switch on zone pages), once the owner
   approves the look. Reuse the viewer (cards, level colours) from `tools/topo-preview/index.html`, which reads the embedded legend
   data. The main hand-drawn site (`site.py`) still shows its legend as a section below the map; the owner wants
   one consistent template.
4. **Mob areas for other zones.** These come from atlas marker shapes (13 zones have them) or from `extras` written
   with a named source. Only Vale of Zintar has description-based areas so far.
5. **The Keeper's Bight valley.** The walk data there shows a basin rather than walls, so the walls are a
   hand-drawn cliff override credited to Ganderdot and the atlas art. Check this in game, or against new atlas
   data, when possible.
6. A 70 px leftover piece of known road near Keeper's Bight is kept because it touches the main road. It is
   harmless, but could be merged into the main road.
7. **Wiki access.** Ask a monstersandmemories.wiki Site Admin for a Partner API key. That would allow mob location
   notes and patrol information to be read properly instead of entered by hand.

## 10. Environment notes for agents

* **Python.** Use `.venv/bin/python`. The system `python3` has no scipy.
* **Network.** The cloud sandbox's allowed hosts include the Miraheze wiki, `static.wikitide.net`, `mnmtitan.com`,
  `monstersandmemories.wiki` and `cogm.app`. GitHub goes through git and `gh`.
* **Files.** `src/` and `out/` are not in git: rebuild them with `build.py` (or `--offline` to use the cache).
