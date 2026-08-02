#!/usr/bin/env python3
"""
FastReID 无监督聚类预分类

对 manual_body/ 下所有人体框:
  1. FastReID ONNX 提取 2048 维特征
  2. DBSCAN 聚类（余弦距离）
  3. 按聚类结果移动图片到 cluster_XXX/body/

输出:
  finetune_data/
    cluster_000/body/    ← 聚类自动分组
    cluster_001/body/
    ...
    noise/body/          ← DBSCAN 标记为噪声的孤立图片
    embeddings.npz       ← 所有特征向量（供后续使用）
    cluster_report.json  ← 聚类统计

用法(远端):
  cd /opt/hik_control/backend
  SP=.venv/lib/python3.10/site-packages/nvidia
  LD_LIBRARY_PATH=$SP/cublas/lib:$SP/cudnn/lib:... \
  .venv/bin/python3 ../deploy/cluster_fast_reid.py [--eps 0.35] [--min-samples 3]
"""

import os, sys, argparse, json, time
from pathlib import Path
import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))

# ============================================================
MANUAL_DIR    = "/opt/hik_control/finetune_data/manual_body"
OUTPUT_ROOT   = "/opt/hik_control/finetune_data"
CLUSTER_DIR   = os.path.join(OUTPUT_ROOT, "cluster_%03d")
NOISE_DIR     = os.path.join(OUTPUT_ROOT, "noise", "body")
NPZ_PATH      = os.path.join(OUTPUT_ROOT, "embeddings.npz")
REPORT_PATH   = os.path.join(OUTPUT_ROOT, "cluster_report.json")

DEFAULT_EPS          = 0.35   # 余弦距离 < 0.35 → 同一人（相似度 > 0.65）
DEFAULT_MIN_SAMPLES  = 3      # 最少 3 张图才算一个簇
BATCH_SIZE           = 64     # ONNX 推理批量
# ============================================================


def ahash(img_bgr, size=8):
    """快速平均哈希，用于在聚类前预去重"""
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    resized = cv2.resize(gray, (size, size))
    return resized > resized.mean()


def dedup_paths(image_paths):
    """粗去重：aHash 汉明距离 ≤ 3 认为重复"""
    kept = []
    hashes = []
    for p in image_paths:
        img = cv2.imread(str(p))
        if img is None:
            continue
        h = ahash(img)
        dup = False
        for prev_h in hashes:
            if np.sum(h != prev_h) <= 3:
                dup = True
                break
        if not dup:
            kept.append(p)
            hashes.append(h)
    return kept


def load_model():
    print("[模型] 加载 FastReID ONNX...")
    import onnxruntime as ort
    model_path = os.path.join(
        os.path.dirname(__file__), "..", "backend", "models", "sbs_r50_ibn.onnx"
    )
    session = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])
    print(f"  input: {session.get_inputs()[0].name} {session.get_inputs()[0].shape}")
    return session


def preprocess(img_bgr):
    """FastReID SBS 预处理: resize 128×384, BGR→RGB, normalize"""
    rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
    resized = cv2.resize(rgb, (128, 384))  # W×H = 128×384
    img = resized.astype(np.float32) / 255.0
    mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
    std  = np.array([0.229, 0.224, 0.225], dtype=np.float32)
    img = (img - mean) / std
    return np.transpose(img, (2, 0, 1))  # CHW


def extract_all(image_paths, session):
    """批量提取所有图片的 ReID 特征"""
    print(f"\n[特征提取] {len(image_paths)} 张图片...")
    embeddings = []
    valid_paths = []
    batch = []
    batch_paths = []

    t0 = time.time()
    for i, p in enumerate(image_paths):
        img = cv2.imread(str(p))
        if img is None:
            continue
        tensor = preprocess(img)
        batch.append(tensor)
        batch_paths.append(p)

        if len(batch) >= BATCH_SIZE:
            inp = np.stack(batch).astype(np.float32)
            feats = session.run(None, {"input": inp})[0]
            for f in feats:
                norm = np.linalg.norm(f)
                embeddings.append(f / norm if norm > 0 else f)
            valid_paths.extend(batch_paths)
            batch = []
            batch_paths = []

        if (i + 1) % 500 == 0:
            elapsed = time.time() - t0
            rate = (i + 1) / elapsed
            print(f"  {i+1}/{len(image_paths)}  ({rate:.0f} img/s)")

    # 最后一批
    if batch:
        inp = np.stack(batch).astype(np.float32)
        feats = session.run(None, {"input": inp})[0]
        for f in feats:
            norm = np.linalg.norm(f)
            embeddings.append(f / norm if norm > 0 else f)
        valid_paths.extend(batch_paths)

    elapsed = time.time() - t0
    print(f"  完成: {len(valid_paths)} 张, {elapsed:.1f}s ({len(valid_paths)/elapsed:.0f} img/s)")
    return np.array(embeddings, dtype=np.float32), valid_paths


def cluster_dbscan(embeddings, eps, min_samples):
    """DBSCAN 聚类（余弦距离，直接传向量）"""
    from sklearn.cluster import DBSCAN

    print(f"\n[聚类] DBSCAN eps={eps} min_samples={min_samples}...")
    t0 = time.time()

    # 先 L2 归一化，cosine 距离 = 1 - dot
    norms = np.linalg.norm(embeddings, axis=1, keepdims=True)
    norms[norms == 0] = 1
    emb_norm = embeddings / norms

    db = DBSCAN(eps=eps, min_samples=min_samples, metric="cosine",
                n_jobs=-1 if len(embeddings) > 1000 else 1)
    labels = db.fit_predict(emb_norm)

    elapsed = time.time() - t0
    n_clusters = len(set(labels)) - (1 if -1 in labels else 0)
    n_noise = list(labels).count(-1)
    print(f"  完成: {n_clusters} 个簇, {n_noise} 个噪声点, {elapsed:.1f}s")

    return labels


def organize_clusters(paths, labels):
    """按聚类结果移动图片到 cluster_XXX/body/ 和 noise/body/"""
    print(f"\n[整理] 移动图片到聚类目录...")

    stats = {}
    for p, lbl in zip(paths, labels):
        if lbl == -1:
            dst_dir = NOISE_DIR
            key = "noise"
        else:
            dst_dir = os.path.join(CLUSTER_DIR % lbl, "body")
            key = f"cluster_{lbl:03d}"

        os.makedirs(dst_dir, exist_ok=True)
        dst = os.path.join(dst_dir, p.name)
        os.rename(str(p), dst)
        stats[key] = stats.get(key, 0) + 1

    # 清理空的 manual_body
    try:
        os.rmdir(MANUAL_DIR)
    except OSError:
        pass

    return stats


def save_embeddings(embeddings, paths, labels):
    np.savez(NPZ_PATH, embeddings=embeddings, labels=labels,
             paths=np.array([str(p) for p in paths]))
    print(f"\n[保存] 特征 → {NPZ_PATH}")


def main():
    parser = argparse.ArgumentParser(description="FastReID 聚类预分类")
    parser.add_argument("--eps", type=float, default=DEFAULT_EPS,
                        help=f"DBSCAN eps（余弦距离，默认{DEFAULT_EPS}）")
    parser.add_argument("--min-samples", type=int, default=DEFAULT_MIN_SAMPLES,
                        help=f"最小簇大小（默认{DEFAULT_MIN_SAMPLES}）")
    parser.add_argument("--skip-dedup", action="store_true",
                        help="跳过去重步骤")
    parser.add_argument("--dry-run", action="store_true",
                        help="只提取特征和聚类，不移动文件")
    parser.add_argument("--load-embeddings", type=str, default=None,
                        help="从 NPZ 加载已缓存的特征（跳过特征提取）")
    args = parser.parse_args()

    print("=" * 60)
    print("FastReID 无监督聚类预分类")
    print(f"  eps={args.eps}  min_samples={args.min_samples}")
    print(f"  输入: {MANUAL_DIR}")
    print("=" * 60)

    # 收集图片
    image_paths = sorted(Path(MANUAL_DIR).glob("*.jpg"))
    print(f"\n[输入] {len(image_paths)} 张图片")

    if args.load_embeddings:
        # 从缓存加载，只重新聚类
        data = np.load(args.load_embeddings, allow_pickle=True)
        embeddings = data["embeddings"]
        valid_paths = [Path(p) for p in data["paths"]]
        print(f"\n[加载] {len(valid_paths)} 个特征来自 {args.load_embeddings}")
        labels = cluster_dbscan(embeddings, args.eps, args.min_samples)
    else:
        image_paths = sorted(Path(MANUAL_DIR).glob("*.jpg"))
        print(f"\n[输入] {len(image_paths)} 张图片")

        if not image_paths:
            print("  无图片，退出")
            return

        # 去重
        if not args.skip_dedup:
            image_paths = dedup_paths(image_paths)
            print(f"[去重] 剩余 {len(image_paths)} 张")

        # 特征提取
        session = load_model()
        embeddings, valid_paths = extract_all(image_paths, session)

        # 保存特征
        save_embeddings(embeddings, valid_paths, np.zeros(len(valid_paths)))

        # 聚类
        labels = cluster_dbscan(embeddings, args.eps, args.min_samples)
        save_embeddings(embeddings, valid_paths, labels)  # 更新 labels

    # 整理文件
    if args.dry_run:
        print("\n[Dry-run] 不移动文件")
        cluster_ids = set(labels) - {-1}
        for cid in sorted(cluster_ids):
            count = list(labels).count(cid)
            print(f"  cluster_{cid:03d}: {count} 张")
        noise_count = list(labels).count(-1)
        print(f"  noise: {noise_count} 张")
    else:
        stats = organize_clusters(valid_paths, labels)
        report = {
            "eps": args.eps,
            "min_samples": args.min_samples,
            "total": len(valid_paths),
            "clusters": {k: v for k, v in sorted(stats.items())},
        }
        with open(REPORT_PATH, "w") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)

        print(f"\n{'='*60}")
        print("聚类结果:")
        for k, v in sorted(stats.items()):
            print(f"  {k}: {v} 张")
        print(f"  总计: {sum(stats.values())} 张")
        print(f"  报告: {REPORT_PATH}")
        print(f"{'='*60}")


if __name__ == "__main__":
    main()
