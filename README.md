**Live site:** https://chavanindrajeet.github.io/After_The_Flood/

# After the Flood: Did Chennai Keep Building Where the Water Stood?

MUSA 5500 final project. Counts buildings added in Chennai from 2016 to 2023 on land that
flooded in December 2015 (and in later floods), using Sentinel-1 radar and Google Open
Buildings 2.5D Temporal.

## Setup (once)

    conda env create -f environment.yml
    conda activate chennai-flood
    python -m ipykernel install --user --name chennai-flood

Open the notebooks in Jupyter and pick the `chennai-flood` kernel.

## Run order

| Notebook | What it does | First run time |
|---|---|---|
| 01_flood_mapping.ipynb | Elevation, water history, and the Dec 2015 flood map from radar | ~10-20 min |
| 02_urbanization.ipynb | Building count check (fast vs exact), then building count, built-up area and height per year | ~5-10 min per year (exact) |
| 03_overlay_results.ipynb | New buildings on flood land, yearly shares, zone ranking | ~2 min |

Notebook 02 starts with `QUICK = True` (2016 and 2023 only). Set `QUICK = False` later for every year.

Then go back to the last cell of notebook 01, set `RUN_MORE = True`, and run it to add the
2021 and 2024 floods and the flood frequency map. Re-run notebook 03 afterwards.

Downloads are cached in `data/processed/`, so later runs are fast.

## Outputs

- `outputs/slides/` - numbered, slide-ready PNGs (s01...s13) and `headline_numbers.md`

- `outputs/figures/` - PNG maps and charts
- `outputs/tables/` - CSV tables
- `outputs/zones_summary.geojson` - results per zone, for the interactive web maps

## Data

- Sentinel-1 RTC, Copernicus DEM 30 m, JRC Global Surface Water: Microsoft Planetary Computer STAC API
- Google Open Buildings 2.5D Temporal: public Google Cloud bucket `open-buildings-temporal-data`

## Key settings (in chennai_flood.py)

- `BBOX_LONLAT` study area; `RES` grid size (10 m)
- `EVENTS` flood dates and dry-season reference periods
- `map_flood()` cutoffs: darkening of 3 dB, slope < 5 deg, elevation < 40 m, minimum patch 0.1 ha

## Version 2 (with official and crowd-sourced 2015 flood data)

Put the four OpenCity KML files in `data/Chennai Flooding 2015/`, then run:

1. `01_flood_mapping_v2.ipynb` - radar flood map + NRSC extent + crowd-reported streets; GCC reports as an independent check
2. `02_urbanization.ipynb` - unchanged
3. `03_overlay_results_v2.ipynb` - built-up exposure, fair comparison (new construction vs buildable land near existing buildings), robustness check, zones

v2 slides: `outputs/slides_v2/`; v2 tables: `outputs/tables_v2/`. The v1 notebooks and outputs are left unchanged.

## Final version (submission, 8 Dec 2026): Flood-Growth Monitor

Run in this order. Figures and tables go to `outputs/final/`; web files to `website/data/`.

| Notebook | What it does | First run |
|---|---|---|
| `Final_Notebook_01_flood_mapping.ipynb` | 2015 flood: radar + NRSC + crowd streets, GCC check | ~2 min (radar saved) |
| `Final_Notebook_02_urbanization.ipynb` | Building data for all years 2016-2023 (`QUICK = False`) | ~5-10 min per new year |
| `Final_Notebook_03_overlay_results.ipynb` | Exposure over time, fair comparison, slowdown by period, ward watchlist | ~1 min |
| `Final_Notebook_04_web_export.ipynb` | Small GeoJSON/CSV/JSON files for the web product | ~1 min |

Optional: put the GCC ward boundaries (e.g. OpenCity "Chennai GCC Ward Map 2022") in `data/raw/wards/`; notebooks 03 and 04 use them automatically, else 1 km cells.
