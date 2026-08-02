# -*- coding: utf-8 -*-
"""最小化 utils，仅提供 DeepGaitV2 推理所需的工具函数。"""
import copy
import torch.nn as nn


def is_list_or_tuple(x):
    return isinstance(x, (list, tuple))


def clones(module, N):
    """Produce N identical layers."""
    return nn.ModuleList([copy.deepcopy(module) for _ in range(N)])
