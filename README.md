# Cairo-Business-Location
Open-data pipeline and Streamlit app that compares café, pharmacy and gym competitors with population density across Cairo and Giza, using H3 hexagons, to help choose a business location.

## Run locally

You need Docker Desktop. Commands are for PowerShell; use `mingw32-make` if `make` is not installed.

```powershell
Copy-Item .env.example .env      # then change the password
docker compose up -d --build     # PostGIS and the etl container
make all                         # build everything and export to app/data/
docker compose exec etl python etl/validate_export.py
```

`make all` needs these files in `data/raw/`, which is not in Git:

| File | Source |
|---|---|
| `egypt-latest.osm.pbf` | [Geofabrik](https://download.geofabrik.de/africa/egypt.html) |
| `overture_places_cairo_giza.parquet` | Overture Maps; command in [docs/refresh.md](docs/refresh.md) |
| `egy_pop_2024_UC_100m_R2024A_v1.tif` | [WorldPop](https://data.worldpop.org/GIS/Population/Global_2015_2030/R2024A/2024/EGY/v1/100m/unconstrained/egy_pop_2024_UC_100m_R2024A_v1.tif) |
| `boundaries/geoBoundaries_EGY_ADM1.geojson` and `..._ADM2.geojson` | [geoBoundaries](https://www.geoboundaries.org) (Egypt, gbOpen) |

## Data

The app reads only the files in `app/data/`; it has no database.

- [Data contract](docs/data_contract.md): files, columns and known limits
- [Refresh the data](docs/refresh.md): how to update the files
- [Coverage report](docs/coverage_report.md): how OpenStreetMap and Overture compare
- [Data notice](DATA_NOTICE.md): attribution and licences
