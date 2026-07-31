"""OpenGait 最小推理包

只包含 DeepGaitV2 推理所需的基类和模块，不包含训练/数据加载等。
"""
# 替换 base_model.BaseModel 为简单 nn.Module 子类
import torch.nn as nn

class BaseModel(nn.Module):
    """最小 BaseModel，仅用于推理时构建网络"""
    def __init__(self, cfgs=None, training=False):
        super().__init__()
        self.build_network(cfgs)
