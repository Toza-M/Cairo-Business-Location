"""Shared settings and helpers for the pipeline scripts."""

import logging
import os
from pathlib import Path

import geopandas as gpd
import pandas as pd
import psycopg
import shapely
from shapely.geometry import box
from sqlalchemy import URL, create_engine

DATA = Path("data")
COVERAGE = DATA / "coverage"
RAW = DATA / "raw"
OSM_PBF = RAW / "egypt-latest.osm.pbf"
OVERTURE_PARQUET = RAW / "overture_places_cairo_giza.parquet"
POPULATION_TIF = RAW / "egy_pop_2024_UC_100m_R2024A_v1.tif"
ADM1_GEOJSON = RAW / "boundaries" / "geoBoundaries_EGY_ADM1.geojson"
ADM2_GEOJSON = RAW / "boundaries" / "geoBoundaries_EGY_ADM2.geojson"

WGS84 = "EPSG:4326"   # storage
UTM = "EPSG:32636"    # distances and areas only
# Fixed study box: west, south, east, north. Same box as the Overture download.
BBOX = (30.6, 29.5, 31.9, 30.4)
H3_RESOLUTION = 8
CATEGORIES = ["cafe", "pharmacy", "gym"]

# Overture taxonomy.primary value -> our category. Similar values such as
# internet_cafe, cafeteria, fitness_trainer and the generic
# sport_or_fitness_facility are left out: they are not clearly one of our types.
OVERTURE_CATEGORY_MAP = {
    "cafe": "cafe",
    "coffee_shop": "cafe",
    "pharmacy": "pharmacy",
    "drugstore": "pharmacy",
    "gym": "gym",
}


def get_logger(name):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    return logging.getLogger(name)


def _db_settings():
    env = os.environ
    return {"host": env["DB_HOST"], "port": int(env["DB_PORT"]),
            "user": env["POSTGRES_USER"], "password": env["POSTGRES_PASSWORD"]}


def get_engine():
    s = _db_settings()
    return create_engine(URL.create("postgresql+psycopg", username=s["user"],
                                    password=s["password"], host=s["host"], port=s["port"],
                                    database=os.environ["POSTGRES_DB"]))


def get_connection():
    return psycopg.connect(dbname=os.environ["POSTGRES_DB"], **_db_settings())


def governorates():
    """Return the full Cairo and Giza ADM1 polygons."""
    adm1 = gpd.read_file(ADM1_GEOJSON)
    gov = adm1[adm1["shapeName"].isin(["Cairo Governorate", "Giza Governorate"])]
    if len(gov) != 2:
        raise ValueError(f"expected Cairo and Giza, found {list(gov['shapeName'])}")
    return gov


def study_area():
    """Return Cairo + Giza clipped to BBOX, as one shapely geometry in EPSG:4326."""
    return governorates().union_all().intersection(box(*BBOX))


def load_districts(area):
    """Return ADM2 districts touching `area`; in_study marks those mainly inside it."""
    adm2 = gpd.read_file(ADM2_GEOJSON)
    near = adm2[adm2.intersects(area)].copy()
    near["in_study"] = near.representative_point().within(area)
    # Some names repeat (Giza, Imbaba, Zemam Out), so add the area to tell them apart.
    km2 = (near.to_crs(UTM).area / 1e6).round().astype(int).astype(str)
    repeated = near["shapeName"].duplicated(keep=False)
    near["district"] = near["shapeName"].where(
        ~repeated, near["shapeName"] + " (" + km2 + " km2)"
    )
    return near[["district", "in_study", "geometry"]]


def osm_category(amenity, leisure, sport):
    """Map OSM tag values to our category, or None."""
    if amenity in ("cafe", "pharmacy"):
        return amenity
    # sport can hold a list such as "tennis;fitness".
    sports = [s.strip() for s in sport.split(";")] if isinstance(sport, str) else []
    if leisure == "fitness_centre" or (leisure == "sports_centre" and "fitness" in sports):
        return "gym"
    return None


def geom_to_ewkb(geoms):
    """Return geometries as hex EWKB strings with SRID 4326, ready for COPY."""
    return shapely.to_wkb(shapely.set_srid(geoms, 4326), hex=True, include_srid=True)


def write_review_csv(df, name):
    """Write a CSV for manual review to data/coverage/."""
    COVERAGE.mkdir(parents=True, exist_ok=True)
    # utf-8-sig: without the marker, Excel shows Arabic text as garbage.
    df.to_csv(COVERAGE / name, index=False, encoding="utf-8-sig")


def replace_table(table, df):
    """Replace all rows of `table` with `df`, whose column names match the table.

    TRUNCATE and COPY share one transaction, so a failed load keeps the old rows.
    """
    columns = ", ".join(df.columns)
    with get_connection() as conn, conn.cursor() as cur:
        # RESTART IDENTITY keeps generated ids the same on every run.
        cur.execute(f"TRUNCATE {table} RESTART IDENTITY")
        with cur.copy(f"COPY {table} ({columns}) FROM STDIN") as copy:
            for row in df.itertuples(index=False, name=None):
                # None, NaN and NA all become a real NULL.
                copy.write_row([None if pd.isna(v) else v for v in row])
    return len(df)
