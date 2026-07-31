"""最小 BaseModel — 仅推理用，不含训练/数据代码"""
import torch.nn as nn

class BaseModel(nn.Module):
    def __init__(self, cfgs=None, training=False):
        super().__init__()
        self.build_network(cfgs)
