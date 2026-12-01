# Anchor-and-Adapt

[![Python 3.8+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![PyTorch](https://img.shields.io/badge/PyTorch-%23EE4C2C.svg?logo=PyTorch&logoColor=white)](https://pytorch.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

This is the official implementation of Anchor-and-Adapt, a flexible and scalable predictive framework for high-level synthesis design space exploration.

## Overview

Graph Neural Networks (GNNs) have emerged as powerful tools for guiding design space exploration (DSE) in high-level synthesis (HLS), yielding significantly more robust and accurate Quality of Results (QoR) predictions compared to traditional machine learning models. However, existing GNN-based methods either rely solely on high-level data (pre-HLS) or require executing the HLS for every design point (post-HLS). This forces a critical trade-off between accuracy and efficiency: pre-HLS methods are fast but often innacurate, and post-HLS methods are highly accurate but face a restrictive recurring cost of running the HLS per-point.

Anchor-and-Adapt introduces a novel strategy to balance this trade-off, providing the fidelity of post-HLS methods with negligible recurring costs. Our approach achieves this balance by learning the QoR delta relative to a pre-implemented reference design. For a given target design, an unoptimized baseline design (the _anchor instance_) is implemented once and used to seed a design graph with rich, post-implementation data. A heterogeneous GNN is trained to predict the QoR delta caused by applying new optimization directives to this anchor, enabling rapid and high-fidelity predictions without executing any synthesis on new points.

Moreover, Anchor-and-Adapt offers two modes of operation: a _quick-setup_ mode, that requires only the anchor (one implementation run), and a _fine-tuned_ mode, that specializes the model for a target kernel via few-shot fine-tuning on a small set of implemented designs (requires additional implementation runs).

## Installation

### Dependencies

- Python 3.10+
- PyTorch
- PyTorch Geometric
- LLVM 14
- CMake 3.13.4+

### Setup

First, clone this repository:

```bash
git clone https://github.com/gct02/Anchor-and-Adapt.git
```

Create and activate a virtual environment:

```bash
python3 -m venv .venv && source .venv/bin/activate
```

Install Anchor-and-Adapt and dependencies:

```bash
bash setup.sh
```

Build the custom LLVM passes:

```bash
cd passes
mkdir build && cd build
cmake ..
make
```

### Dataset

Anchor-and-Adapt uses the [MLDHLS dataset](https://doi.org/10.1145/3862466), which features over 3,000 fully implemented FPGA designs across 10 applications.

Download MLDHLS here: [MLDHLS.tar.gz](http://www.inf.ufrgs.br/~glnazar/MLDHLS.tar.gz).

## Usage

### Data processing

Assuming the dataset was downloaded from the link above and extracted to `<source-dataset>`, run the following script to process the dataset and write the processed data to `<processed-dataset>`:

```bash
python3 -m ancad.scripts.process_dataset <source-dataset> -o <processed-dataset>
```

### Pre-training

To pre-train a model for a metric (or group of metrics) `<target>` using instances from a benchmark `<bench>` as the held-out test set, run:

```bash
python3 -m ancad.scripts.train <target> <bench>
```

### Fine-tuning

To fine-tune a pre-trained model for a metric (or group of metrics) `<target>` on a small set of previously selected instances (these instances were selected via the procedure in "ancad/scripts/select_fine_tuning.py" and are available at "ancad/configs/fine_tuning_split.json") for a benchmark `<bench>`, run:

```bash
python3 -m ancad.scripts.fine_tune <target> <bench>
```

## Citation

If you find the project helpful, please consider citing our paper:

```bibtex
@inproceedings{tavares2026anchor,
  title={Anchor-and-Adapt: HLS QoR Prediction using Ground-Truth Seeding and Few-Shot Fine-Tuning},
  author={Tavares, Gabriel C and De Andrade, Heitor C and Itturriet, F{\'a}bio P and Nazar, Gabriel L},
  booktitle={2026 Design, Automation \& Test in Europe Conference (DATE)},
  pages={1--7},
  year={2026},
  organization={IEEE}
}
```

_Note: The framework proposed in the DATE 2026 papers covers only area metrics. This repository, however, extends and adapts that framework for multiple QoR metrics (area, dynamic power, clock cycles, and achieved clock period)._
