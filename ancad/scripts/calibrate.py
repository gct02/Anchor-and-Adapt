import json
import pickle
from pathlib import Path
from typing import Any

import torch
from torch.nn.utils import clip_grad_norm_
from torch_geometric.data import HeteroData
from tqdm import tqdm

from ancad.data.graph import Graph, GRAPH_CONFIG_MAP
from ancad.estimator.dataset import HLSDataset
from ancad.estimator.model import QoRModel
from ancad.estimator.utils import get_loss_function, prepare_loader
from ancad.utils.constants import BENCHMARKS, METRIC_GROUPS
from ancad.utils.seeding import set_seed, SEED
from ancad.utils.train_eval import evaluate, export_eval_results


def parse_arguments() -> dict[str, Any]:
    import argparse

    parser = argparse.ArgumentParser(
        description="Calibrate pre-trained ensemble on the target kernel's anchor."
    )
    parser.add_argument("metric_group", type=str, choices=METRIC_GROUPS,
                        help="Target QoR metric group.")
    parser.add_argument("test-bench", type=str, choices=BENCHMARKS,
                        help="Held-out test benchmark.")
    parser.add_argument("-m", "--model-dir", type=str, default=None,
                        help="Pre-trained model directory.")
    parser.add_argument("-D", "--dataset", type=str, default=None,
                        help="Dataset root directory.")
    parser.add_argument("-o", "--out-dir", type=str, default=None,
                        help="Directory to save models and results.")
    parser.add_argument("-s", "--seed", type=int, default=SEED,
                        help="Random seed for reproducibility.")
    parser.add_argument("-e", "--epochs", type=int, default=30,
                        help="Number of fine-tuning epochs.")
    parser.add_argument("-b", "--batch-size", type=int, default=96,
                        help="Batch size for evaluation.")
    parser.add_argument("-L", "--loss-fn", type=str, default="huber",
                        choices=("huber", "l1", "mse", "rank"),
                        help="Loss function for training.")
    parser.add_argument("-l", "--learning-rate", type=float, default=1e-4,
                        help="AdamW learning rate.")
    parser.add_argument("-d", "--weight-decay", type=float, default=0.0,
                        help="AdamW weight decay.")
    parser.add_argument("-S", "--swa", action="store_true",
                        help="Fine-tune SWA ensemble model.")
    return vars(parser.parse_args())


def process_anchor(ds: HLSDataset, graph: Graph) -> HeteroData:
    data = ds.initialize_data(graph)
    if ds.use_log1p:
        data.y_abs = torch.expm1(data.y_anchor.clone())
    else:
        data.y_abs = torch.exp(data.y_anchor.clone())
    data.y = torch.zeros_like(data.y_abs)
    data.sol_idx = torch.tensor(0, dtype=torch.long).unsqueeze(0)
    return data


def main():
    args = parse_arguments()
    gp = args["metric_group"]
    tb = args["test_bench"]
    model_dir = Path(args["model_dir"] or f"ancad/models/pre_trained/{gp}/{tb}")
    ds_root = Path(args["dataset"] or f"ancad/dataset/{gp}")
    out_dir = Path(args["out_dir"] or f"ancad/models/quick_setup/{gp}/{tb}")
    seed = args["seed"]
    bs = args["batch_size"]
    epochs = args["epochs"]
    loss = args["loss_fn"]
    lr = args["learning_rate"]
    wd = args["weight_decay"]
    swa = args["swa"]

    set_seed(seed)

    with open(model_dir / "model_cfg.json") as f:
        model_cfg = json.load(f)

    out_dir.mkdir(exist_ok=True, parents=True)
    device = torch.device(
        "cuda:0" if torch.cuda.is_available() else "cpu"
    )
    graph_cfg = GRAPH_CONFIG_MAP[gp]
    model = QoRModel(graph_cfg, **model_cfg).to(device)

    if swa:
        model_paths = [model_dir / "model_swa.pt"]
    else:
        model_paths = []
        for path in model_dir.iterdir():
            if (path.name.startswith("model_") and path.name.endswith(".pt")
                and "swa" not in path.name):
                model_paths.append(path)
        model_paths = sorted(
            model_paths, key=lambda p: int(p.stem.replace("model_", ""))
        )

    anchor_path = ds_root / f"raw/{tb}/anchor_graph.pkl"
    with open(anchor_path, "rb") as f:
        graph = pickle.load(f)

    ds = HLSDataset(ds_root, graph_cfg)
    anchor_data = process_anchor(ds, graph).to(device)
    batch_dict = {
        nt: torch.zeros(x.size(0), dtype=torch.long, device=x.device) 
        for nt, x in anchor_data.x_dict.items()
    }
    loss_fn = get_loss_function(loss)

    ft_model_paths = []
    for path in model_paths:
        print(f"Fine-tuning {path}")

        model.reset_parameters()
        model.load_state_dict(
            torch.load(path, weights_only=False, map_location=device)
        )
        model.to(device)
        model.eval()

        trainable = []
        for n, p in model.named_parameters():
            if n.startswith("mlp.") and ".0." not in n:
                p.requires_grad  = True
                trainable.append(p)
            else:
                p.requires_grad = False

        optim = torch.optim.AdamW(trainable, lr=lr, weight_decay=wd)

        for _ in tqdm(range(epochs)):
            out = model(
                x_dict=anchor_data.x_dict,
                edge_index_dict=anchor_data.edge_index_dict,
                y_anchor=anchor_data.y_anchor,
                batch_dict=batch_dict,
                batch_size=1
            )
            loss = loss_fn(out, anchor_data.y)
            loss.backward()
            clip_grad_norm_(trainable, max_norm=1.0)
            optim.step()

        ft_model_paths.append(out_dir / path.name)
        torch.save(model.state_dict(), out_dir / path.name)

    with open("ancad/configs/fine_tuning_split.json") as f:
        test_sols = json.load(f)[tb]["test"]

    test_ld = prepare_loader(
        ds_root, graph_cfg, [tb], solutions={tb: test_sols},
        balanced=False, batch_size=bs, seed=seed,
        shuffle=False, drop_last=False, num_workers=4, pin_memory=True
    )
    rpt_dict = evaluate(model, test_ld, ft_model_paths)
    export_eval_results(rpt_dict, out_dir, tb)


if __name__ == "__main__":
    main()