"""
FastReID SBS R50-IBN → ONNX 导出脚本

用法（在项目 venv 中执行）：
    .venv/Scripts/python.exe export_fastreid_onnx.py

前提：
    1. fast-reid 已 clone 到 TEMP/fastreid_export/fast-reid
    2. 权重已下载到 TEMP/fastreid_export/market_sbs_R50-ibn.pth
    3. 已安装 yacs, tabulate

输出：
    C:\crestron\coding\hik_control\backend\models\sbs_r50_ibn.onnx
"""

import os
import sys

# 将 FastReID 加入 Python 路径
FASTREID_ROOT = os.path.join(os.environ["TEMP"], "fastreid_export", "fast-reid")
sys.path.insert(0, FASTREID_ROOT)

WEIGHTS_PATH = os.path.join(os.environ["TEMP"], "fastreid_export", "market_sbs_R50-ibn.pth")
OUTPUT_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "backend", "models", "sbs_r50_ibn.onnx",
)

import torch
from fastreid.config import get_cfg
from fastreid.modeling.meta_arch import build_model


def export():
    if not os.path.exists(WEIGHTS_PATH):
        print(f"[错误] 权重文件不存在: {WEIGHTS_PATH}")
        print("请等待后台下载完成后再运行")
        return

    # 1. 构建配置
    cfg = get_cfg()
    config_file = os.path.join(
        FASTREID_ROOT, "configs", "Market1501", "sbs_R50-ibn.yml"
    )
    cfg.merge_from_file(config_file)
    cfg.MODEL.WEIGHTS = WEIGHTS_PATH
    cfg.MODEL.DEVICE = "cpu"

    # 2. 构建模型并加载权重
    print("构建模型...")
    model = build_model(cfg)
    model.eval()
    print(f"模型参数: {sum(p.numel() for p in model.parameters()) / 1e6:.1f}M")

    # 3. 包装导出层（FastReID 的 forward 可能返回 dict）
    class ExportWrapper(torch.nn.Module):
        def __init__(self, model):
            super().__init__()
            self.model = model

        def forward(self, x):
            output = self.model(x)
            if isinstance(output, dict):
                return output.get("features", list(output.values())[0])
            elif isinstance(output, (list, tuple)):
                return output[0]
            return output

    wrapped = ExportWrapper(model)

    # 4. 导出 ONNX（384×128，与 SBS 配置一致）
    print("导出 ONNX...")
    dummy = torch.randn(1, 3, 384, 128)
    torch.onnx.export(
        wrapped,
        dummy,
        OUTPUT_PATH,
        input_names=["input"],
        output_names=["feature"],
        opset_version=14,
        dynamo=False,
        dynamic_axes={"input": {0: "batch"}},
    )

    # 5. 验证
    import onnxruntime as ort
    session = ort.InferenceSession(OUTPUT_PATH)
    test_input = dummy.numpy().astype("float32")
    result = session.run(None, {"input": test_input})
    feat_dim = result[0].shape[-1]
    file_size = os.path.getsize(OUTPUT_PATH) / 1024 / 1024

    print(f"\n✓ ONNX 导出成功!")
    print(f"  路径: {OUTPUT_PATH}")
    print(f"  文件大小: {file_size:.1f} MB")
    print(f"  特征维度: {feat_dim}")
    print(f"  输入尺寸: 384×128")


if __name__ == "__main__":
    export()
