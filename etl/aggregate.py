"""Phase 4: count competitors per hexagon and category into fact_hex_category."""

import h3
import pandas as pd

from common import CATEGORIES, get_engine, get_logger, replace_table

log = get_logger("aggregate")


def count_places(hexes, engine):
    """Return one row per hexagon and category, with 0 where there are no places."""
    sql = """
        SELECT hex_id, category, count(*) AS n_total,
               count(*) FILTER (WHERE is_chain) AS n_chain
        FROM poi GROUP BY hex_id, category
    """
    grid = pd.MultiIndex.from_product([hexes["hex_id"], CATEGORIES], names=["hex_id", "category"])
    # Places in cells outside dim_hex are dropped here.
    counts = pd.read_sql(sql, engine).set_index(["hex_id", "category"]).reindex(grid, fill_value=0)
    counts["n_independent"] = counts["n_total"] - counts["n_chain"]
    return counts.reset_index()


def neighbours(hexes, k):
    """Return (hex_id, near_id) for every cell within k steps that is in dim_hex.

    grid_disk includes the cell itself, so ring sums include the centre cell.
    """
    known = set(hexes["hex_id"])
    rows = [(cell, near) for cell in hexes["hex_id"]
            for near in h3.grid_disk(cell, k) if near in known]
    return pd.DataFrame(rows, columns=["hex_id", "near_id"])


def ring_sums(hexes, counts, k):
    links = neighbours(hexes, k)
    places = links.merge(counts.rename(columns={"hex_id": "near_id"}), on="near_id")
    places = places.groupby(["hex_id", "category"])[["n_total", "n_chain", "n_independent"]].sum()
    places.columns = [f"ring{k}_total", f"ring{k}_chain", f"ring{k}_independent"]
    people = links.merge(hexes.rename(columns={"hex_id": "near_id"}), on="near_id")
    people = people.groupby("hex_id")["population"].sum().rename(f"ring{k}_population")
    return places.join(people)


def main():
    engine = get_engine()
    hexes = pd.read_sql("SELECT hex_id, population FROM dim_hex ORDER BY hex_id", engine)
    counts = count_places(hexes, engine)
    fact = counts
    for k in (1, 2):
        fact = fact.join(ring_sums(hexes, counts, k), on=["hex_id", "category"])
    n = replace_table("fact_hex_category", fact)
    log.info("loaded %d rows into fact_hex_category (%d hexagons x %d categories)",
             n, len(hexes), len(CATEGORIES))
    totals = fact.groupby("category")[["n_total", "n_chain", "n_independent"]].sum()
    log.info("places counted:\n%s", totals.to_string())


if __name__ == "__main__":
    main()
