import copy
import math
from typing import Iterable, Literal

import torch
import torch.nn as nn
import torch.nn.functional as F
from torch import Tensor
from torch.nn.modules.container import ModuleDict
from torch.nn.parameter import Parameter

from torch_geometric.nn.aggr import AttentionalAggregation
from torch_geometric.nn.conv import HGTConv
from torch_geometric.nn.dense import Linear, HeteroDictLinear
from torch_geometric.nn.models import JumpingKnowledge, HeteroJumpingKnowledge
from torch_geometric.nn.norm import LayerNorm
from torch_geometric.nn.pool import global_max_pool

from ancad.data.graph import GraphConfig


class QoRModel(nn.Module):
    def __init__(
        self,
        graph_cfg: GraphConfig,
        hidden_dim: int = 96,
        n_layers_micro: int = 2,
        n_layers_macro: int = 3,
        heads: int = 4,
        dropout: float = 0.1,
        jk_mode: Literal["max", "cat"] = "max",
        hybrid_pool: bool = True,
        cp_aware: bool = False
    ):
        super(QoRModel, self).__init__()
        self.in_channels = copy.deepcopy(graph_cfg.node_dim_dict)
        self.out_channels = len(graph_cfg.target_metrics)
        self.target_metrics = graph_cfg.target_metrics
        self.node_types = graph_cfg.node_types
        self.edge_types = graph_cfg.edge_types
        self.macro_node_types = graph_cfg.macro_node_types
        self.macro_edge_types = graph_cfg.macro_edge_types
        self.hidden_dim = hidden_dim
        self.n_layers_micro = n_layers_micro
        self.n_layers_macro = n_layers_macro
        self.heads = heads
        self.dropout = dropout
        self.hybrid_pool = hybrid_pool
        self.cp_aware = cp_aware

        d, h = hidden_dim, heads
        macro_nts = self.macro_node_types
        macro_ets = self.macro_edge_types

        self.proj_lin = HeteroDictLinear(self.in_channels, d)
        self.proj_norm = HeteroDictLayerNorm(d, self.node_types)

        # First graph encoder: full graph
        md = (self.node_types, self.edge_types)
        self.convs_micro = nn.ModuleList()
        self.norms_micro = nn.ModuleList()
        for _ in range(n_layers_micro - 1):
            self.convs_micro.append(HGTConv(d, d, md, heads=h))
            self.norms_micro.append(HeteroDictLayerNorm(d, self.node_types))
        self.convs_micro.append(HGTConv(d, d, md, heads=h))
        self.norms_micro.append(HeteroDictLayerNorm(d, macro_nts))

        self.jk_micro = HeteroJumpingKnowledge(macro_nts, mode=jk_mode)
        if jk_mode == "cat":
            self.jk_micro_lin = HeteroDictLinear(
                d * (n_layers_micro + 1), d, types=macro_nts
            )
            self.jk_micro_norm = HeteroDictLayerNorm(d, macro_nts)
        else:
            self.jk_micro_lin = None
            self.jk_micro_norm = None

        # Second graph encoder: pruned graph
        macro_md = (macro_nts, macro_ets)
        self.convs_macro = nn.ModuleList()
        self.norms_macro = nn.ModuleList()
        for _ in range(n_layers_macro - 1):
            self.convs_macro.append(HGTConv(d, d, macro_md, heads=h))
            self.norms_macro.append(HeteroDictLayerNorm(d, macro_nts))
        self.convs_macro.append(HGTConv(d, d, macro_md, heads=h))
        self.norms_macro.append(LayerNorm(d))

        self.jk_macro = JumpingKnowledge(mode=jk_mode)

        if jk_mode == "cat":
            gnn_out_feats = d * (n_layers_macro + 1)
        else:
            gnn_out_feats = d

        self.global_att = AttentionalAggregation(
            gate_nn=nn.Sequential(
                Linear(gnn_out_feats, gnn_out_feats),
                nn.GELU(), nn.Dropout(dropout),
                Linear(gnn_out_feats, 1)
            )
        )
        mlp_in_feats = gnn_out_feats + self.out_channels
        if hybrid_pool:
            mlp_in_feats += gnn_out_feats

        if cp_aware:
            first_layer = CPAwareFirstLayer(mlp_in_feats, mlp_in_feats // 2)
        else:
            first_layer = nn.Linear(mlp_in_feats, mlp_in_feats // 2)

        self.mlp = nn.Sequential(
            first_layer, 
            nn.GELU(), nn.Dropout(dropout),
            nn.Linear(mlp_in_feats // 2, mlp_in_feats // 4),
            nn.GELU(), nn.Dropout(dropout),
            nn.Linear(mlp_in_feats // 4, mlp_in_feats // 8),
            nn.GELU(),
            nn.Linear(mlp_in_feats // 8, self.out_channels)
        )
        self.reset_parameters()

    def reset_parameters(self):
        self.proj_lin.reset_parameters()
        self.proj_norm.reset_parameters()
        for conv, norm in zip(self.convs_micro, self.norms_micro):
            conv.reset_parameters()
            norm.reset_parameters()
        self.jk_micro.reset_parameters()
        if self.jk_micro_lin is not None:
            self.jk_micro_lin.reset_parameters()
            self.jk_micro_norm.reset_parameters()
        for conv, norm in zip(self.convs_macro, self.norms_macro):
            conv.reset_parameters()
            norm.reset_parameters()
        self.jk_macro.reset_parameters()
        self.global_att.reset_parameters()
        for m in self.mlp:
            if isinstance(m, CPAwareFirstLayer):
                m.reset_parameters()
            elif isinstance(m, nn.Linear):
                nn.init.kaiming_uniform_(m.weight, nonlinearity="relu")
                if m.bias is not None:
                    nn.init.zeros_(m.bias)

    def forward(
        self, 
        x_dict: dict[str, Tensor],
        edge_index_dict: dict[tuple[str, str, str], Tensor],
        y_anchor: Tensor,
        batch_dict: dict[str, Tensor] | None = None,
        batch_size: int | None = None,
        return_embedding: bool = False,
        cp_delta: Tensor | None = None
    ) -> Tensor | tuple[Tensor, Tensor]:
        if batch_dict is None:
            batch_dict = {
                nt: torch.zeros(x.size(0), dtype=torch.long, device=x.device) 
                for nt, x in x_dict.items()
            }
        if batch_size is None:
            batch_size = max(
                int(b.max()) + 1 for b in batch_dict.values() 
                if b.numel() > 0
            )
    
        x_dict = self.proj_lin(x_dict)
        x_dict = {nt: F.gelu(x) for nt, x in x_dict.items()}
        x_dict = self.proj_norm(x_dict, batch_dict, batch_size)

        macro_nts = self.macro_node_types
        macro_ets = self.macro_edge_types
        xs_dict = {nt: [x_dict[nt]] for nt in macro_nts}
        for i in range(self.n_layers_micro - 1):
            x_dict = self.convs_micro[i](x_dict, edge_index_dict)
            x_dict = self.norms_micro[i](x_dict, batch_dict, batch_size)
            for nt in macro_nts: 
                xs_dict[nt].append(x_dict[nt])

        batch_dict_macro = {nt: batch_dict[nt] for nt in macro_nts}
        edge_index_dict_macro = {et: edge_index_dict[et] for et in macro_ets}
        x_dict = self.convs_micro[-1](x_dict, edge_index_dict)
        x_dict = {nt: x_dict[nt] for nt in macro_nts}
        x_dict = self.norms_micro[-1](x_dict, batch_dict_macro, batch_size)
        for nt, x in x_dict.items(): 
            xs_dict[nt].append(x)

        x_dict = self.jk_micro(xs_dict)
        if self.jk_micro_lin is not None:
            x_dict = self.jk_micro_norm(
                self.jk_micro_lin(x_dict), batch_dict_macro, batch_size
            )

        xs = [x_dict["region"]]
        for i in range(self.n_layers_macro - 1):
            x_dict = self.convs_macro[i](x_dict, edge_index_dict_macro)
            x_dict = self.norms_macro[i](x_dict, batch_dict_macro, batch_size)
            xs.append(x_dict["region"])

        x_dict = self.convs_macro[-1](x_dict, edge_index_dict_macro)
        x = self.norms_macro[-1](
            x_dict["region"], batch_dict["region"], batch_size
        )
        xs.append(x)
        x = self.jk_macro(xs)

        emb = self.global_att(
            x, index=batch_dict["region"], dim_size=batch_size
        )
        if self.hybrid_pool:
            emb_max = global_max_pool(x, batch_dict["region"], batch_size)
            emb = torch.cat([emb, emb_max], dim=-1)

        if self.cp_aware:
            if cp_delta is None:
                cp_delta = torch.zeros(
                    (emb.size(0), 1), dtype=torch.float32, device=emb.device
                )
            emb_anchor = torch.cat([emb, y_anchor, cp_delta], dim=-1)
        else:
            emb_anchor = torch.cat([emb, y_anchor], dim=-1)

        out = self.mlp(emb_anchor)

        if return_embedding: 
            return out, emb
        return out
    

class HeteroDictLayerNorm(nn.Module):
    def __init__(self, channels: int, node_types: Iterable[str]):
        super(HeteroDictLayerNorm, self).__init__()
        self.norms = ModuleDict({nt: LayerNorm(channels) for nt in node_types})

    def reset_parameters(self):
        for norm in self.norms.values(): 
            norm.reset_parameters()

    def forward(
        self,
        x_dict: dict[str, Tensor],
        batch_dict: dict[str, Tensor] | None = None,
        batch_size: int | None = None
    ) -> dict[str, Tensor]:
        out = {}
        for nt, norm in self.norms.items():
            batch = batch_dict[nt] if batch_dict is not None else None
            out[nt] = norm(x_dict[nt], batch, batch_size)
        return out


class CPAwareFirstLayer(nn.Module):
    def __init__(self, in_features: int, out_features: int, bias: bool = True):
        super().__init__()
        self.in_features = in_features
        self.out_features = out_features
        self.weight = Parameter(torch.empty((out_features, in_features)))
        if bias:
            self.bias = Parameter(torch.empty(out_features))
        else:
            self.register_parameter("bias", None)
        self.cp_weight = Parameter(torch.empty((out_features, 1)))
        self.reset_parameters()

    def reset_parameters(self):
        nn.init.kaiming_uniform_(self.weight, nonlinearity="relu")
        if self.bias is not None:
            nn.init.zeros_(self.bias)
        nn.init.zeros_(self.cp_weight)

    def forward(self, x: Tensor) -> Tensor:
        emb, cp = x[..., :-1], x[..., -1:]
        return F.linear(emb, self.weight, self.bias) + F.linear(cp, self.cp_weight)
    
        
