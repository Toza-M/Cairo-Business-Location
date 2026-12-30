"""Phase 4 checks: print PASS or FAIL per check; exit code 1 if any check fails."""

import sys

import h3
import shapely

from common import CATEGORIES, get_connection, study_area

MAX_POPULATION_DIFF = 1.0  # people

failed = []


def check(name, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {name}{f'  ({detail})' if detail else ''}")
    if not ok:
        failed.append(name)


def rows(sql):
    with get_connection() as conn:
        return conn.execute(sql).fetchall()


def scalar(sql):
    return rows(sql)[0][0]


def check_none(name, sql):
    """Pass when the counting query returns 0."""
    n = scalar(sql)
    check(name, n == 0, f"{n} found")


def check_poi():
    check_none("poi: no NULL category", "SELECT count(*) FROM poi WHERE category IS NULL")
    for col in ("osm_ref", "overture_id"):
        check_none(f"poi: no duplicate {col}",
                   f"SELECT count({col}) - count(DISTINCT {col}) FROM poi")
    poi, stg, merged = (scalar(f"SELECT count(*) FROM {t}")
                        for t in ("poi", "stg_poi_norm", "dedupe_audit"))
    check("poi: rows = OSM + Overture - merged", poi > 0 and poi == stg - merged,
          f"{poi} = {stg} - {merged}")
    check_none("poi: every source place is present once", """
        SELECT count(*) FROM stg_poi_norm s
        LEFT JOIN poi p ON s.source_id = CASE s.source WHEN 'osm' THEN p.osm_ref
                                                       ELSE p.overture_id END
        WHERE p.poi_id IS NULL""")
    check_none("poi: is_chain agrees with chain_basis",
               "SELECT count(*) FROM poi WHERE is_chain IS DISTINCT FROM (chain_basis IS NOT NULL)")
    check_none("poi: every place has a hex_id", "SELECT count(*) FROM poi WHERE hex_id IS NULL")
    # A place near the border can sit in a cell whose centre is outside the
    # study area. That is expected, so report it instead of failing.
    outside = scalar("SELECT count(*) FROM poi WHERE hex_id NOT IN (SELECT hex_id FROM dim_hex)")
    print(f"INFO  poi: places in border cells outside dim_hex  ({outside} of {poi})")


def check_hexes():
    check_none("dim_hex: no duplicate hex_id",
               "SELECT count(*) - count(DISTINCT hex_id) FROM dim_hex")
    check_none("dim_hex: no NULL population",
               "SELECT count(*) FROM dim_hex WHERE population IS NULL")
    check_none("dim_hex: every geometry is present and valid",
               "SELECT count(*) FROM dim_hex WHERE geom IS NULL OR NOT ST_IsValid(geom)")
    # Swapped lat/lng would move the polygon away from the cell's own places.
    check_none("dim_hex: places fall inside their hexagon's polygon",
               "SELECT count(*) FROM poi JOIN dim_hex d USING (hex_id) "
               "WHERE NOT ST_Intersects(poi.geom, d.geom)")


def check_facts():
    hexes, facts = scalar("SELECT count(*) FROM dim_hex"), scalar("SELECT count(*) FROM fact_hex_category")
    check("fact: rows = hexagons x categories", hexes > 0 and facts == hexes * len(CATEGORIES),
          f"{facts} = {hexes} x {len(CATEGORIES)}")
    check_none("fact: no duplicate (hex_id, category)",
               "SELECT count(*) - count(DISTINCT (hex_id, category)) FROM fact_hex_category")
    in_poi = dict(rows("SELECT category, count(*) FROM poi JOIN dim_hex USING (hex_id) GROUP BY 1"))
    in_fact = dict(rows("SELECT category, sum(n_total)::int FROM fact_hex_category GROUP BY 1"))
    for cat in CATEGORIES:
        check(f"fact: {cat} total equals poi rows in dim_hex", in_fact.get(cat) == in_poi.get(cat),
              f"{in_fact.get(cat)} and {in_poi.get(cat)}")
    # COALESCE makes a NULL count as a failure.
    check_none("fact: ring2 >= ring1 >= own cell", """
        SELECT count(*) FROM fact_hex_category f JOIN dim_hex d USING (hex_id)
        WHERE NOT COALESCE(ring1_total >= n_total AND ring2_total >= ring1_total
                           AND ring1_population >= d.population - 0.001
                           AND ring2_population >= ring1_population - 0.001, false)""")
    check_none("fact: chain + independent = total, in every ring", """
        SELECT count(*) FROM fact_hex_category
        WHERE NOT COALESCE(n_chain + n_independent = n_total
                           AND ring1_chain + ring1_independent = ring1_total
                           AND ring2_chain + ring2_independent = ring2_total, false)""")


def check_high_confidence():
    check_none("poi: low_confidence follows its rule", """
        SELECT count(*) FROM poi WHERE low_confidence IS DISTINCT FROM
            (source = 'overture' AND COALESCE(confidence < 0.5, false))""")
    kept = dict(rows("SELECT category, count(*) FROM poi JOIN dim_hex USING (hex_id) "
                     "WHERE NOT low_confidence GROUP BY 1"))
    in_fact = dict(rows("SELECT category, sum(n_total_hc)::int FROM fact_hex_category GROUP BY 1"))
    check("fact: _hc totals equal high-confidence poi rows", kept == in_fact, f"{in_fact}")
    check_none("fact: every _hc count is present and <= its full count", """
        SELECT count(*) FROM fact_hex_category
        WHERE NOT COALESCE(
            n_total_hc <= n_total AND n_chain_hc <= n_chain AND n_independent_hc <= n_independent
            AND ring1_total_hc <= ring1_total AND ring1_chain_hc <= ring1_chain
            AND ring1_independent_hc <= ring1_independent
            AND ring2_total_hc <= ring2_total AND ring2_chain_hc <= ring2_chain
            AND ring2_independent_hc <= ring2_independent, false)""")
    check_none("fact: _hc chain + independent = total, and rings grow outward", """
        SELECT count(*) FROM fact_hex_category
        WHERE NOT COALESCE(
            n_chain_hc + n_independent_hc = n_total_hc
            AND ring1_chain_hc + ring1_independent_hc = ring1_total_hc
            AND ring2_chain_hc + ring2_independent_hc = ring2_total_hc
            AND ring1_total_hc >= n_total_hc AND ring2_total_hc >= ring1_total_hc, false)""")


def check_population():
    staged = dict(rows("SELECT hex_id, population FROM stg_population_hex"))
    # NULLs have their own check above; count them as 0 here.
    hexes = dict(rows("SELECT hex_id, COALESCE(population, 0) FROM dim_hex"))
    left_out = {h: p for h, p in staged.items() if h not in hexes}
    total, kept, lost = sum(staged.values()), sum(hexes.values()), sum(left_out.values())
    check("population: dim_hex + left-out cells = staging total",
          abs(total - kept - lost) <= MAX_POPULATION_DIFF,
          f"{kept:.0f} + {lost:.0f} = {total:.0f}")
    # Left-out cells must be centred outside the study area, not dropped by mistake.
    centres = [h3.cell_to_latlng(h) for h in left_out]
    inside = shapely.contains_xy(study_area(), [lng for _, lng in centres],
                                 [lat for lat, _ in centres]).sum()
    check("population: no left-out cell is centred in the study area", inside == 0,
          f"{inside} of {len(left_out)}")


def main():
    check_poi()
    check_hexes()
    check_facts()
    check_high_confidence()
    check_population()
    print(f"\n{len(failed)} check(s) failed" if failed else "\nAll checks passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
