from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns

_METRIC_NAME_MAP = {
    "cc": "Clock Cycles",
    "achieved_clk": "Clock Period",
    "dynamic_power": "Dynamic Power",
    "bram": "BRAM",
    "dsp": "DSP",
    "ff": "FF",
    "lut": "LUT",
    "snru": "SNRU",
    "latency": "Latency",
    "energy": "Energy",
    "edp": "EDP"
}

class EvalReport:
    pass


def plot_prediction_bars(
    rpt: EvalReport,
    benchmark: str, 
    out_path: str | Path | None = None,
    sort_by_error: bool = True
):
    """Plot instance-level predictions and errors."""
    if rpt.smapes is None:
        errors = rpt.abs_errors
        avg_error = rpt.avg_abs_error
        error_metric = "MAE"
    else:
        errors = rpt.smapes
        avg_error = rpt.avg_smape
        error_metric = "SMAPE"

    df = pd.DataFrame({
        "index": rpt.indices,
        "target": rpt.targets,
        "pred": rpt.preds,
        "error": errors
    })

    if sort_by_error:
        df = df.sort_values(by=["error"], ascending=True, ignore_index=True)

    _, ax = plt.subplots(figsize=(16, 8), dpi=350)
    sns.set_style("whitegrid")

    x = np.arange(len(rpt.indices))
    ax.bar(x, df["target"], color="blue", alpha=0.5, label="Targets")
    ax.bar(x, df["pred"], color="darkorange", alpha=0.5, label="Predictions")

    max_val = max(df["target"].max(), df["pred"].max(), 1e-4)
    ax.set_ylim(0, max_val * 1.2)
    ax.set_xlim(x[0] - 1, x[-1] + 1)

    for i, row in df.iterrows():
        p, t, r = row["pred"], row["target"], row["error"]
        ax.text(i, max(p, t) + 0.005 * max_val, f"{r:.2f}%", 
                rotation=90, alpha=0.9, fontsize=4, ha="center")

    ax.grid(axis="y", linestyle="--", alpha=0.7)
    ax.set_xticks(x)
    ax.set_xticklabels(df["index"], rotation=90, alpha=0.9,
                       fontsize=3.5, ha="center", va="top")

    tau_fmt = f"{rpt.tau:.4f}" if rpt.tau is not None else "-"
    if error_metric == "SMAPE":
        ax.text(0.1, 0.95, f"SMAPE: {avg_error:.2f}%\n\u03c4: {tau_fmt}", 
                transform=ax.transAxes, fontsize=11, ha="left")
    else:
        ax.text(0.1, 0.95, f"MAE: {avg_error:.3f}\n\u03c4: {tau_fmt}", 
                transform=ax.transAxes, fontsize=11, ha="left")

    metric = _METRIC_NAME_MAP.get(rpt.metric, rpt.metric.upper())
    ax.set_title(f"{metric} predictions on {benchmark}", fontsize=14)
    ax.set_xlabel("Solution Index", fontsize=12)
    ax.set_ylabel(metric, fontsize=12)
    ax.legend()

    plt.tight_layout()
    if out_path is not None:
        plt.savefig(out_path, bbox_inches="tight", dpi=350)
    else:
        plt.show()
    plt.close()


def plot_prediction_scatter(
    rpt: EvalReport,
    benchmark: str, 
    out_path: str | Path | None = None
):
    """Scatter plot of target vs predicted values."""
    targets, preds = rpt.targets, rpt.preds
    max_val = max(max(targets), max(preds))
    min_val = min(min(targets), min(preds))

    if len(np.unique(preds)) > 1 and len(np.unique(targets)) > 1:
        corr = np.corrcoef(targets, preds)[0, 1]
        corr_fmt = f"{corr:.4f}"
    else:
        corr, corr_fmt = None, "-"

    plt.figure(figsize=(10, 10), dpi=200)
    sns.set_style("whitegrid")

    # Reference line for perfect prediction
    plt.plot([min_val, max_val], [min_val, max_val], "r--", 
             label="Reference", alpha=0.7)
    # Regression line
    sns.regplot(x=targets, y=preds, scatter=False, color="blue", 
                label="Trend Line")
    # Scatter plot
    sns.scatterplot(x=targets, y=preds, alpha=0.6, edgecolor="w", 
                    label="Predictions")

    plt.text(min_val*1.05, max(1e-4, max_val)*0.9, f"R: {corr_fmt}", 
             bbox=dict(facecolor="white", alpha=0.8))

    metric = _METRIC_NAME_MAP.get(rpt.metric, rpt.metric.upper())
    
    plt.title(f"{metric} predictions on {benchmark}", fontsize=14)
    plt.xlabel("Targets", fontsize=12)
    plt.ylabel("Predictions", fontsize=12)
    plt.legend()

    plt.tight_layout()
    if out_path is not None:
        plt.savefig(out_path, bbox_inches="tight", dpi=350)
    else:
        plt.show()
    plt.close()