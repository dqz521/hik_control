#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ReID 模型评估：闭集 Rank/mAP + 阈值分析 + 开集 FAR

在服务器 192.168.0.77 上运行:
  cd /opt/hik_control/backend
  # 官方基线（现网 ONNX）
  .venv/bin/python3 /opt/hik_control/training/eval_reid.py \
      --onnx /opt/hik_control/backend/models/sbs_r50_ibn.onnx --tag official
  # 微调 ckpt
  .venv/bin/python3 /opt/hik_control/training/eval_reid.py \
      --ckpt /opt/hik_control/finetune_data/sbs_runs/<run>/model_final.pth --tag <run>

评估集与 train_sbs_finetune.py 用同一划分（seed=42）。
"""
import os, sys, json, random, argparse, glob

import numpy as np
import cv2

# ============================================================
DATA_DIR       = "/opt/hik_control/finetune_data/labeled_reid"
DISTRACTOR_DIR = "/opt/hik_control/finetune_data/manual_body"
CFG_FILE       = "/opt/fast-reid/configs/Market1501/sbs_R50-ibn.yml"
RESULT_DIR     = "/opt/hik_control/finetune_data/sbs_runs/_eval"
IMG_H, IMG_W   = 384, 128
SPLIT_SEED     = 42
MEAN = [0.485, 0.456, 0.406]
STD  = [0.229, 0.224, 0.225]
N_DISTRACTOR   = 1000
CURRENT_THRESHOLD = 0.55
# ============================================================


def make_split(data_dir, seed=SPLIT_SEED, holdout_ratio=0.2, min_eval=4):
    """与 train_sbs_finetune.py 完全一致的划分逻辑。"""
    persons = sorted(d for d in os.listdir(data_dir) if d.startswith("person_"))
    train, query = [], []
    pid = 0
    for d in persons:
        body = os.path.join(data_dir, d, "body")
        if not os.path.isdir(body):
            continue
        files = sorted(f for f in os.listdir(body) if f.lower().endswith(".jpg"))
        if not files:
            continue
        files = list(files)
        random.Random(seed).shuffle(files)
        n_hold = max(1, round(len(files) * holdout_ratio)) if len(files) >= min_eval else 0
        query += [(os.path.join(body, f), pid, d) for f in files[:n_hold]]
        train += [(os.path.join(body, f), pid, d) for f in files[n_hold:]]
        pid += 1
    return train, query


# ── 特征提取（预处理与生产 backend/reid_recognizer._embed_onnx 逐行一致）──

def preprocess(path):
    img = cv2.imread(path)
    if img is None:
        return None
    rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    resized = cv2.resize(rgb, (IMG_W, IMG_H))
    x = resized.astype(np.float32) / 255.0
    for c in range(3):
        x[:, :, c] = (x[:, :, c] - MEAN[c]) / STD[c]
    return np.transpose(x, (2, 0, 1))[np.newaxis, ...].astype(np.float32)


class OnnxEmbedder:
    def __init__(self, path):
        import onnxruntime as ort
        self.sess = ort.InferenceSession(
            path, providers=["CUDAExecutionProvider", "CPUExecutionProvider"])
        self.input_name = self.sess.get_inputs()[0].name

    def embed(self, paths):
        feats = []
        for p in paths:
            x = preprocess(p)
            if x is None:
                feats.append(None)
                continue
            out = self.sess.run(None, {self.input_name: x})[0].reshape(-1)
            n = np.linalg.norm(out)
            feats.append(out / n if n > 0 else None)
        return feats


class CkptEmbedder:
    def __init__(self, path):
        sys.path.insert(0, "/opt/fast-reid")
        import torch
        from fastreid.config import get_cfg
        from fastreid.modeling import build_model
        self.torch = torch
        ckpt = torch.load(path, map_location="cpu")
        num_classes = ckpt.get("num_classes", 29)
        cfg = get_cfg()
        cfg.merge_from_file(CFG_FILE)
        cfg.MODEL.BACKBONE.PRETRAIN = False
        cfg.MODEL.HEADS.NUM_CLASSES = num_classes
        model = build_model(cfg)
        model.load_state_dict(ckpt["model"])
        model.eval().cuda()
        self.model = model

    def embed(self, paths):
        feats = []
        for p in paths:
            x = preprocess(p)          # 已归一化；fastreid preprocess 会重复减均值，
            if x is None:              # 因此这里直接走 backbone+heads 跳过 preprocess
                feats.append(None)
                continue
            with self.torch.no_grad():
                t = self.torch.from_numpy(x).cuda()
                f = self.model.heads(self.model.backbone(t))
            out = f.detach().float().cpu().numpy().reshape(-1)
            n = np.linalg.norm(out)
            feats.append(out / n if n > 0 else None)
        return feats


# ── 指标 ────────────────────────────────────────────────────

def cosine_matrix(q, g):
    """q: [Nq, D], g: [Ng, D]（均已 L2 归一化）→ [Nq, Ng]"""
    return q @ g.T


def closed_set_metrics(sim, q_pid, g_pid):
    """sim: [Nq, Ng]。返回 rank1, rank5, mAP。"""
    nq = sim.shape[0]
    ranks = []
    aps = []
    for i in range(nq):
        order = np.argsort(-sim[i])
        hits = (g_pid[order] == q_pid[i]).astype(np.int32)
        first = np.where(hits == 1)[0]
        ranks.append(first[0] + 1 if len(first) else 10 ** 9)
        # AP
        cum = np.cumsum(hits)
        denom = np.arange(1, len(hits) + 1)
        valid = hits.sum()
        aps.append(float((cum * hits / denom).sum() / valid) if valid else 0.0)
    ranks = np.array(ranks)
    return {
        "rank1": float((ranks <= 1).mean()),
        "rank5": float((ranks <= 5).mean()),
        "mAP": float(np.mean(aps)),
    }


def threshold_analysis(sim, q_pid, g_pid):
    """同 ID / 跨 ID 分布 + 推荐阈值（Youden J）。"""
    same, cross = [], []
    for i in range(sim.shape[0]):
        mask = g_pid == q_pid[i]
        same.extend(sim[i][mask].tolist())
        cross.extend(sim[i][~mask].tolist())
    same = np.array(same)
    cross = np.array(cross)
    # Youden's J: max(TPR - FPR)
    cand = np.unique(np.concatenate([same, cross]))
    best_t, best_j = 0.5, -1
    for t in cand:
        tpr = (same >= t).mean()
        fpr = (cross >= t).mean()
        j = tpr - fpr
        if j > best_j:
            best_j, best_t = j, float(t)
    return {
        "same_min": float(same.min()), "same_mean": float(same.mean()),
        "cross_max": float(cross.max()), "cross_mean": float(cross.mean()),
        "margin": float(same.min() - cross.max()),
        "recall_at_current_thr": float((same >= CURRENT_THRESHOLD).mean()),
        "far_at_current_thr": float((cross >= CURRENT_THRESHOLD).mean()),
        "recommended_thr": best_t,
        "recall_at_recommended": float((same >= best_t).mean()),
        "far_at_recommended": float((cross >= best_t).mean()),
    }


def event_metrics(sim, q_samples, g_samples):
    """事件级分解：同事件(同人同衣) rank-1、同人跨事件余弦、跨人余弦。

    生产场景是同日进出匹配（同衣），这是选型主指标。
    """
    def ev(p):
        return os.path.basename(p).rsplit("_f", 1)[0]
    g_pid = np.array([s[1] for s in g_samples])
    q_pid = np.array([s[1] for s in q_samples])
    g_ev = [ev(s[0]) for s in g_samples]
    n_se = 0
    se_rank1 = 0
    se_cos, ce_cos, cr_cos = [], [], []
    for i, qs in enumerate(q_samples):
        same_person = g_pid == q_pid[i]
        same_event = np.array([e == ev(qs[0]) for e in g_ev])
        se = same_person & same_event
        ce = same_person & ~same_event
        cr = ~same_person
        if se.any():
            n_se += 1
            se_cos.append(float(sim[i][se].max()))
            if int(sim[i].argmax()) in np.where(se)[0]:
                se_rank1 += 1
        if ce.any():
            ce_cos.append(float(sim[i][ce].max()))
        cr_cos.append(float(sim[i][cr].max()))
    return {
        "n_query_same_event": n_se,
        "same_event_rank1": se_rank1 / n_se if n_se else None,
        "cos_same_event": float(np.mean(se_cos)) if se_cos else None,
        "cos_cross_event_same_person": float(np.mean(ce_cos)) if ce_cos else None,
        "cos_cross_person": float(np.mean(cr_cos)) if cr_cos else None,
    }


def open_set_far(embedder, gallery_emb, gallery_paths, thr_list):
    files = sorted(glob.glob(os.path.join(DISTRACTOR_DIR, "*.jpg")))
    rng = random.Random(7)
    files = rng.sample(files, min(N_DISTRACTOR, len(files)))
    feats = embedder.embed(files)
    feats = [f for f in feats if f is not None]
    if not feats:
        return {"n_distractor": 0}
    d = np.stack(feats)
    max_sim = (d @ gallery_emb.T).max(axis=1)
    res = {"n_distractor": len(feats),
           "max_sim_p95": float(np.percentile(max_sim, 95))}
    for t in thr_list:
        res[f"FAR@{t:.2f}"] = float((max_sim >= t).mean())
    return res


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--onnx", type=str)
    g.add_argument("--ckpt", type=str)
    ap.add_argument("--tag", type=str, required=True)
    args = ap.parse_args()

    train, query = make_split(DATA_DIR)
    print(f"[数据] gallery={len(train)} query={len(query)}", flush=True)

    embedder = OnnxEmbedder(args.onnx) if args.onnx else CkptEmbedder(args.ckpt)
    model_desc = args.onnx or args.ckpt

    g_paths = [s[0] for s in train]
    q_paths = [s[0] for s in query]
    g_pid = np.array([s[1] for s in train])
    q_pid = np.array([s[1] for s in query])

    print("[特征] gallery ...", flush=True)
    g_feats = embedder.embed(g_paths)
    keep = [i for i, f in enumerate(g_feats) if f is not None]
    gallery_emb = np.stack([g_feats[i] for i in keep])
    g_pid = g_pid[keep]

    print("[特征] query ...", flush=True)
    q_feats = embedder.embed(q_paths)
    keepq = [i for i, f in enumerate(q_feats) if f is not None]
    q_emb = np.stack([q_feats[i] for i in keepq])
    q_pid = q_pid[keepq]

    sim = cosine_matrix(q_emb, gallery_emb)
    closed = closed_set_metrics(sim, q_pid, g_pid)
    thr = threshold_analysis(sim, q_pid, g_pid)
    train_f = [train[i] for i in keep]
    query_f = [query[i] for i in keepq]
    events = event_metrics(sim, query_f, train_f)

    print("[特征] 开集干扰集 ...", flush=True)
    open_set = open_set_far(
        embedder, gallery_emb, g_paths,
        [CURRENT_THRESHOLD, thr["recommended_thr"]])

    result = {
        "tag": args.tag, "model": model_desc,
        "n_gallery": int(len(gallery_emb)), "n_query": int(len(q_emb)),
        "closed_set": closed, "threshold": thr, "events": events,
        "open_set": open_set,
    }
    os.makedirs(RESULT_DIR, exist_ok=True)
    out_path = os.path.join(RESULT_DIR, f"{args.tag}.json")
    with open(out_path, "w") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print("\n========== 评估结果 ==========")
    print(f"模型: {args.tag}  ({model_desc})")
    print(f"闭集  Rank-1={closed['rank1']*100:.1f}%  "
          f"Rank-5={closed['rank5']*100:.1f}%  mAP={closed['mAP']*100:.1f}%")
    if events["n_query_same_event"]:
        print(f"事件  同事件rank-1={events['same_event_rank1']*100:.1f}% "
              f"(n={events['n_query_same_event']})  "
              f"cos[同事件={events['cos_same_event']:.3f} "
              f"同人跨事件={events['cos_cross_event_same_person']:.3f} "
              f"跨人={events['cos_cross_person']:.3f}]")
    print(f"阈值  same[min={thr['same_min']:.3f} mean={thr['same_mean']:.3f}]  "
          f"cross[max={thr['cross_max']:.3f} mean={thr['cross_mean']:.3f}]  "
          f"margin={thr['margin']:.3f}")
    print(f"      当前阈值 {CURRENT_THRESHOLD}: "
          f"recall={thr['recall_at_current_thr']*100:.1f}%  "
          f"FAR={thr['far_at_current_thr']*100:.2f}%")
    print(f"      推荐阈值 {thr['recommended_thr']:.3f}: "
          f"recall={thr['recall_at_recommended']*100:.1f}%  "
          f"FAR={thr['far_at_recommended']*100:.2f}%")
    if open_set.get("n_distractor"):
        fa = {k: v for k, v in open_set.items() if k.startswith("FAR@")}
        print(f"开集  n={open_set['n_distractor']}  " +
              "  ".join(f"{k}={v*100:.2f}%" for k, v in fa.items()))
    print(f"结果已存: {out_path}")


if __name__ == "__main__":
    main()
