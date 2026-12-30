# Refresh the data

Run these steps in PowerShell from the repo root, with Docker Desktop open. If `make` is not installed, use `mingw32-make` or the `docker compose exec` lines in the [Makefile](../Makefile).

## 1. Download newer sources

Do not resume into an old file (`curl -C -`): a mix of two versions is corrupt.

```powershell
# OpenStreetMap. -R keeps the server's file date, which goes into meta.json.
curl.exe -L -R -f -o data/raw/egypt-latest.osm.pbf https://download.geofabrik.de/africa/egypt-latest.osm.pbf

# Overture (pip install overturemaps). Keep the .parquet.state file it writes: it holds the release.
overturemaps download "--bbox=30.6,29.5,31.9,30.4" -f geoparquet --type=place -o data/raw/overture_places_cairo_giza.parquet
```

WorldPop and geoBoundaries rarely change. For a new WorldPop year, download the file to `data/raw/` and change `POPULATION_TIF` in `etl/common.py`. The box must match `BBOX` in the same file. First-time download links are in the [README](../README.md).

## 2. Rebuild

```powershell
docker compose up -d --build
make all
```

`make all` runs the eight scripts in order, ending with the export to `app/data/`.

## 3. Check

```powershell
docker compose exec etl python etl/checks_phase3.py
docker compose exec etl python etl/checks_phase4.py
docker compose exec etl python etl/validate_export.py
```

Do not commit if any line says FAIL. If the Overture release is unknown, set it in `etl/source_versions.json` and run `make export` again.

After a new Overture release, also run `docker compose exec etl python etl/coverage_test.py`. It lists the category names, so you can see whether `OVERTURE_CATEGORY_MAP` in `etl/common.py` needs a change.

## 4. Publish

```powershell
git add app/data
git commit -m "Refresh app data"
git push
```

If row counts changed, update the numbers in the [data contract](data_contract.md).
