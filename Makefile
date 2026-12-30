# Reads the database name and user for db-shell. The leading "-" lets make run
# before .env exists.
-include .env

RUN = docker compose exec etl python etl

# The pipeline order matters, so never run targets in parallel (make -j).
.NOTPARALLEL:

.PHONY: db-up db-down db-reset db-shell build all \
	ingest-osm ingest-overture ingest-population normalize dedupe \
	build-hex aggregate export

# --- Database and image ---

db-up:
	docker compose up -d db

# Stops all containers; the data volume is kept.
db-down:
	docker compose down

# Deletes ALL database data, then recreates the schema from db/init.sql.
db-reset:
	docker compose down -v
	docker compose up -d

db-shell:
	docker compose exec db psql -U $(POSTGRES_USER) -d $(POSTGRES_DB)

build:
	docker compose build etl

# --- Pipeline (placeholders until later phases) ---

all: ingest-osm ingest-overture ingest-population normalize dedupe build-hex aggregate export

ingest-osm:
	$(RUN)/ingest_osm.py

ingest-overture:
	$(RUN)/ingest_overture.py

ingest-population:
	$(RUN)/ingest_population.py

normalize:
	$(RUN)/normalize.py

dedupe:
	$(RUN)/dedupe.py

build-hex:
	$(RUN)/build_hex.py

aggregate:
	$(RUN)/aggregate.py

# The container has no git, so pass in the commit hash for meta.json.
export:
	docker compose exec -e GIT_COMMIT=$(shell git rev-parse HEAD) etl python etl/export.py
