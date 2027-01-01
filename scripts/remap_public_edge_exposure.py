"""Carry exposure only across identical directed OSM edges after a graph refresh."""
import argparse
import json
from pathlib import Path

import numpy as np
from scipy.sparse import load_npz


def remap(old, old_ids, old_classes, new, new_ids):
    if len(old_classes) != old.nnz or len(old_ids) != old.shape[0] or len(new_ids) != new.shape[0]:
        raise ValueError("Graph, node and class counts disagree.")
    if not (old.has_sorted_indices and new.has_sorted_indices):
        raise ValueError("Expected sorted CSR edge ordering.")
    positions = np.searchsorted(old_ids, new_ids)
    valid = positions < len(old_ids)
    valid[valid] &= old_ids[positions[valid]] == new_ids[valid]
    stride = np.uint64(len(old_ids))
    old_keys = np.repeat(np.arange(len(old_ids), dtype=np.uint64), np.diff(old.indptr))
    old_keys *= stride
    old_keys += old.indices.astype(np.uint64)
    result = np.zeros(new.nnz, dtype=np.uint8)
    matched = 0
    for start in range(0, len(new_ids), 65_536):
        stop = min(start + 65_536, len(new_ids))
        a, b = new.indptr[start], new.indptr[stop]
        origins = np.repeat(np.arange(start, stop), np.diff(new.indptr[start:stop + 1]))
        targets = new.indices[a:b]
        mask = valid[origins] & valid[targets]
        offsets = np.flatnonzero(mask)
        keys = positions[origins[mask]].astype(np.uint64) * stride + positions[targets[mask]].astype(np.uint64)
        indices = np.searchsorted(old_keys, keys)
        found = indices < len(old_keys)
        found[found] &= old_keys[indices[found]] == keys[found]
        result[a + offsets[found]] = old_classes[indices[found]]
        matched += int(found.sum())
    return result, matched


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous", type=Path)
    parser.add_argument("updated", type=Path)
    args = parser.parse_args()
    prior = args.previous / "data/processed"
    latest = args.updated / "data/processed"
    graph_name, nodes_name = "uttarakhand_osm_route_graph.npz", "uttarakhand_osm_route_nodes.npz"
    class_name = "uttarakhand_route_edge_terrain_only_classes.npy"
    old, new = load_npz(prior / graph_name), load_npz(latest / graph_name)
    with np.load(prior / nodes_name) as old_nodes, np.load(latest / nodes_name) as new_nodes:
        values, matched = remap(old, old_nodes["node_ids"], np.load(prior / class_name, mmap_mode="r"),
                                new, new_nodes["node_ids"])
    np.save(latest / class_name, values, allow_pickle=False)
    name = "data_sources/uttarakhand_road_exposure_terrain_only_manifest.json"
    manifest = json.loads((args.previous / name).read_text(encoding="utf-8"))
    manifest.update(directed_graph_edges=new.nnz, edges_with_mapped_class=int(np.count_nonzero(values)),
                    edges_retaining_prior_directed_osm_pair=matched, new_unknown_directed_edges=new.nnz-matched)
    (args.updated / name).write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(f"Matched directed edges: {matched:,}; new unknown edges: {new.nnz-matched:,}; total: {new.nnz:,}")


if __name__ == "__main__":
    main()
