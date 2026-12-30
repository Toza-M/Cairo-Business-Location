"""Phase 3 checks: print PASS or FAIL per check; exit code 1 if any check fails.

Runs the four load scripts again to prove that they are repeatable.
"""

import subprocess
import sys

from common import get_connection, study_area
from ingest_population import read_window

TABLES = ["raw_osm_poi", "raw_overture_poi", "stg_population_hex", "stg_poi_norm"]
POINT_TABLES = ["raw_osm_poi", "raw_overture_poi", "stg_poi_norm"]
MAX_POPULATION_DIFF = 1.0  # people

failed = []


def check(name, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {name}{f'  ({detail})' if detail else ''}")
    if not ok:
        failed.append(name)


def scalar(sql, params=None):
    with get_connection() as conn:
        return conn.execute(sql, params).fetchone()[0]


def table_counts():
    return {t: scalar(f"SELECT count(*) FROM {t}") for t in TABLES}


def check_tables(counts):
    for t, n in counts.items():
        check(f"{t} has rows", n > 0, f"{n} rows")

    area = study_area().wkt
    for t in POINT_TABLES:
        bad = scalar(f"SELECT count(*) FROM {t} WHERE geom IS NULL OR ST_IsEmpty(geom) "
                     "OR NOT ST_IsValid(geom) OR GeometryType(geom) <> 'POINT'")
        check(f"{t}: every geometry is a valid point", bad == 0, f"{bad} bad")
        # IS NOT TRUE also catches a NULL geometry.
        outside = scalar(f"SELECT count(*) FROM {t} WHERE "
                         "ST_Covers(ST_GeomFromText(%s, 4326), geom) IS NOT TRUE", (area,))
        check(f"{t}: every point is in the study area", outside == 0, f"{outside} outside")


def check_normalised(counts):
    n = scalar("SELECT count(*) FROM stg_poi_norm WHERE category IS NULL")
    check("stg_poi_norm: every row has a category", n == 0, f"{n} without")
    n = scalar("SELECT count(*) FROM stg_poi_norm WHERE lower(trim(name_raw)) IN ('none', 'nan', '')")
    check("stg_poi_norm: no name_raw is 'None' or blank", n == 0, f"{n} found")
    n = scalar("SELECT count(*) FROM (SELECT 1 FROM stg_poi_norm "
               "GROUP BY source, source_id HAVING count(*) > 1) d")
    check("stg_poi_norm: no duplicate (source, source_id)", n == 0, f"{n} duplicates")
    raw = counts["raw_osm_poi"] + counts["raw_overture_poi"]
    check("stg_poi_norm has one row per raw row", counts["stg_poi_norm"] == raw,
          f"{counts['stg_poi_norm']} of {raw}")


def check_population():
    raster = read_window()[0].sum()
    table = scalar("SELECT sum(population) FROM stg_population_hex") or 0
    check("population: table total matches the raster",
          abs(raster - table) <= MAX_POPULATION_DIFF, f"raster {raster:.2f}, table {table:.2f}")


def rerun_scripts():
    """Run every load script once more. Returns True if all of them succeed."""
    def start(name):
        return subprocess.Popen([sys.executable, f"etl/{name}.py"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # The ingest scripts fill different tables, so they can run side by side.
    ingest = [start(s) for s in ("ingest_osm", "ingest_overture", "ingest_population")]
    if any([p.wait() for p in ingest]):
        return False
    return start("normalize").wait() == 0


def main():
    before = table_counts()
    check_tables(before)
    check_normalised(before)
    check_population()

    check("all scripts run again without errors", rerun_scripts())
    after = table_counts()
    check("row counts do not change on a second run", before == after,
          "same" if before == after else f"before {before}, after {after}")

    print(f"\n{len(failed)} check(s) failed" if failed else "\nAll checks passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
