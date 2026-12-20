"""Convert TLC EPSG:2263 shapefile into WGS84 GeoJSON for MongoDB/Streamlit."""

import json
import zipfile
from pathlib import Path

import shapefile
from pyproj import Transformer

ROOT = Path(__file__).resolve().parents[1]
folder = ROOT / "build/zones"
folder.mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile(ROOT / "data/reference/taxi_zones.zip") as z:
    z.extractall(folder)
reader = shapefile.Reader(str(next(folder.rglob("*.shp"))))
transform = Transformer.from_crs(2263, 4326, always_xy=True)


def coords(v):
    """Reproject shapefile coordinates (at any nesting depth) to [longitude, latitude]."""
    if isinstance(v[0], (float, int)):
        return list(transform.transform(v[0], v[1]))
    return [coords(x) for x in v]


features = []
for record in reader.iterShapeRecords():
    geom = record.shape.__geo_interface__
    geom["coordinates"] = coords(geom["coordinates"])
    props = record.record.as_dict()
    features.append({"type": "Feature", "properties": props, "geometry": geom})
(ROOT / "data/reference/zones.geojson").write_text(
    json.dumps({"type": "FeatureCollection", "features": features})
)
print(len(features), "zone features")
