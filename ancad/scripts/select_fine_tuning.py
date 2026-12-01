from typing import Any, Iterable

import numpy as np
import torch
from numpy.typing import NDArray
from sklearn.decomposition import PCA
from sklearn.cluster import KMeans
from torch_geometric.loader import DataLoader

from ancad.estimator.model import QoRModel
from ancad.utils.seeding import SEED


def _cluster_solutions(
    X: NDArray[np.float32], 
    indices: Iterable[int], 
    n_clusters: int, 
    seed: int = SEED
) -> dict[int, list[int]]:
    pca = PCA(n_components=0.9)
    X_pca = pca.fit_transform(X)
    model = KMeans(n_clusters=n_clusters, random_state=seed)
    clusters = model.fit_predict(X_pca)
    out_dict = {}
    for c in range(model.n_clusters):
        idx = np.where(clusters == c)[0]
        center = model.cluster_centers_[c]
        closest = np.argmin(np.linalg.norm(X_pca[idx] - center, axis=1))
        out_dict[c] = indices[idx[closest]]
    return list(out_dict.values())[:n_clusters]


@torch.no_grad()
def select_solutions(
    model: QoRModel,
    loader: DataLoader,
    last_base: int,
    n_base: int = 5,
    n_complex: int = 4,
    seed: int = SEED
) -> dict[str, list[int]]:
    model.eval()
    device = next(model.parameters()).device
    embs_b, indices_b = [], []
    embs_c, indices_c = [], []
    all_indices = []

    for data in loader:
        data = data.to(device)
        _, embs = model(
            x_dict=data.x_dict, 
            edge_index_dict=data.edge_index_dict, 
            y_anchor=data.y_anchor,
            batch_dict=data.batch_dict,
            batch_size=data.num_graphs,
            return_embedding=True
        )
        for i in range(data.sol_idx.size(0)):
            emb = embs[i].view(1, -1).detach().cpu().numpy()
            idx = data.sol_idx[i].item()
            all_indices.append(idx)
            if idx > last_base:
                embs_c.append(emb)
                indices_c.append(idx)
            else:
                embs_b.append(emb)
                indices_b.append(idx)

    X_b = np.concatenate(embs_b, axis=0)
    X_c = np.concatenate(embs_c, axis=0)
    sel_b = _cluster_solutions(X_b, indices_b, n_base, seed)
    sel_c = _cluster_solutions(X_c, indices_c, n_complex, seed)
    train_sols = sel_b + sel_c
    test_sols = [s for s in all_indices if s not in train_sols]
    return {"train": train_sols, "test": test_sols}


def parse_arguments() -> dict[str, Any]:
    import argparse

    parser = argparse.ArgumentParser(description='Select solutions for fine-tuning.')

    parser.add_argument('-b', '--batch-size', type=int, default=32, 
                        help='The batch size for inference. Default: 32.')
    parser.add_argument("-s", "--seed", type=int, default=SEED,
                        help="Random seed for reproducibility.")
    parser.add_argument("-o", "--out-path", type=str, default="ancad/configs/fine_tuning_split.json",
                        help="Output filepath.")
    parser.add_argument('--n-base', type=int, default=5,
                        help='Number of base (single directive) solutions.')
    parser.add_argument('--n-complex', type=int, default=4,
                        help='Number of complex (multiple directives) solutions.')
    return vars(parser.parse_args())


def main():
    import json
    from ancad.estimator.utils import prepare_loader
    from ancad.data.graph import GRAPH_CONFIG_MAP
    from ancad.utils.constants import BENCHMARKS, BENCHMARK_INFO_PATH
    from ancad.utils.seeding import set_seed

    args = parse_arguments()
    n_base = args["n_base"]
    n_complex = args["n_complex"]
    out_path = args["out_path"]
    batch_size = args["batch_size"]
    seed = args["seed"]
    set_seed(seed)

    with open(BENCHMARK_INFO_PATH) as f:
        bench_info_dict = json.load(f)

    with open("ancad/configs/model_cfg.json") as f:
        model_cfg = json.load(f)["mtl"]
    graph_cfg = GRAPH_CONFIG_MAP["mtl"]

    device = torch.device(
        "cuda:0" if torch.cuda.is_available() else "cpu"
    )
    model = QoRModel(graph_cfg=graph_cfg, **model_cfg)

    out_dict = {}
    for bench in BENCHMARKS:
        model_path = f"ancad/models/pre_trained/mtl/{bench}/model_1.pt"
        model.load_state_dict(torch.load(
            model_path, map_location=device, weights_only=False
        ))
        model.to(device)

        loader = prepare_loader(
            "ancad/dataset/mtl", graph_cfg, [bench],
            batch_size=batch_size, seed=seed,
            balanced=False, shuffle=False, drop_last=False,
            num_workers=4, pin_memory=True
        )
        last_base = bench_info_dict[bench]["last_base_index"]

        out_dict[bench] = select_solutions(
            model, loader, last_base, n_base, n_complex, seed
        )

    with open(out_path, "w") as f:
        json.dump(out_dict, f, indent=2)


if __name__ == "__main__":
    main()