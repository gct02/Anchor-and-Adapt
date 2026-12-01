import copy
import json
import math
import pickle
import shutil
from pathlib import Path
from typing import Any, Iterable

import torch
from torch_geometric.data import Dataset, HeteroData

from ancad.data.graph import Graph, GraphConfig, GRAPH_CONFIG_MAP
from ancad.utils.constants import (
    BENCHMARKS, DEFAULT_TARGET_CP, FEATURES_TO_LOG_SCALE
)


class HLSDataset(Dataset):
    def __init__(
        self,
        root: str | Path,
        graph_cfg: GraphConfig,
        benchmarks: Iterable[str] | None = None,
        solutions: dict[str, Iterable[int]] | None = None,
        target_cps: Iterable[int] | None = None,
        **kwargs
    ):
        self.root = root or self.default_root
        self.benchmarks = benchmarks or BENCHMARKS
        self.metric_group = graph_cfg.metric_group
        self.target_metrics = graph_cfg.target_metrics
        self.node_types = graph_cfg.node_types
        self.edge_types = graph_cfg.edge_types
        self.node_dim_dict = copy.deepcopy(graph_cfg.node_dim_dict)
        self.directive_feat_index_map = copy.deepcopy(
            graph_cfg.directive_feat_index_map
        )
        self.use_log1p = graph_cfg.metric_group in ("area", "mtl")

        super().__init__(self.root, **kwargs)

        manifest_path = Path(self.processed_dir) / "manifest.json"
        if not manifest_path.exists():
            raise RuntimeError("Dataset manifest not found.")
        
        with open(manifest_path) as f:
            self.manifest: dict[int, dict[str, Any]] = json.load(f)

        self.valid_indices = []
        for idx, info in self.manifest.items():
            bench, sol = info["benchmark"], int(info["sol_idx"])
            if bench not in self.benchmarks:
                continue
            if solutions is None or sol in solutions.get(bench, []):
                cp = int(info.get("target_cp", 8))
                if target_cps is None or cp in target_cps:
                    self.valid_indices.append(int(idx))

    @property
    def raw_file_names(self):
        return []
    
    @property
    def processed_file_names(self):
        return ["manifest.json"]

    def len(self):
        return len(self.valid_indices)

    def get(self, idx):
        real_idx = self.valid_indices[idx]
        return torch.load(
            Path(self.processed_dir) / f"data_{real_idx}.pt",
            weights_only=False
        )
    
    def process(self):
        raw_dir = Path(self.raw_dir)
        if not raw_dir.is_dir():
            raise FileNotFoundError("Raw dataset directory not found.")
        
        processed_dir = Path(self.processed_dir)
        if processed_dir.is_dir():
            shutil.rmtree(processed_dir)
        processed_dir.mkdir()

        idx, manifest = 0, {}

        for bench_dir in raw_dir.iterdir():
            bench = bench_dir.name
            if not bench_dir.is_dir() or bench not in BENCHMARKS:
                continue

            try:
                with open(bench_dir / "anchor_graph.pkl", "rb") as f:
                    graph: Graph = pickle.load(f)
            except:
                graph = Graph(GRAPH_CONFIG_MAP[self.metric_group], bench)

            data = self.initialize_data(graph)

            for sol_dir in bench_dir.iterdir():
                sol = sol_dir.name
                if (not sol_dir.is_dir() 
                    or not sol.startswith("solution")):
                    continue

                with open(sol_dir / "metrics.json") as f:
                    targets = json.load(f)

                targets = {m: targets.get(m, -1) for m in self.target_metrics}
                if any(v < 0 for v in targets.values()):
                    continue

                with open(sol_dir / "directive_features.json") as f:
                    dct_feats = json.load(f)

                target_cp = int(dct_feats.get("target_cp", 8))
                if "directives" in dct_feats: 
                    dct_feats = dct_feats["directives"]

                if "_" in sol: sol = sol.split("_")[0]
                sol_idx = int(sol.split("solution")[-1])
                out_path = processed_dir / f"data_{idx}.pt"

                self.update_data(
                    data, graph, dct_feats, targets, sol_idx, 
                    target_cp=target_cp, output_path=out_path
                )
                manifest[idx] = {
                    "benchmark": bench, 
                    "sol_idx": sol_idx, 
                    "target_cp": target_cp
                }
                idx += 1

        with open(processed_dir / "manifest.json", "w") as f:
            json.dump(manifest, f)
                
        print(f"Processing complete. Saved {idx} samples.")

    def initialize_data(self, graph: Graph) -> HeteroData:
        x_dict = {nt: [] for nt in self.node_types}
        for n in graph.sorted_node_ids:
            node = graph.nodes[n]
            x_dict[node.type].append(node.get_feature_tensor())

        index_map = graph.node_index_map
        edge_index_dict = {et: [] for et in self.edge_types}
        for edge in graph.edges.values():
            src = index_map.get(edge.type[0], {}).get(edge.src)
            dst = index_map.get(edge.type[2], {}).get(edge.dst)
            if src is not None and dst is not None:
                edge_index_dict[edge.type].append((src, dst))

        data = HeteroData()
        for nt, x in x_dict.items():
            if len(x) > 0:
                data[nt].x = torch.stack(x, dim=0)
            else:
                data[nt].x = torch.empty((0, self.node_dim_dict[nt]))

        for et, edge_index in edge_index_dict.items():
            if len(edge_index) > 0:
                src, dst = zip(*edge_index)
                src = torch.tensor(src, dtype=torch.long)
                dst = torch.tensor(dst, dtype=torch.long)
                data[et].edge_index = torch.stack([src, dst], dim=0)
            else:
                data[et].edge_index = torch.empty((2, 0), dtype=torch.long)

        y_anchor = torch.tensor(
            [float(graph.anchor_metrics[m]) for m in self.target_metrics],
            dtype=torch.float32
        ).unsqueeze(0)
        data.y_anchor = (y_anchor.log1p() if self.use_log1p 
                         else y_anchor.log())

        data.bench_idx = torch.tensor(
            BENCHMARKS.index(graph.benchmark), dtype=torch.long
        ).unsqueeze(0)
        return data

    def update_data(
        self,
        data: HeteroData,
        graph: Graph,
        directive_feats: dict[str, dict[str, float]],
        targets_dict: dict[str, float],
        sol_idx: int,
        target_cp: int = 8,
        output_path: str | Path | None = None
    ) -> HeteroData:
        new_data = data.clone()
        new_data.sol_idx = torch.tensor(
            sol_idx, dtype=torch.long
        ).unsqueeze(0)

        for n, feats in directive_feats.items():
            if n not in graph.nodes: continue
            nt = graph.nodes[n].type
            index_map = self.directive_feat_index_map[nt]
            i = graph.node_index_map[nt][n]
            for k, v in feats.items():
                if k not in index_map: continue
                j = index_map[k]
                v = float(v)
                if k in FEATURES_TO_LOG_SCALE: 
                    v = math.log1p(v)
                new_data[nt].x[i, j] = v

        new_data.y_abs = torch.tensor(
            [float(targets_dict[m]) for m in self.target_metrics],
            dtype=torch.float32
        ).unsqueeze(0)

        y = new_data.y_abs.detach().clone()
        new_data.y = ((y.log1p() if self.use_log1p else y.log()) 
                      - new_data.y_anchor)

        new_data.cp_delta = torch.tensor(
            [math.log(float(target_cp)) - math.log(DEFAULT_TARGET_CP)], 
            dtype=torch.float32
        ).unsqueeze(0)

        if output_path is not None:
            torch.save(new_data, output_path)
        return new_data

