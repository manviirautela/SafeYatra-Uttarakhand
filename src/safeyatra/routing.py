"""Compact OSM shortest-distance routing on a sparse directed graph."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from pyproj import Geod, Transformer
from scipy.sparse import csr_matrix, load_npz
from scipy.spatial import cKDTree
from scipy.sparse.csgraph import dijkstra

GEOD = Geod(ellps="WGS84")
TO_METRIC = Transformer.from_crs(4326, 32644, always_xy=True)


@dataclass(frozen=True)
class RouteResult:
    distance_m: float
    coordinates: list[tuple[float, float]]
    start_snap_m: float
    end_snap_m: float
    traversed_nodes: int
    mapped_coverage_pct: float | None = None
    mean_relative_class: float | None = None
    high_very_high_pct: float | None = None
    unknown_distance_m: float | None = None


MIN_MAPPED_COVERAGE_FOR_COMPARISON = 90.0
MAX_COVERAGE_DIFFERENCE_PP = 5.0


def exposure_comparison(shortest: RouteResult, candidate: RouteResult,
                        minimum_coverage_pct: float = MIN_MAPPED_COVERAGE_FOR_COMPARISON,
                        maximum_coverage_difference_pp: float = MAX_COVERAGE_DIFFERENCE_PP) -> tuple[bool, str | None]:
    """Return whether mapped classes support a cautious relative comparison.

    Thresholds are display/reporting safeguards, not scientific validation
    cutoffs. They prevent a route with materially more unknown raster coverage
    from being advertised as lower mapped exposure.
    """
    left, right = shortest.mapped_coverage_pct, candidate.mapped_coverage_pct
    if left is None or right is None:
        return False, "Mapped exposure is unavailable for at least one route."
    if min(left, right) < minimum_coverage_pct:
        return False, f"Exposure comparison withheld: both routes need at least {minimum_coverage_pct:.0f}% mapped coverage."
    if abs(left - right) > maximum_coverage_difference_pp:
        return False, f"Exposure comparison withheld: mapped coverage differs by more than {maximum_coverage_difference_pp:.0f} percentage points."
    if shortest.mean_relative_class is None or candidate.mean_relative_class is None:
        return False, "Exposure comparison withheld: mapped class summaries are incomplete."
    if shortest.high_very_high_pct is None or candidate.high_very_high_pct is None:
        return False, "Exposure comparison withheld: high-class summaries are incomplete."
    mean_delta = candidate.mean_relative_class - shortest.mean_relative_class
    high_delta = candidate.high_very_high_pct - shortest.high_very_high_pct
    if mean_delta <= 1e-9 and high_delta <= 1e-9 and (mean_delta < -1e-9 or high_delta < -1e-9):
        return True, None
    return False, "The AHP-weighted candidate does not consistently reduce both mapped-class summaries."


class CompactRouteEngine:
    """Load a CSR graph and run a single-source shortest-distance query.

    The graph artifact is an OSM-derived local output and inherits ODbL duties.
    This routes on mapped, permitted roads only; it does not model closures,
    slope safety, traffic, vehicle dimensions, or current hazards.
    """

    def __init__(self, graph_path: Path, nodes_path: Path, edge_classes_path: Path | None = None):
        self.graph: csr_matrix = load_npz(graph_path).tocsr()
        data = np.load(nodes_path, allow_pickle=False)
        self.node_ids = data["node_ids"].astype(np.int64, copy=False)
        self.lonlat = data["lonlat"].astype(np.float64, copy=False)
        x, y = TO_METRIC.transform(self.lonlat[:, 0], self.lonlat[:, 1])
        self.xy = np.column_stack((x, y))
        self.tree = cKDTree(self.xy)
        if self.graph.shape[0] != len(self.node_ids) or len(self.lonlat) != len(self.node_ids):
            raise ValueError("Graph nodes and location arrays are inconsistent")
        self.edge_classes = None
        if edge_classes_path is not None and Path(edge_classes_path).is_file():
            edge_classes = np.load(edge_classes_path, mmap_mode="r", allow_pickle=False)
            if edge_classes.ndim != 1 or len(edge_classes) != self.graph.nnz:
                raise ValueError("Route exposure classes are not aligned with the CSR graph")
            self.edge_classes = edge_classes

    def _snap(self, lon: float, lat: float) -> tuple[int, float]:
        if not np.isfinite([lon, lat]).all() or not -180 <= lon <= 180 or not -90 <= lat <= 90:
            raise ValueError("Coordinates must be finite longitude/latitude values")
        x, y = TO_METRIC.transform(lon, lat)
        distance, index = self.tree.query([x, y], k=1)
        if distance > 2_000:
            raise ValueError("Location is more than 2 km from a mapped routable road")
        return int(index), float(distance)

    def _route(self, graph: csr_matrix, start_lonlat: tuple[float, float], end_lonlat: tuple[float, float]) -> tuple[RouteResult, np.ndarray]:
        source, start_offset = self._snap(*start_lonlat)
        target, end_offset = self._snap(*end_lonlat)
        distances, predecessor = dijkstra(graph, directed=True, indices=source, return_predecessors=True)
        total = float(distances[target])
        if not np.isfinite(total):
            raise LookupError("No connected drivable-road path exists between the snapped locations")
        path = [target]
        while path[-1] != source:
            previous = int(predecessor[path[-1]])
            if previous < 0 or len(path) > self.graph.shape[0]:
                raise LookupError("The road network path could not be reconstructed")
            path.append(previous)
        path.reverse()
        edge_positions = []
        for left, right in zip(path, path[1:]):
            edge_start, edge_end = int(self.graph.indptr[left]), int(self.graph.indptr[left + 1])
            offset = int(np.searchsorted(self.graph.indices[edge_start:edge_end], right))
            edge_positions.append(edge_start + offset)
        coordinates = [tuple(map(float, self.lonlat[index])) for index in path]
        if start_offset > 1.0:
            coordinates.insert(0, (float(start_lonlat[0]), float(start_lonlat[1])))
        if end_offset > 1.0:
            coordinates.append((float(end_lonlat[0]), float(end_lonlat[1])))
        network_lengths = self.graph.data[np.asarray(edge_positions, dtype=np.int64)] if edge_positions else np.empty(0)
        exposure = self._exposure_metrics(np.asarray(edge_positions, dtype=np.int64), network_lengths, start_offset + end_offset)
        actual_distance = float(network_lengths.sum()) + start_offset + end_offset
        return RouteResult(
            distance_m=actual_distance,
            coordinates=coordinates,
            start_snap_m=start_offset,
            end_snap_m=end_offset,
            traversed_nodes=len(path),
            **exposure,
        ), np.asarray(edge_positions, dtype=np.int64)

    def _exposure_metrics(self, edge_positions: np.ndarray, lengths: np.ndarray, snap_distance: float) -> dict:
        if self.edge_classes is None:
            return {}
        classes = np.asarray(self.edge_classes[edge_positions], dtype=np.uint8) if len(edge_positions) else np.empty(0, dtype=np.uint8)
        valid = (classes >= 1) & (classes <= 5)
        known_m = float(lengths[valid].sum())
        total_m = float(lengths.sum()) + snap_distance
        high_m = float(lengths[np.isin(classes, (4, 5))].sum())
        mean_class = float(np.average(classes[valid], weights=lengths[valid])) if known_m else None
        return {
            "mapped_coverage_pct": known_m / total_m * 100 if total_m else 0.0,
            "mean_relative_class": mean_class,
            "high_very_high_pct": high_m / known_m * 100 if known_m else None,
            "unknown_distance_m": max(0.0, total_m - known_m),
        }

    def shortest_distance(self, start_lonlat: tuple[float, float], end_lonlat: tuple[float, float]) -> RouteResult:
        """Route between (longitude, latitude) points using Dijkstra distance."""
        result, _ = self._route(self.graph, start_lonlat, end_lonlat)
        return result

    def compare_routes(self, start_lonlat: tuple[float, float], end_lonlat: tuple[float, float], exposure_preference: float = 2.0, unknown_class_assumption: int | None = None) -> list[tuple[str, RouteResult]]:
        """Return shortest-distance and optional AHP-weighted candidate paths.

        Unknown-edge classes contribute zero exposure penalty (distance-only)
        by default and remain unknown in coverage metrics. For sensitivity
        analysis only, `unknown_class_assumption` applies a hypothetical class
        1..5 penalty to missing edges; it never changes reported exposure.
        """
        if not np.isfinite(exposure_preference) or not 0.0 <= exposure_preference <= 5.0:
            raise ValueError("Exposure preference must be between 0 and 5")
        if unknown_class_assumption is not None and unknown_class_assumption not in (1, 2, 3, 4, 5):
            raise ValueError("Hypothetical unknown class must be an integer from 1 to 5")
        shortest, shortest_edges = self._route(self.graph, start_lonlat, end_lonlat)
        routes = [("shortest", shortest)]
        if self.edge_classes is None or exposure_preference == 0.0:
            return routes
        classes = self.edge_classes
        known = (classes >= 1) & (classes <= 5)
        weighted_data = self.graph.data.copy()
        for start in range(0, len(classes), 500_000):
            end = min(len(classes), start + 500_000)
            class_chunk = np.asarray(classes[start:end], dtype=np.float64)
            valid_chunk = known[start:end]
            if unknown_class_assumption is not None:
                class_chunk[~valid_chunk] = unknown_class_assumption
                valid_chunk = np.ones(valid_chunk.shape, dtype=bool)
            chunk = weighted_data[start:end]
            chunk[valid_chunk] *= 1.0 + exposure_preference * (class_chunk[valid_chunk] - 1.0) / 4.0
        weighted_graph = csr_matrix((weighted_data, self.graph.indices, self.graph.indptr), shape=self.graph.shape, copy=False)
        candidate, candidate_edges = self._route(weighted_graph, start_lonlat, end_lonlat)
        if len(candidate_edges) == len(shortest_edges) and np.array_equal(candidate_edges, shortest_edges):
            return routes
        routes.append(("mapped_exposure_preference", candidate))
        return routes
