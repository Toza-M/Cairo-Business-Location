"""Phase 4: build the H3 resolution 8 grid with districts in dim_hex and set poi.hex_id."""

import geopandas as gpd
import h3
import pandas as pd
from shapely.geometry import Point, Polygon

from common import (H3_RESOLUTION, WGS84, geom_to_ewkb, get_connection, get_engine, get_logger,
                    governorates, load_districts, replace_table, study_area)

log = get_logger("build_hex")


def lat_lng(ring):
    # shapely stores (lng, lat); h3 wants (lat, lng).
    return [(lat, lng) for lng, lat in ring.coords]


def cells_in(area):
    """Return the cells whose centre is inside the area."""
    cells = set()
    for part in getattr(area, "geoms", [area]):  # MultiPolygon or single Polygon
        poly = h3.LatLngPoly(lat_lng(part.exterior), *[lat_lng(r) for r in part.interiors])
        cells.update(h3.polygon_to_cells(poly, H3_RESOLUTION))
    return sorted(cells)


def cell_polygon(cell):
    # h3 returns (lat, lng); shapely wants (lng, lat).
    return Polygon([(lng, lat) for lat, lng in h3.cell_to_boundary(cell)])


def cell_centre(cell):
    lat, lng = h3.cell_to_latlng(cell)
    return Point(lng, lat)


def add_areas(hexes):
    """Add the district and governorate that contain each cell centre."""
    gov = governorates()[["shapeName", "geometry"]].rename(columns={"shapeName": "governorate"})
    # Repeated district names carry their area, for example "Giza (12 km2)".
    districts = load_districts(gov.union_all())[["district", "geometry"]]
    centres = gpd.GeoDataFrame(hexes[["hex_id"]], geometry=hexes["hex_id"].map(cell_centre),
                               crs=WGS84)
    for areas, col in [(districts, "district"), (gov, "governorate")]:
        joined = gpd.sjoin(centres, areas, how="left", predicate="within")
        # A centre on a shared border would match twice; keep one.
        hexes[col] = joined.drop_duplicates("hex_id").set_index("hex_id")[col].reindex(
            hexes["hex_id"]).values
    return hexes


def set_poi_hex_ids():
    """Fill poi.hex_id and return how many places lie outside dim_hex."""
    with get_connection() as conn, conn.cursor() as cur:
        points = cur.execute("SELECT poi_id, ST_Y(geom), ST_X(geom) FROM poi").fetchall()
        cur.executemany(
            "UPDATE poi SET hex_id = %s WHERE poi_id = %s",
            [(h3.latlng_to_cell(lat, lng, H3_RESOLUTION), poi_id) for poi_id, lat, lng in points],
        )
        return cur.execute("SELECT count(*) FROM poi LEFT JOIN dim_hex USING (hex_id) "
                           "WHERE dim_hex.hex_id IS NULL").fetchone()[0], len(points)


def main():
    hexes = add_areas(pd.DataFrame({"hex_id": cells_in(study_area())}))
    population = pd.read_sql("SELECT hex_id, population FROM stg_population_hex", get_engine())
    hexes = hexes.merge(population, on="hex_id", how="left")
    # No row in the staging table means no populated pixel, so 0 is a real value.
    empty = hexes["population"].isna().sum()
    hexes["population"] = hexes["population"].fillna(0.0)
    hexes["geom"] = geom_to_ewkb(hexes["hex_id"].map(cell_polygon).values)
    n = replace_table("dim_hex", hexes)
    log.info("loaded %d hexagons into dim_hex", n)
    log.info("without a district: %d", hexes["district"].isna().sum())
    log.info("with no population row, set to 0: %d", empty)

    total, kept = population["population"].sum(), hexes["population"].sum()
    log.info("population in dim_hex: %.0f of %.0f", kept, total)
    log.info("population outside dim_hex: %.0f (%.1f%%)", total - kept, 100 * (1 - kept / total))

    outside, places = set_poi_hex_ids()
    log.info("set hex_id on %d places, %d of them outside dim_hex", places, outside)


if __name__ == "__main__":
    main()
