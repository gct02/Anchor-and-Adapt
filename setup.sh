#!/usr/bin/env bash
# Environment setup for Anchor-and-Adapt.
set -euo pipefail

CUDA_VER="${1:-cu124}"

# --- Preconditions -------------------------------------------------------

if [ -z "${VIRTUAL_ENV:-}" ]; then
    echo "ERROR: no virtualenv active. Run:" >&2
    echo "    python3 -m venv .venv && source .venv/bin/activate" >&2
    exit 1
fi
echo "==> Using $VIRTUAL_ENV"

command -v git >/dev/null || { echo "ERROR: git not found" >&2; exit 1; }

# --- PyTorch -------------------------------------------------------------

echo "==> Installing PyTorch and PyG"
pip3 install torchvision torch==2.4.1 --index-url https://download.pytorch.org/whl/$CUDA_VER

pip3 install torch_geometric==2.6.1

pip3 install pyg_lib torch_scatter torch_sparse torch_cluster torch_spline_conv \
  -f https://data.pyg.org/whl/torch-2.4.0+${CUDA_VER}.html

echo "==> Verifying CUDA"
python3 - <<'PY'
import torch
print(f"torch {torch.__version__}, CUDA available: {torch.cuda.is_available()}")
if not torch.cuda.is_available():
    print("WARNING: CUDA not available.")
PY

# --- Project -------------------------------------------------------------

echo "==> Installing Anchor-and-Adapt and dev tools"
pip3 install -e ".[dev]"
