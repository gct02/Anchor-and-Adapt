import json
import pickle
from pathlib import Path
from typing import Any

from ancad.data.graph import Graph, GRAPH_CONFIG_MAP
from ancad.utils.constants import (
    BENCHMARKS,
    EXTENDED_METRICS,
    METRIC_GROUPS
)
from ancad.utils.parsers import (
    extract_metrics,
    export_directives_as_tcl,
    parse_tcl_directives
)


def parse_arguments() -> dict[str, Any]:
    import argparse

    parser = argparse.ArgumentParser(
        description="Process dataset for each target QoR metric."
    )
    parser.add_argument("source_dataset", type=str, 
                        help="Source dataset directory.")
    parser.add_argument("-o", "--out-dir", type=str, default="ancad/dataset",
                        help="Output directory for processed data.")
    return vars(parser.parse_args())


def main():
    args = parse_arguments()
    src_dir = Path(args["source_dataset"])
    out_dir = Path(args["out_dir"])

    out_dir.mkdir(parents=True, exist_ok=True)

    for gp in METRIC_GROUPS:
        out_dir_gp = out_dir / f"{gp}/raw"
        out_dir_gp.mkdir(parents=True, exist_ok=True)

        for bench in BENCHMARKS:
            src_dir_bench = src_dir / bench
            out_dir_bench = out_dir_gp / bench
            out_dir_bench.mkdir(exist_ok=True)

            graph = Graph(GRAPH_CONFIG_MAP[gp], bench)
            with open(out_dir_bench / "anchor_graph.pkl", "wb") as f:
                pickle.dump(graph, f)

            with open(out_dir_bench / "anchor_metrics.json", "w") as f:
                json.dump(graph.anchor_metrics, f, indent=2)

            n_processed = 0
            for sol_dir in src_dir_bench.iterdir():
                sol = sol_dir.name
                if (not sol_dir.is_dir() or not sol.startswith("solution")
                    or sol == "solution0"):
                    continue
                try:
                    metrics = extract_metrics(sol_dir)
                    assert all(metrics.get(m, -1) >= 0 for m in EXTENDED_METRICS)
                except:
                    continue
                dct_tcl = sol_dir / "directives.tcl"
                if not dct_tcl.exists():
                    data_json = sol_dir / f"{sol}_data.json"
                    if not data_json.exists():
                        continue
                    export_directives_as_tcl(data_json, dct_tcl)

                dcts = parse_tcl_directives(dct_tcl)
                if any(dct.get("directive") == "dataflow" for dct in dcts):
                    continue

                out_dir_sol = out_dir_bench / sol
                out_dir_sol.mkdir(exist_ok=True)

                with open(out_dir_sol / "metrics.json", "w") as f:
                    json.dump(metrics, f, indent=2)

                dct_feats = graph.get_directive_features(
                    dcts, log_path=sol_dir / f"{sol}.log"
                )
                with open(out_dir_sol / "directive_features.json", "w") as f:
                    json.dump(dct_feats, f, indent=2)
                n_processed += 1

            print(f"Processed {n_processed} solutions for {bench}")


if __name__ == "__main__":
    main()
    