# After the Flood: Is Chennai Still Building Where the Water Stood?

**Live website:** https://chavanindrajeet.github.io/After_The_Flood/
**Flood-Growth Monitor (web product):** https://chavanindrajeet.github.io/After_The_Flood/website/monitor.html

MUSA 5500 · Geospatial Data Science in Python · University of Pennsylvania · Final project, December 2026 · Indrajeet (Jeet) Chavan

## The project

In December 2015, extreme rainfall flooded large parts of Chennai, India. This project asks whether the city kept building on the land that flooded, and whether that is slowing down.

It combines a flood map of December 2015 (Sentinel-1 radar plus the official NRSC flood extent and crowd-reported flooded streets) with yearly building maps from Google Open Buildings 2.5D Temporal (2016–2023), and turns the result into the **Flood-Growth Monitor**: a web map with a year slider, a watchlist of all 200 Greater Chennai Corporation (GCC) wards ranked by growth in built-up area on 2015 flood land, ward-by-ward trend charts, and a downloadable watchlist for planning review.

## Key findings (2017–2023)

- **186 km²** of the study area lies inside the official 2015 flood extent (NRSC); 293 km² when radar and crowd-reported streets are added.
- Built-up area on 2015 flood land grew from **35.1 to 38.1 km² (+9%)**, compared with +11% for the whole study area.
- **4.5 km²** of new construction went onto 2015 flood land: **1.10×** what its share of buildable land near existing buildings would predict (1.06 excluding dense neighbourhoods).
- **No slowdown:** the ratio was 1.12 (2017–19), 1.10 (2019–21) and 1.18 (2021–23). The flood did not steer growth away from flood land.
- Top of the ward watchlist: **Ward 22 · Madhavaram** (+8 ha of built-up area on flood land).

**Two baselines.** The hazard baseline is the December 2015 flood. The growth baseline is **2017**, the first year of consistent building data: built-up area jumps about 15% citywide from 2016 to 2017 and the jump is smaller on flood land than elsewhere, which points to a data effect rather than post-flood rebuilding. 2016 is kept on the Monitor's slider for context. Full reasoning: [Technical appendix](https://chavanindrajeet.github.io/After_The_Flood/website/appendix.html#two-baselines-why-the-trend-starts-in-2017).

## Website

| Page | Contents |
|---|---|
| [Home](https://chavanindrajeet.github.io/After_The_Flood/) | The question, key numbers, what a planning team can do with the Monitor |
| [Flood-Growth Monitor](https://chavanindrajeet.github.io/After_The_Flood/website/monitor.html) | Interactive map (MapLibre): year slider, layer toggles, ward watchlist, ward trends, CSV download |
| [Process](https://chavanindrajeet.github.io/After_The_Flood/website/process.html) | The five analysis steps, with maps and charts |
| [Technical appendix](https://chavanindrajeet.github.io/After_The_Flood/website/appendix.html) | Data, pipeline, validation, the two baselines, limitations, course requirements, and the four notebooks |

## Repository structure

```
after_the_flood/
├── README.md                              this file
├── environment.yml                        Python environment (conda)
├── chennai_flood.py                       all reusable functions used by the notebooks
├── Final_Notebook_01_flood_mapping.ipynb  2015 flood: radar, NRSC extent, crowd streets, GCC validation
├── Final_Notebook_02_urbanization.ipynb   building data 2016-2023, method check, consistency check
├── Final_Notebook_03_overlay_results.ipynb exposure, fair comparison, periods, ward watchlist
├── Final_Notebook_04_web_export.ipynb     summaries for the web product
├── data/
│   ├── Chennai Flooding 2015/             OpenCity KMLs: NRSC flood extent, crowd-reported streets, GCC reports
│   ├── Wards/Wards.geojson                GCC ward boundaries (200 wards)
│   └── processed/                         10 m rasters made by the notebooks (radar, flood layers, buildings per year, terrain, water history)
├── outputs/final/
│   ├── figures/                           maps and charts (PNG) and headline_numbers.md
│   └── tables/                            results tables (CSV), incl. watchlist.csv and slowdown_by_period.csv
├── _quarto.yml, index.qmd, website/       Quarto website source (pages, Monitor JavaScript, styles, local MapLibre copy)
│   └── website/data/                      web data: 250 m cells, wards, flood layers, city.json, watchlist.csv
└── docs/                                  the built website, served by GitHub Pages
```

## Data

| Data | Use | Source / access | In this repo |
|---|---|---|---|
| Sentinel-1 RTC radar (ESA) | Flood map, 6 Dec 2015 vs pre-flood median Mar–Sep 2015 | Microsoft Planetary Computer, STAC API | Processed: `data/processed/s1_*.tif` |
| NRSC 2015 flood extent | Main flood layer | OpenCity, *Chennai Floods 2015 Data* | `data/Chennai Flooding 2015/` |
| Crowd-reported flooded streets (OpenStreetMap India) | Supporting flood layer (±25 m) | OpenCity | `data/Chennai Flooding 2015/` |
| GCC water-stagnation points and flood hotspots | Independent validation | OpenCity | `data/Chennai Flooding 2015/` |
| Google Open Buildings 2.5D Temporal, 2016–2023 | Built-up area per year at 0.5 m | Public bucket `open-buildings-temporal-data` | Processed: `data/processed/buildings_*_exact.tif` |
| Copernicus DEM 30 m | Elevation, slope | Planetary Computer | Processed: `data/processed/elev.tif`, `slope.tif` |
| JRC Global Surface Water | Permanent water, former water bodies | Planetary Computer | Processed: `data/processed/jrc_occurrence.tif` |
| GCC ward boundaries | Watchlist units | OpenCity | `data/Wards/Wards.geojson` |

The processed rasters are included so every notebook can be rerun without downloading again. The raw radar and building tiles are not stored; Notebooks 01 and 02 download them if the processed files are deleted.

## Reproduce the analysis

1. **Environment** (once):
   ```
   conda env create -f environment.yml
   conda activate chennai-flood
   python -m ipykernel install --user --name chennai-flood
   ```
2. **Notebooks**, in order, with the `chennai-flood` kernel (run from this folder):

   | Notebook | Run time with the included processed data | Without it (fresh download) |
   |---|---|---|
   | `Final_Notebook_01_flood_mapping.ipynb` | ~2 min | 30 min |
   | `Final_Notebook_02_urbanization.ipynb` | ~1 min | 15 min per year |
   | `Final_Notebook_03_overlay_results.ipynb` | ~1-2 min | 2 min |
   | `Final_Notebook_04_web_export.ipynb` | ~1-2 min | 2 min |

3. **Website** (needs [Quarto](https://quarto.org) 1.8 or newer):
   ```
   quarto preview            # local preview
   quarto render             # builds the site into docs/
   touch docs/.nojekyll
   ```
   Commit and push; GitHub Pages serves `docs/` from the `main` branch.

Key settings are at the top of `chennai_flood.py`: study area (`BBOX_LONLAT`), grid size (`RES`, 10 m), radar water cutoff (`WATER_DB`, −15 dB), flood events (`EVENTS`), growth baseline (`TREND_START`, 2017) and periods (`PERIODS`).

## Methods in brief

1. **Flood map:** Sentinel-1 VV backscatter, Lee speckle filter, seasonal offset removed; water below −15 dB and at least 3 dB darker than before the flood; permanent water, slopes and high ground removed.
2. **Reference layers:** NRSC extent and buffered crowd streets rasterized to the 10 m grid; radar alone captured 0.6% of 1,080 GCC flood reports, all layers combined 89.6%.
3. **Buildings:** every 0.5 m pixel summed exactly into 10 m cells (built-up share, count, height).
4. **Overlay:** built-up area on flood land per year; new construction = under 5% built at the start, 30% or more at the end; fair comparison against empty land within 100 m of existing buildings; robustness check without dense neighbourhoods.
5. **Wards and web export:** ward totals and 250 m cells as GeoJSON for the Monitor.

## Limitations

- One flood event (December 2015); the NRSC extent is about 100 m detail.
- Building data are model estimates and noisy year to year; built-up *area* is used rather than building counts.
- Assumptions: crowd streets buffered ±25 m; new-construction thresholds 5% / 30%; buildable land within 100 m of buildings.
- Wards cover the Greater Chennai Corporation only; suburbs appear on the map but not in the watchlist.
- A screening tool for planning review, not a property-level flood-risk assessment.

## Tools

Python (NumPy, pandas, SciPy, scikit-image, rasterio, GeoPandas, Shapely, pyproj, pystac-client, planetary-computer, matplotlib, contextily), Quarto, MapLibre GL JS, OpenFreeMap basemap, GitHub Pages. The website is developed with AI assistance (Claude) using vibe coding as encouraged for this project.

## Credits

Data: ESA Copernicus (Sentinel-1, DEM) via Microsoft Planetary Computer; Google Open Buildings; NRSC/ISRO; OpenStreetMap India community; Greater Chennai Corporation; OpenCity; EC JRC Global Surface Water. Course: MUSA 5500, University of Pennsylvania.
