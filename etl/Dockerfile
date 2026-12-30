FROM python:3.11-slim

# GDAL, GEOS and PROJ for geopandas and rasterio; build tools for packages
# without a ready-made wheel, such as pyrosm.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential gdal-bin libgdal-dev libgeos-dev libproj-dev proj-bin \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# The scripts are mounted by Compose, so only the requirements are copied.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
