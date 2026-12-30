"""Phase 3: unify categories, normalise names and flag chains in stg_poi_norm."""

import re
import unicodedata
from pathlib import Path

import pandas as pd

from common import (OVERTURE_CATEGORY_MAP, get_engine, get_logger, osm_category, replace_table,
                    write_review_csv)

log = get_logger("normalize")

CHAIN_MIN_REPEATS = 3
CHAIN_MIN_LENGTH = 4  # shorter names repeat by chance
# Common words that unrelated places share. One normalised name per line.
GENERIC_NAMES_FILE = Path(__file__).with_name("generic_names.txt")
REVIEW_NAMES = 30  # per category

# geom comes back as hex EWKB text, which COPY can load again unchanged.
OSM_SQL = """
    SELECT osm_type || '/' || osm_id AS source_id,  -- ids are unique only within a type
           tags->>'amenity' AS amenity, tags->>'leisure' AS leisure, tags->>'sport' AS sport,
           COALESCE(NULLIF(trim(tags->>'name'), ''), NULLIF(trim(tags->>'name:en'), ''),
                    NULLIF(trim(tags->>'name:ar'), '')) AS name_raw,
           NULLIF(trim(tags->>'brand'), '') AS brand,
           NULL::double precision AS confidence,
           geom::text AS geom
    FROM raw_osm_poi
"""
OVERTURE_SQL = """
    SELECT overture_id AS source_id, taxonomy->>'primary' AS raw_category,
           NULLIF(trim(names->>'primary'), '') AS name_raw,
           NULLIF(trim(brand), '') AS brand,
           confidence,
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


def count_repeats(df):
    """Return how often each row's name appears in its category (0 without a name)."""
    # Count inside each source, so a place listed in both is not counted twice,
    # then use the larger count for that name in both sources.
    per_source = df.groupby(["category", "name_norm", "source"]).size()  # skips NULL names
    repeats = per_source.groupby(["category", "name_norm"]).max().rename("repeats")
    return df.join(repeats, on=["category", "name_norm"])["repeats"].fillna(0).astype(int)


def find_chain_basis(df):
    """Return 'brand', 'repeat' or None per row. A brand wins over a repeated name."""
    generic = set(GENERIC_NAMES_FILE.read_text(encoding="utf-8").split("\n"))
    repeat = (
        (df["repeats"] >= CHAIN_MIN_REPEATS)
        & (df["name_norm"].str.len() >= CHAIN_MIN_LENGTH)
        & ~df["name_norm"].isin(generic)
    )
    return ["brand" if b else "repeat" if r else None
            for b, r in zip(df["brand"].notna(), repeat)]


def write_chain_review(df):
    """List the most frequent chain names that no brand confirms."""
    chains = df[df["is_chain"]]
    names = chains.groupby(["category", "name_norm"]).agg(
        count=("repeats", "max"), has_brand=("brand", "count")
    ).reset_index()
    names = names[names["has_brand"] == 0].drop(columns="has_brand")
    names = names.sort_values(["category", "count", "name_norm"], ascending=[True, False, True])
    write_review_csv(names.groupby("category").head(REVIEW_NAMES), "chain_repeat_review.csv")


def main():
    engine = get_engine()
    osm = pd.read_sql(OSM_SQL, engine)
    osm["source"] = "osm"
    osm["category"] = [osm_category(*t) for t in zip(osm["amenity"], osm["leisure"], osm["sport"])]
    overture = pd.read_sql(OVERTURE_SQL, engine)
    overture["source"] = "overture"
    overture["category"] = overture["raw_category"].map(OVERTURE_CATEGORY_MAP)

    columns = ["source", "source_id", "category", "name_raw", "brand", "confidence", "geom"]
    df = pd.concat([osm[columns], overture[columns]], ignore_index=True)
    df["name_norm"] = df["name_raw"].map(normalise_name)
    df["repeats"] = count_repeats(df)
    df["chain_basis"] = find_chain_basis(df)
    df["is_chain"] = df["chain_basis"].notna()

    n = replace_table("stg_poi_norm", df.drop(columns="repeats"))
    write_chain_review(df)
    log.info("loaded %d rows into stg_poi_norm", n)
    summary = df.groupby(["source", "category"]).agg(places=("source_id", "size"),
                                                      chains=("is_chain", "sum"))
    log.info("places and chains:\n%s", summary.to_string())
    log.info("chains in total: %d (%s)", df["is_chain"].sum(),
             df["chain_basis"].value_counts().to_dict())


if __name__ == "__main__":
    main()
