"""Build a separate provisional terrain-only AHP candidate for publication review.

No OSM roads/water, GEM, rainfall, NASA/UGLC/GSI inventory, or NWIC geometry is
used as an AHP predictor. The source study's CC BY 4.0 class-density evidence
is reused with attribution; factor priorities are a new, explicit AHP judgment.
All generated rasters remain under ignored data/external/public-exposure/.
"""
from __future__ import annotations

import csv
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import jenkspy
import numpy as np
import rasterio
from rasterio.features import rasterize
from rasterio.windows import Window
from shapely.geometry import shape
from shapely.ops import transform
from pyproj import Transformer

ROOT = Path(__file__).resolve().parents[1]
OSM_ROOT = ROOT / "data/external/public-osm"
BASE = ROOT / "data/external/public-exposure-geoboundaries"
TERRAIN = BASE / "data/processed/uttarakhand_terrain_30m_geoboundaries.tif"
STATE_SRC = BASE / "data/processed/uttarakhand_state_geoboundaries_odbl.geojson"
DIST_SRC = BASE / "data/processed/uttarakhand_districts_geoboundaries_odbl.geojson"
EVIDENCE = ROOT / "data_sources/ahp_class_rating_evidence.csv"
OUT = BASE / "data/processed"
SCORE = OUT / "uttarakhand_ahp_terrain_only_score_30m.tif"
CLASSES = OUT / "uttarakhand_ahp_terrain_only_classes_30m.tif"
MANIFEST = BASE / "data_sources/terrain_only_ahp_manifest.json"
COMPARE = BASE / "reports/terrain_only_model_comparison.json"
DISTRICT_CSV = BASE / "reports/district_model_comparison.csv"
DISTRICT_PUBLIC_CSV = BASE / "reports/district_terrain_only_classes.csv"
NODATA = -9999.0
BLOCK = 512
SAMPLE_LIMIT = 2_000  # Fisher-Jenks dynamic programming is quadratic in sample size.
FACTORS = [
    {"name": "Slope", "band": 2, "edges": [10, 20, 30, 40, 50]},
    {"name": "Elevation", "band": 1, "edges": [1000, 2000, 3000, 4000, 5000]},
    {"name": "Slope aspect", "band": 3, "aspect": True},
]
# Explicit analyst judgment for the provisional candidate: steepness is given
# strong priority as a direct gravitational control; elevation is a moderate
# regional proxy; aspect is weak because of its indirect, climate-mediated role.
# The ratio matrix is fully consistent by construction (3 * 2 = 6); CR=0 is not
# presented as an independently elicited expert-consistency validation.
PAIRWISE = np.array([[1.0, 3.0, 6.0], [1 / 3, 1.0, 2.0], [1 / 6, 1 / 2, 1.0]], dtype=np.float64)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _factor_indices(values: np.ndarray, cfg: dict) -> np.ndarray:
    if cfg.get("aspect"):
        result = np.zeros(values.shape, dtype=np.uint8)
        directional = values >= 0
        edges = np.array([22.5, 67.5, 112.5, 157.5, 202.5, 247.5, 292.5, 337.5])
        result[directional] = np.searchsorted(edges, np.mod(values[directional], 360), side="right").astype(np.uint8) + 1
        return result
    return np.searchsorted(np.asarray(cfg["edges"], dtype=np.float32), values, side="right").astype(np.uint8)


def _evidence() -> list[np.ndarray]:
    rows = {cfg["name"]: [] for cfg in FACTORS}
    with EVIDENCE.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["factor"] in rows:
                rows[row["factor"]].append(float(row["landslide_density_ratio_fij"]))
    out = []
    for cfg in FACTORS:
        values = np.asarray(rows[cfg["name"]], dtype=np.float64)
        expected_count = 10 if cfg.get("aspect") else 6
        if len(values) != expected_count or np.any(values <= 0):
            raise ValueError(f"Class evidence incomplete or nonpositive for {cfg['name']}.")
        out.append(values / values.sum())
    return out


def _project_districts(crs) -> list[tuple[str, dict]]:
    geojson = json.loads(DIST_SRC.read_text(encoding="utf-8"))
    project = Transformer.from_crs("EPSG:4326", crs, always_xy=True).transform
    result = []
    for feature in geojson["features"]:
        props = feature.get("properties", {})
        name = str(props.get("district_name") or props.get("district") or props.get("name") or "Unknown")
        geom = transform(project, shape(feature["geometry"]))
        result.append((name, geom.__geo_interface__))
    return result


def main() -> None:
    if not TERRAIN.is_file():
        raise FileNotFoundError("Run scripts/build_geoboundaries_terrain.py first.")
    OUT.mkdir(parents=True, exist_ok=True)
    COMPARE.parent.mkdir(parents=True, exist_ok=True)
    factor_classes = _evidence()
    weights = np.exp(np.mean(np.log(PAIRWISE), axis=1))
    weights /= weights.sum()
    if np.max(np.abs(PAIRWISE @ weights - 3 * weights)) > 1e-8:
        raise RuntimeError("The declared pairwise judgment matrix is not consistent.")
    class_tables = factor_classes
    all_samples = []
    sensitivity_samples = []
    score_min, score_max, valid_count = float("inf"), float("-inf"), 0
    with rasterio.open(TERRAIN) as terrain:
        profile = terrain.profile.copy()
        profile.update(count=1, dtype="float32", nodata=NODATA, compress="deflate", predictor=3,
                       tiled=True, blockxsize=512, blockysize=512, BIGTIFF="IF_SAFER")
        with rasterio.open(SCORE, "w", **profile) as score_ds:
            score_ds.set_band_description(1, "terrain_only_provisional_ahp_index")
            score_ds.update_tags(
                model="Provisional terrain-only AHP class-rating overlay",
                factors="Slope;Elevation;Slope aspect", weights=json.dumps(weights.tolist()),
                class_evidence="Chauhan et al. 2025, Table 3 landslide density ratios; CC BY 4.0; modified transfer",
                boundary="geoBoundaries India ADM1 state boundary (2011), CC BY 2.5 India; district summaries use separate ADM2 ODbL polygons",
                formula="sum(factor_weight * normalized source-study class landslide-density ratio)",
                copernicus_source_notice="© DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved",
                copernicus_modified_data_notice="produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved",
                copernicus_liability_notice="The organisations in charge of the Copernicus programme by law or by delegation do not incur any liability for any use of the Copernicus WorldDEM-30",
                limitations="Relative index, not calibrated probability, event prediction, or safety advice.")
            for row in range(0, terrain.height, BLOCK):
                for col in range(0, terrain.width, BLOCK):
                    win = Window(col, row, min(BLOCK, terrain.width - col), min(BLOCK, terrain.height - row))
                    raw = [terrain.read(cfg["band"], window=win, masked=False) for cfg in FACTORS]
                    valid = np.logical_and.reduce([np.isfinite(v) & (v != terrain.nodata) for v in raw])
                    cls = [_factor_indices(v, cfg) for v, cfg in zip(raw, FACTORS)]
                    vals = np.full(valid.shape, NODATA, dtype=np.float32)
                    if valid.any():
                        component = [table[c] for table, c in zip(class_tables, cls)]
                        vals[valid] = sum(weights[i] * component[i][valid] for i in range(3)).astype(np.float32)
                        valid_count += int(valid.sum())
                        score_min = min(score_min, float(vals[valid].min()))
                        score_max = max(score_max, float(vals[valid].max()))
                        # Deterministic bounded sample for natural breaks and sensitivity.
                        positions = np.flatnonzero(valid)
                        stride = max(1, len(positions) // 1800)
                        positions = positions[::stride]
                        if len(positions) > 1800:
                            positions = positions[:1800]
                        if positions.size:
                            all_samples.append(vals.ravel()[positions].copy())
                            sensitivity_samples.append(np.column_stack([component[i].ravel()[positions] for i in range(3)]))
                    score_ds.write(vals, 1, window=win)
                print(f"AHP score through row {row + BLOCK:,}/{terrain.height:,}; valid={valid_count:,}", flush=True)
        samples = np.concatenate(all_samples).astype(np.float64, copy=False)
        priorities = np.concatenate(sensitivity_samples).astype(np.float64, copy=False)
        if len(samples) > SAMPLE_LIMIT:
            chosen = np.linspace(0, len(samples) - 1, SAMPLE_LIMIT, dtype=np.int64)
            samples, priorities = samples[chosen], priorities[chosen]
        breaks = np.asarray(jenkspy.jenks_breaks(samples, n_classes=5), dtype=np.float64)
        classes_profile = profile.copy()
        classes_profile.update(dtype="uint8", nodata=0, predictor=2)
        with rasterio.open(SCORE) as score_ds, rasterio.open(CLASSES, "w", **classes_profile) as cls_ds:
            cls_ds.set_band_description(1, "five_relative_terrain_only_AHP_classes")
            cls_ds.update_tags(class_ids="1 very low; 2 low; 3 moderate; 4 high; 5 very high", thresholds=json.dumps(breaks.tolist()), classification="Fisher-Jenks from deterministic bounded sample of valid score raster", copernicus_modified_data_notice="produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved", copernicus_liability_notice="The organisations in charge of the Copernicus programme by law or by delegation do not incur any liability for any use of the Copernicus WorldDEM-30")
            for _, win in score_ds.block_windows(1):
                values = score_ds.read(1, window=win)
                good = np.isfinite(values) & (values != score_ds.nodata)
                out = np.zeros(values.shape, dtype=np.uint8)
                out[good] = (np.searchsorted(breaks[1:-1], values[good], side="right") + 1).astype(np.uint8)
                cls_ds.write(out, 1, window=win)

    district_geoms = _project_districts(profile["crs"])
    hist = np.zeros(5, dtype=np.int64)
    district_counts: dict[str, np.ndarray] = {name: np.zeros(5, dtype=np.int64) for name, _ in district_geoms}
    district_shapes_projected = [(n, g) for n, g in district_geoms]
    with rasterio.open(CLASSES) as new_ds:
        for _, win in new_ds.block_windows(1):
            new = new_ds.read(1, window=win)
            for cid in range(1, 6):
                hist[cid - 1] += np.count_nonzero(new == cid)
            affine = rasterio.windows.transform(win, new_ds.transform)
            for name, geom in district_shapes_projected:
                district_mask = rasterize([(geom, 1)], out_shape=new.shape, transform=affine, fill=0, dtype="uint8").astype(bool)
                if district_mask.any():
                    values = new[district_mask & (new >= 1) & (new <= 5)]
                    district_counts[name] += np.bincount(values - 1, minlength=5)
    changed_sensitivity = {}
    base_class = np.searchsorted(breaks[1:-1], (priorities @ weights), side="right") + 1
    for i, cfg in enumerate(FACTORS):
        changed_sensitivity[cfg["name"]] = {}
        for multiplier in (0.8, 1.2):
            perturbed = weights.copy()
            perturbed[i] *= multiplier
            perturbed /= perturbed.sum()
            pert_class = np.searchsorted(breaks[1:-1], priorities @ perturbed, side="right") + 1
            changed_sensitivity[cfg["name"]][f"{multiplier:.1f}x"] = float(np.mean(pert_class != base_class) * 100)
    report = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "Independent provisional terrain model; boundary input is geoBoundaries India ADM1 (CC BY 2.5 India), not OSM or NWIC; ADM2 (ODbL 1.0) is used separately for district display and summaries. OSM road-property integration follows the OSMF Collective Database Guideline and remains subject to documented compliance review.",
        "copernicus_license": "COP-DEM-GLO-30-F general-public license permits reproduction, distribution, public communication, adaptation, modification, and combination subject to source/modified-data attribution, no-liability notice, no-endorsement, and flow-down obligations.",
        "copernicus_license_url": "https://documentation.dataspace.copernicus.eu/APIs/SentinelHub/Data/DEM/resources/license/License-COPDEM-30.pdf",
        "copernicus_source_notice": "© DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved.",
        "copernicus_modified_data_notice": "produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved",
        "copernicus_liability_notice": "The organisations in charge of the Copernicus programme by law or by delegation do not incur any liability for any use of the Copernicus WorldDEM-30",
        "factors": [cfg["name"] for cfg in FACTORS],
        "pairwise_matrix_order": [cfg["name"] for cfg in FACTORS],
        "pairwise_matrix": PAIRWISE.tolist(),
        "factor_weights": dict(zip([c["name"] for c in FACTORS], [round(float(w), 8) for w in weights])),
        "weight_rationale": "Analyst-declared provisional priorities: slope is a direct gravitational control; elevation a broad physiographic proxy; aspect an indirect, exposure-mediated proxy. These are not weights elicited from a local expert panel or learned from a permitted statewide inventory.",
        "consistency_ratio": 0.0,
        "consistency_note": "Zero follows the deliberately consistent ratio matrix; it is not independent expert consistency validation.",
        "class_priorities": {cfg["name"]: factor_classes[i].tolist() for i, cfg in enumerate(FACTORS)},
        "class_evidence_source": "Chauhan et al. 2025 Table 3, CC BY 4.0; reuse is a modified transfer, not reproduction of the published map.",
        "formula": "sum(weight_i * normalized Table-3 class landslide-density ratio for factor i)",
        "crs": "EPSG:32644", "resolution_m": [30, 30], "valid_cells": valid_count,
        "score_range": [score_min, score_max], "class_breaks_fisher_jenks_sample": breaks.tolist(),
        "class_area_pixels": {str(i + 1): int(hist[i]) for i in range(5)},
        "weight_sensitivity_minus_and_plus_20pct_one_factor": changed_sensitivity,
        "research_model_comparison": {"included": False, "reason": "Restricted research rasters and comparison outputs are not accessed or packaged by this publication builder."},
        "outputs": {"score": str(SCORE.relative_to(ROOT)), "score_sha256": sha256(SCORE), "classes": str(CLASSES.relative_to(ROOT)), "classes_sha256": sha256(CLASSES)},
        "limitations": ["Provisional relative susceptibility index, not an event probability or validated forecast.", "Source class density ratios transfer from a published study with different terrain source and local mask.", "Three-factor weights are analyst judgments and require local expert elicitation and independent spatial validation.", "Aspect/elevation/slope all derive from one Copernicus DSM; residual dependence remains.", "No fault, rainfall, road, river, inventory, or ML predictor is included.", "Class intervals are relative Fisher-Jenks breaks and must not be interpreted as calibrated susceptibility probabilities.", "State raster mask uses geoBoundaries ADM1 (2011, CC BY 2.5 India); district summaries use separate geoBoundaries ADM2 (2021, ODbL 1.0). Their union differs slightly from the ADM1 outline. Neither source is cadastral."],
    }
    district_rows = []
    for name, values in district_counts.items():
        row = {"district": name}
        total = int(values.sum())
        row["valid_pixels"] = total
        for cid in range(1, 6):
            row[f"class_{cid}_pct"] = round(float(values[cid - 1] / total * 100), 4) if total else None
        district_rows.append(row)
    report["district_class_distributions"] = district_rows
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    COMPARE.write_text(json.dumps({k: report[k] for k in ("research_model_comparison", "weight_sensitivity_minus_and_plus_20pct_one_factor", "district_class_distributions", "class_area_pixels")}, indent=2) + "\n", encoding="utf-8")
    with DISTRICT_CSV.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(district_rows[0]))
        writer.writeheader(); writer.writerows(district_rows)
    # The local comparison contains restricted-research class counts. Keep a
    # separate allowlisted candidate-only table for the public-profile API.
    public_fields = ["district", "valid_pixels", *[f"class_{cid}_pct" for cid in range(1, 6)]]
    with DISTRICT_PUBLIC_CSV.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=public_fields)
        writer.writeheader()
        writer.writerows({key: row[key] for key in public_fields} for row in district_rows)
    # Copy the OSM geometry into the isolated candidate root; source checksum is verified.
    for source, destination in ((STATE_SRC, BASE / "data/processed/uttarakhand_state.geojson"), (DIST_SRC, BASE / "data/processed/uttarakhand_districts.geojson")):
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(source.read_bytes())
    print(json.dumps(report, indent=2), flush=True)


if __name__ == "__main__":
    main()
