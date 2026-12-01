import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Callable

import torch
import torch.nn as nn
from torch import Tensor
from torch.nn.utils import clip_grad_norm_
from torch.optim import Optimizer
from torch.optim.lr_scheduler import LRScheduler
from torch_geometric.data import HeteroData
from torch_geometric.loader import DataLoader
from tqdm import tqdm

from ancad.analysis.plot_eval import (
    plot_prediction_bars,
    plot_prediction_scatter
)
from ancad.estimator.model import QoRModel
from ancad.utils.constants import AREA_METRICS
from ancad.utils.metrics import compute_snru, compute_tau, smape_loss


@dataclass
class EvalReport:
    metric: str
    indices: Iterable[int]
    preds: Iterable[float]
    targets: Iterable[float]
    abs_errors: Iterable[float]
    avg_abs_error: float
    smapes: Iterable[float] | None
    avg_smape: float | None
    tau: float | None


@torch.no_grad()
def run_inference(
    model: QoRModel, 
    data: HeteroData,
    use_log1p: bool = False,
    zero_thresh: float = 0.5
) -> Tensor:
    model.eval()
    target_metrics = model.target_metrics
    device = next(model.parameters()).device
    data = data.to(device)
    out = model(
        x_dict=data.x_dict, 
        edge_index_dict=data.edge_index_dict, 
        y_anchor=data.y_anchor,
        batch_dict=data.batch_dict, 
        batch_size=data.num_graphs
    )
    out += data.y_anchor.view_as(out)
    pred = out.expm1() if use_log1p else out.exp()
    if any(m in AREA_METRICS for m in target_metrics):
        pred[pred <= zero_thresh] = 0.0
    return pred.view_as(data.y_abs)


@torch.no_grad()
def evaluate(
    model: QoRModel,
    loader: DataLoader,
    snapshot_paths: list[str] | None = None,
    zero_thresh: float = 0.5
) -> dict[str, EvalReport]:
    target_metrics = model.target_metrics
    log1p = loader.dataset.use_log1p
    device = next(model.parameters()).device
    preds_dict = {m: [] for m in target_metrics}
    targets_dict = {m: [] for m in target_metrics}
    indices = []
    
    for data in loader:
        data = data.to(device)
        target = data.y_abs
        indices.append(data.sol_idx)

        if snapshot_paths:
            pred = torch.zeros_like(target)
            for path in snapshot_paths:
                model.load_state_dict(torch.load(
                    path, map_location=device, weights_only=False
                ))
                model = model.to(device).eval()
                pred += run_inference(model, data, log1p, zero_thresh)
            pred /= len(snapshot_paths)
        else:
            pred = run_inference(model, data, log1p, zero_thresh)
        
        for i, m in enumerate(target_metrics):
            preds_dict[m].append(pred[:, i].view(-1, 1))
            targets_dict[m].append(target[:, i].view(-1, 1))

    indices = torch.cat(indices).flatten().tolist()

    eval_rpts: dict[str, EvalReport] = {}
    for m in target_metrics:
        preds_dict[m] = torch.cat(preds_dict[m])
        targets_dict[m] = torch.cat(targets_dict[m])
        preds, targets = preds_dict[m], targets_dict[m]
        abs_errors = torch.abs(targets - preds)

        if m in ("bram", "dsp"):
            smapes, avg_smape = None, None
        else:
            smapes = smape_loss(preds, targets, reduce=False)
            avg_smape = smapes.mean().item()
            smapes = smapes.flatten().tolist()

        pred_lst = preds.flatten().tolist()
        target_lst = targets.flatten().tolist()

        eval_rpts[m] = EvalReport(
            metric=m,
            indices=indices,
            preds=pred_lst,
            targets=target_lst,
            abs_errors=abs_errors.flatten().tolist(),
            avg_abs_error=abs_errors.mean().item(),
            smapes=smapes,
            avg_smape=avg_smape,
            tau=compute_tau(pred_lst, target_lst)
        )

    if all(m in AREA_METRICS for m in target_metrics):
        snru_preds = compute_snru(preds_dict)
        snru_targets = compute_snru(targets_dict)
        abs_errors = torch.abs(snru_targets - snru_preds)
        smapes = smape_loss(snru_preds, snru_targets, reduce=False)

        snru_pred_lst = snru_preds.flatten().tolist()
        snru_target_lst = snru_targets.flatten().tolist()

        eval_rpts["snru"] = EvalReport(
            metric="snru",
            indices=indices,
            preds=snru_pred_lst,
            targets=snru_target_lst,
            abs_errors=abs_errors.flatten().tolist(),
            avg_abs_error=abs_errors.mean().item(),
            smapes=smapes.flatten().tolist(),
            avg_smape=smapes.mean().item(),
            tau=compute_tau(snru_pred_lst, snru_target_lst)
        )
    return eval_rpts


def train_epoch(
    model: nn.Module, 
    loader: DataLoader, 
    loss_fn: nn.Module | Callable, 
    optim: Optimizer, 
    scheduler: LRScheduler
):
    model.train()
    device = next(model.parameters()).device
    for data in loader:
        optim.zero_grad()
        data = data.to(device)
        out = model(
            x_dict=data.x_dict, 
            edge_index_dict=data.edge_index_dict, 
            y_anchor=data.y_anchor,
            batch_dict=data.batch_dict, 
            batch_size=data.num_graphs
        )
        loss = loss_fn(out, data.y, data.bench_idx)
        loss.backward()
        clip_grad_norm_(model.parameters(), max_norm=1.0)
        optim.step()
        scheduler.step()


def train_and_eval(
    model: nn.Module, 
    train_loader: DataLoader, 
    test_loader: DataLoader,
    loss_fn: nn.Module | Callable, 
    optim: Optimizer, 
    out_dir: Path,
    scheduler: LRScheduler,
    warmup_scheduler: LRScheduler | None = None,
    warmup_epochs: int = 5,
    n_cycles: int = 3,
    cycle_epochs: int = 25
) -> dict[str, EvalReport]:
    out_dir = Path(out_dir)
    snap_dir = out_dir / "snapshots"
    snap_dir.mkdir(exist_ok=True)

    if warmup_epochs > 0 and warmup_scheduler is not None:
        print(f"Warming up ({warmup_epochs} epochs)...")
        for _ in range(warmup_epochs):
            train_epoch(
                model, train_loader, loss_fn, optim, warmup_scheduler
            )

    snap_paths = []
    for cycle in range(n_cycles):
        print(f"Cycle {cycle + 1}/{n_cycles}:")
        for _ in tqdm(range(cycle_epochs)):
            train_epoch(model, train_loader, loss_fn, optim, scheduler)
        snap_path = out_dir / f"model_{cycle}.pt"
        torch.save(model.state_dict(), snap_path)
        snap_paths.append(snap_path)

    print("Evaluating ensemble...")
    rpts = evaluate(model, test_loader, snap_paths)
    test_bench = test_loader.dataset.benchmarks[0]
    export_eval_results(rpts, out_dir, test_bench)

    return rpts


def export_eval_results(
    rpt_dict: dict[str, EvalReport], 
    out_dir: Path,
    test_bench: str
):
    out_dir = Path(out_dir)
    with open(out_dir / f"eval_rpt.json", "w") as f:
        json.dump(
            {m: asdict(rpt) for m, rpt in rpt_dict.items()}, f, indent=2
        )
    for m, rpt in rpt_dict.items():
        barplot_path = out_dir / f"{m}_barplot.pdf"
        scatter_path = out_dir / f"{m}_scatter.pdf"
        plot_prediction_bars(rpt, test_bench, barplot_path)
        plot_prediction_scatter(rpt, test_bench, scatter_path)
