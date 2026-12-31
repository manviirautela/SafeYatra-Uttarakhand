"""Rebuild Copernicus terrain on a grid derived solely from the non-OSM district union.

The academic NWIC-masked products remain untouched. This builder selects raw
Copernicus COGs using the geoBoundaries district-union geometry, creates a fresh grid from those bounds, and then applies that union. It does not use OSM or NWIC boundaries/grid specs.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import rasterio
from rasterio import Affine
from rasterio.features import rasterize
from rasterio.vrt import WarpedVRT
from rasterio.warp import Resampling, transform_bounds
from rasterio.windows import Window, bounds as window_bounds
from shapely.geometry import mapping, shape
from shapely.ops import transform
from pyproj import Transformer

ROOT = Path(__file__).resolve().parents[1]
PROFILE_ROOT = ROOT / "data/external/public-exposure-geoboundaries"
ASSET_ROOT = PROFILE_ROOT
TILE_MANIFEST = ASSET_ROOT / "data_sources/copdem_tiles_manifest.json"
STAGE = ASSET_ROOT / "data/interim/public_exposure_dem_32644_unmasked.tif"
STATE = PROFILE_ROOT / "data/processed/uttarakhand_state_geoboundaries_odbl.geojson"
OUT_DIR = ASSET_ROOT / "data/processed"
OUT = OUT_DIR / "uttarakhand_terrain_30m_geoboundaries.tif"
MANIFEST = ASSET_ROOT / "data_sources/terrain_geoboundaries_manifest.json"
NODATA = -9999.0
BLOCK = 384


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def windows(width: int, height: int):
    for row in range(0, height, BLOCK):
        for col in range(0, width, BLOCK):
            yield Window(col, row, min(BLOCK, width - col), min(BLOCK, height - row))


def main() -> None:
    if not STATE.is_file() or not TILE_MANIFEST.is_file():
        raise FileNotFoundError("Need the pinned Copernicus tile manifest and validated geoBoundaries district union.")
    state_fc = json.loads(STATE.read_text(encoding="utf-8"))
    state = shape(state_fc["features"][0]["geometry"])
    tile_manifest = json.loads(TILE_MANIFEST.read_text(encoding="utf-8"))
    target_crs = "EPSG:32644"
    transformer = Transformer.from_crs("EPSG:4326", target_crs, always_xy=True)
    state_projected = transform(transformer.transform, state)
    left, bottom, right, top = state_projected.bounds
    left, bottom = np.floor(left / 30.0) * 30.0, np.floor(bottom / 30.0) * 30.0
    right, top = np.ceil(right / 30.0) * 30.0, np.ceil(top / 30.0) * 30.0
    width, height = int(round((right - left) / 30.0)), int(round((top - bottom) / 30.0))
    grid_transform = Affine(30.0, 0.0, left, 0.0, -30.0, top)
    stage_profile = {"driver": "GTiff", "width": width, "height": height, "count": 1,
                     "dtype": "float32", "crs": target_crs, "transform": grid_transform,
                     "nodata": NODATA, "tiled": True, "blockxsize": 512, "blockysize": 512,
                     "compress": "deflate", "predictor": 3, "BIGTIFF": "IF_SAFER"}
    sources, vrts, records = [], [], []
    west, south, east, north = state.bounds
    for record in tile_manifest["tiles"]:
        rw, rs, re, rn = record["bounds"]
        if re <= west or rw >= east or rn <= south or rs >= north:
            continue
        source_path = ROOT / Path(record["path"])
        if not source_path.is_file():
            raise FileNotFoundError(f"Required Copernicus source tile missing: {source_path}")
        dataset = rasterio.open(source_path)
        sources.append(dataset)
        vrt = WarpedVRT(dataset, crs=target_crs, transform=grid_transform,
                         width=width, height=height, src_nodata=dataset.nodata,
                         nodata=NODATA, resampling=Resampling.bilinear, warp_mem_limit=32)
        vrts.append((record, vrt))
        records.append(record)
    if not vrts:
        raise RuntimeError("No acquired Copernicus tiles intersect the geoBoundaries district union.")
    tile_bounds = [transform_bounds("EPSG:4326", target_crs, *record["bounds"], densify_pts=11) for record, _ in vrts]
    STAGE.parent.mkdir(parents=True, exist_ok=True)
    try:
        with rasterio.Env(GDAL_CACHEMAX=96, GDAL_NUM_THREADS="1"), rasterio.open(STAGE, "w", **stage_profile) as stage:
            stage.set_band_description(1, "unmasked_Copernicus_GLO30_DSM_m")
            stage.update_tags(source="Copernicus GLO-30 Public", target_grid="snapped from geoBoundaries district-union bounds", boundary_mask="not applied at this source-mosaic stage")
            for win in windows(width, height):
                l, b, r, t = window_bounds(win, grid_transform)
                block = np.full((int(win.height), int(win.width)), NODATA, dtype=np.float32)
                for (_, vrt), tb in zip(vrts, tile_bounds):
                    if r <= tb[0] or l >= tb[2] or t <= tb[1] or b >= tb[3]:
                        continue
                    values = vrt.read(1, window=win, masked=False)
                    fill = (block == NODATA) & np.isfinite(values) & (values != NODATA)
                    block[fill] = values[fill]
                stage.write(block, 1, window=win)
        print(f"Created geoBoundaries-grid unmasked DEM from {len(vrts)} Copernicus tiles ({width}x{height}).", flush=True)
    finally:
        for _, vrt in vrts:
            vrt.close()
        for dataset in sources:
            dataset.close()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with rasterio.open(STAGE) as src:
        state_projected = transform(transformer.transform, state)
        state_feature = [(mapping(state_projected), 1)]
        profile = src.profile.copy()
        profile.update(count=3, dtype="float32", nodata=NODATA, compress="deflate", predictor=3,
                       tiled=True, blockxsize=512, blockysize=512, BIGTIFF="IF_SAFER")
        valid_total = 0
        slope_min, slope_max = float("inf"), float("-inf")
        with rasterio.Env(GDAL_CACHEMAX=96, GDAL_NUM_THREADS="1"), rasterio.open(OUT, "w", **profile) as dst:
            dst.set_band_description(1, "elevation_m")
            dst.set_band_description(2, "slope_degrees_horn_3x3")
            dst.set_band_description(3, "downslope_aspect_degrees_clockwise_from_north")
            dst.update_tags(
                source="Copernicus DEM GLO-30 Public", boundary="geoBoundaries gbOpen India ADM1 Uttarakhand outline (2011), DataMeet India community",
                boundary_license="CC BY 2.5 India; DataMeet India community attribution and license link required",
                attribution="© DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved",
                copernicus_modified_data_notice="produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved",
                liability="The organisations in charge of the Copernicus programme by law or by delegation do not incur any liability for any use of the Copernicus WorldDEM-30",
                processing="Raw Copernicus tiles freshly warped to 30 m grid snapped from projected geoBoundaries ADM1 state bounds; Horn 3x3; state outline mask rasterized per output window",
                source_surface="DSM, not bare-earth DTM")
            for win in windows(src.width, src.height):
                c, r, w, h = map(int, (win.col_off, win.row_off, win.width, win.height))
                x0, y0 = max(0, c - 1), max(0, r - 1)
                x1, y1 = min(src.width, c + w + 1), min(src.height, r + h + 1)
                halo = Window(x0, y0, x1 - x0, y1 - y0)
                read_z = src.read(1, window=halo, masked=False)
                z = np.full((h + 2, w + 2), NODATA, dtype=np.float32)
                oy, ox = y0 - r + 1, x0 - c + 1
                z[oy:oy + read_z.shape[0], ox:ox + read_z.shape[1]] = read_z
                valid = np.isfinite(z) & (z != NODATA)
                center = z[1:-1, 1:-1]
                dzdx = ((z[:-2, 2:] + 2*z[1:-1, 2:] + z[2:, 2:]) - (z[:-2, :-2] + 2*z[1:-1, :-2] + z[2:, :-2])) / 240.0
                dzdy = ((z[2:, :-2] + 2*z[2:, 1:-1] + z[2:, 2:]) - (z[:-2, :-2] + 2*z[:-2, 1:-1] + z[:-2, 2:])) / 240.0
                support = valid[1:-1, 1:-1].copy()
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        support &= valid[1 + dy:1 + dy + h, 1 + dx:1 + dx + w]
                inside = rasterize(state_feature, out_shape=(h, w), transform=rasterio.windows.transform(win, src.transform), fill=0, dtype="uint8").astype(bool)
                good = support & inside
                slope = np.degrees(np.arctan(np.hypot(dzdx, dzdy))).astype(np.float32)
                aspect = ((np.degrees(np.arctan2(-dzdx, -dzdy)) + 360.0) % 360.0).astype(np.float32)
                aspect[np.hypot(dzdx, dzdy) < 1e-6] = -1.0
                dem = center.copy()
                dem[~inside | (center == NODATA)] = NODATA
                slope[~good] = NODATA
                aspect[~good] = NODATA
                dst.write(dem, 1, window=win)
                dst.write(slope, 2, window=win)
                dst.write(aspect, 3, window=win)
                dst.write_mask(good.astype("uint8") * 255, window=win)
                if good.any():
                    valid_total += int(good.sum())
                    slope_min = min(slope_min, float(slope[good].min()))
                    slope_max = max(slope_max, float(slope[good].max()))
                if c == 0:
                    print(f"geoBoundaries-masked terrain rows {r:,}/{src.height:,}; valid cells {valid_total:,}", flush=True)
    manifest = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "source_dem": str(STAGE.relative_to(ROOT)),
        "source_dem_sha256": digest(STAGE),
        "source_tile_manifest": str(TILE_MANIFEST.relative_to(ROOT)),
        "source_tiles_used": [record["tile"] for record in records],
        "copernicus_license": "COP-DEM-GLO-30-F general-public terms permit reproduction, distribution, public communication, adaptation, modification, and combination subject to the licence user obligations.",
        "copernicus_license_url": "https://documentation.dataspace.copernicus.eu/APIs/SentinelHub/Data/DEM/resources/license/License-COPDEM-30.pdf",
        "copernicus_source_notice": "© DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved.",
        "copernicus_modified_data_notice": "produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved",
        "copernicus_liability_notice": "The organisations in charge of the Copernicus programme by law or by delegation do not incur any liability for any use of the Copernicus WorldDEM-30",
        "boundary_source": "geoBoundaries gbOpen India ADM1 Uttarakhand (2011), source DataMeet India community, CC BY 2.5 India; see geoboundaries_boundary_manifest.json",
        "output": str(OUT.relative_to(ROOT)), "sha256": digest(OUT), "bytes": OUT.stat().st_size,
        "crs": "EPSG:32644", "resolution_m": [30, 30], "width": profile["width"], "height": profile["height"],
        "grid_bounds_projected": [left, bottom, right, top],
        "nodata": NODATA, "valid_derivative_cells": valid_total,
        "slope_range_degrees": [slope_min, slope_max],
        "method": "Selected raw Copernicus tiles by the geoBoundaries ADM1 state outline; warped to a fresh 30 m grid from its projected bounds; calculated Horn 3x3 slope/aspect and rasterized the state outline. No OSM, geoBoundaries ADM2, NWIC boundary, raster, or grid specification was used.",
        "limitations": ["geoBoundaries ADM1 is a community boundary, not a cadastral authority boundary; its comparison with the separate ADM2 district union is reported in the boundary manifest.", "Copernicus DSM includes vegetation/building effects; not a bare-earth DTM.", "30 m nominal grid and source NoData/edge support limits apply.", "Independent terrain raster; publish with the Copernicus and CC BY 2.5 India notices listed in its manifest."],
    }
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
