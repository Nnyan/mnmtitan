# Extra markers

Drop a file named `<zone-id>.json` here (zone ids are the map file names, e.g. `night-harbor.json`) to add
access points or camps the MnM Atlas data doesn't have yet. They are merged in on the next build.

Coordinates are MnM Atlas map pixels: open the zone on https://www.mnmatlas.com, and use the same x/y you
see in its marker data (or compare against nearby markers in `src/mnmatlas/data/<zone>/markers.json`).

```json
[
  {"id": "my-hidden-tunnel", "name": "Hidden tunnel - down to the lower caves", "category": "Passage",
   "x": 2016, "y": 1453, "note": "Behind the waterfall.", "toLevel": "floor-2", "direction": "down"}
]
```

Useful categories: `Teleporter`, `Passage`, `Stairs`, `Ladder`, `Lift`, `Dungeon` (add `"toMap": "<zone-id>"`
to draw it as an entrance callout), `Mob camp` and `Named mob` (add `"levels": [min, max]`).
Ids starting with `_` are ignored, so you can keep commented-out examples.
