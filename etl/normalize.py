"""Phase 3: unify categories, normalise names and flag chains in stg_poi_norm."""

import re
import unicodedata

import pandas as pd

from common import (OVERTURE_CATEGORY_MAP, get_engine, get_logger, osm_category, replace_table)

log = get_logger("normalize")

CHAIN_MIN_REPEATS = 3

# geom comes back as hex EWKB text, which COPY can load again unchanged.
OSM_SQL = """
    SELECT osm_id::text AS source_id,
           tags->>'amenity' AS amenity, tags->>'leisure' AS leisure, tags->>'sport' AS sport,
           COALESCE(NULLIF(trim(tags->>'name'), ''), NULLIF(trim(tags->>'name:en'), ''),
                    NULLIF(trim(tags->>'name:ar'), '')) AS name_raw,
           NULLIF(trim(tags->>'brand'), '') AS brand,
           geom::text AS geom
    FROM raw_osm_poi
"""
OVERTURE_SQL = """
    SELECT overture_id AS source_id, taxonomy->>'primary' AS raw_category,
           NULLIF(trim(names->>'primary'), '') AS name_raw,
           NULLIF(trim(brand), '') AS brand,
           geom::text AS geom
    FROM raw_overture_poi
"""

TASHKEEL_TATWEEL = re.compile("[\u0610-\u061a\u0640\u064b-\u065f\u0670\u06d6-\u06ed]")
LETTERS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه"})
ACCENTED_LATIN = re.compile("[\u00c0-\u024f]")
# Written in normalised spelling. Phrases come first so that "coffee shop" goes
# as a whole and does not leave "shop", which would look like a chain name.
# "caf" is a cut-off "cafe" that appears as a full name in OSM.
GENERIC = re.compile(
    r"\b(?:coffee ?shops?|coffee ?house|fitness (?:center|centre|club)|drug ?stores?"
    r"|cafes?|caffe|caf|coffee|pharmac(?:y|ies)|gyms?|fitness"
    r"|(?:ال)?(?:كوفي ?شوب|لياقه بدنيه|كافيهات|كافيه|كافي|كوفي|قهوه|مقهي"
    r"|صيدليات|صيدليه|جيم|فيتنس|فتنس))\b"
)


def strip_accents(match):
    return "".join(c for c in unicodedata.normalize("NFKD", match.group())
                   if not unicodedata.combining(c))


def normalise_name(name):
    if pd.isna(name):
        return None
    # NFKC turns presentation forms and full-width characters into normal letters.
    s = unicodedata.normalize("NFKC", name)
    s = "".join(c for c in s if unicodedata.category(c) != "Cf")  # invisible marks
    s = TASHKEEL_TATWEEL.sub("", s).translate(LETTERS).lower()
    s = ACCENTED_LATIN.sub(strip_accents, s)
    # Punctuation is not in a name's identity: "Gold's" = "Golds", "a-b" = "a b".
    s = re.sub(r"['’‘`]", "", s)
    s = re.sub(r"[\W_]+", " ", s).strip()
    s = GENERIC.sub(" ", s)
    return " ".join(s.split()) or None


def flag_chains(df):
    # Count inside each source, so a place listed in both is not counted twice,
    # then use the larger count for that name in both sources.
    per_source = df.groupby(["name_norm", "source"]).size()  # ignores NULL names
    repeats = df["name_norm"].map(per_source.groupby("name_norm").max()).fillna(0)
    return df["brand"].notna() | (repeats >= CHAIN_MIN_REPEATS)


def main():
    engine = get_engine()
    osm = pd.read_sql(OSM_SQL, engine)
    osm["source"] = "osm"
    osm["category"] = [osm_category(*t) for t in zip(osm["amenity"], osm["leisure"], osm["sport"])]
    overture = pd.read_sql(OVERTURE_SQL, engine)
    overture["source"] = "overture"
    overture["category"] = overture["raw_category"].map(OVERTURE_CATEGORY_MAP)

    columns = ["source", "source_id", "category", "name_raw", "brand", "geom"]
    df = pd.concat([osm[columns], overture[columns]], ignore_index=True)
    df["name_norm"] = df["name_raw"].map(normalise_name)
    df["is_chain"] = flag_chains(df)

    n = replace_table("stg_poi_norm", df)
    log.info("loaded %d rows into stg_poi_norm", n)
    summary = df.groupby(["source", "category"]).agg(places=("source_id", "size"),
                                                      chains=("is_chain", "sum"))
    log.info("places and chains:\n%s", summary.to_string())
    log.info("chains in total: %d", df["is_chain"].sum())


if __name__ == "__main__":
    main()
