# MnM Titan — a hand-drawn Monsters & Memories atlas

Flat colour-blocked, pencil-style navigation maps of every charted Monsters & Memories zone, built in the spirit
of the classic EQ Atlas maps on [EQTitan](http://eqtitan.com/), which inspired the name: zone lines, numbered camps with level ranges, named mobs labelled on the map,
teleporters and floor links you can follow, wizard/druid portal spots, and a zone-connection overview.

Everything is drawn from data, not traced by hand, so a rebuild picks up new community markers automatically.

*A fan project. Not affiliated with EQTitan, the MnM Atlas project, the Monsters and Memories Wiki, or the makers
of Monsters & Memories.*

## Install

**Windows:** double-click **`install.cmd`**.
**macOS / Linux:** open a terminal in this folder and run `./install.sh`.

Get the folder with `git clone https://github.com/Nnyan/mnmtitan.git` so the daily update can also pull code
fixes (a ZIP download works too, but only the map data will update).

The installer:

1. Checks for **Python 3.10+**, **Git** and **Edge/Chrome/Chromium**, and offers to install whatever is missing:
   winget on Windows; Homebrew, apt, dnf or pacman on macOS and Linux.
2. Creates a private Python environment in `.venv` and installs the latest compatible packages. Your system Python
   is left alone.
3. Asks whether you want print PDFs (they add 20–40 minutes to each full rebuild) and saves that choice in
   `atlas.config.json`.
4. Downloads the **latest** MnM Atlas data and wiki pages, and builds the atlas.
5. Adds shortcuts: a **MnM Titan** shortcut on the Desktop and a Start menu folder on Windows (including *Update
   now*, the update log and *Uninstall*), or an applications-menu entry on Linux.
6. Schedules a **daily update check**: Task Scheduler at 06:30 and 15 minutes after sign-in on Windows, cron at
   06:30 on macOS and Linux.

Options: `install.cmd -NoPdf`, `-Yes` (no questions), `-UpdateTime 21:00`, `-NoSchedule`, `-NoShortcut`, and
`-Uninstall`. For `install.sh` use `--no-pdf`, `--yes`, `--no-schedule` and `--uninstall`.

### Staying up to date

The daily check runs `build.py --update`, which:

* updates this project's code, if you installed it with `git clone`;
* upgrades the Python packages, once a week;
* fetches the latest MnM Atlas data, and rebuilds everything if it changed (or if the code changed);
* otherwise refreshes the wiki drop data once it's a week old, which takes about a minute;
* otherwise does nothing.

What it did is written to `logs/update.log`, and the index page shows the date of the map data and of the last
build. To update by hand, use the **Update MnM Titan now** shortcut or run `.venv\Scripts\python build.py --update`.

### Hosting on a server

The wiki shows many datacenter IPs a "checking your connection" page instead of its API, so a server may not be
able to refresh the drop data itself. In that case let one or more home computers fetch the wiki and send the
cache over SSH. The installers set this up:

* **Server:** `./install.sh --wiki-offline`
* **Each sending computer:** `install.cmd -WikiSync atlas@server -WikiSyncServerDir /home/atlas/mnmtitan` on
  Windows, or `./install.sh --wiki-sync=atlas@server --wiki-sync-dir=/home/atlas/mnmtitan` on macOS/Linux. It
  creates a key, schedules a weekly send (Sundays 05:00), and prints the one line to add on the server. Add
  `-SkipBuild -NoSchedule -NoShortcut` (or `--skip-build --no-schedule`) to a computer that's already installed.

The server keeps whichever cache is newest, so several computers can send. What the installers do, by hand:

* **On the server**, set `"wiki_online": false` in `atlas.config.json`, and add a key for the sync to the atlas
  user's `~/.ssh/authorized_keys`, locked to the receiver so it can do nothing else:
  `command="/path/to/.venv/bin/python /path/to/tools/receive_wiki_cache.py",restrict ssh-ed25519 AAAA... wiki-sync`
* **On the PC**, set `"wiki_push": {"target": "user@server", "key": "~/.ssh/that_key"}` and run
  `build.py --wiki-sync` weekly (it refreshes the cache if it's a week old, then sends it). The server checks
  the file and refreshes its drops and search straight away.

## Manual setup (if you'd rather not use the installer)

```
pip install -r requirements.txt
python build.py --serve
```

You can also skip the server and just open `out/index.html` straight from disk.

| Command | What it does |
|---|---|
| `python build.py` | update data, draw everything, PNG + PDF, build the pages |
| `python build.py --serve` | same, then open it at http://localhost:8000 |
| `python build.py --serve-only` | serve what's already built |
| `python build.py --zones scarwood night-harbor --no-pdf` | quick redraw of a few zones |
| `python build.py --papers letter` | PDFs for one paper size only |
| `python build.py --update` | check every source and rebuild only what changed (this is what the daily task runs) |
| `python build.py --offline` | don't fetch new data (uses the cached map data and wiki pages) |
| `python build.py --no-drops` | skip the wiki drop table, so item search is off |

## Browsing

`out/index.html` opens on the zone connection map (the world map): click any zone to open its map. It fills the
window, each zone in its own colour, with the key and port destinations in a side panel. The **Zones** menu in the
header lists every zone by type (cities, outdoor zones, dungeons) with its recommended level, and filters as you
type. **World map** in the header goes back to it from any zone, centred on that zone and outlined in red; a fully
zoomed-out zone map also shows a World map button. Zones with both map styles have a **Topographic / Classic**
switch in the title bar.

Each zone page shows the map as SVG, so it stays sharp at any zoom. The map fills the window and resizes with it.
Scroll, pinch or double-click to zoom towards the pointer (shift-double-click zooms out), drag to pan, and use
**+**, **−** and **Fit** (or the `+`, `-` and `0` keys). Floor tabs switch levels in multi-level dungeons. The
legend is a normal section below the map, so zooming the map leaves it alone: click any entry to find it on the
map. **Download** has the PNG, the full SVG sheet, the PDFs (when built) and Print.

### Layers

The **Layers** menu in the header switches off what you don't need: place names, camps, camp levels, named mobs,
named labels, outlier flags, hazards, NPCs and vendors, services, secrets, teleporters and stairs, exits, portals,
grid and compass. It also has presets:

* **Clean**: terrain, exits and grid only.
* **Hunting**: camps, named mobs, levels, outliers, portals and exits.
* **Town**: places, NPCs, services and teleporters.
* **All**: everything.

Your choice is remembered from page to page, and Print prints what you see. The ready-made PDFs and PNGs always
include every layer, and the legend.

### Search

Every page has a search box (press `/` to jump to it). It searches zones, camps, named mobs, NPCs and vendors
(by name, role or what they sell), places, exits, portals, and **notable drops**. Pick a result and the right map
and floor open, zoomed to the spot with a pulsing red ring. Hidden layers switch back on if needed. Item results
link to the item's wiki page and list each named mob that drops it, each with a link to its spot.

`items.html` lists every notable drop: about 1,060 gear pieces with stats, and a few dozen rare crafting
materials. You can filter it to gear or materials. Vendor junk, quest items and keys are left out.

## Printing

Every map is exported as an **edge-to-edge vector PDF** in `out/print/`, turned to suit its shape, on four paper
sizes: `*.letter.pdf`, `*.a4.pdf`, `*.tabloid.pdf` (11×17) and `*.a3.pdf`. `atlas.<paper>.pdf` is the whole
set in one file: the zone-connection map first, then every zone and floor.

For true edge-to-edge prints, choose your printer's **borderless** option and **100% / actual size** scaling.
You can also print straight from a zone page with the *print* button (the page sets zero margins).

## Reading a map

* **Red circles**: mob camps with their level range (`L25–26`).
* **Purple double diamonds**: named mobs, with the name and level written beside them.
* **Red `!`**: an outlier, a mob well above the zone's recommended level. Outliers are also listed in the legend.
* **W / D / E medallions**: wizard portal landing, druid ring, wizard Exodus spot.
* **Teal ★**: teleporter (pad or teleporter NPC), with its destination in the pill.
* **Dashed tinted outlines**: camp areas, where a camp spreads out. **Dotted lines**: patrol routes of mobs or
  NPCs that roam.
* **Place names**: districts, buildings and landmarks; every one is on the map (smaller if space is tight) and in
  the search.
* **Lettered circles**: stairs, ladders and lifts. The same letter marks both ends, so **A** on Floor 1 is
  **A** on Floor 2.
* **Boxed callouts**: zone lines and dungeon entrances. They are also listed under *Getting around*.
* **Grid**: A–H across and 1–n down. Every legend entry gives its square, e.g. `D3`.
* **Game coordinates** (optional, off by default): Monsters & Memories doesn't show players their position today,
  but if it ever does, add `"grid": {"game_coords": true, "step": 500}` to `atlas.config.json`. Every sheet then
  gets a dotted grid labelled in game units (its own *Game coordinates* layer). The positions come from the
  MnM Atlas projection, so treat them as approximate until checked in game.
* Green bands show elevation, hatched grey-brown shows cliffs and impassable ground, and blue shows swimmable water.
  A dashed ring means the spot is approximate.

Builds only redo what changed: unchanged sheets keep their SVG, PNG and PDFs (add `--all` to `tools/topng.py` or
`tools/topdf.py` to force them). Files are swapped in whole, so a server never shows a half-built page, and only
one build or update runs at a time (`.build.lock`).

### Topographic zone pages

Every single-floor outdoor zone (9 so far) opens in the topographic style described below. Its classic hand-drawn
map, with the PNG, PDF and print downloads, is one click away under **Classic map**. Cities, dungeons and
multi-floor zones keep the classic page for now.

Cities on one floor (Night Harbor, Faelindral) open as a **city plan** instead: buildings, walls and streets traced
from the walk data, buildings tinted by district, and a lettered icon for every vendor, quest giver, trainer, bank,
inn and stable. Faelindral, a tree city, is drawn as separate wooden platforms over the forest canopy, stacked (with shadows) in
the order the atlas art draws them, joined by their bridges. The build draws these sheets itself (`topo.py --site`, into
`out/topo/`).


`tools/topo.py` draws a second style of sheet: a true top-down plan in game metres with contour lines (every 5 m,
labelled every 25 m), hill shading, a real coastline with shallow water, and labels that sit on the map with no
boxes. Named mobs are named at their spawn spot and camps sit off to the side on a thin leader line; levels are
in the key's "Mobs and levels" list. The MnM Atlas draws its terrain at a slant, lifting each point up the page by
its height, so this style drops that slant and moves every marker to match. Heights only exist for ground a
player can reach, so cliffs and mountains have no contours: they get a soft, partly see-through brown relief instead, a darker step
of the high-ground colour. It is made up (rising gently from the edge of walkable ground) and only shows that
nobody can go there.

Everything on the sheet sits in a layer (`L-areas`, `L-paths`, `L-roads`, `L-camps`, `L-named`, `L-npcs`,
`L-exits`, `L-places`, `L-contours`, `L-grid`) a viewer can hide. Mob areas and patrol paths come from the shapes
drawn on MnM Atlas markers. Roads are traced from the atlas map art by `tools/roads.py` (tuned on desert art for
now; the result is cached in `out/cache/`) and drawn solid teal. Gaps, and the way on to zone lines and big places
the art shows no road to, are estimated as the gentlest walkable path and drawn dashed amber. Short winding pieces
are dropped as marks in the art. A zone can also have hand-drawn additions in
`extras/<zone>.topo.json`: mob areas built from written descriptions (the walkable ground near named places) and
cliffs where other sources disagree with the walk data, each with its source and a credit that goes on the sheet.

To draw sheets by hand for a look before a build (they land in `out/trial/`, with a preview):

    .venv/bin/python tools/topo.py src/mnmatlas out vale-of-zintar
    .venv/bin/python tools/topng.py out trial/vale-of-zintar.topo.svg

The sheet lands in `out/trial/`. Each run also writes a ready-made viewer to `out/trial/preview/`: serve that
folder (`python3 -m http.server`), or open `out/trial/topo-maps.html`, one file with every sheet inside that
works straight from disk. The map fills the window. **Layers**, **Legend** and **Mobs** open as small cards over it.
Mobs are coloured by level band (the Legend shows the colours), and the Mobs card lists every camp under its name;
click one to find it on the map. Zoomed out, the map shows big area, zone-line and landmark names instead of the
small labels, and pointing at any marker shows its name in a popup. Click a zone line's name to open that
zone's map (this works on the classic maps too). Project
notes for whoever works on this next (goals, history, sources, how it fits together) are in
[`docs/PROJECT.md`](docs/PROJECT.md). Its labels use Inter (SIL Open Font License, `fonts/OFL-Inter.txt`).

## Adding missing spots

Put a `<zone-id>.json` file in `extras/` to add camps, teleporters or entrances that the source data doesn't
have yet; see `extras/README.md`. Zones that are announced but not in the game yet (for example the Night
Harbor Sewers) are marked as such on the overview, and get no routes.

## Where the data comes from

* **Terrain** is traced from the walk grids (`ground.bin`) published with [MnM Atlas](https://www.mnmatlas.com)
  ([source](https://github.com/ocombe/mnmatlas)).
* **Markers** (camps, named, NPCs, exits, portals) are the MnM Atlas community markers, many linked to the
  [Monsters and Memories Wiki](https://monstersandmemories.wiki).
* **Recommended zone levels and connections** come from the wiki's zone list, cross-checked with
  [cogm.app](https://cogm.app/monsters-and-memories/map). When the wiki gives no level, one is estimated from the
  middle 70% of the zone's mob levels and marked `*`.
* **Named-mob loot and item stats** come from every enabled drops source (see [Data sources](#data-sources));
  by default the [Monsters and Memories Wiki on Miraheze](https://monstersandmemories.miraheze.org/wiki/Main_Page), licensed
  [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). They are read through the wiki's API (at most one
  request a second), cached in `src/wiki-cache/` and refreshed weekly. They are then filtered: gear needs a slot plus
  stats, magic or an effect; materials need no slot, no vendor selling them, at most 8 sources, and a
  material-sounding name. The generated drop table (`out/drops.json`, `items.html`, `search-index.js`) is an
  adaptation of wiki content, so it carries the same licence: credit the wiki and keep CC BY-SA if you share it.

This project downloads that data onto your own machine when you build. The MnM Atlas repository doesn't state a
licence, so **ask its maintainer before publishing the generated maps** anywhere public. Unofficial fan project,
not affiliated with Niche Worlds Cult. The Kalam font is under the SIL Open Font License (`fonts/OFL-Kalam.txt`).

## Data sources

Nothing is tied to one site. The sources are listed in [`sources.json`](sources.json), and you add your own, or
switch one on or off, under `"sources"` in `atlas.config.json`. An entry with the same `id` as a default changes
that default; a new `id` adds a source. Run `python build.py --sources` to see what's in use.

| Kind | Role | What it reads |
|---|---|---|
| `mnmatlas-git` | map | A git repository in the MnM Atlas data format: walk grids, markers, world map (one is used). |
| `mediawiki` | drops | Any MediaWiki wiki whose named-mob and item pages use infobox templates. |
| `mnmwiki-partner` | drops | The [monstersandmemories.wiki Partner API](https://monstersandmemories.wiki/api/partner/v1/docs) (needs a key). |
| `markers-url` | markers | A JSON file of extra map markers, at a URL or a local path. |

**Drops** from every enabled source are merged. Each item links to every source with a page for it, the first
source in the list that can describe it supplies the stats, and the credits on every page are generated from the
sources that were actually used. A source that is down or refuses the request is skipped, and the build goes on.

Examples for `atlas.config.json`:

```json
"sources": [
  {"id": "mnmwiki", "enabled": true, "key": "mnmp_your_key_here"},

  {"id": "another-wiki", "kind": "mediawiki", "name": "Some Other MnM Wiki",
   "api": "https://wiki.example.org/api.php", "pages": "https://wiki.example.org/wiki/",
   "home": "https://wiki.example.org", "license": "CC BY-SA 4.0",
   "templates": {"mob": "NPC", "mob_loot": ["drops"], "item": "Item", "item_page": "Item"}},

  {"id": "guild-camps", "kind": "markers-url", "name": "Our guild's camp list",
   "url": "https://example.org/mnm-camps.json", "home": "https://example.org"},

  {"id": "miraheze", "enabled": false}
]
```

A **markers** file maps zone ids to markers in the same format as [`extras/`](extras/README.md):
`{"night-harbor": [{"id": "...", "name": "...", "category": "Mob camp", "x": 1200, "y": 840, "levels": [10, 14]}]}`.
It's downloaded on every build and update, and a change triggers a redraw. Keep keys in `atlas.config.json`, which
is never committed, or in the environment variable the source names (`MNMWIKI_KEY` for the partner API). A new kind
of site needs a small adapter class in [`tools/sources.py`](tools/sources.py): `loot(mob names)` and
`items(item names)` for drops.

Before adding a source, check its terms: only use sites that allow it (an open licence or an API meant for fan
sites), and credit them as they ask.

## How it works

`tools/ground.py` decodes the walk grids, and `tools/render.py` turns them into colour-blocked terrain (scikit-image
contours, elevation bands, water and cliffs), with the hand-drawn wobble baked into the vector paths
(`tools/rough.py`). It then places badges, labels and callouts so they don't collide. `tools/zones_meta.py` builds
the zone table, `tools/overview.py` draws the connection map, `tools/topng.py` and `tools/topdf.py` export through
headless Edge or Chrome, `tools/wiki.py` and `tools/drops.py` build the drop table from the wiki, and `tools/site.py`
writes the HTML viewer: inline SVG with layers, search and jump-to.
