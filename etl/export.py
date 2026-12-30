"""Phase 5: write the Parquet files the app reads into app/data/."""

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from common import OSM_PBF, OVERTURE_PARQUET, POPULATION_TIF, get_engine, get_logger
from dedupe import (MAX_DISTANCE_M, MAX_UNNAMED_DISTANCE_M, MIN_NAME_SCORE,
                    MIN_OVERTURE_CONFIDENCE)
from normalize import CHAIN_MIN_REPEATS

log = get_logger("export")

OUT = Path("app_data")  # docker-compose.yml mounts app/data here
MAX_TOTAL_BYTES = 50 * 1024 * 1024
VERSIONS_FILE = Path(__file__).with_name("source_versions.json")

COUNTS = ["total", "chain", "independent"]
METRIC_COLUMNS = [
    *[f"n_{c}" for c in COUNTS],
    *[f"ring1_{c}" for c in COUNTS], "ring1_population",
    *[f"ring2_{c}" for c in COUNTS], "ring2_population",
    *[f"{level}_{c}_hc" for level in ("n", "ring1", "ring2") for c in COUNTS],
]
# Explicit types, so the files do not depend on what pandas guesses.
METRICS_SCHEMA = pa.schema(
    [("hex_id", pa.string()), ("category", pa.string()), ("population", pa.float64())]
    + [(c, pa.float64() if c.endswith("population") else pa.int32()) for c in METRIC_COLUMNS]
)
POI_SCHEMA = pa.schema([
    ("poi_id", pa.int64()), ("category", pa.string()), ("name", pa.string()),
    ("is_chain", pa.bool_()), ("chain_basis", pa.string()), ("low_confidence", pa.bool_()),
    ("confidence", pa.float64()), ("source", pa.string()), ("hex_id", pa.string()),
    ("lon", pa.float64()), ("lat", pa.float64()),
])

HEX_SQL = "SELECT hex_id, district, governorate, geom AS geometry FROM dim_hex ORDER BY hex_id"
METRICS_SQL = f"""
    SELECT hex_id, category, d.population, {", ".join(METRIC_COLUMNS)}
    FROM fact_hex_category JOIN dim_hex d USING (hex_id)
    ORDER BY hex_id, category
"""
# The join leaves out places in border cells that are not in dim_hex, so that
# the places always add up to the counts in hex_metrics.
POI_SQL = """
    SELECT poi_id, category, name_raw AS name, is_chain, chain_basis, low_confidence,
           confidence, source, hex_id, ST_X(poi.geom) AS lon, ST_Y(poi.geom) AS lat
    FROM poi JOIN dim_hex USING (hex_id)
    ORDER BY poi_id
"""

ATTRIBUTION = [
    "(c) OpenStreetMap contributors (ODbL)",
    "Overture Maps Foundation",
    "WorldPop",
    "geoBoundaries",
]


def write_table(df, schema, name):
    # from_pandas turns NaN and None into real NULLs.
    pq.write_table(pa.Table.from_pandas(df, schema=schema, preserve_index=False), OUT / name)
    return len(df)


def overture_release():
    # The Parquet metadata has no release, but the download tool records it.
    state = Path(f"{OVERTURE_PARQUET}.state")
    if state.exists():
        release = json.loads(state.read_text(encoding="utf-8")).get("last_release")
        if release:
            return release
    return json.loads(VERSIONS_FILE.read_text(encoding="utf-8"))["overture_release"]


def build_meta(rows):
    modified = datetime.fromtimestamp(OSM_PBF.stat().st_mtime, timezone.utc)
    return {
        "export_date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        # The container has no git, so `make export` passes the hash in.
        "git_commit": os.environ.get("GIT_COMMIT") or None,
        "files": {name: {"rows": n, "bytes": (OUT / name).stat().st_size}
                  for name, n in rows.items()},
        "source_versions": {
            "geofabrik_file_modified": modified.isoformat(timespec="seconds"),
            "worldpop_file": POPULATION_TIF.name,
            "overture_release": overture_release(),
        },
        "thresholds": {
            "match_distance_m": MAX_DISTANCE_M,
            "name_similarity": MIN_NAME_SCORE,
            "close_unnamed_m": MAX_UNNAMED_DISTANCE_M,
            "repeat_chain_count": CHAIN_MIN_REPEATS,
            "MIN_OVERTURE_CONFIDENCE": MIN_OVERTURE_CONFIDENCE,
        },
        "attribution": ATTRIBUTION,
    }


def main():
    engine = get_engine()
    OUT.mkdir(parents=True, exist_ok=True)

    hexes = gpd.read_postgis(HEX_SQL, engine, geom_col="geometry", crs="EPSG:4326")
    hexes.to_parquet(OUT / "hex_geometry.parquet", index=False)

    metrics = pd.read_sql(METRICS_SQL, engine)
    people = [c for c in metrics.columns if c.endswith("population")]
    metrics[people] = metrics[people].round(2)
    poi = pd.read_sql(POI_SQL, engine)

    rows = {
        "hex_geometry.parquet": len(hexes),
        "hex_metrics.parquet": write_table(metrics, METRICS_SCHEMA, "hex_metrics.parquet"),
        "poi.parquet": write_table(poi, POI_SCHEMA, "poi.parquet"),
    }
    meta = json.dumps(build_meta(rows), indent=2, ensure_ascii=False)
    (OUT / "meta.json").write_text(meta + "\n", encoding="utf-8")

    for name, n in rows.items():
        log.info("%-21s %6d rows %9d bytes", name, n, (OUT / name).stat().st_size)
    left_out = pd.read_sql("SELECT count(*) AS n FROM poi", engine)["n"][0] - len(poi)
    log.info("places left out because their cell is outside the grid: %d", left_out)
    total = sum(f.stat().st_size for f in OUT.iterdir() if f.is_file())
    log.info("total size of app/data: %.2f MB", total / 1024**2)
    if total >= MAX_TOTAL_BYTES:
        raise SystemExit("app/data/ is 50 MB or more: too large to commit")


if __name__ == "__main__":
    main()
