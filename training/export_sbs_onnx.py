#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""导出微调后的 SBS 模型为 ONNX（与现网接口一致）

在服务器运行:
  .venv/bin/python3 /opt/hik_control/training/export_sbs_onnx.py \
      --ckpt /opt/hik_control/finetune_data/sbs_runs/<run>/model_final.pth \
      --out  /opt/hik_control/finetune_data/sbs_runs/_export/sbs_r50_ibn_ft.onnx

输入 "input" [batch,3,384,128]（已按 ImageNet 归一化，与生产预处理一致），
输出 "feature" [batch,2048]（neck 特征，未归一化，生产侧做 L2 归一化）。
"""
import os, sys, argparse
import numpy as np

sys.path.insert(0, "/opt/fast-reid")
sys.path.insert(0, "/opt/hik_control/training")

IMG_H, IMG_W = 384, 128


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ckpt", type=str, required=True)
    ap.add_argument("--out", type=str, required=True)
    args = ap.parse_args()

    import torch
    import torch.nn as nn
    from fastreid.config import get_cfg
    from fastreid.modeling import build_model

    ckpt = torch.load(args.ckpt, map_location="cpu")
    num_classes = ckpt.get("num_classes", 29)

    cfg = get_cfg()
    cfg.merge_from_file("/opt/fast-reid/configs/Market1501/sbs_R50-ibn.yml")
    cfg.MODEL.BACKBONE.PRETRAIN = False
    cfg.MODEL.HEADS.NUM_CLASSES = num_classes
    model = build_model(cfg)
    model.load_state_dict(ckpt["model"])
    model.eval().cuda()

    class FeatureExtractor(nn.Module):
        """跳过 fastreid 的 preprocess（生产侧已归一化），直接 backbone+heads。"""

        def __init__(self, m):
            super().__init__()
            self.backbone = m.backbone
            self.heads = m.heads

        def forward(self, x):
            return self.heads(self.backbone(x))

    extractor = FeatureExtractor(model).cuda().eval()
    dummy = torch.randn(1, 3, IMG_H, IMG_W, device="cuda")
    with torch.no_grad():
        ref = extractor(dummy)
    assert ref.shape[1] == 2048, ref.shape

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    torch.onnx.export(
        extractor, dummy, args.out,
        input_names=["input"], output_names=["feature"],
        dynamic_axes={"input": {0: "batch"}, "feature": {0: "batch"}},
        opset_version=14,
    )
    # 新版 dynamo 导出会拆外部权重文件，合并回单文件（生产加载用）
    import onnx
    m = onnx.load(args.out)
    onnx.save_model(m, args.out, save_as_external_data=False)
    sidecar = args.out + ".data"
    if os.path.isfile(sidecar):
        os.remove(sidecar)
    size_mb = os.path.getsize(args.out) / 1024 / 1024
    print(f"[导出] {args.out}  ({size_mb:.1f} MB)")

    # ── 数值校验：ONNX vs PyTorch ──
    import onnxruntime as ort
    sess = ort.InferenceSession(args.out, providers=["CPUExecutionProvider"])
    print(f"onnx input: {sess.get_inputs()[0].name} {sess.get_inputs()[0].shape}")
    print(f"onnx output: {sess.get_outputs()[0].name} {sess.get_outputs()[0].shape}")

    from eval_reid import preprocess
    import glob
    samples = sorted(glob.glob(
        "/opt/hik_control/finetune_data/labeled_reid/person_*/body/*.jpg"))[:5]
    cos_list = []
    for p in samples:
        x = preprocess(p)
        with torch.no_grad():
            fpt = extractor(torch.from_numpy(x).cuda()).cpu().numpy().reshape(-1)
        fox = sess.run(None, {"input": x})[0].reshape(-1)
        cos = float(fpt @ fox / (np.linalg.norm(fpt) * np.linalg.norm(fox)))
        cos_list.append(cos)
    print(f"数值校验 cos(onnx, pytorch): min={min(cos_list):.6f} "
          f"mean={np.mean(cos_list):.6f}")
    assert min(cos_list) > 0.999, "ONNX 与 PyTorch 不一致!"
    print("[校验] 通过")


if __name__ == "__main__":
    main()
