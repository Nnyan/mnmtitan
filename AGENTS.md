# Notes for coding agents

Start with [`docs/PROJECT.md`](docs/PROJECT.md): goals, history, sources, how the build and the topographic trial
work, the owner's design preferences and the open work. `README.md` is the user guide.

The short version:

* Static fan atlas of Monsters & Memories zones (mnmtitan.com), drawn from MnM Atlas data plus wiki drop data.
  `python build.py` builds everything into `out/`; `src/` and `out/` are downloaded/built, not in git.
* Use `.venv/bin/python`. Topo trial: `.venv/bin/python tools/topo.py src/mnmatlas out <zone>` (pass `out`, not
  `out/trial`); it also writes a viewer to `out/trial/preview/` (page from `tools/topo-preview/index.html`, legend
  in its own panel, read from data embedded in each sheet).
* Never extract or reverse-engineer game client files. Never scrape monstersandmemories.wiki (Partner API key only).
  Use more than one source and credit each one; hand additions go in `extras/` with their source.
* Check visual changes with Playwright screenshots before showing them. Work on a feature branch with a draft PR.
