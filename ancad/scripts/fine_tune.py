import json
from pathlib import Path
from typing import Any

import torch
from torch.nn.utils import clip_grad_norm_
from tqdm import tqdm

from ancad.data.graph import GRAPH_CONFIG_MAP
from ancad.estimator.model import QoRModel
from ancad.estimator.utils import (
    get_layerwise_decay_params,
    get_loss_function,
    prepare_loader
)
from ancad.utils.constants import BENCHMARKS, METRIC_GROUPS
from ancad.utils.seeding import set_seed, SEED
from ancad.utils.train_eval import evaluate, export_eval_results


def parse_arguments() -> dict[str, Any]:
    import argparse

    parser = argparse.ArgumentParser(
        description="Fine-tune a pre-trained ensemble for a target kernel."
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
    parser.add_argument("-e", "--epochs", type=int, default=100,
                        help="Number of fine-tuning epochs.")
    parser.add_argument("-b", "--batch-size", type=int, default=96,
                        help="Batch size for evaluation.")
    parser.add_argument("-L", "--loss-fn", type=str, default="huber",
                        choices=("huber", "l1", "mse", "rank"),
                        help="Loss function for training.")
    parser.add_argument("-l", "--learning-rate", type=float, default=5e-4,
                        help="AdamW learning rate.")
    parser.add_argument("-d", "--weight-decay", type=float, default=5e-4,
                        help="AdamW weight decay.")
    parser.add_argument("-r", "--decay-rate", type=float, default=0.8,
                        help="Decay rate for the learning rate.")
    parser.add_argument("-S", "--swa", action="store_true",
                        help="Fine-tune SWA ensemble model.")
    return vars(parser.parse_args())


def main():
    args = parse_arguments()
    gp = args["metric_group"]
    tb = args["test_bench"]
    model_dir = Path(args["model_dir"] or f"ancad/models/pre_trained/{gp}/{tb}")
    ds_root = Path(args["dataset"] or f"ancad/dataset/{gp}")
    out_dir = Path(args["out_dir"] or f"ancad/models/fine_tuned/{gp}/{tb}")
    seed = args["seed"]
    bs = args["batch_size"]
    epochs = args["epochs"]
    loss = args["loss_fn"]
    lr = args["learning_rate"]
    wd = args["weight_decay"]
    dr = args["decay_rate"]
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

    with open("ancad/configs/fine_tuning_split.json") as f:
        ft_split = json.load(f)[tb]

    train_ld = prepare_loader(
        ds_root, graph_cfg, [tb], solutions={tb: ft_split["train"]},
        balanced=False, batch_size=None, seed=seed,
        shuffle=True, drop_last=False, num_workers=4, pin_memory=True
    )
    test_ld = prepare_loader(
        ds_root, graph_cfg, [tb], solutions={tb: ft_split["test"]},
        balanced=False, batch_size=bs, seed=seed,
        shuffle=False, drop_last=False, num_workers=4, pin_memory=True
    )

    loss_fn = get_loss_function(loss)
    freeze = ("proj_lin.", "proj_norm.", "convs_micro.0", "norms_micro.0")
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
            if any(n.startswith(pfx) for pfx in freeze):
                p.requires_grad = False
            else:
                p.requires_grad = True
                trainable.append(p)

        optim = torch.optim.AdamW(
            get_layerwise_decay_params(model, lr, wd, dr)
        )
        for _ in tqdm(range(epochs)):
            for data in train_ld:
                optim.zero_grad()
                data = data.to(device)
                out = model(
                    x_dict=data.x_dict, 
                    edge_index_dict=data.edge_index_dict, 
                    y_anchor=data.y_anchor,
                    batch_dict=data.batch_dict,
                    batch_size=data.num_graphs
                )
                loss = loss_fn(out, data.y)
                loss.backward()
                clip_grad_norm_(trainable, max_norm=1.0)
                optim.step()

        ft_model_paths.append(out_dir / path.name)
        torch.save(model.state_dict(), out_dir / path.name)

    rpt_dict = evaluate(model, test_ld, ft_model_paths)
    export_eval_results(rpt_dict, out_dir, tb)


if __name__ == "__main__":
    main()