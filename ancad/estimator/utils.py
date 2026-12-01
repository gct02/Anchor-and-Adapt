from pathlib import Path
from typing import Any, Callable, Iterable

import torch
import torch.nn as nn
from torch.optim import Optimizer, AdamW
from torch.optim.lr_scheduler import CosineAnnealingWarmRestarts, LinearLR
import torch_geometric.nn as pyg_nn
from torch_geometric.loader import DataLoader

from ancad.data.graph import GraphConfig
from ancad.estimator.dataset import HLSDataset
from ancad.estimator.loss import GroupWiseRankingLoss
from ancad.estimator.sampler import BalancedBenchmarkSampler
from ancad.utils.constants import BENCHMARKS
from ancad.utils.seeding import seed_worker, SEED


def get_no_decay_param_names(model: nn.Module) -> set[str]:
    out = set()
    for module_name, module in model.named_modules():
        if (isinstance(module, (nn.LayerNorm, pyg_nn.LayerNorm))
            or "norm" in module_name):
            for param_name, _ in module.named_parameters():
                prefix = f"{module_name}." if module_name else ""
                out.add(f"{prefix}{param_name}")
    for param_name, _ in model.named_parameters():
        if param_name.endswith(".bias"):
            out.add(param_name)
    return out


def group_params_for_weight_decay(
    model: nn.Module, weight_decay: float
) -> list[dict[str, Any]]:
    """Exclude norms and biases from weight decay."""
    no_decay_names = get_no_decay_param_names(model)
    decay, no_decay = [], []
    for name, param in model.named_parameters():
        if param.requires_grad:
            if name in no_decay_names: 
                no_decay.append(param)
            else: 
                decay.append(param)
    return [
        {"params": decay, "weight_decay": weight_decay},
        {"params": no_decay, "weight_decay": 0.0}
    ]


def prepare_loader(
    dataset_root_dir: str | Path, 
    graph_cfg: GraphConfig,
    benchmarks: Iterable[str] | None = None,
    solutions: dict[str, Iterable[int]] | None = None,
    target_cps: Iterable[int] | None = None,
    batch_size: int | None = None,
    balanced: bool = False,
    shuffle: bool = False,
    drop_last: bool = False,
    num_workers: int = 4,
    pin_memory: bool = True,
    seed: int = SEED
) -> DataLoader:
    ds = HLSDataset(
        dataset_root_dir, graph_cfg,
        benchmarks=benchmarks, solutions=solutions,
        target_cps=target_cps
    )
    if batch_size is None:
        batch_size = len(ds)
        drop_last = False

    sampler = None
    if balanced and len(benchmarks) > 1:
        sampler = BalancedBenchmarkSampler(
            [data.bench_idx.item() for data in ds]
        )
        shuffle = False

    return DataLoader(
        ds, 
        batch_size=batch_size, 
        shuffle=shuffle,
        drop_last=drop_last, 
        num_workers=num_workers,
        pin_memory=pin_memory, 
        worker_init_fn=seed_worker, 
        generator=torch.Generator().manual_seed(seed),
        sampler=sampler
    )


def prepare_train_test_loaders(
    dataset_root_dir: str | Path, 
    graph_cfg: GraphConfig,
    test_bench: str,
    test_solutions: dict[str, Iterable[int]] | None = None,
    test_target_cps: Iterable[int] | None = None,
    train_solutions: dict[str, Iterable[int]] | None = None,
    train_target_cps: Iterable[int] | None = None,
    balanced: bool = True,
    batch_size: int = 64, 
    shuffle: bool = True,
    drop_last: bool = False,
    num_workers: int = 4, 
    pin_memory: bool = True,
    seed: int = SEED
) -> tuple[DataLoader, DataLoader]:
    HLSDataset(dataset_root_dir, graph_cfg)  # Pre-process

    train_benches = [b for b in BENCHMARKS if b != test_bench]

    train_loader = prepare_loader(
        dataset_root_dir, graph_cfg, 
        benchmarks=train_benches, solutions=train_solutions,
        target_cps=train_target_cps, seed=seed, 
        balanced=balanced, batch_size=batch_size, 
        shuffle=shuffle, drop_last=drop_last, 
        num_workers=num_workers, pin_memory=pin_memory,
    )
    test_loader = prepare_loader(
        dataset_root_dir, graph_cfg, 
        benchmarks=[test_bench], solutions=test_solutions,
        target_cps=test_target_cps, seed=seed, 
        balanced=False, batch_size=batch_size, 
        shuffle=False, drop_last=False, 
        num_workers=num_workers, pin_memory=pin_memory,
    )
    return train_loader, test_loader


def prepare_optim(
    model: nn.Module, 
    lr: float = 5e-4, 
    weight_decay: float = 5e-4
) -> AdamW:
    grouped_params = group_params_for_weight_decay(model, weight_decay)
    return AdamW(grouped_params, lr=lr)


def prepare_schedulers(
    train_loader: DataLoader,
    optim: Optimizer,
    cycle_epochs: int = 25,
    warmup_epochs: int | None = 5
) -> tuple[LinearLR, CosineAnnealingWarmRestarts] | CosineAnnealingWarmRestarts:
    annealing_steps = cycle_epochs * len(train_loader)
    cosine = CosineAnnealingWarmRestarts(optim, T_0=annealing_steps, T_mult=1)
    if warmup_epochs is None or warmup_epochs <= 0:
        return cosine
    warmup_steps = warmup_epochs * len(train_loader)
    warmup = LinearLR(
        optim, start_factor=0.1, end_factor=1.0, 
        total_iters=warmup_steps
    )
    return warmup, cosine


def get_loss_function(loss_type: str) -> nn.Module | Callable:
    if loss_type == "rank":
        return GroupWiseRankingLoss(margin=0.0, alpha=0.5, delta=1.0)
    if loss_type == "mse": 
        loss_fn = nn.MSELoss()
    elif loss_type == "l1": 
        loss_fn = nn.L1Loss()
    elif loss_type == "huber": 
        loss_fn = nn.HuberLoss(delta=1.0)
    else:
        raise ValueError(f"Unsupported loss function: {loss_type}")
    return lambda pred, target, group_ids=None: loss_fn(pred, target)


def get_layerwise_decay_params(
    model: nn.Module, 
    initial_lr: float = 5e-4, 
    weight_decay: float = 5e-4, 
    decay_rate: float = 0.8
) -> list[dict[str, Any]]:
    params, assigned = [], set()
    no_decay_names = get_no_decay_param_names(model)

    def add_param_groups(named_params, lr):
        decay_params, no_decay_params = [], []
        for n, p in named_params:
            if n in no_decay_names: 
                no_decay_params.append(p)
            else: 
                decay_params.append(p)
        if no_decay_params:
            params.append({
                "params": no_decay_params, 
                "lr": lr, "weight_decay": 0.0
            })
        if decay_params:
            params.append({
                "params": decay_params, 
                "lr": lr, "weight_decay": weight_decay
            })

    group_defs = [
        {"lr": initial_lr, "prefixes": ["mlp."]},
        {"lr": initial_lr * decay_rate, 
         "prefixes": ["global_att.", "convs_macro.", "norms_macro."]},
        {"lr": initial_lr * (decay_rate ** 2), 
         "prefixes": ["jk_micro_lin.", "jk_micro_norm."]}
    ]
    for i in range(1, model.n_layers_micro):
        layer_decay = decay_rate ** (model.n_layers_micro - i + 1)
        group_defs.append({
            "lr": initial_lr * layer_decay,
            "prefixes": [f"convs_micro.{i}.", f"norms_micro.{i}."]
        })

    # Assign parameters to their respective groups
    for gp_def in group_defs:
        named_params = []
        for n, p in model.named_parameters():
            if not p.requires_grad or n in assigned:
                continue
            if any(n.startswith(pfx) for pfx in gp_def["prefixes"]):
                named_params.append((n, p))
                assigned.add(n)
        add_param_groups(named_params, gp_def["lr"])

    remaining = [
        (n, p) for n, p in model.named_parameters() 
        if n not in assigned and p.requires_grad
    ]
    lowest_lr = initial_lr * (decay_rate ** model.n_layers_micro)
    add_param_groups(remaining, lowest_lr)

    return params
