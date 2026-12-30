"""Phase 3: load Overture Maps places into raw_overture_poi."""

import json

import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import shapely

from common import (OVERTURE_CATEGORY_MAP, OVERTURE_PARQUET, geom_to_ewkb, get_logger,
                    replace_table, study_area)

log = get_logger("ingest_overture")

COLUMNS = ["id", "geometry", "names", "taxonomy", "brand", "sources", "operating_status",
           "confidence"]


def to_json(value):
    return None if value is None else json.dumps(value, ensure_ascii=False)


def brand_name(brand):
    # Some brands have only a wikidata id and no name.
    names = (brand or {}).get("names") or {}
    return names.get("primary")


def main():
    table = pq.read_table(OVERTURE_PARQUET, columns=COLUMNS)
    primary = pc.struct_field(table["taxonomy"], "primary")
    table = table.filter(pc.is_in(primary, value_set=pa.array(list(OVERTURE_CATEGORY_MAP))))
    places = pd.DataFrame(table.to_pylist(maps_as_pydicts="strict"))

    geoms = shapely.from_wkb(places["geometry"].tolist())
    inside = shapely.covers(study_area(), geoms)
    # Same rule as the coverage test: a permanently closed place is no competitor.
    closed = places["operating_status"].eq("permanently_closed").to_numpy()
    keep = inside & ~closed
    log.info("%d in our categories, %d outside the study area, %d permanently closed",
             len(places), (~inside).sum(), (inside & closed).sum())
    places, geoms = places[keep], geoms[keep]

    rows = pd.DataFrame({
        "overture_id": places["id"],
        "names": places["names"].map(to_json),
        "taxonomy": places["taxonomy"].map(to_json),
        "brand": places["brand"].map(brand_name),
        "source": places["sources"].map(lambda s: s[0]["dataset"] if s else None),
        "confidence": places["confidence"],
        "geom": geom_to_ewkb(geoms),
    })
    n = replace_table("raw_overture_poi", rows)
    log.info("loaded %d rows into raw_overture_poi", n)
    category = places["taxonomy"].map(lambda t: OVERTURE_CATEGORY_MAP[t["primary"]])
    for cat, count in category.value_counts().items():
        log.info("  %-9s %d", cat, count)


if __name__ == "__main__":
    main()
