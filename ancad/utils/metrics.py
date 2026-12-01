import numpy as np
import torch
from torch import Tensor
from scipy.stats import kendalltau

from ancad.utils.constants import AVAILABLE_RESOURCES


def compute_snru(
    util_dict: dict[str, Tensor], as_tensor: bool = True
) -> Tensor | list[float]:
    snru = None
    for m, avail in AVAILABLE_RESOURCES.items():
        if m not in util_dict:
            raise ValueError(f"Invalid 'util_dict': missing {m}.")
        util = torch.as_tensor(util_dict[m], dtype=torch.float32)
        if snru is None:
            snru = util / avail
        else:
            snru += util / avail
    if as_tensor: 
        return snru
    return snru.flatten().tolist()


def compute_tau(preds: list[float], targets: list[float]) -> float:
    if not preds or not targets:
        return None
    if len(np.unique(preds)) == 1 or len(np.unique(targets)) == 1:
        return None
    return kendalltau(preds, targets)[0]


def mape_loss(
    pred: Tensor, target: Tensor, 
    reduce: bool = True, as_pct: bool = True,
    eps: float = 1e-12
) -> Tensor:
    pred, target = map(torch.as_tensor, (pred, target))
    pred = pred.view_as(target)
    num = torch.abs(pred - target)
    denom = torch.clamp(torch.abs(target), min=eps)
    loss = num / denom
    if as_pct: loss *= 100
    if reduce: loss = torch.mean(loss)
    return loss


def smape_loss(    
    pred: Tensor, target: Tensor, 
    reduce: bool = True, as_pct: bool = True,
    eps: float = 1e-12
) -> Tensor:
    pred, target = map(torch.as_tensor, (pred, target))
    pred = pred.view_as(target)
    num = torch.abs(pred - target)
    denom = torch.clamp(
        (torch.abs(pred) + torch.abs(target)) / 2.0, min=eps
    )
    loss = num / denom
    if as_pct: loss *= 100
    if reduce: loss = torch.mean(loss)
    return loss

