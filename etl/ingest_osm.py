"""Phase 3: load cafes, pharmacies and gyms from the OSM extract into raw_osm_poi."""

import json

import pandas as pd
import pyrosm

from common import (OSM_PBF, UTM, WGS84, geom_to_ewkb, get_logger, osm_category, replace_table,
                    study_area)

log = get_logger("ingest_osm")

# Columns pyrosm adds that are not OSM tags.
NOT_TAGS = {"id", "lon", "lat", "visible", "version", "timestamp", "changeset",
            "geometry", "osm_type", "tags", "category"}


def read_places(area):
    # The bounding box keeps memory low: the file covers all of Egypt.
    osm = pyrosm.OSM(str(OSM_PBF), bounding_box=list(area.bounds))
    df = osm.get_pois(
        custom_filter={
            "amenity": ["cafe", "pharmacy"],
            "leisure": ["fitness_centre", "sports_centre"],
        },
        extra_attributes=["brand", "sport"],
    )
    df["category"] = [
        osm_category(*tags) for tags in zip(df["amenity"], df["leisure"], df["sport"])
    ]
    df = df[df["category"].notna()].set_crs(WGS84, allow_override=True)
    # Buildings and areas become their centre point, computed in metres.
    df["geometry"] = df.to_crs(UTM).centroid.to_crs(WGS84)
    return df[df.within(area)].reset_index(drop=True)


def collect_tags(df):
    """Rebuild the full tag set: pyrosm puts common tags in columns, the rest in `tags`."""
    tag_cols = [c for c in df.columns if c not in NOT_TAGS]
    result = []
    for row in df.to_dict("records"):
        tags = {c: row[c] for c in tag_cols if not pd.isna(row[c])}
        if isinstance(row["tags"], str):
            tags.update(json.loads(row["tags"]))
        if row["osm_type"] == "relation":
            tags.pop("members", None)  # added by pyrosm, not an OSM tag
        result.append(json.dumps(tags, ensure_ascii=False))
    return result


def main():
    df = read_places(study_area())
    rows = pd.DataFrame({
        "osm_id": df["id"],
        "osm_type": df["osm_type"],
        "tags": collect_tags(df),
        "geom": geom_to_ewkb(df.geometry.values),
    })
    n = replace_table("raw_osm_poi", rows)
    log.info("loaded %d rows into raw_osm_poi", n)
    for cat, count in df["category"].value_counts().items():
        log.info("  %-9s %d", cat, count)


if __name__ == "__main__":
    main()
