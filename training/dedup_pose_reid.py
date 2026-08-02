#!/usr/bin/env python3
"""
YOLO-Pose + ReID 去重清理

对 manual_body/ 的图片:
  1. YOLO11n-pose 检测 → 统计可见关键点数量 (conf > 0.3)
     - 关键点 < 8 → 人体不完整，移入 discard_body/
  2. 完整人体 → FastReID 提特征
  3. 同批内 cosine sim > 0.95 → 保留关键点最多的，其余移入 dup_discard/

输出:
  manual_body/      ← 清理后保留的独特完整人体
  discard_body/     ← 不完整人体（截断）
  dup_discard/      ← ReID 重复
"""
import os, sys, cv2, numpy as np
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
from ultralytics import YOLO

# ============================================================
MANUAL_DIR   = "/opt/hik_control/finetune_data/manual_body"
DISCARD_DIR  = "/opt/hik_control/finetune_data/discard_body"
DUP_DIR      = "/opt/hik_control/finetune_data/dup_discard"

POSE_CONF      = 0.3      # 关键点置信度阈值
MIN_KEYPOINTS  = 8        # 最少可见关键点数（17个中至少8个 → 完整人体）
DEDUP_SIM      = 0.95     # ReID 去重阈值
BATCH_SIZE     = 32
# ============================================================


def load_models():
    print("[模型] 加载 YOLO11n-pose...")
    proot = os.path.join(os.path.dirname(__file__), "..", "backend")
    pose = YOLO(os.path.join(proot, "yolo11n-pose.pt"))

    print("[模型] 加载 FastReID...")
    from reid_recognizer import ReIDRecognizer
    reid = ReIDRecognizer()
    reid._ensure_model()
    if not reid.ready:
        print("ReID 加载失败!")
        sys.exit(1)
    return pose, reid


def count_keypoints(pose_model, body_img):
    """检测人体姿态，返回 (num_visible_kpts, max_kpt_conf, kpt_coords)"""
    # 在完整图上的姿态检测（小图输入提高速度）
    h, w = body_img.shape[:2]
    scale = 640 / max(h, w)
    small = cv2.resize(body_img, (int(w * scale), int(h * scale)))
    results = pose_model(small, classes=[0], conf=POSE_CONF, verbose=False)
    best = (0, 0, None)
    for r in results:
        if r.keypoints is None:
            continue
        for kp in r.keypoints:
            xy = kp.xy.cpu().numpy()[0] / scale  # 还原到原图
            conf = kp.conf.cpu().numpy()[0]
            visible = int((conf > POSE_CONF).sum())
            if visible > best[0]:
                best = (visible, float(conf.max()) if len(conf) else 0, xy)
    return best


def main():
    print("=" * 55)
    print("  YOLO-Pose + ReID 去重清理")
    print(f"  输入: {MANUAL_DIR}")
    print("=" * 55)

    pose, reid = load_models()

    images = sorted(Path(MANUAL_DIR).glob("*.jpg"))
    print(f"\n待处理: {len(images)} 张\n")

    os.makedirs(DISCARD_DIR, exist_ok=True)
    os.makedirs(DUP_DIR, exist_ok=True)

    # ── 第一遍: pose 过滤 + 提特征 ──
    valid = []       # (path, num_kpts, embedding)
    n_discard = 0
    n_extract_fail = 0

    for i, p in enumerate(images):
        img = cv2.imread(str(p))
        if img is None:
            continue
        num_kpts, max_conf, _ = count_keypoints(pose, img)
        if num_kpts < MIN_KEYPOINTS:
            # 人体不完整 → 丢弃
            os.rename(str(p), os.path.join(DISCARD_DIR, p.name))
            n_discard += 1
            continue
        emb = reid.embed(img)
        if emb is None:
            n_extract_fail += 1
            continue
        valid.append((p, num_kpts, emb))
        if (i + 1) % 1000 == 0:
            print(f"  {i+1}/{len(images)} | 有效:{len(valid)} 丢弃:{n_discard}")

    print(f"\n[Pose过滤] 有效: {len(valid)}  不完整丢弃: {n_discard}  特征失败: {n_extract_fail}")

    # ── 第二遍: ReID 去重 ──
    n_dup = 0
    if len(valid) > 1:
        embs = np.array([v[2] for v in valid])
        sim = np.dot(embs, embs.T)
        keep = set(range(len(valid)))
        for i in range(len(valid)):
            if i not in keep:
                continue
            for j in range(i + 1, len(valid)):
                if j not in keep:
                    continue
                if sim[i, j] > DEDUP_SIM:
                    # 保留关键点多的
                    if valid[i][1] >= valid[j][1]:
                        keep.discard(j)
                    else:
                        keep.discard(i)
                        break

        # 移动重复
        for i, (p, _, _) in enumerate(valid):
            if i not in keep:
                os.rename(str(p), os.path.join(DUP_DIR, p.name))
                n_dup += 1

    remaining = len(list(Path(MANUAL_DIR).glob("*.jpg")))
    print(f"\n[ReID去重] 重复: {n_dup}")
    print(f"\n{'='*55}")
    print(f"  完成!")
    print(f"  保留(独特完整人体): {remaining}")
    print(f"  不完整丢弃: {n_discard}")
    print(f"  重复丢弃: {n_dup}")
    print(f"{'='*55}")


if __name__ == "__main__":
    main()
