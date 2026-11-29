# Contributing

Thanks for helping. Bug reports with the `site.json` that shows the problem are the most useful thing you can send.
Please leave out private addresses if the site is a client's; any public address near it usually reproduces the
issue.

## Development

```bash
git clone https://github.com/sumanthreddyc/sitecontext
cd sitecontext
python -m venv .venv && . .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest
ruff check . && ruff format --check .
```

The tests are offline: they build synthetic sites (OSM XML, parcels, a DEM) in a temp folder. Please keep it that
way, and add a test with every fix.

## Adding a county parcel preset

1. Find the county's parcel layer (an ArcGIS REST `.../MapServer/<n>` or `.../FeatureServer/<n>`) and check that
   its terms allow public use.
2. Check that a query by envelope with `outSR=4326` returns polygons, and note the parcel id field and the
   situs-address fields.
3. Add it to `PRESETS` in `src/sitecontext/parcels.py`, with a `note` naming the source. In the PR, include one
   public address you tested it on.

## Style

- Small, focused pull requests with a clear title (`fix: ...`, `feat: ...`, `docs: ...`).
- Respect the data services: identify the client, cache downloads, and never add parallel request fan-out to
  Nominatim or Overpass.
