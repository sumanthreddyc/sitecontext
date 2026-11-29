# Changelog

## 0.1.0

First release.

- `init`, `fetch`: geocoding (Nominatim), OpenStreetMap (Overpass, with a fallback to the main API), county parcels
  from any ArcGIS layer (LA County preset), USGS 3DEP terrain, GEOID18 / EGM96 geoid heights.
- `fit`: rigid fit of the model's property lines to the lot parcel (coarse search + robust ICP) with per-line
  residuals; `register` for manual registration.
- `build`: terrain, roads, paths, buildings and destroyed-building pads to a named, attributed GLB in the model frame;
  optional cutout with a ground skirt; snapping OSM roads onto the model street.
- `check`: top-down check plot.
- `earth`: Google Earth Pro KMZ of the model and context with the correct altitude, heading and imagery offset.
- Dependency-free GLB writer and reader.
