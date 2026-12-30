# Data contract

What the app can rely on in `app/data/`. The app needs only these files, no database. `python etl/validate_export.py` checks everything promised here.

| File | One row per | Rows in v1 |
|---|---|---|
| `hex_geometry.parquet` | hexagon | 10,205 |
| `hex_metrics.parquet` | hexagon and category | 30,615 |
| `poi.parquet` | place | 9,574 |
| `meta.json` | – | – |

**Join on `hex_id`.** `hex_geometry` and `hex_metrics` hold the same hexagons, and every place's `hex_id` is among them. Coordinates are EPSG:4326 (longitude, latitude).

**Area:** Cairo and Giza governorates inside the box 30.6–31.9° E, 29.5–30.4° N. The desert and far south of Giza are left out.

## Key terms

- **Hexagon:** an H3 cell at resolution 8, about 0.87 km² here.
- **`n_`:** places in the hexagon itself.
- **`ring1_`:** the hexagon **plus** its first ring of neighbours (up to 7 cells).
- **`ring2_`:** the hexagon **plus** its first two rings (up to 19 cells). Do not add `n_`, `ring1_` and `ring2_` together: each one contains the one before. Rings are smaller at the edge of the study area.
- **Population:** the sum of WorldPop 2024 estimates in the hexagon. Hexagons on the edge of the box are slightly low, because only pixels inside the box are counted.
- **Chain:** a place with a known brand, or whose name appears 3 or more times in its category. Everything else is **independent**. Repeated names can be a coincidence, so `chain_basis` = `repeat` is less certain than `brand`.
- **Low confidence:** a place found only in Overture, with an Overture confidence below 0.5. It may not exist.
- **`_hc`:** high confidence, the same count without low-confidence places. Use either all plain columns or all `_hc` columns; do not mix them.

## hex_geometry.parquet

GeoParquet for drawing the map. Read it with `geopandas.read_parquet`.

| Column | Type | NULL? | Meaning |
|---|---|---|---|
| `hex_id` | string | no | H3 cell id |
| `district` | string | yes (51 rows) | District containing the hexagon centre. Repeated names carry their area, such as `Imbaba (201 km2)`. `Zemam Out` is the mostly desert remainder of a governorate |
| `governorate` | string | no | `Cairo Governorate` or `Giza Governorate` |
| `geometry` | polygon | no | Hexagon outline |

| hex_id | district | governorate | geometry |
|---|---|---|---|
| 883e6281bbfffff | Zamalik | Giza Governorate | POLYGON ((31.2164 30.0657, 31.2138 30.0610, …)) |
| 883e628e61fffff | Qasr Al-Nile | Cairo Governorate | POLYGON ((31.2351 30.0579, 31.2326 30.0532, …)) |
| 883e628e67fffff | Abdin | Cairo Governorate | POLYGON ((31.2360 30.0489, 31.2335 30.0442, …)) |

## hex_metrics.parquet

Counts per hexagon and category. Every hexagon has all three categories; 0 means no places were found.

| Column | Type | NULL? | Meaning |
|---|---|---|---|
| `hex_id` | string | no | H3 cell id |
| `category` | string | no | `cafe`, `pharmacy` or `gym` |
| `population` | float64 | no | People in the hexagon. Repeated on all three category rows, so do not sum it across categories |
| `n_total`, `n_chain`, `n_independent` | int32 | no | Places in the hexagon. Total = chain + independent |
| `ring1_total`, `ring1_chain`, `ring1_independent` | int32 | no | The same for ring 1 |
| `ring1_population` | float64 | no | People in ring 1 |
| `ring2_total`, `ring2_chain`, `ring2_independent` | int32 | no | The same for ring 2 |
| `ring2_population` | float64 | no | People in ring 2 |
| the nine count columns with `_hc` added | int32 | no | The same counts without low-confidence places, such as `ring1_chain_hc` |

Selected columns:

| hex_id | category | population | n_total | n_chain | n_total_hc | ring1_total | ring1_population | ring2_total |
|---|---|---|---|---|---|---|---|---|
| 883e6281bbfffff | cafe | 7415.03 | 92 | 20 | 77 | 231 | 136379.62 | 535 |
| 883e6281bbfffff | gym | 7415.03 | 8 | 2 | 8 | 26 | 136379.62 | 70 |
| 883e6281bbfffff | pharmacy | 7415.03 | 11 | 5 | 10 | 47 | 136379.62 | 122 |

## poi.parquet

The places themselves, for map markers.

| Column | Type | NULL? | Meaning |
|---|---|---|---|
| `poi_id` | int64 | no | Row id. **It can change with each refresh**, so do not store it |
| `category` | string | no | `cafe`, `pharmacy` or `gym` |
| `name` | string | yes (151 rows) | Name as in the source, in Arabic, English or both |
| `is_chain` | bool | no | Chain or independent |
| `chain_basis` | string | yes | `brand` or `repeat`; NULL when not a chain |
| `low_confidence` | bool | no | Leave these rows out to match the `_hc` counts |
| `confidence` | float64 | yes | Overture's score from 0 to 1; NULL for places only in OSM |
| `source` | string | no | `osm`, `overture` or `both` |
| `hex_id` | string | no | Hexagon containing the place |
| `lon`, `lat` | float64 | no | Position |

| poi_id | category | name | is_chain | chain_basis | low_confidence | confidence | source | hex_id | lon | lat |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | pharmacy | El Ezaby Pharmacy | True | brand | False | 0.981 | both | 883e62b12dfffff | 31.491917 | 30.057062 |
| 169 | cafe | كافا كافيه | False | NULL | False | NULL | osm | 883e628b35fffff | 31.017439 | 30.005251 |
| 910 | cafe | بن قاسم | False | NULL | True | 0.345 | overture | 883e628507fffff | 31.326892 | 30.079027 |

## meta.json

`export_date` (UTC), `git_commit` (the code version that made the files; can be null), `files` (rows and bytes), `source_versions`, `thresholds`, and `attribution`. The app must show the attribution, for example in the footer.

Example:

```json
{
  "export_date": "2026-12-30T09:56:13+00:00",
  "git_commit": "eb0b9adb153b139974d7306aca9bbdee36f030f7",
  "files": {
    "hex_geometry.parquet": {
      "rows": 10205,
      "bytes": 672372
    },
    "hex_metrics.parquet": {
      "rows": 30615,
      "bytes": 390033
    },
    "poi.parquet": {
      "rows": 9574,
      "bytes": 471759
    }
  },
  "source_versions": {
    "geofabrik_file_modified": "2026-12-30T09:12:36+00:00",
    "worldpop_file": "egy_pop_2024_UC_100m_R2024A_v1.tif",
    "overture_release": "2026-12-16.0"
  },
  "thresholds": {
    "match_distance_m": 50,
    "name_similarity": 80,
    "close_unnamed_m": 15,
    "repeat_chain_count": 3,
    "MIN_OVERTURE_CONFIDENCE": 0.5
  },
  "attribution": [
    "(c) OpenStreetMap contributors (ODbL)",
    "Overture Maps Foundation",
    "WorldPop",
    "geoBoundaries"
  ]
}
```

## Known limits

- **Supply against population only.** There is no income, rent, footfall or opening-hours data.
- **Listings, not a register.** A count is what open data knows about. 0 does not prove there is no competitor. See the [coverage report](coverage_report.md).
- **Three types only.** Overture's `cafe` and `coffee_shop` become cafe, `pharmacy` and `drugstore` become pharmacy, and `gym` stays gym. Similar types, such as internet cafes and general sports centres, are left out.
- **Some duplicates remain,** when one place is listed twice in Overture or under very different names.
- **Boundaries are not perfect.** For example, Zamalek is labelled Giza Governorate in the source files, although it belongs to Cairo.
- **Edge places:** a few places (18 in v1) sit in border hexagons outside the grid and are not exported.
