import json
from pathlib import Path
from typing import Any

import torch

from ancad.data.graph import GRAPH_CONFIG_MAP
from ancad.estimator.model import QoRModel
from ancad.estimator.utils import (
    get_loss_function,
    prepare_optim,
    prepare_schedulers,
    prepare_train_test_loaders
)
from ancad.utils.constants import BENCHMARKS, METRIC_GROUPS
from ancad.utils.seeding import set_seed, SEED
from ancad.utils.train_eval import train_and_eval


def parse_arguments() -> dict[str, Any]:
    import argparse

    parser = argparse.ArgumentParser(description="Pre-train a QoR estimator.")

    parser.add_argument("metric_group", type=str, choices=METRIC_GROUPS,
                        help="Target QoR metric group.")
    parser.add_argument("test-bench", type=str, choices=BENCHMARKS,
                        help="Held-out test benchmark.")
    parser.add_argument("-C", "--model-cfg", type=str, default=None,
                        help="Path to model configuration file.")
    parser.add_argument("-D", "--dataset", type=str, default=None,
                        help="Dataset root directory.")
    parser.add_argument("-o", "--out-dir", type=str, default=None,
                        help="Directory to save models and results.")
    parser.add_argument("-s", "--seed", type=int, default=SEED,
                        help="Random seed for reproducibility.")
    parser.add_argument("-b", "--batch-size", type=int, default=96,
                        help="Batch size for training and evaluation.")
    parser.add_argument("-L", "--loss-fn", type=str, default="huber",
                        choices=("huber", "l1", "mse", "rank"),
                        help="Loss function for training.")
    parser.add_argument("-l", "--learning-rate", type=float, default=5e-4,
                        help="AdamW learning rate.")
    parser.add_argument("-d", "--weight-decay", type=float, default=5e-4,
                        help="AdamW weight decay.")
    parser.add_argument("-w", "--warmup-epochs", type=int, default=5,
                        help="Number of warm-up epochs.")
    parser.add_argument("-c", "--n-cycles", type=int, default=3,
                        help="Number of training cycles.")
    parser.add_argument("-e", "--epochs-per-cycle", type=int, default=25,
                        help="Number of epochs per training cycle.")
    return vars(parser.parse_args())


def main():
    args = parse_arguments()
    gp = args["metric_group"]
    tb = args["test_bench"]
    cfg_path = Path(args["config"] or "ancad/configs/model_cfg.json")
    ds_root = Path(args["dataset"] or f"ancad/dataset/{gp}")
    out_dir = Path(args["out_dir"] or f"ancad/models/pre_trained/{gp}/{tb}")
    seed = args["seed"]
    bs = args["batch_size"]
    loss = args["loss_fn"]
    lr = args["learning_rate"]
    wd = args["weight_decay"]
    warmup_epochs = args["warmup_epochs"]
    n_cycles = args["n_cycles"]
    cycle_epochs = args["epochs_per_cycle"]

    set_seed(seed)

    with open(cfg_path) as f:
        model_cfg = json.load(f)
        if gp in model_cfg: model_cfg = model_cfg[gp]

    with open("ancad/configs/fine_tuning_split.json") as f:
        test_sols = json.load(f)[tb]["test"]
    
    out_dir.mkdir(exist_ok=True, parents=True)
    with open(out_dir / "model_cfg.json", "w") as f:
        json.dump(model_cfg, f, indent=2)

    device = torch.device(
        "cuda:0" if torch.cuda.is_available() else "cpu"
    )
    graph_cfg = GRAPH_CONFIG_MAP[gp]
    model = QoRModel(graph_cfg, **model_cfg).to(device)

    train_ld, test_ld = prepare_train_test_loaders(
        ds_root, graph_cfg, tb, test_solutions={tb: test_sols},
        balanced=True, batch_size=bs, seed=seed
    )
    loss_fn = get_loss_function(loss)

    optim = prepare_optim(model, lr, wd)
    warmup_sched, cosine_sched = prepare_schedulers(
        train_ld, optim, 
        cycle_epochs=cycle_epochs, 
        warmup_epochs=warmup_epochs
    )
    train_and_eval(
        model, train_ld, test_ld, loss_fn, optim, out_dir, 
        scheduler=cosine_sched, warmup_scheduler=warmup_sched, 
        warmup_epochs=warmup_epochs, n_cycles=n_cycles, 
        cycle_epochs=cycle_epochs
    )


if __name__ == "__main__":
    main()