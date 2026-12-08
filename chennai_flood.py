"""
chennai_flood.py
Reusable functions for "After the Flood: Did Chennai Keep Building Where the Water Stood?"

Pipeline
  1. Flood mapping from Sentinel-1 radar (Planetary Computer, RTC product)
  2. Urbanization 2016-2023 from Google Open Buildings 2.5D Temporal
  3. Overlay: new construction on flood-prone land, summarized by zone (wards or grid)

Everything is put on ONE analysis grid (UTM 44N, 10 m) so layers line up pixel for pixel.
"""
from __future__ import annotations

import os
import re
import json
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
from rasterio.transform import from_origin, array_bounds
from rasterio.warp import reproject, Resampling, transform_bounds
from rasterio.vrt import WarpedVRT
from rasterio.features import rasterize
from scipy import ndimage

# Remote raster reading settings (faster opening of cloud GeoTIFFs)
os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
os.environ.setdefault("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", ".tif,.TIF,.tiff")
os.environ.setdefault("GDAL_HTTP_MAX_RETRY", "5")
os.environ.setdefault("GDAL_HTTP_RETRY_DELAY", "2")

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
# Study area: Greater Chennai Corporation + southern suburbs (Tambaram, Pallikaranai, OMR)
BBOX_LONLAT = (80.05, 12.82, 80.33, 13.24)  # (west, south, east, north)
CRS = "EPSG:32644"                          # UTM zone 44N, metres
RES = 10                                    # analysis grid resolution, metres

STAC_URL = "https://planetarycomputer.microsoft.com/api/stac/v1"
OB_BUCKET = "https://storage.googleapis.com/open-buildings-temporal-data"
YEARS = list(range(2016, 2024))

# Flood events: post-flood radar date + a DRY reference period (same year, before monsoon).
# Dry reference is a median of several scenes, so it is not affected by rain on one day.
EVENTS = {
    "2015": {"post": "2015-12-06", "dry": "2015-03-01/2015-09-30", "building_year": 2016},  # pre-flood reference
    "2021": {"post": "2021-11-16", "dry": "2021-02-01/2021-05-31", "building_year": 2021},
    "2024_oct": {"post": "2024-10-19", "dry": "2024-02-01/2024-05-31", "building_year": 2023},
    "2024_dec": {"post": "2024-12-06", "dry": "2024-02-01/2024-05-31", "building_year": 2023},
}

# Approximate centres of localities reported flooded in Dec 2015 (for a sanity check only)
VALIDATION_POINTS_2015 = {
    "Velachery": (80.2180, 12.9815),
    "Pallikaranai": (80.2130, 12.9350),
    "Mudichur": (80.0700, 12.9100),
    "Saidapet (Adyar bank)": (80.2231, 13.0213),
    "Jafferkhanpet": (80.2060, 13.0270),
    "Tambaram West": (80.1000, 12.9249),
}


# ---------------------------------------------------------------------------
# Analysis grid
# ---------------------------------------------------------------------------
@dataclass
class Grid:
    crs: str
    transform: rasterio.Affine
    width: int
    height: int

    @property
    def shape(self):
        return (self.height, self.width)

    @property
    def bounds(self):
        return array_bounds(self.height, self.width, self.transform)  # (w, s, e, n)

    def profile(self, dtype="float32", nodata=np.nan, count=1):
        return dict(driver="GTiff", crs=self.crs, transform=self.transform,
                    width=self.width, height=self.height, count=count, dtype=dtype,
                    nodata=nodata, compress="deflate", tiled=True, blockxsize=512, blockysize=512)


def make_grid(bbox_lonlat=BBOX_LONLAT, crs=CRS, res=RES) -> Grid:
    """Snap the study-area box to a clean UTM grid."""
    w, s, e, n = transform_bounds("EPSG:4326", crs, *bbox_lonlat, densify_pts=21)
    w, s = np.floor(w / res) * res, np.floor(s / res) * res
    e, n = np.ceil(e / res) * res, np.ceil(n / res) * res
    return Grid(crs, from_origin(w, n, res, res), int((e - w) / res), int((n - s) / res))


def warp_to_grid(src, grid: Grid, band=1, resampling=Resampling.bilinear, src_nodata=None):
    """Read only the part of a (local or remote) raster that covers the grid, warped onto it."""
    with WarpedVRT(src, crs=grid.crs, transform=grid.transform, width=grid.width,
                   height=grid.height, resampling=resampling,
                   src_nodata=src_nodata if src_nodata is not None else src.nodata,
                   nodata=np.nan, dtype="float32") as vrt:
        return vrt.read(band)


def save_tif(path, arr, grid: Grid, dtype="float32", nodata=np.nan):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(path, "w", **grid.profile(dtype=dtype, nodata=nodata)) as dst:
        dst.write(arr.astype(dtype), 1)
    return path


def load_tif(path):
    with rasterio.open(path) as src:
        return src.read(1)


# ---------------------------------------------------------------------------
# Planetary Computer (STAC API)
# ---------------------------------------------------------------------------
def stac_client():
    import pystac_client
    import planetary_computer
    return pystac_client.Client.open(STAC_URL, modifier=planetary_computer.sign_inplace)


def search_items(collection, datetime=None, bbox=BBOX_LONLAT, query=None):
    items = list(stac_client().search(collections=[collection], bbox=bbox,
                                      datetime=datetime, query=query).items())
    return sorted(items, key=lambda it: it.datetime or 0)


def mosaic_items(items, asset, grid: Grid, resampling=Resampling.bilinear):
    """Warp several items onto the grid; later items only fill gaps."""
    out = np.full(grid.shape, np.nan, dtype="float32")
    for it in items:
        with rasterio.open(it.assets[asset].href) as src:
            arr = warp_to_grid(src, grid, resampling=resampling)
        fill = np.isnan(out) & ~np.isnan(arr)
        out[fill] = arr[fill]
    return out


# ---------------------------------------------------------------------------
# Part 1: flood mapping from Sentinel-1 radar
# ---------------------------------------------------------------------------
def s1_scenes(date_range, orbit=None, bbox=BBOX_LONLAT):
    """Sentinel-1 RTC scenes. RTC = terrain-corrected backscatter on a UTM grid."""
    items = search_items("sentinel-1-rtc", datetime=date_range, bbox=bbox)
    if orbit is not None:
        items = [i for i in items if i.properties.get("sat:relative_orbit") == orbit]
    return items


def load_s1(items, grid: Grid, pol="vv"):
    """Backscatter in dB. Values <= 0 are no-data. Several scenes -> per-pixel median."""
    if not items:
        raise ValueError("No Sentinel-1 scenes found for these dates.")
    # group by date (one pass can be split into 2 adjacent frames)
    by_date = {}
    for it in items:
        by_date.setdefault(it.datetime.date(), []).append(it)
    layers = []
    for d, its in sorted(by_date.items()):
        lin = mosaic_items(its, pol, grid)
        lin[lin <= 0] = np.nan
        layers.append(10 * np.log10(lin))
    stack = np.stack(layers)
    return np.nanmedian(stack, axis=0) if len(layers) > 1 else stack[0]


def lee_filter(img, size=5):
    """Classic Lee speckle filter (works with NaN gaps)."""
    valid = ~np.isnan(img)
    x = np.where(valid, img, 0.0)
    w = ndimage.uniform_filter(valid.astype("float32"), size)
    w = np.where(w == 0, np.nan, w)
    mean = ndimage.uniform_filter(x, size) / w
    sqmean = ndimage.uniform_filter(x * x, size) / w
    var = np.maximum(sqmean - mean ** 2, 0)
    noise = np.nanmean(var)
    k = var / (var + noise)
    out = mean + k * (x - mean)
    return np.where(valid, out, np.nan).astype("float32")


def otsu_threshold(db, lo=-26.0, hi=-12.0, sample=2_000_000, seed=0):
    """Otsu threshold between water (dark) and land (bright).
    Computed only on pixels in a plausible range and clipped to [lo, hi] so one odd scene
    cannot produce a nonsense cutoff."""
    from skimage.filters import threshold_otsu
    v = db[np.isfinite(db)]
    v = v[(v > -35) & (v < 5)]
    if v.size > sample:
        v = np.random.default_rng(seed).choice(v, sample, replace=False)
    return float(np.clip(threshold_otsu(v), lo, hi))


def load_dem(grid: Grid):
    """Copernicus 30 m DEM -> elevation (m) and slope (degrees) on the grid."""
    items = search_items("cop-dem-glo-30")
    elev = mosaic_items(items, "data", grid, resampling=Resampling.bilinear)
    gy, gx = np.gradient(np.where(np.isnan(elev), np.nanmean(elev), elev), RES)
    slope = np.degrees(np.arctan(np.hypot(gx, gy)))
    return elev, slope.astype("float32")


def load_jrc_occurrence(grid: Grid):
    """JRC Global Surface Water: % of time each pixel was water, 1984-2020."""
    items = search_items("jrc-gsw")
    occ = mosaic_items(items, "occurrence", grid, resampling=Resampling.nearest)
    occ[occ > 100] = np.nan   # 255 = no data
    return np.nan_to_num(occ, nan=0.0)


WATER_DB = -15.0   # VV backscatter below this = open water (common Sentinel-1 cutoff).
# Otsu was tried first, but on 6 Dec 2015 the histogram has no separate water peak (the sea was
# rough, so even the sea read about -12 dB) and Otsu returned a cutoff that was too high.


def map_flood(post_db, dry_db, permanent_water, slope, elev,
              threshold=WATER_DB, change_db=-3.0, max_slope=5.0, max_elev=40.0,
              min_pixels=10, exclude=None, return_offset=False):
    """Flood = dark after the flood AND much darker than the dry reference,
    minus permanent water, slopes and high ground.
    The whole post-flood image is often brighter than the dry one (wet soil, season), so the
    citywide median change on land is removed before testing the -3 dB drop.
    threshold=None uses Otsu (only sensible when the histogram has two peaks)."""
    post_f = lee_filter(post_db)
    thr = otsu_threshold(post_f) if threshold is None else threshold
    land = ~permanent_water & np.isfinite(post_f) & np.isfinite(dry_db)
    offset = float(np.nanmedian((post_f - dry_db)[land]))
    water_now = post_f < thr
    darker = (post_f - dry_db - offset) < change_db
    flood = water_now & darker & ~permanent_water & (slope < max_slope) & (elev < max_elev)
    if exclude is not None:          # e.g. pixels that changed from empty to built between dates
        flood &= ~exclude
    flood &= land
    lab, n = ndimage.label(flood)   # remove specks smaller than min_pixels (10 px = 0.1 ha)
    if n:
        sizes = ndimage.sum(flood, lab, index=np.arange(1, n + 1))
        keep = np.zeros(n + 1, bool)
        keep[1:] = sizes >= min_pixels
        flood = keep[lab]
    return (flood, thr, offset) if return_offset else (flood, thr)


def threshold_sensitivity(post_db, dry_db, aux, thresholds=(-14, -15, -16, -17)):
    """Flooded area for several water cutoffs, to show how much the result depends on it."""
    rows = []
    for t in thresholds:
        f, _ = map_flood(post_db, dry_db, aux["permanent_water"], aux["slope"], aux["elev"], threshold=t)
        rows.append({"water_cutoff_db": t, "flooded_km2": round(f.sum() * RES * RES / 1e6, 1)})
    return pd.DataFrame(rows)


def run_flood_event(name, grid: Grid, out_dir="data/processed", aux=None, exclude=None):
    """Full repeatable flood map for one event in EVENTS. Saves flood_<name>.tif."""
    ev = EVENTS[name]
    p_post, p_dry = Path(out_dir) / f"s1_post_{name}_db.tif", Path(out_dir) / f"s1_dry_{name}_db.tif"
    if p_post.exists() and p_dry.exists():          # radar already downloaded: reuse it
        post_db, dry_db = load_tif(p_post), load_tif(p_dry)
        print(f"[{name}] using saved radar images")
    else:
        post_items = s1_scenes(f"{ev['post']}T00:00:00Z/{ev['post']}T23:59:59Z")
        orbit = post_items[0].properties.get("sat:relative_orbit")
        dry_items = s1_scenes(ev["dry"], orbit=orbit)
        print(f"[{name}] post scenes: {len(post_items)} | dry scenes (orbit {orbit}): {len(dry_items)}")
        post_db = load_s1(post_items, grid)
        dry_db = load_s1(dry_items, grid)
        save_tif(p_post, post_db, grid)
        save_tif(p_dry, dry_db, grid)
    if aux is None:
        aux = load_aux(grid, out_dir)
    flood, thr, off = map_flood(post_db, dry_db, aux["permanent_water"], aux["slope"], aux["elev"],
                                exclude=exclude, return_offset=True)
    save_tif(Path(out_dir) / f"flood_{name}.tif", flood, grid, dtype="uint8", nodata=255)
    km2 = flood.sum() * RES * RES / 1e6
    print(f"[{name}] water cutoff {thr:.1f} dB | seasonal offset removed {off:+.1f} dB | flooded area {km2:.1f} km2")
    return {"flood": flood, "post_db": post_db, "dry_db": dry_db, "threshold": thr, "offset": off}


def load_aux(grid: Grid, out_dir="data/processed"):
    """Elevation, slope and water history. Cached to disk after the first run."""
    out_dir = Path(out_dir)
    p = {k: out_dir / f"{k}.tif" for k in ["elev", "slope", "jrc_occurrence"]}
    if all(f.exists() for f in p.values()):
        elev, slope, occ = (load_tif(p[k]) for k in ["elev", "slope", "jrc_occurrence"])
    else:
        elev, slope = load_dem(grid)
        occ = load_jrc_occurrence(grid)
        save_tif(p["elev"], elev, grid)
        save_tif(p["slope"], slope, grid)
        save_tif(p["jrc_occurrence"], occ, grid)
    return {"elev": elev, "slope": slope, "occurrence": occ,
            "permanent_water": occ >= 75,              # water >= 75% of the time = lake/river
            "former_water": (occ >= 10) & (occ < 75),  # often water in the past
            "low_lying": elev < np.nanpercentile(elev, 25)}


def flood_frequency(names, out_dir="data/processed"):
    """Number of mapped events in which each pixel flooded."""
    return sum(load_tif(Path(out_dir) / f"flood_{n}.tif").astype("uint8") == 1 for n in names)


def check_points(flood, grid: Grid, points=VALIDATION_POINTS_2015, radius_m=500, change=None):
    """Share of pixels flagged as flooded within radius of each reported locality.
    change (optional) = post - dry - offset in dB; its median is reported too. In dense
    neighbourhoods floodwater often makes radar BRIGHTER (signal bounces water -> wall -> sensor)."""
    from pyproj import Transformer
    tr = Transformer.from_crs("EPSG:4326", grid.crs, always_xy=True)
    rows = []
    for name, (lon, lat) in points.items():
        x, y = tr.transform(lon, lat)
        col, row = ~grid.transform * (x, y)
        r = int(radius_m / RES)
        r0, r1 = max(int(row) - r, 0), min(int(row) + r, grid.height)
        c0, c1 = max(int(col) - r, 0), min(int(col) + r, grid.width)
        win = flood[r0:r1, c0:c1]
        row = {"locality": name, "flooded_share_within_500m": round(float(win.mean()), 3)}
        if change is not None:
            row["median_radar_change_db"] = round(float(np.nanmedian(change[r0:r1, c0:c1])), 1)
        rows.append(row)
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Part 2: urbanization from Google Open Buildings 2.5D Temporal
#   Bands: 1 = building_fractional_count, 2 = building_height, 3 = building_presence
#   Native 0.5 m pixels in 12.5 km tiles. Two ways to summarise them onto the 10 m grid:
#   'exact' (adds up every 0.5 m pixel) and 'fast' (Google's 4 m overview). check_building_methods compares them.
# ---------------------------------------------------------------------------
def _http_text(url):
    with urllib.request.urlopen(url, timeout=60) as r:
        return r.read().decode()


def building_tiles(year, grid: Grid, epsg_code=32644):
    """Find the GeoTIFF tiles for one year that overlap the grid, using Google's manifests."""
    listing = _http_text(f"{OB_BUCKET}/?prefix=v1/manifests/&max-keys=5000")
    keys = re.findall(r"<Key>([^<]+)</Key>", listing)
    keys = [k for k in keys if f"_EPSG_{epsg_code}_{year}_06_30.json" in k]
    gw, gs, ge, gn = grid.bounds
    urls = []
    for k in keys:
        man = json.loads(_http_text(f"{OB_BUCKET}/{k}"))
        prefix = man["uriPrefix"].replace("gs://open-buildings-temporal-data", OB_BUCKET)
        for ts in man["tilesets"]:
            for s in ts["sources"]:
                a, d = s["affineTransform"], s["dimensions"]
                x0, y1 = a["translateX"], a["translateY"]
                x1, y0 = x0 + d["width"] * a["scaleX"], y1 + d["height"] * a["scaleY"]
                if x1 > gw and x0 < ge and y1 > gs and y0 < gn:
                    urls.append(prefix + s["uris"][0])
    return sorted(set(urls))


def _overview_level(src, target_res=4.0):
    facs = src.overviews(1)
    if not facs:
        return None
    return max([i for i, f in enumerate(facs) if f * src.res[0] <= target_res], default=None)


def _buildings_overview(urls, grid: Grid, target_res=4.0):
    """FAST method: read Google's pre-made 4 m overview and scale counts up.
    Correct only if the overviews were made by averaging (checked by check_building_methods)."""
    count = np.full(grid.shape, np.nan, "float32")
    built = np.full(grid.shape, np.nan, "float32")
    height = np.full(grid.shape, np.nan, "float32")
    for u in urls:
        with rasterio.open(u) as src0:
            lvl = _overview_level(src0, target_res)
            native = src0.res[0]
        opener = rasterio.open(u, overview_level=lvl) if lvl is not None else rasterio.open(u)
        with opener as src:
            frac = warp_to_grid(src, grid, band=1, resampling=Resampling.average)
            hgt = warp_to_grid(src, grid, band=2, resampling=Resampling.average)
            pres = src.read(3)
            pres_bin = np.where(pres == src.nodata, np.nan, (pres > 0.5).astype("float32"))
            dst = np.full(grid.shape, np.nan, "float32")
            reproject(pres_bin, dst, src_transform=src.transform, src_crs=src.crs,
                      dst_transform=grid.transform, dst_crs=grid.crs,
                      src_nodata=np.nan, dst_nodata=np.nan, resampling=Resampling.average)
        cnt = frac * (RES / native) ** 2      # mean per native pixel x native pixels per cell
        m = np.isnan(count) & np.isfinite(cnt)
        count[m], height[m] = cnt[m], hgt[m]
        m2 = np.isnan(built) & np.isfinite(dst)
        built[m2] = dst[m2]
    return {"count": count, "built": built, "height": height}


def _buildings_exact(urls, grid: Grid, block_cells=200, presence_threshold=0.5):
    """EXACT method: read the full 0.5 m data in chunks and add up every native pixel inside
    each 10 m cell. No resampling, so the building count is the true sum of the fractional
    counts. Tiles that share a cell along their edges are added together correctly.
      count  = sum of building_fractional_count
      built  = share of the cell's 0.5 m pixels with presence > threshold
      height = mean height of those building pixels (m)"""
    from rasterio.windows import Window
    H, W = grid.shape
    gw, gs, ge, gn = grid.bounds
    cnt_sum = np.zeros(grid.shape, "float64")
    pres_n = np.zeros(grid.shape, "float64")
    h_sum = np.zeros(grid.shape, "float64")
    valid_n = np.zeros(grid.shape, "float64")
    for u in urls:
        with rasterio.open(u) as src:
            native = src.res[0]
            F = int(round(RES / native))
            assert abs(F * native - RES) < 1e-6, "grid size must be a multiple of the native pixel"
            x0, y1 = src.transform.c, src.transform.f
            dx, dy = int(round((x0 - gw) / native)), int(round((gn - y1) / native))
            th, tw = src.height, src.width
            nod = src.nodata
            # overlap of tile with grid, in global native pixel indices, aligned to cells
            R0, R1 = max(dy, 0) // F * F, min(dy + th, H * F)
            C0, C1 = max(dx, 0) // F * F, min(dx + tw, W * F)
            R1, C1 = -(-R1 // F) * F, -(-C1 // F) * F
            B = block_cells * F
            for gr0 in range(R0, R1, B):
                gr1 = min(gr0 + B, R1)
                tr0, tr1 = max(gr0 - dy, 0), min(gr1 - dy, th)
                if tr1 <= tr0:
                    continue
                for gc0 in range(C0, C1, B):
                    gc1 = min(gc0 + B, C1)
                    tc0, tc1 = max(gc0 - dx, 0), min(gc1 - dx, tw)
                    if tc1 <= tc0:
                        continue
                    win = Window(tc0, tr0, tc1 - tc0, tr1 - tr0)
                    a = src.read([1, 2, 3], window=win).astype("float32")
                    ok = np.all(np.isfinite(a), axis=0)
                    if nod is not None:
                        ok &= a[0] != nod
                    frac, hgt, pres = (np.where(ok, a[i], 0.0) for i in range(3))
                    isb = (pres > presence_threshold) & ok
                    bh, bw = gr1 - gr0, gc1 - gc0
                    ro, co = tr0 + dy - gr0, tc0 + dx - gc0
                    cr, cc = gr0 // F, gc0 // F
                    for acc, val in ((cnt_sum, frac), (pres_n, isb), (h_sum, hgt * isb), (valid_n, ok)):
                        buf = np.zeros((bh, bw), "float32")
                        buf[ro:ro + val.shape[0], co:co + val.shape[1]] = val
                        cells = buf.reshape(bh // F, F, bw // F, F).sum(axis=(1, 3))
                        acc[cr:cr + cells.shape[0], cc:cc + cells.shape[1]] += cells
    F = int(round(RES / 0.5))
    nodata = valid_n == 0
    count = np.where(nodata, np.nan, cnt_sum).astype("float32")
    built = np.where(nodata, np.nan, pres_n / (F * F)).astype("float32")
    with np.errstate(invalid="ignore", divide="ignore"):
        height = np.where(pres_n > 0, h_sum / pres_n, np.nan).astype("float32")
    return {"count": count, "built": built, "height": height}


def sub_grid(grid: Grid, lon, lat, size_m=3000):
    """A small square of the main grid (same pixel alignment) centred on lon/lat."""
    from pyproj import Transformer
    x, y = Transformer.from_crs("EPSG:4326", grid.crs, always_xy=True).transform(lon, lat)
    col, row = ~grid.transform * (x, y)
    n = int(size_m / RES)
    c0, r0 = int(col) - n // 2, int(row) - n // 2
    return Grid(grid.crs, grid.transform * rasterio.Affine.translation(c0, r0), n, n)


def check_building_methods(year, grid: Grid, places=None, size_m=3000):
    """Compare the FAST (overview) and EXACT (full-resolution) building counts on a few
    3 km squares. Returns a table; a ratio near 1.00 means the fast method can be trusted."""
    places = places or {"Velachery": (80.2180, 12.9815), "T. Nagar": (80.2340, 13.0418),
                        "Sholinganallur (OMR)": (80.2270, 12.9010), "Tambaram": (80.1100, 12.9250)}
    rows = []
    for name, (lon, lat) in places.items():
        sg = sub_grid(grid, lon, lat, size_m)
        urls = building_tiles(year, sg)
        fast, exact = _buildings_overview(urls, sg), _buildings_exact(urls, sg)
        fc, ec = np.nan_to_num(fast["count"]), np.nan_to_num(exact["count"])
        fb, eb = np.nan_to_num(fast["built"]), np.nan_to_num(exact["built"])
        # compare at 100 m blocks (cell-level noise from resampling is expected)
        k = 10
        blk = lambda a: a.reshape(a.shape[0] // k, k, a.shape[1] // k, k).sum(axis=(1, 3)).ravel()
        r = np.corrcoef(blk(fc), blk(ec))[0, 1] if ec.sum() > 0 else np.nan
        rows.append({"place": name, "year": year,
                     "exact_buildings": round(ec.sum()), "fast_buildings": round(fc.sum()),
                     "count_ratio_fast_vs_exact": round(fc.sum() / max(ec.sum(), 1e-9), 3),
                     "builtup_ratio_fast_vs_exact": round(fb.sum() / max(eb.sum(), 1e-9), 3),
                     "block_correlation": round(float(r), 3)})
    return pd.DataFrame(rows)


def load_buildings(year, grid: Grid, out_dir="data/processed", method="exact"):
    """Per 10 m cell: estimated building count, built-up share and height for one year.
    method = "exact" (full resolution, accurate, slower) or "fast" (4 m overview).
    Cached as buildings_<year>_<method>.tif."""
    path = Path(out_dir) / f"buildings_{year}_{method}.tif"
    if path.exists():
        with rasterio.open(path) as src:
            return {"count": src.read(1), "built": src.read(2), "height": src.read(3)}
    urls = building_tiles(year, grid)
    print(f"[buildings {year}] {len(urls)} tiles, method={method}")
    res = _buildings_exact(urls, grid) if method == "exact" else _buildings_overview(urls, grid)
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(path, "w", **grid.profile(count=3)) as dst_f:
        for i, k in enumerate(["count", "built", "height"], 1):
            dst_f.write(res[k], i)
        dst_f.set_band_description(1, "building_count")
        dst_f.set_band_description(2, "built_share")
        dst_f.set_band_description(3, "building_height_m")
    return res


# ---------------------------------------------------------------------------
# Zones (wards if available, otherwise a 1 km grid)
# ---------------------------------------------------------------------------
def load_zones(grid: Grid, ward_file=None, cell_m=1000, id_col=None):
    """Returns (GeoDataFrame of zones with 'zone_id', raster of zone ids)."""
    import geopandas as gpd
    from shapely.geometry import box
    if ward_file and Path(ward_file).exists():
        z = gpd.read_file(ward_file).to_crs(grid.crs)
        z["zone_name"] = z[id_col].astype(str) if id_col else z.index.astype(str)
    else:
        w, s, e, n = grid.bounds
        xs, ys = np.arange(w, e, cell_m), np.arange(s, n, cell_m)
        z = gpd.GeoDataFrame({"geometry": [box(x, y, x + cell_m, y + cell_m) for x in xs for y in ys]},
                             crs=grid.crs)
        z["zone_name"] = [f"cell_{i}" for i in range(len(z))]
    z = z.reset_index(drop=True)
    z["zone_id"] = np.arange(1, len(z) + 1)
    ras = rasterize(zip(z.geometry, z.zone_id), out_shape=grid.shape,
                    transform=grid.transform, fill=0, dtype="int32")
    return z, ras


def zonal_sum(values, zone_ras, n_zones):
    v = np.nan_to_num(values, nan=0.0).ravel()
    return np.bincount(zone_ras.ravel(), weights=v, minlength=n_zones + 1)[1:]


# ---------------------------------------------------------------------------
# Part 3: overlay
# ---------------------------------------------------------------------------
def yearly_growth_table(bld, hazards, base_year=2016):
    """City-wide table per year: buildings, new since base year, and how many sit on each hazard.
    bld: {year: dict from load_buildings}; hazards: {name: bool mask}."""
    base = np.nan_to_num(bld[base_year]["count"])
    rows = []
    for y in sorted(bld):
        c = np.nan_to_num(bld[y]["count"])
        new = np.clip(c - base, 0, None)
        r = {"year": y, "buildings": c.sum(), "new_since_2016": new.sum()}
        for hz, mask in hazards.items():
            r[f"buildings_on_{hz}"] = c[mask].sum()
            r[f"new_on_{hz}"] = new[mask].sum()
        rows.append(r)
    return pd.DataFrame(rows).round(0)


def annual_share_table(bld, hazard, land_mask=None):
    """For each year, share of that year's added buildings on hazard land, compared with
    the share of all land that is hazard land. Ratio > 1 = growth favours flood-prone land."""
    land = np.ones_like(hazard, bool) if land_mask is None else land_mask
    expected = hazard[land].mean()
    yrs = sorted(bld)
    rows = []
    for a, b in zip(yrs[:-1], yrs[1:]):
        add = np.clip(np.nan_to_num(bld[b]["count"]) - np.nan_to_num(bld[a]["count"]), 0, None)
        add = np.where(land, add, 0)
        share = add[hazard].sum() / max(add.sum(), 1e-9)
        rows.append({"period": f"{a}-{b}", "buildings_added": add.sum(),
                     "share_on_flood_land": share, "share_of_land_that_floods": expected,
                     "ratio": share / expected if expected else np.nan})
    return pd.DataFrame(rows).round(3)


def zone_table(zones, zone_ras, bld, hazard, base_year=2016, last_year=2023):
    n = len(zones)
    base = np.nan_to_num(bld[base_year]["count"])
    last = np.nan_to_num(bld[last_year]["count"])
    new = np.clip(last - base, 0, None)
    out = zones[["zone_id", "zone_name", "geometry"]].copy()
    out["buildings_2016"] = zonal_sum(base, zone_ras, n)
    out["buildings_2023"] = zonal_sum(last, zone_ras, n)
    out["new_buildings"] = zonal_sum(new, zone_ras, n)
    out["new_on_flood_land"] = zonal_sum(np.where(hazard, new, 0), zone_ras, n)
    out["flood_land_km2"] = zonal_sum(hazard.astype(float), zone_ras, n) * RES * RES / 1e6
    out["pct_new_on_flood_land"] = 100 * out.new_on_flood_land / out.new_buildings.where(out.new_buildings > 0)
    return out.sort_values("new_on_flood_land", ascending=False)


# ---------------------------------------------------------------------------
# Quick plots
# ---------------------------------------------------------------------------
def show(arr, title="", cmap="viridis", vmin=None, vmax=None, ax=None, grid: Grid | None = None):
    import matplotlib.pyplot as plt
    if ax is None:
        _, ax = plt.subplots(figsize=(7, 9))
    ext = None
    if grid is not None:
        w, s, e, n = grid.bounds
        ext = (w / 1000, e / 1000, s / 1000, n / 1000)
    im = ax.imshow(arr, cmap=cmap, vmin=vmin, vmax=vmax, extent=ext, interpolation="nearest")
    ax.set_title(title)
    if ext:
        ax.set_xlabel("UTM 44N easting (km)"); ax.set_ylabel("northing (km)")
    plt.colorbar(im, ax=ax, shrink=0.6)
    return ax


def building_method(out_dir="data/processed"):
    """The method chosen in notebook 02 (saved to building_method.txt); 'exact' if not set."""
    f = Path(out_dir) / "building_method.txt"
    return f.read_text().strip() if f.exists() else "exact"


# ---------------------------------------------------------------------------
# Slide-ready figures: consistent style, basemap, scale bar, saved to outputs/slides/
# ---------------------------------------------------------------------------
SLIDES = Path("outputs/slides")
COLORS = {"flood": "#2166ac", "new_on_flood": "#d7301f", "new": "#fdae61",
          "ink": "#222222", "muted": "#777777"}
PLACES = {"Velachery": (80.2180, 12.9815), "Pallikaranai": (80.2130, 12.9350),
          "Mudichur": (80.0700, 12.9100), "Tambaram": (80.1100, 12.9250),
          "T. Nagar": (80.2340, 13.0418), "Sholinganallur": (80.2270, 12.9010),
          "Anna Nagar": (80.2101, 13.0850), "Adyar": (80.2570, 13.0012),
          "Porur": (80.1574, 13.0382), "Avadi": (80.1018, 13.1067), "Madhavaram": (80.2310, 13.1488),
          "Perungudi": (80.2425, 12.9654), "Medavakkam": (80.1923, 12.9200), "Ambattur": (80.1548, 13.1143),
          "Manali": (80.2630, 13.1667), "Puzhal": (80.2030, 13.1580), "Kolathur": (80.2120, 13.1240),
          "Perambur": (80.2370, 13.1180), "Kodungaiyur": (80.2470, 13.1370), "Royapuram": (80.2950, 13.1140)}
MAP_PLACES = {k: PLACES[k] for k in ["Velachery", "Pallikaranai", "Mudichur", "Tambaram", "T. Nagar",
                                     "Sholinganallur", "Anna Nagar", "Adyar"]}


def slide_style():
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 12, "axes.titlesize": 16, "axes.titleweight": "bold",
                         "axes.labelsize": 12, "axes.spines.top": False, "axes.spines.right": False,
                         "figure.dpi": 100, "savefig.dpi": 200, "savefig.bbox": "tight",
                         "figure.facecolor": "white"})


def save_slide(fig, name):
    """Save as outputs/slides/<name>.png (200 dpi) for pasting into the deck."""
    SLIDES.mkdir(parents=True, exist_ok=True)
    path = SLIDES / f"{name}.png"
    fig.savefig(path, facecolor="white")
    print("saved", path)
    return path


def _extent(grid: Grid):
    w, s, e, n = grid.bounds
    return (w, e, s, n)


def _basemap(ax, grid: Grid, labels=False):
    try:
        import contextily as cx
        if labels:        # the grey canvas has no separate label layer; our own place names are used
            return
        cx.add_basemap(ax, crs=grid.crs, source=cx.providers.Esri.WorldGrayCanvas, attribution_size=6, zorder=0)
    except Exception as e:  # no internet or contextily missing: plain background
        if not labels:
            ax.set_facecolor("#f2f2f2")
            print("basemap skipped:", type(e).__name__)


def _scalebar(ax, grid: Grid, km=5):
    w, s, e, n = grid.bounds
    x0, y0 = w + 0.06 * (e - w), s + 0.04 * (n - s)
    ax.plot([x0, x0 + km * 1000], [y0, y0], color="k", lw=3, zorder=10)
    ax.text(x0 + km * 500, y0 + 0.012 * (n - s), f"{km} km", ha="center", fontsize=10, zorder=10)
    ax.annotate("N", xy=(e - 0.06 * (e - w), n - 0.05 * (n - s)), xytext=(e - 0.06 * (e - w), n - 0.12 * (n - s)),
                ha="center", fontsize=12, fontweight="bold", zorder=10,
                arrowprops=dict(arrowstyle="-|>", color="k"))


def _places(ax, grid: Grid, places=MAP_PLACES):
    from pyproj import Transformer
    tr = Transformer.from_crs("EPSG:4326", grid.crs, always_xy=True)
    for name, (lon, lat) in places.items():
        x, y = tr.transform(lon, lat)
        ax.plot(x, y, "o", ms=4, color="k", zorder=11)
        ax.text(x + 300, y + 300, name, fontsize=9, zorder=11,
                bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.7))


def slide_map(grid: Grid, layers=(), title="", subtitle=None, legend=None, places=True,
              basemap=True, figsize=(8, 10), ax=None):
    """A map for slides. layers = list of dicts:
       {"data": 2D array, "cmap": ..., "vmin":..., "vmax":..., "alpha":..., "colorbar": "label"}
       or {"mask": bool array, "color": "#hex", "alpha": ...} for a single-colour overlay.
       legend = list of (label, color) patches."""
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap
    from matplotlib.patches import Patch
    slide_style()
    fig = None
    if ax is None:
        fig, ax = plt.subplots(figsize=figsize)
    ext = _extent(grid)
    ax.set_xlim(ext[0], ext[1]); ax.set_ylim(ext[2], ext[3])
    if basemap:
        _basemap(ax, grid)
    for L in layers:
        if "mask" in L:
            m = np.ma.masked_where(~L["mask"].astype(bool), np.ones(L["mask"].shape))
            ax.imshow(m, cmap=ListedColormap([L["color"]]), extent=ext, alpha=L.get("alpha", 0.85),
                      interpolation="nearest", zorder=2)
        else:
            im = ax.imshow(L["data"], cmap=L.get("cmap", "viridis"), vmin=L.get("vmin"), vmax=L.get("vmax"),
                           extent=ext, alpha=L.get("alpha", 0.9), interpolation="nearest", zorder=2)
            if L.get("colorbar"):
                cb = plt.colorbar(im, ax=ax, shrink=0.5, pad=0.02)
                cb.set_label(L["colorbar"])
    if basemap:
        _basemap(ax, grid, labels=True)
    if places:
        _places(ax, grid)
    _scalebar(ax, grid)
    if legend:
        ax.legend(handles=[Patch(color=c, label=l) for l, c in legend], loc="lower right",
                  fontsize=10, framealpha=0.9).set_zorder(12)
    ax.set_xticks([]); ax.set_yticks([]); ax.set_xlabel(""); ax.set_ylabel("")
    for sp in ax.spines.values():
        sp.set_visible(True); sp.set_color("#bbbbbb")
    ax.set_title(title, loc="left")
    if subtitle:
        ax.text(0, 1.005, subtitle, transform=ax.transAxes, fontsize=11, color=COLORS["muted"], va="bottom")
        ax.set_title(title, loc="left", pad=22)
    return (fig or ax.figure), ax


def coarsen_sum(a, k=10):
    """Sum k x k blocks (10 -> 100 m blocks = 1 hectare)."""
    a = np.nan_to_num(a)
    h, w = (a.shape[0] // k) * k, (a.shape[1] // k) * k
    return a[:h, :w].reshape(h // k, k, w // k, k).sum(axis=(1, 3))


def coarse_grid(grid: Grid, k=10):
    """Grid matching coarsen_sum output, for plotting."""
    h, w = grid.height // k, grid.width // k
    return Grid(grid.crs, grid.transform * rasterio.Affine.scale(k), w, h)


# ---------------------------------------------------------------------------
# Reference flood data for 2015 (OpenCity "Chennai Floods 2015 Data", KML files)
#   NRSC flood extent (polygons)      -> main flood layer (national agency, ~100 m pixels)
#   Crowd-sourced flooded streets     -> supporting layer (OSM India, street lines, buffered)
#   GCC stagnation points + hotspots  -> independent check only (points, not used as area)
# Files are recognised by their content, so the long OpenCity file names do not matter.
# ---------------------------------------------------------------------------
REF_DIR = Path("data/Chennai Flooding 2015")
STREET_BUFFER_M = 25     # half-width of a flooded street corridor (assumption, stated in report)
POINT_RADIUS_M = 100     # how close a GCC report must be to a layer to count as "captured"


def _kml_kind(path):
    head = Path(path).read_text(errors="ignore")[:4000]
    if "nrsc_flood_extent" in head or 'name="pixelvalue"' in head:
        return "nrsc"
    if 'name="is_flooded"' in head or "chennai_2015_locations" in head:
        return "streets"
    if "flood_hotspots" in head or 'name="inundation_level"' in head:
        return "gcc_hotspots"
    if "water_stagnation" in head:
        return "gcc_stagnation"
    return None


def load_reference_floods(grid: Grid, folder=REF_DIR):
    """Read the OpenCity 2015 flood KMLs. Returns {kind: GeoDataFrame in grid CRS}."""
    import geopandas as gpd
    out = {}
    for f in sorted(Path(folder).glob("*.kml")):
        kind = _kml_kind(f)
        if kind is None:
            print("skipped (not recognised):", f.name)
            continue
        g = gpd.read_file(f).to_crs(grid.crs)
        g = g[g.geometry.notna() & ~g.geometry.is_empty]
        if kind == "streets" and "is_flooded" in g.columns:
            g = g[g["is_flooded"].astype(str).isin(["1", "1.0"])]
        if kind == "streets":   # drop broken or zero-length street lines before buffering
            g = g[g.geometry.is_valid & (g.geometry.length > 0)]
        out[kind] = g.reset_index(drop=True)
        print(f"{kind:15s} {len(g):6,d} features  ({f.name})")
    return out


def rasterize_gdf(gdf, grid: Grid, buffer_m=0):
    """Burn polygons/lines/points (optionally buffered) onto the analysis grid as a bool mask."""
    geoms = gdf.geometry.buffer(buffer_m) if buffer_m else gdf.geometry
    shapes = ((geo, 1) for geo in geoms if geo is not None and not geo.is_empty)
    return rasterize(shapes, out_shape=grid.shape, transform=grid.transform, fill=0, dtype="uint8") == 1


def reference_masks(ref, grid: Grid, permanent_water=None):
    """NRSC extent and buffered crowd streets as grid masks (permanent water removed)."""
    m = {}
    if "nrsc" in ref:
        m["nrsc"] = rasterize_gdf(ref["nrsc"], grid)
    if "streets" in ref:
        m["streets"] = rasterize_gdf(ref["streets"], grid, buffer_m=STREET_BUFFER_M)
    if permanent_water is not None:
        m = {k: v & ~permanent_water for k, v in m.items()}
    return m


def capture_table(points_gdf, layers, grid: Grid, radius_m=POINT_RADIUS_M):
    """Share of independent flood reports (points) within radius_m of each layer."""
    r = int(round(radius_m / RES))
    inv = ~grid.transform
    pix = [tuple(int(v) for v in inv * (p.x, p.y)) for p in points_gdf.geometry.centroid]
    rows = []
    for name, mask in layers.items():
        near = ndimage.binary_dilation(mask, iterations=r) if r > 0 else mask
        hits = sum(1 for c, rw in pix if 0 <= rw < grid.height and 0 <= c < grid.width and near[rw, c])
        rows.append({"layer": name, "reports": len(pix), "captured": hits,
                     "pct_captured": round(100 * hits / max(len(pix), 1), 1)})
    return pd.DataFrame(rows)


def area_km2(mask):
    return float(np.sum(mask)) * RES * RES / 1e6


def new_construction(b_start, b_end, land, empty_max=0.05, built_min=0.3):
    """10 m cells empty in the start year (<5% built) and built in the end year (>=30%)."""
    s, e = np.nan_to_num(b_start), np.nan_to_num(b_end)
    empty = (s < empty_max) & land
    return empty, empty & (e >= built_min)


def dense_neighbourhood(b_start, window_m=250, share=0.35):
    """Cells whose surroundings were already >35% built in the start year. "New" pixels there are
    mostly infill or differences in how the model draws dense blocks, so results are also
    reported without them."""
    k = max(int(window_m / RES), 1)
    return ndimage.uniform_filter(np.nan_to_num(b_start), size=k) >= share


def fair_comparison(b_start, b_end, hazards, land, near_m=100):
    """Is new construction over- or under-represented on each hazard?
    Compared only with empty land within near_m of existing buildings (where building happens).
    ratio > 1 = more new construction on the hazard than its share of buildable land."""
    empty, new = new_construction(b_start, b_end, land)
    dist = ndimage.distance_transform_edt(~(np.nan_to_num(b_start) >= 0.3)) * RES
    base = empty & (dist <= near_m)
    nb = new & base
    rows = []
    for name, h in hazards.items():
        share_new = (nb & h).sum() / max(nb.sum(), 1)
        share_avail = (base & h).sum() / max(base.sum(), 1)
        rows.append({"hazard": name, "new_construction_km2": round(area_km2(new & h), 2),
                     "pct_of_new_construction": round(100 * share_new, 1),
                     "pct_of_buildable_land": round(100 * share_avail, 1),
                     "ratio": round(share_new / share_avail, 2) if share_avail else np.nan})
    return pd.DataFrame(rows)


def exposure_table(bld, hazards):
    """Built-up area and estimated buildings inside each hazard, per loaded year."""
    rows = []
    for y in sorted(bld):
        b, c = np.nan_to_num(bld[y]["built"]), np.nan_to_num(bld[y]["count"])
        for name, h in hazards.items():
            rows.append({"year": y, "hazard": name,
                         "builtup_km2": round(float(b[h].sum()) * RES * RES / 1e6, 2),
                         "buildings_est": round(float(c[h].sum()))})
    return pd.DataFrame(rows)


def zone_table_area(zones, zone_ras, b_start, b_end, hazard, land):
    """Per zone: new construction (km2) in total and on the hazard."""
    n = len(zones)
    _, new = new_construction(b_start, b_end, land)
    out = zones[["zone_id", "zone_name", "geometry"]].copy()
    out["new_construction_km2"] = zonal_sum(new.astype(float), zone_ras, n) * RES * RES / 1e6
    out["new_on_flood_km2"] = zonal_sum((new & hazard).astype(float), zone_ras, n) * RES * RES / 1e6
    out["flood_land_km2"] = zonal_sum(hazard.astype(float), zone_ras, n) * RES * RES / 1e6
    out["pct_new_on_flood"] = 100 * out.new_on_flood_km2 / out.new_construction_km2.where(out.new_construction_km2 > 0)
    return out.sort_values("new_on_flood_km2", ascending=False)


def nearest_place_label(geom, grid: Grid, places=PLACES):
    from pyproj import Transformer
    tr = Transformer.from_crs("EPSG:4326", grid.crs, always_xy=True)
    c = geom.centroid
    best, bd = None, 1e18
    for name, ll in places.items():
        x, y = tr.transform(*ll)
        d = (x - c.x) ** 2 + (y - c.y) ** 2
        if d < bd:
            best, bd = name, d
    return f"{best} area ({bd ** 0.5 / 1000:.1f} km)"



# ---------------------------------------------------------------------------
# Final version: year-by-year trends, wards, and export for the web product
# ---------------------------------------------------------------------------
WARD_DIR = Path("data/raw/wards")
WEB_DIR = Path("website/data")
TREND_START = 2017   # growth baseline: first year of consistent building data (hazard baseline stays Dec 2015)
PERIODS = [(2017, 2019), (2019, 2021), (2021, 2023)]


def find_ward_file(folder=WARD_DIR):
    """First boundary file in data/raw/wards (geojson, json, kml, gpkg or shp), else None."""
    folder = Path(folder)
    if not folder.exists():
        return None
    for ext in ("*.geojson", "*.json", "*.gpkg", "*.shp", "*.kml"):
        hits = sorted(folder.glob(ext))
        if hits:
            return hits[0]
    return None


def guess_ward_column(gdf):
    """Pick the column most likely to hold the ward number or name."""
    cols = [c for c in gdf.columns if c != "geometry"]
    ranked = sorted(cols, key=lambda c: (0 if "ward" in c.lower() and ("no" in c.lower() or "num" in c.lower() or "id" in c.lower())
                                         else 1 if "ward" in c.lower() else 2 if c.lower() in ("name", "id") else 3))
    return ranked[0] if ranked else None


def yearly_exposure(bld, hazard, land):
    """Per year: total built-up km2, built-up km2 on the hazard, both indexed to the first year."""
    rows = []
    for y in sorted(bld):
        b = np.nan_to_num(bld[y]["built"])
        tot = float(b[land].sum()) * RES * RES / 1e6
        haz = float(b[hazard & land].sum()) * RES * RES / 1e6
        rows.append({"year": y, "builtup_km2": tot, "builtup_on_flood_km2": haz})
    df = pd.DataFrame(rows)
    df["index_all"] = 100 * df.builtup_km2 / df.builtup_km2.iloc[0]
    df["index_flood"] = 100 * df.builtup_on_flood_km2 / df.builtup_on_flood_km2.iloc[0]
    df["share_of_builtup_on_flood_pct"] = 100 * df.builtup_on_flood_km2 / df.builtup_km2
    return df.round(3)


def period_comparison(bld, hazard, land, periods=PERIODS, name="flood"):
    """Fair comparison for each period (empty at the period start, built at its end).
    Multi-year periods smooth out year-to-year noise in the building model."""
    rows = []
    for a, b in periods:
        if a not in bld or b not in bld:
            continue
        r = fair_comparison(bld[a]["built"], bld[b]["built"], {name: hazard}, land).iloc[0]
        _, new = new_construction(bld[a]["built"], bld[b]["built"], land)
        rows.append({"period": f"{a}-{b}", "years": b - a,
                     "new_construction_km2": round(area_km2(new), 2),
                     "new_on_flood_km2": r.new_construction_km2,
                     "new_on_flood_km2_per_year": round(r.new_construction_km2 / (b - a), 2),
                     "pct_of_new_construction": r.pct_of_new_construction,
                     "pct_of_buildable_land": r.pct_of_buildable_land, "ratio": r.ratio})
    return pd.DataFrame(rows)


def _cells(a, k, how="sum"):
    h, w = (a.shape[0] // k) * k, (a.shape[1] // k) * k
    r = np.nan_to_num(a[:h, :w]).reshape(h // k, k, w // k, k)
    return r.sum(axis=(1, 3)) if how == "sum" else r.mean(axis=(1, 3))


def cell_summary(grid: Grid, bld, nrsc, combined, radar, land, elev, gcc_points=None, cell_m=250, trend_start=None):
    """250 m cells for the web map: built-up hectares per year (total and on the NRSC 2015
    flood extent), flood shares, mean elevation, GCC reports. Returns a GeoDataFrame in EPSG:4326."""
    import geopandas as gpd
    from shapely.geometry import box
    k = int(cell_m / RES)
    ha = RES * RES / 1e4
    years = sorted(bld)
    nh, nw = grid.height // k, grid.width // k
    data = {"flood_nrsc": _cells(nrsc.astype(float), k, "mean"),
            "flood_any": _cells(combined.astype(float), k, "mean"),
            "flood_radar": _cells(radar.astype(float), k, "mean"),
            "land": _cells(land.astype(float), k, "mean"),
            "elev_m": _cells(np.where(land, elev, np.nan), k, "mean")}
    for y in years:
        b = np.nan_to_num(bld[y]["built"]) * land
        data[f"bu_{y}"] = _cells(b, k) * ha
        data[f"bf_{y}"] = _cells(b * nrsc, k) * ha
    t0 = trend_start if trend_start in bld else years[0]   # growth measured from the trend start year
    _, new = new_construction(bld[t0]["built"], bld[years[-1]]["built"], land)
    data["new_ha"] = _cells(new.astype(float), k) * ha
    data["new_on_flood_ha"] = _cells((new & nrsc).astype(float), k) * ha
    if gcc_points is not None and len(gcc_points):
        inv = ~grid.transform
        cnt = np.zeros((nh, nw), int)
        for p in gcc_points.geometry.centroid:
            c, r = inv * (p.x, p.y)
            r, c = int(r) // k, int(c) // k
            if 0 <= r < nh and 0 <= c < nw:
                cnt[r, c] += 1
        data["gcc_reports"] = cnt
    keep = (data.pop("land") > 0.05) & ((data[f"bu_{years[-1]}"] > 0.01) | (data["flood_any"] > 0))
    data.pop("flood_radar")   # not shown in the web product; keeps the file small
    rr, cc = np.nonzero(keep)
    x0, y0 = grid.transform.c, grid.transform.f
    geoms = [box(x0 + c * cell_m, y0 - (r + 1) * cell_m, x0 + (c + 1) * cell_m, y0 - r * cell_m) for r, c in zip(rr, cc)]
    df = pd.DataFrame({key: arr[rr, cc] for key, arr in data.items()})
    df.insert(0, "cell_id", [f"r{r}c{c}" for r, c in zip(rr, cc)])
    gdf = gpd.GeoDataFrame(df, geometry=geoms, crs=grid.crs)
    for col in gdf.columns:
        if col not in ("cell_id", "geometry", "gcc_reports"):
            gdf[col] = gdf[col].astype(float).round(2)
    return gdf


def zone_summary(zones, zone_ras, bld, nrsc, land, periods=PERIODS, trend_start=None):
    """Per zone (ward or 1 km cell): built-up km2 per year in total and on the NRSC 2015 flood
    extent, new construction on flood land, and the change per period. Sorted as a watchlist.
    trend_start: year the change and new construction are measured from (default: first year);
    every year in bld still gets its own columns, so the web chart can show the full record."""
    n = len(zones)
    km2 = RES * RES / 1e6
    years = sorted(bld)
    out = zones.drop(columns=[c for c in zones.columns if c not in ("zone_id", "zone_name", "geometry")]).copy()
    out["flood_land_km2"] = zonal_sum(nrsc & land, zone_ras, n) * km2
    out["land_km2"] = zonal_sum(land, zone_ras, n) * km2
    for y in years:
        b = np.nan_to_num(bld[y]["built"]) * land
        out[f"builtup_{y}_km2"] = zonal_sum(b, zone_ras, n) * km2
        out[f"builtup_flood_{y}_km2"] = zonal_sum(b * nrsc, zone_ras, n) * km2
    f, l = (trend_start if trend_start in bld else years[0]), years[-1]   # change measured from the trend start
    out["flood_builtup_change_km2"] = out[f"builtup_flood_{l}_km2"] - out[f"builtup_flood_{f}_km2"]
    out["flood_builtup_change_pct"] = 100 * out.flood_builtup_change_km2 / out[f"builtup_flood_{f}_km2"].where(out[f"builtup_flood_{f}_km2"] > 0.01)
    _, new = new_construction(bld[f]["built"], bld[l]["built"], land)
    out["new_construction_km2"] = zonal_sum(new, zone_ras, n) * km2
    out["new_on_flood_km2"] = zonal_sum(new & nrsc, zone_ras, n) * km2
    out["pct_new_on_flood"] = 100 * out.new_on_flood_km2 / out.new_construction_km2.where(out.new_construction_km2 > 0)
    for a, b in periods:
        if a in bld and b in bld:
            out[f"flood_change_{a}_{b}_km2"] = out[f"builtup_flood_{b}_km2"] - out[f"builtup_flood_{a}_km2"]
    out = out[out.land_km2 > 0].sort_values("flood_builtup_change_km2", ascending=False).reset_index(drop=True)
    out.insert(1, "rank", np.arange(1, len(out) + 1))
    num = out.select_dtypes("number").columns.drop(["zone_id", "rank"])
    out[num] = out[num].round(4)
    return out


def write_geojson(gdf, path, precision=5, simplify_m=0):
    """Write a small web GeoJSON in EPSG:4326 with rounded coordinates."""
    import shapely
    g = gdf.copy()
    if simplify_m:
        g["geometry"] = g.geometry.simplify(simplify_m, preserve_topology=True)
    g = g.to_crs("EPSG:4326")
    g["geometry"] = shapely.set_precision(g.geometry.values, 10 ** -precision)
    g = g[~g.geometry.is_empty]
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    g.to_file(path, driver="GeoJSON")
    print(f"wrote {path} ({path.stat().st_size / 1e6:.2f} MB, {len(g):,} features)")
    return path
