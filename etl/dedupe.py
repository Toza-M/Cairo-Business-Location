"""Phase 4: merge OSM and Overture duplicates into poi and log pairs in dedupe_audit."""

import geopandas as gpd
import pandas as pd
from rapidfuzz import fuzz

from common import (CATEGORIES, UTM, geom_to_ewkb, get_engine, get_logger, replace_table,
                    write_review_csv)
from normalize import normalise_name

log = get_logger("dedupe")

MAX_DISTANCE_M = 50          # two listings further apart are different places
MIN_NAME_SCORE = 80          # rapidfuzz token_set_ratio, 0 to 100
MAX_UNNAMED_DISTANCE_M = 15  # stricter limit when a name is missing
MIN_ALIAS_COUNT = 3          # places seen side by side to learn a spelling alias

MIN_OVERTURE_CONFIDENCE = 0.5  # below this, an Overture-only place is low confidence

NEAR_MISS_DISTANCE_M = 100   # for the unmerged audit sample
SAMPLE_SIZE = 50
SPOTCHECK_SIZE = 20
SAMPLE_SEED = 42             # same audit sample on every run


def has_text(value):
    # pandas stores missing text as NaN, which counts as true in "if value".
    return isinstance(value, str) and value != ""


def first_text(a, b):
    return a if has_text(a) else b if has_text(b) else None


def load_places():
    sql = "SELECT * FROM stg_poi_norm ORDER BY source, source_id"
    places = gpd.read_postgis(sql, get_engine(), geom_col="geom")
    places["brand_norm"] = places["brand"].map(normalise_name)
    return places


def nearby_pairs(places, max_distance):
    """Return same-category (OSM, Overture) pairs within max_distance metres."""
    points = places.to_crs(UTM)
    found = []
    for category in CATEGORIES:
        same = points[points["category"] == category]
        osm, ovt = same[same["source"] == "osm"], same[same["source"] == "overture"]
        # The spatial index avoids comparing every OSM place with every Overture place.
        i, j = ovt.sindex.query(osm.geometry, predicate="dwithin", distance=max_distance)
        found.append(pd.DataFrame({
            "osm": osm.index[i], "ovt": ovt.index[j], "category": category,
            "distance_m": osm.geometry.iloc[i].distance(ovt.geometry.iloc[j], align=False).values,
        }))
    pairs = pd.concat(found, ignore_index=True)
    for col in ["name_raw", "name_norm", "brand_norm"]:
        pairs[f"osm_{col}"] = places[col].reindex(pairs["osm"]).values
        pairs[f"ovt_{col}"] = places[col].reindex(pairs["ovt"]).values
    pairs["name_score"] = [
        fuzz.token_set_ratio(a, b) if has_text(a) and has_text(b) else None
        for a, b in zip(pairs["osm_name_norm"], pairs["ovt_name_norm"])
    ]
    return pairs


def match_reason(pair, aliases):
    """Return the first rule that holds, or None."""
    if pair.name_score >= MIN_NAME_SCORE:  # False when the score is missing
        return "name"
    if has_text(pair.osm_brand_norm) and pair.osm_brand_norm == pair.ovt_brand_norm:
        return "brand"
    if (pair.osm_name_norm, pair.ovt_name_norm) in aliases:
        return "alias"
    unnamed = not (has_text(pair.osm_name_norm) and has_text(pair.ovt_name_norm))
    if unnamed and pair.distance_m <= MAX_UNNAMED_DISTANCE_M:
        return "close_unnamed"
    return None


def learn_aliases(pairs):
    """Find names that keep appearing side by side, such as Arabic and English spellings."""
    reasons = [match_reason(p, set()) for p in pairs.itertuples()]
    left = pairs[[r not in ("name", "brand") for r in reasons]]
    left = left.dropna(subset=["osm_name_norm", "ovt_name_norm"])
    counts = left.groupby(["osm_name_norm", "ovt_name_norm"]).agg(
        count=("osm", "size"), osm_places=("osm", "nunique"), overture_places=("ovt", "nunique")
    ).reset_index()
    counts = counts[counts["count"] >= MIN_ALIAS_COUNT].copy()
    # Ask for that many different places on both sides. Otherwise one cafe next
    # to three listings of its neighbour would make the two names "aliases".
    places = counts[["osm_places", "overture_places"]].min(axis=1)
    counts["applied"] = (places >= MIN_ALIAS_COUNT).map({True: "yes", False: "no"})
    return counts.sort_values(["applied", "count"], ascending=False, kind="stable")


def assign_one_to_one(pairs):
    """Keep the strongest pairs so that each place is used at most once."""
    ranked = pairs.sort_values(["name_score", "distance_m"], ascending=[False, True],
                               na_position="last", kind="stable")
    used_osm, used_ovt, keep = set(), set(), []
    for pair in ranked.itertuples():
        if pair.osm not in used_osm and pair.ovt not in used_ovt:
            used_osm.add(pair.osm)
            used_ovt.add(pair.ovt)
            keep.append(pair.Index)
    return ranked.loc[keep]


def build_poi(places, merged):
    """Return one row per real place: merged pairs, then unmatched places."""
    osm = places.loc[merged["osm"]].reset_index(drop=True)
    ovt = places.loc[merged["ovt"]].reset_index(drop=True)
    both = osm[["category", "geom"]].copy()  # the OSM point wins
    for col in ["name_raw", "name_norm", "brand"]:
        both[col] = [first_text(a, b) for a, b in zip(osm[col], ovt[col])]
    both["chain_basis"] = [
        "brand" if "brand" in basis else "repeat" if "repeat" in basis else None
        for basis in zip(osm["chain_basis"], ovt["chain_basis"])
    ]
    both["osm_ref"], both["overture_id"] = osm["source_id"], ovt["source_id"]
    both["confidence"], both["source"] = ovt["confidence"], "both"

    single = places.drop(index=[*merged["osm"], *merged["ovt"]])
    single = single[["category", "geom", "name_raw", "name_norm", "brand", "chain_basis",
                     "confidence", "source", "source_id"]].copy()
    single["osm_ref"] = single["source_id"].where(single["source"] == "osm")
    single["overture_id"] = single["source_id"].where(single["source"] == "overture")

    poi = pd.concat([both, single.drop(columns="source_id")], ignore_index=True)
    poi["is_chain"] = poi["chain_basis"].notna()
    # A place that OSM also lists is confirmed, whatever its Overture score.
    poi["low_confidence"] = (
        (poi["source"] == "overture") & (poi["confidence"] < MIN_OVERTURE_CONFIDENCE)
    )
    # chain_basis already carries what we need from the brand; poi has no brand column.
    return poi.drop(columns="brand")


def audit_columns(pairs, places):
    """Return the readable columns that both audit samples share."""
    point = places.geometry.reindex(pairs["osm"])
    return pd.DataFrame({
        "category": pairs["category"].values,
        "osm_name": pairs["osm_name_raw"].values,
        "overture_name": pairs["ovt_name_raw"].values,
        "distance_m": pairs["distance_m"].round(1).values,
        "name_score": pairs["name_score"].round(0).values,
        "lat": point.y.round(6).values,
        "lon": point.x.round(6).values,
    })


def write_audit_samples(places, merged):
    sample = merged.sample(min(SAMPLE_SIZE, len(merged)), random_state=SAMPLE_SEED)
    out = audit_columns(sample, places)
    out.insert(5, "match_reason", sample["match_reason"].values)
    write_review_csv(out, "audit_merged_sample.csv")

    near = nearby_pairs(places, NEAR_MISS_DISTANCE_M)
    merged_pairs = set(zip(merged["osm"], merged["ovt"]))
    near = near[[p not in merged_pairs for p in zip(near["osm"], near["ovt"])]]
    sample = near.sample(min(SAMPLE_SIZE, len(near)), random_state=SAMPLE_SEED)
    out = audit_columns(sample, places)
    # "yes": one of the two was merged with another place, so this pair could
    # not merge. "no" rows are the ones that may be missed duplicates.
    taken = sample["osm"].isin(merged["osm"]) | sample["ovt"].isin(merged["ovt"])
    out["matched_elsewhere"] = taken.map({True: "yes", False: "no"}).values
    write_review_csv(out, "audit_unmerged_near_sample.csv")


def write_spotcheck(poi):
    """List random low-confidence places with a map link, for a check by hand."""
    low = poi[poi["low_confidence"]]
    sample = low.sample(min(SPOTCHECK_SIZE, len(low)), random_state=SAMPLE_SEED)
    lat, lon = sample["geom"].map(lambda p: p.y), sample["geom"].map(lambda p: p.x)
    out = sample[["category", "name_raw", "confidence"]].assign(
        confidence=sample["confidence"].round(3), lat=lat.round(6), lon=lon.round(6))
    out["link"] = [f"https://www.openstreetmap.org/?mlat={a}&mlon={b}#map=19/{a}/{b}"
                   for a, b in zip(out["lat"], out["lon"])]
    write_review_csv(out, "lowconf_spotcheck.csv")


def main():
    places = load_places()
    pairs = nearby_pairs(places, MAX_DISTANCE_M)
    aliases = learn_aliases(pairs)
    write_review_csv(aliases, "alias_pairs.csv")
    aliases = aliases[aliases["applied"] == "yes"]
    alias_set = set(zip(aliases["osm_name_norm"], aliases["ovt_name_norm"]))
    pairs["match_reason"] = [match_reason(p, alias_set) for p in pairs.itertuples()]
    merged = assign_one_to_one(pairs[pairs["match_reason"].notna()])

    poi = build_poi(places, merged)
    expected = len(places) - len(merged)
    if len(poi) != expected:
        raise ValueError(f"poi has {len(poi)} rows, expected {expected}")
    rows = pd.DataFrame(poi.drop(columns="geom")).assign(geom=geom_to_ewkb(poi["geom"].values))
    replace_table("poi", rows)
    replace_table("dedupe_audit", pd.DataFrame({
        "osm_ref": places["source_id"].reindex(merged["osm"]).values,
        "overture_id": places["source_id"].reindex(merged["ovt"]).values,
        "category": merged["category"].values,
        "distance_m": merged["distance_m"].values,
        "name_score": merged["name_score"].values,
        "match_reason": merged["match_reason"].values,
    }))
    write_audit_samples(places, merged)
    write_spotcheck(poi)

    n = places["source"].value_counts()
    log.info("%d OSM + %d Overture - %d merged = %d poi rows",
             n["osm"], n["overture"], len(merged), len(poi))
    log.info("%d candidate pairs, %d learned aliases", len(pairs), len(aliases))
    log.info("merged by reason:\n%s",
             merged.groupby(["category", "match_reason"]).size().unstack(fill_value=0).to_string())
    log.info("poi rows:\n%s",
             poi.groupby(["category", "source"]).size().unstack(fill_value=0).to_string())
    log.info("poi chains by basis: %s", poi["chain_basis"].value_counts().to_dict())
    log.info("Overture-only places with confidence below %s: %s", MIN_OVERTURE_CONFIDENCE,
             poi.loc[poi["low_confidence"], "category"].value_counts().to_dict())


if __name__ == "__main__":
    main()
