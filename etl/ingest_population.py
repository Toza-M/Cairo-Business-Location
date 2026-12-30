"""Phase 3: sum WorldPop pixels per H3 cell into stg_population_hex."""

import h3
import numpy as np
import pandas as pd
import rasterio
from rasterio.features import rasterize
from rasterio.windows import from_bounds
from rasterio.windows import transform as window_transform
from shapely.geometry import box

from common import (BBOX, DATA, POPULATION_TIF, RAW, UTM, get_logger, governorates,
                    load_districts, replace_table)

log = get_logger("ingest_population")

H3_RESOLUTION = 8
DISTRICT_CSV = DATA / "coverage" / "population_by_district.csv"
OFFICIAL_CSV = RAW / "official_population.csv"


def read_window():
    """Return the raster window over BBOX (empty pixels set to 0) and its transform."""
    with rasterio.open(POPULATION_TIF) as src:
        window = from_bounds(*BBOX, transform=src.transform).round_offsets().round_lengths()
        # float64: summing a million float32 values would lose precision.
        pop = src.read(1, window=window).astype("float64")
        transform = window_transform(window, src.transform)
        pop[(pop == src.nodata) | ~(pop > 0)] = 0
    return pop, transform


def population_per_hex(pop, transform):
    # Hexagons on the edge of the box get only the pixels inside the box, so
    # their population is too low. The box also covers land outside Cairo and
    # Giza; build_hex.py keeps only the hexagons of the study area.
    rows, cols = np.nonzero(pop)
    lons, lats = rasterio.transform.xy(transform, rows, cols)  # pixel centres
    cells = [h3.latlng_to_cell(lat, lon, H3_RESOLUTION)
             for lat, lon in zip(np.asarray(lats).tolist(), np.asarray(lons).tolist())]
    df = pd.DataFrame({"hex_id": cells, "population": pop[rows, cols]})
    return df.groupby("hex_id", as_index=False)["population"].sum()


def population_per_district(pop, transform):
    # Pick from the full governorates, so districts cut by the box are kept.
    districts = load_districts(governorates().union_all())
    districts = districts[districts["in_study"] & districts.intersects(box(*BBOX))]
    districts = districts.reset_index(drop=True)
    # rasterize gives each pixel to the district that contains its centre; 0 = none.
    ids = rasterize(zip(districts.geometry, districts.index + 1), out_shape=pop.shape,
                    transform=transform, dtype="int32")
    totals = np.bincount(ids.ravel(), weights=pop.ravel(), minlength=len(districts) + 1)
    in_box = districts.intersection(box(*BBOX)).to_crs(UTM).area / districts.to_crs(UTM).area
    return pd.DataFrame({
        "district": districts["district"],
        "population": totals[1:].round().astype(int),
        # Below 1 the box cuts the district, so its population is incomplete.
        "share_of_area_in_box": in_box.round(3),
    }).sort_values("population", ascending=False)


def compare_official(districts):
    if not OFFICIAL_CSV.exists():
        log.info("%s not found, skipping the comparison with official figures", OFFICIAL_CSV)
        return
    official = pd.read_csv(OFFICIAL_CSV)
    merged = districts.merge(official, on="district", how="outer", suffixes=("", "_official"))
    merged["diff_pct"] = 100 * (merged["population"] / merged["population_official"] - 1)
    log.info("comparison with official figures:\n%s", merged.round(1).to_string(index=False))


def main():
    pop, transform = read_window()
    per_hex = population_per_hex(pop, transform)
    n = replace_table("stg_population_hex", per_hex)
    raster_total, hex_total = pop.sum(), per_hex["population"].sum()
    log.info("loaded %d hexagons into stg_population_hex", n)
    log.info("raster total in the box: %.2f", raster_total)
    log.info("stg_population_hex total: %.2f (difference %.6f)", hex_total, hex_total - raster_total)

    districts = population_per_district(pop, transform)
    DISTRICT_CSV.parent.mkdir(parents=True, exist_ok=True)
    districts.to_csv(DISTRICT_CSV, index=False, encoding="utf-8")
    log.info("wrote %s: %d districts, %d people", DISTRICT_CSV, len(districts),
             districts["population"].sum())
    compare_official(districts)


if __name__ == "__main__":
    main()
