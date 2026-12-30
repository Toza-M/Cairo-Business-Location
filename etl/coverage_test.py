"""Phase 2: count cafes, pharmacies and gyms in OSM and Overture for Cairo and Giza.

Run: docker compose exec etl python etl/coverage_test.py [data_dir]
Reads data/raw/, writes data/coverage/coverage_counts.csv and
docs/coverage_report.md. Does not use the database.
"""

import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyarrow.parquet as pq
import pyrosm
from shapely.geometry import box

# Overture taxonomy.primary value -> our category. Values that match the
# search words but are not listed here are printed and left out: internet_cafe,
# cafeteria, fitness_trainer and the generic sport_or_fitness_facility are not
# clearly one of our three business types.
OVERTURE_CATEGORY_MAP = {
    "cafe": "cafe",
    "coffee_shop": "cafe",
    "pharmacy": "pharmacy",
    "drugstore": "pharmacy",
    "gym": "gym",
}
OVERTURE_SEARCH = "cafe|coffee|pharmacy|drugstore|gym|fitness"
# Box used for the Overture download: west, south, east, north.
OVERTURE_BBOX = (30.6, 29.5, 31.9, 30.4)

CATEGORIES = ["cafe", "pharmacy", "gym"]
SOURCES = ["osm", "overture"]
WGS84, UTM = "EPSG:4326", "EPSG:32636"
MATCH_M = 50
# Verdict rule: a source is usable alone if it has at least this share of the
# combined places, and at least one place in this share of districts.
ALONE_SHARE = 0.8

DATA = Path(sys.argv[1] if len(sys.argv) > 1 else "data")
RAW = DATA / "raw"
CSV_OUT = DATA / "coverage" / "coverage_counts.csv"
REPORT_OUT = Path("docs") / "coverage_report.md"


def load_areas():
    """Return the two governorates and all ADM2 districts."""
    adm1 = gpd.read_file(RAW / "boundaries" / "geoBoundaries_EGY_ADM1.geojson")
    adm2 = gpd.read_file(RAW / "boundaries" / "geoBoundaries_EGY_ADM2.geojson")
    names = ["Cairo Governorate", "Giza Governorate"]
    gov = adm1[adm1["shapeName"].isin(names)]
    assert len(gov) == 2, f"expected Cairo and Giza, found {list(gov['shapeName'])}"
    gov = gov[["shapeName", "geometry"]].rename(columns={"shapeName": "governorate"})

    # Some names repeat (Giza, Imbaba, Zemam Out), so add the area to tell them apart.
    km2 = (adm2.to_crs(UTM).area / 1e6).round().astype(int).astype(str)
    study = gov.union_all()
    adm2["in_study"] = adm2.representative_point().within(study)
    # Look for repeats only among districts that touch the study area.
    near = adm2.intersects(study)
    repeated = adm2["shapeName"].where(near).duplicated(keep=False) & near
    adm2["district"] = adm2["shapeName"].where(
        ~repeated, adm2["shapeName"] + " (" + km2 + " km2)"
    )
    return gov, adm2.loc[near, ["district", "in_study", "geometry"]]


def load_osm(study):
    osm = pyrosm.OSM(
        str(RAW / "egypt-latest.osm.pbf"), bounding_box=list(study.bounds)
    )
    df = osm.get_pois(
        custom_filter={
            "amenity": ["cafe", "pharmacy"],
            "leisure": ["fitness_centre", "sports_centre"],
        },
        extra_attributes=["brand", "sport"],
    )
    # sport can hold a list such as "tennis;fitness".
    fitness = df["sport"].fillna("").str.split(r"\s*;\s*", regex=True).map(lambda s: "fitness" in s)
    gym = (df["leisure"] == "fitness_centre") | (
        (df["leisure"] == "sports_centre") & fitness
    )
    df["category"] = df["amenity"].where(df["amenity"].isin(["cafe", "pharmacy"]))
    df.loc[df["category"].isna() & gym, "category"] = "gym"
    df = df[df["category"].notna()].copy()

    # OSM ids are unique only within a type (node, way, relation).
    df["place_id"] = df["osm_type"] + "/" + df["id"].astype(str)
    df["source"], df["dataset"], df["confidence"] = "osm", "OpenStreetMap", None
    df = df.set_crs(WGS84, allow_override=True)
    df["geometry"] = df.to_crs(UTM).centroid.to_crs(WGS84)
    return df


def load_overture():
    cols = ["id", "geometry", "names", "brand", "sources", "taxonomy",
            "confidence", "operating_status"]
    t = pq.read_table(RAW / "overture_places_cairo_giza.parquet", columns=cols).to_pandas()
    t["raw_category"] = t["taxonomy"].map(lambda x: x["primary"] if x else None)

    found = t.loc[t["raw_category"].str.contains(OVERTURE_SEARCH, na=False), "raw_category"]
    print("Overture categories found (whole download box):")
    for value, n in found.value_counts().items():
        print(f"  {value:32}{n:6}  -> {OVERTURE_CATEGORY_MAP.get(value, 'not used')}")

    t["category"] = t["raw_category"].map(OVERTURE_CATEGORY_MAP)
    t = t[t["category"].notna() & (t["operating_status"] != "permanently_closed")].copy()
    t["place_id"] = t["id"]
    t["name"] = t["names"].map(lambda x: x["primary"] if x else None)
    t["brand"] = t["brand"].map(
        lambda x: x["names"]["primary"] if x and x["names"] else None
    )
    t["dataset"] = t["sources"].map(lambda s: s[0]["dataset"])
    t["source"] = "overture"
    return gpd.GeoDataFrame(
        t.drop(columns="geometry"), geometry=gpd.GeoSeries.from_wkb(t["geometry"]), crs=WGS84
    )


def assign_areas(places, gov, districts):
    """Clip to the study area and add governorate and district."""
    places = gpd.sjoin(places, gov, predicate="within").drop(columns="index_right")
    places = gpd.sjoin(places, districts, how="left", predicate="within")
    # A point on a shared border can match two districts; keep one.
    places = places.drop_duplicates(["source", "place_id"]).drop(columns="index_right")
    # ADM1 and ADM2 come from different sources and leave small gaps.
    places["district"] = places["district"].fillna("(no district)")
    places["in_study"] = places["in_study"].eq(True)
    return places.reset_index(drop=True)


def match_sources(places):
    """Flag OSM places that have an Overture place of the same category within 50 m.

    Pairs are taken closest first and each place is used at most once.
    """
    pts = places.to_crs(UTM)[["source", "category", "geometry"]]
    matched = set()
    for cat in CATEGORIES:
        osm = pts[(pts["source"] == "osm") & (pts["category"] == cat)]
        ovt = pts[(pts["source"] == "overture") & (pts["category"] == cat)]
        i_osm, i_ovt = ovt.sindex.query(osm.geometry, predicate="dwithin", distance=MATCH_M)
        pairs = pd.DataFrame({"osm": osm.index[i_osm], "ovt": ovt.index[i_ovt]})
        pairs["dist"] = [
            osm.geometry[a].distance(ovt.geometry[b]) for a, b in zip(pairs["osm"], pairs["ovt"])
        ]
        used_ovt = set()
        for a, b in pairs.sort_values("dist")[["osm", "ovt"]].itertuples(index=False):
            if a not in matched and b not in used_ovt:
                matched.add(a)
                used_ovt.add(b)
    return places.index.isin(matched)


def has_text(col):
    return col.fillna("").astype(str).str.strip().ne("")


def summarise(places, keys):
    return places.groupby(keys).agg(
        n_places=("place_id", "size"), n_named=("has_name", "sum"), n_brand=("has_brand", "sum")
    )


def district_table(places, districts, cat):
    """Counts per study-area district, including districts with no places."""
    sub = places[places["category"] == cat]
    t = sub.pivot_table(index="district", columns="source", values="place_id", aggfunc="size")
    t = t.reindex(index=sorted(districts), columns=SOURCES).fillna(0).astype(int)
    both = sub[sub["matched"]].groupby("district").size()
    t["combined"] = t["osm"] + t["overture"] - both.reindex(t.index).fillna(0).astype(int)
    return t


def md_table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    return "\n".join(lines + ["| " + " | ".join(map(str, r)) + " |" for r in rows])


def pct(part, whole):
    return f"{100 * part / whole:.1f}%" if whole else "n/a"


def verdict(cat, o, tables):
    """Plain-language verdict from the ALONE_SHARE rule."""
    t, n = tables[cat], len(tables[cat])
    text, alone = [], []
    for src, label in [("osm", "OSM"), ("overture", "Overture")]:
        share, reach = o[src] / o["combined"], (t[src] > 0).mean()
        ok = share >= ALONE_SHARE and reach >= ALONE_SHARE
        if ok:
            alone.append(label)
        text.append(
            f"{label} has {pct(o[src], o['combined'])} of the combined places and covers "
            f"{(t[src] > 0).sum()} of {n} districts, so it is "
            f"{'usable' if ok else 'not usable'} alone."
        )
    extra = o["osm"] - o["pairs"]
    if alone == ["Overture"]:
        text.append(
            f"Use Overture as the base. OSM is not essential, but it adds up to {extra} "
            f"places ({pct(extra, o['combined'])} of the combined total)."
        )
    elif not alone:
        text.append("Both sources are needed.")
    else:
        text.append(f"{' and '.join(alone)} can stand alone.")
    return f"**{cat.capitalize()}:** " + " ".join(text)


def write_report(places, overall, tables, stats):
    parts = [
        "# Coverage report: Cairo and Giza",
        "Generated by `etl/coverage_test.py`. Counts are listings in open data. They were "
        "not checked against an official register or on the ground, so they show how the two "
        "sources compare, not how complete either one is.",
        "## Overall",
        md_table(
            ["Category", "OSM", "Overture", f"Pairs within {MATCH_M} m", "OSM places matched",
             "Combined estimate"],
            [[c, o["osm"], o["overture"], o["pairs"], pct(o["pairs"], o["osm"]), o["combined"]]
             for c, o in overall.items()],
        ),
        f"A pair is an OSM and an Overture place of the same category within {MATCH_M} m, each "
        "used once. Names are not compared, so in dense streets some pairs are different "
        "businesses. Combined estimate = OSM + Overture - pairs. Duplicates inside one source "
        "are not removed.",
        "## Names and brands",
        md_table(
            ["Source", "Category", "Places", "With a name", "With a brand"],
            [[s, c, r.n_places, pct(r.n_named, r.n_places), pct(r.n_brand, r.n_places)]
             for (s, c), r in summarise(places, ["source", "category"]).iterrows()],
        ),
        "## Districts",
        f"Ranked by combined estimate over {len(tables['cafe'])} districts. Names that repeat "
        "show their area. \"Zemam Out\" is the name in the boundary file for the large, mostly "
        "desert remainder of a governorate.",
    ]
    for cat, t in tables.items():
        zero = int((t["combined"] == 0).sum())
        # Stable sort keeps ties in alphabetical order.
        for title, part in [
            ("top 10", t.sort_values("combined", ascending=False, kind="stable").head(10)),
            ("bottom 10", t.sort_values("combined", kind="stable").head(10)),
        ]:
            parts.append(f"### {cat.capitalize()}: {title}")
            if title == "bottom 10":
                parts.append(f"{zero} districts have no {cat} in either source.")
            parts.append(md_table(
                ["District", "OSM", "Overture", "Combined"],
                [[d, r["osm"], r["overture"], r["combined"]] for d, r in part.iterrows()],
            ))
    parts += [
        "## Verdict",
        f"Rule used: a source is usable alone if it has at least {ALONE_SHARE:.0%} of the "
        f"combined places and at least one place in {ALONE_SHARE:.0%} of districts. The "
        "threshold is our choice, not a standard.",
        *[verdict(c, o, tables) for c, o in overall.items()],
        "## Limits",
        "\n".join([
            f"- The Overture download covers {OVERTURE_BBOX} (west, south, east, north), but Giza "
            f"reaches further south and west. {stats['osm_outside']} OSM places lie in the study "
            "area outside that box, where Overture could not be counted. These districts are partly "
            f"or fully outside it, so their low counts may not be real: {stats['outside_box']}.",
            f"- {stats['low_conf']} of {stats['n_overture']} Overture places "
            f"({pct(stats['low_conf'], stats['n_overture'])}) have a confidence below 0.5, "
            "Overture's own score for whether the place exists.",
            f"- {pct(stats['n_meta'], stats['n_overture'])} of the Overture places come from Meta.",
            f"- {stats['other_district']} places are inside the study area but fall in a district "
            "that mostly belongs to another governorate, or in no district. They count in the "
            "overall table but not in the rankings. The two boundary levels come from different "
            "sources and do not line up exactly.",
        ]),
        "Sources: OpenStreetMap contributors (ODbL), Overture Maps Foundation, geoBoundaries.",
    ]
    REPORT_OUT.parent.mkdir(parents=True, exist_ok=True)
    REPORT_OUT.write_text("\n\n".join(parts) + "\n", encoding="utf-8")


def write_csv(places, districts):
    overall = summarise(places, ["source", "category"]).reset_index()
    overall.insert(0, "level", "overall")
    keys = ["district", "source", "category"]
    # Full grid, so a study-area district with no places shows as 0.
    names = sorted(set(districts) | set(places["district"]))
    grid = pd.MultiIndex.from_product([names, SOURCES, CATEGORIES], names=keys)
    by_district = summarise(places, keys).reindex(grid, fill_value=0).reset_index()
    by_district.insert(0, "level", "district")
    out = pd.concat([overall, by_district])
    out = out[["level", *keys, "n_places", "n_named", "n_brand"]]
    CSV_OUT.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(CSV_OUT, index=False, encoding="utf-8")


def main():
    gov, districts = load_areas()
    study = gov.union_all()
    cols = ["source", "place_id", "category", "name", "brand", "dataset", "confidence", "geometry"]
    frames = [load_osm(study)[cols], load_overture()[cols]]
    places = assign_areas(pd.concat(frames, ignore_index=True), gov, districts)
    places["has_name"], places["has_brand"] = has_text(places["name"]), has_text(places["brand"])
    places["matched"] = match_sources(places)

    study_districts = districts.loc[districts["in_study"], "district"].tolist()
    overall = {}
    for cat in CATEGORIES:
        sub = places[places["category"] == cat]
        n = sub["source"].value_counts()
        o = {"osm": int(n["osm"]), "overture": int(n["overture"]), "pairs": int(sub["matched"].sum())}
        o["combined"] = o["osm"] + o["overture"] - o["pairs"]
        overall[cat] = o
    tables = {c: district_table(places, study_districts, c) for c in CATEGORIES}

    ovt = places[places["source"] == "overture"]
    west, south, east, north = OVERTURE_BBOX
    # Share of each study district that the Overture download covers.
    ranked = districts[districts["in_study"]].set_index("district").to_crs(UTM)
    dl_box = gpd.GeoSeries([box(*OVERTURE_BBOX)], crs=WGS84).to_crs(UTM).iloc[0]
    covered = ranked.intersection(dl_box).area / ranked.area
    outside = covered[covered < 0.99].sort_values()
    osm = places[places["source"] == "osm"]
    stats = {
        "osm_outside": len(osm) - len(osm.cx[west:east, south:north]),
        "outside_box": ", ".join(f"{d} ({c:.0%} covered)" for d, c in outside.items()),
        "n_overture": len(ovt),
        "low_conf": int((ovt["confidence"].astype(float) < 0.5).sum()),
        "n_meta": int((ovt["dataset"] == "meta").sum()),
        "other_district": int((~places["in_study"]).sum()),
    }
    write_csv(places, study_districts)
    write_report(places, overall, tables, stats)

    print("\nPlaces in Cairo and Giza:")
    print(pd.DataFrame(overall).T.to_string())
    print(f"\nWrote {CSV_OUT} and {REPORT_OUT}")


if __name__ == "__main__":
    main()
