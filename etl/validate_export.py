"""Phase 5: check the files in app/data/. Needs no database.

Run in Docker:      docker compose exec etl python etl/validate_export.py
Run on your machine: python etl/validate_export.py   (needs pandas, geopandas, pyarrow)
Prints PASS or FAIL per check; exit code 1 if any check fails.
"""

import json
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
# app/data in the repo; the etl container mounts the same folder as app_data.
DATA = next((p for p in (ROOT / "app" / "data", ROOT / "app_data") if p.is_dir()), None)
MAX_TOTAL_BYTES = 50 * 1024 * 1024
CATEGORIES = {"cafe", "pharmacy", "gym"}

LEVELS, COUNTS = ("n", "ring1", "ring2"), ("total", "chain", "independent")
COUNT_COLUMNS = [f"{level}_{c}" for level in LEVELS for c in COUNTS]
EXPECTED = {
    "hex_geometry.parquet": {"hex_id": "string", "district": "string", "governorate": "string",
                             "geometry": "binary"},
    "hex_metrics.parquet": {
        "hex_id": "string", "category": "string",
        **{c: "double" for c in ("population", "ring1_population", "ring2_population")},
        **{c + suffix: "int32" for c in COUNT_COLUMNS for suffix in ("", "_hc")},
    },
    "poi.parquet": {
        "poi_id": "int64", "category": "string", "name": "string", "is_chain": "bool",
        "chain_basis": "string", "low_confidence": "bool", "confidence": "double",
        "source": "string", "hex_id": "string", "lon": "double", "lat": "double",
    },
}

failed = []


def check(name, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {name}{f'  ({detail})' if detail else ''}")
    if not ok:
        failed.append(name)


def check_columns():
    for name, expected in EXPECTED.items():
        # large_string and string hold the same data.
        found = {f.name: str(f.type).replace("large_", "") for f in pq.read_schema(DATA / name)}
        wrong = {c: (found.get(c), expected.get(c)) for c in {*found, *expected}
                 if found.get(c) != expected.get(c)}
        check(f"{name}: columns and types", not wrong,
              f"found, expected: {wrong}" if wrong else f"{len(expected)} columns")


def check_hexes(hexes, metrics, poi):
    for name, df in [("hex_geometry", hexes), ("hex_metrics", metrics), ("poi", poi)]:
        check(f"{name}: has rows and no NULL hex_id", len(df) > 0 and df["hex_id"].notna().all(),
              f"{len(df)} rows")
    ids = set(hexes["hex_id"])
    check("hex_geometry: no duplicate hex_id", len(ids) == len(hexes))
    check("hex_geometry: EPSG:4326 and valid polygons",
          hexes.crs is not None and hexes.crs.to_epsg() == 4326
          and bool((hexes.geom_type == "Polygon").all() and hexes.is_valid.all()))
    check("hex_metrics: same hexagons as hex_geometry", set(metrics["hex_id"]) == ids)
    check("poi: every hex_id is in hex_geometry", poi["hex_id"].isin(ids).all())


def check_metrics(hexes, metrics, poi):
    check("hex_metrics: rows = hexagons x 3 categories",
          len(metrics) == len(hexes) * 3 and set(metrics["category"]) == CATEGORIES,
          f"{len(metrics)}")
    check("hex_metrics: no duplicate (hex_id, category)",
          not metrics.duplicated(["hex_id", "category"]).any())
    check("hex_metrics: no NULL anywhere", not metrics.isna().any().any())
    # The same comparison for all places and for high-confidence places.
    for column, places in [("n_total", poi), ("n_total_hc", poi[~poi["low_confidence"]])]:
        in_metrics = metrics.groupby("category")[column].sum().to_dict()
        in_poi = places["category"].value_counts().to_dict()
        check(f"hex_metrics: {column} adds up to the poi rows", in_metrics == in_poi,
              f"{in_metrics}")
    check("hex_metrics: every _hc count <= its full count",
          all((metrics[f"{c}_hc"] <= metrics[c]).all() for c in COUNT_COLUMNS))
    for suffix in ("", "_hc"):
        own, ring1, ring2 = (metrics[f"{level}_total{suffix}"] for level in LEVELS)
        check(f"hex_metrics: ring2 >= ring1 >= own cell (total{suffix})",
              bool((ring1 >= own).all() and (ring2 >= ring1).all()))


def check_poi(poi):
    text = poi[["name", "chain_basis", "source", "category"]]
    check("poi: no text 'None' or 'nan'", not text.isin(["None", "nan", ""]).any().any())
    check("poi: no duplicate poi_id", poi["poi_id"].is_unique)
    check("poi: is_chain agrees with chain_basis",
          (poi["is_chain"] == poi["chain_basis"].notna()).all())


def check_meta(tables):
    meta = json.loads((DATA / "meta.json").read_text(encoding="utf-8"))
    rows = {name: info["rows"] for name, info in meta["files"].items()}
    actual = {f"{name}.parquet": len(df) for name, df in tables.items()}
    check("meta.json: row counts match the files", rows == actual, f"{rows}")
    unknown = "unknown" in str(meta["source_versions"]["overture_release"])
    check("meta.json: Overture release is filled in", not unknown,
          meta["source_versions"]["overture_release"])


def main():
    if DATA is None:
        sys.exit("app/data/ not found")
    missing = [n for n in (*EXPECTED, "meta.json") if not (DATA / n).exists()]
    check("all files exist", not missing, f"missing: {missing}" if missing else str(DATA))
    if missing:
        sys.exit(1)
    total = sum(f.stat().st_size for f in DATA.iterdir() if f.is_file())
    check("total size is under 50 MB", total < MAX_TOTAL_BYTES, f"{total / 1024**2:.2f} MB")

    check_columns()
    if failed:
        sys.exit("\nFix the columns first: the other checks need them")
    hexes = gpd.read_parquet(DATA / "hex_geometry.parquet")
    metrics = pd.read_parquet(DATA / "hex_metrics.parquet")
    poi = pd.read_parquet(DATA / "poi.parquet")
    check_hexes(hexes, metrics, poi)
    check_metrics(hexes, metrics, poi)
    check_poi(poi)
    check_meta({"hex_geometry": hexes, "hex_metrics": metrics, "poi": poi})

    print(f"\n{len(failed)} check(s) failed" if failed else "\nAll checks passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
