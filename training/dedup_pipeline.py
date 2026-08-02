#!/usr/bin/env python3
"""
FastReID 数据集多阶段去重与样本均衡脚本

数据: 同一摄像头视频流 YOLO 检出的人体框 (可含每个 ID 数百~上千张高度相似图)

阶段:
  0. (可选) 合并目录回 manual_body
  1. 时序去重: 相邻帧 姿态变化小 + 外观变化小 → 仅保留一帧
  2. 姿态聚类分组: front/left/right/back + 组内外观去重
  3. 人脸辅助校验: face embedding 与 ID 人脸中心一致性 (仅有人脸帧)
  4. 质量过滤: 尺寸/宽高比/遮挡/模糊/检测置信度
  5. PK 采样均衡: 按姿态组加权/过采样 + 生成 train_list.txt

用法:
  # 标注数据 (person_XX-姓名/body/ 已就绪)
  .venv/bin/python3 ../deploy/dedup_pipeline.py --labeled
  # 未标注批量清理 (manual_body)
  .venv/bin/python3 ../deploy/dedup_pipeline.py --unlabeled
  # 合并目录后重跑
  .venv/bin/python3 ../deploy/dedup_pipeline.py --merge --unlabeled
"""

import os, sys, json, time, argparse
from pathlib import Path
import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
from ultralytics import YOLO

# ════════════════════════════════════════════════════════════
# 阈值配置（集中调参）
CONFIG = {
    # ── Stage 1 时序去重 ──
    "TEMP_POSE_L2": 30.0,        # 相邻帧归一化关键点 L2 距离 < 此值 视为姿态未变
    "TEMP_REID_SIM": 0.95,       # 相邻帧 ReID 余弦相似度 > 此值 视为外观未变
    # ── Stage 2 姿态分组+组内去重 ──
    "POSE_GROUPS": ["front", "left", "right", "back", "unknown"],
    "POSE_REID_SIM": 0.92,       # 同姿态组内去重阈值（宽松些，组内本来就相似）
    # ── Stage 3 人脸校验 ──
    "FACE_CONF_MIN": 0.6,        # 人脸检测置信度下限
    "FACE_CONSIST_SIM": 0.50,    # face embedding 与 ID 人脸中心最小相似度
    "FACE_MATCH_STRICT": 0.55,   # 高于此值强确认，低于 FACE_CONSIST_SIM 标记可疑
    # ── Stage 4 质量过滤 ──
    "MIN_BBOX_H": 100,           # 人体框最小高度
    "MIN_BBOX_W": 40,            # 最小宽度
    "ASPECT_MIN": 0.2,           # w/h 下限
    "ASPECT_MAX": 0.8,           # w/h 上限
    "MIN_VISIBLE_KPTS": 8,       # 可见关键点下限 (COCO 17 点)
    "MIN_LAPLACIAN_VAR": 60.0,   # 拉普拉斯方差（模糊度）下限
    "MIN_DET_CONF": 0.5,         # 检测置信度下限
    # ── Stage 5 PK 采样 ──
    "PK_P": 16,                  # batch 中 ID 数
    "PK_K": 4,                   # 每个 ID 抽取图数
    "POSE_BALANCE_MIN": 8,       # 每姿态组最少保留数（不足则过采样到该值）
    "POSE_OVER_SAMPLE": 3,       # 少样本姿态组过采样倍数上限
    # ── 通用 ──
    "BATCH_SIZE": 32,            # ReID/pose 推理批大小
    "KP_CONF": 0.3,              # 关键点可见置信度
    "KEEP_DISCARD": True,        # 被剔除的样本保留到 *_discard 目录（不真删）
}

# ════════════════════════════════════════════════════════════
ROOT       = "/opt/hik_control/finetune_data"
MANUAL_DIR = os.path.join(ROOT, "manual_body")
# 输出
CLEAN_DIR    = os.path.join(ROOT, "clean")
LIST_OUT    = os.path.join(ROOT, "train_list.txt")
REPORT_OUT  = os.path.join(ROOT, "dedup_report.json")
POSE_CONF    = CONFIG["KP_CONF"]


# ────────────────────────────────────────────────────────────
# 工具函数
# ────────────────────────────────────────────────────────────
def parse_frame_no(fname):
    """从文件名提取帧号用于时序排序: CH3_20260330_0850-0910_f10000_00240.jpg → 10000"""
    m = fname.split("_f")[-1].split("_")[0]
    try:
        return int(m)
    except ValueError:
        return 0


def laplacian_var(img):
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def classify_view(kpts, confs):
    """COCO 17 关键点 → 视角分类"""
    vis = confs > POSE_CONF
    nose = vis[0]
    eyes = vis[1] and vis[2]
    ls, rs = vis[5], vis[6]
    both_shoulders = ls and rs
    if both_shoulders:
        return "front" if (eyes or nose) else "back"
    if ls != rs:
        return "left" if ls else "right"
    # 肩膀不可见，退回髋部判断
    lh, rh = vis[11], vis[12]
    if both_shoulders or (lh and rh):
        # 髋宽 vs 肩宽不成比例，粗略用 nose
        return "front" if nose else "back"
    return "unknown"


# ────────────────────────────────────────────────────────────
# 模型加载
# ────────────────────────────────────────────────────────────
def load_models():
    print("[模型] 加载 YOLO11n-pose...")
    proot = os.path.join(os.path.dirname(__file__), "..", "backend")
    pose = YOLO(os.path.join(proot, "yolo11n-pose.pt"))
    print("[模型] 加载 FastReID ONNX...")
    from reid_recognizer import ReIDRecognizer
    reid = ReIDRecognizer()
    reid._ensure_model()
    face = None
    try:
        from face_recognizer import FaceRecognizer
        face = FaceRecognizer()
        print("[模型] InsightFace: OK")
    except Exception as e:
        print(f"[模型] InsightFace: 跳过 ({e})")
    return pose, reid, face


# ────────────────────────────────────────────────────────────
# 单图特征提取
# ────────────────────────────────────────────────────────────
def extract_features(path, pose_model, reid, face):
    """返回 dict 或 None(不可读)"""
    img = cv2.imread(str(path))
    if img is None:
        return None
    h, w = img.shape[:2]
    feat = {
        "path": str(path),
        "name": path.name,
        "frame": parse_frame_no(path.name),
        "h": h, "w": w,
        "blur": laplacian_var(img),
        "pose_view": "unknown",
        "kpts_visible": 0,
        "kpts_norm": None,
        "reid": None,
        "face_emb": None,
        "face_conf": 0.0,
    }

    # 姿态
    scale = 640 / max(h, w)
    small = cv2.resize(img, (int(w * scale), int(h * scale)))
    results = pose_model(small, classes=[0], conf=POSE_CONF, verbose=False)
    best_kpts, best_conf = None, None
    for r in results:
        if r.keypoints is not None:
            for kp in r.keypoints:
                xy = kp.xy.cpu().numpy()[0] / scale
                cf = kp.conf.cpu().numpy()[0]
                if best_conf is None or (cf > POSE_CONF).sum() > (best_conf > POSE_CONF).sum():
                    best_kpts, best_conf = xy, cf
    if best_kpts is not None:
        feat["kpts_visible"] = int((best_conf > POSE_CONF).sum())
        feat["kpts_norm"] = (best_kpts / np.array([w, h])).astype(np.float32)  # 归一化
        feat["pose_view"] = classify_view(best_kpts, best_conf)

    # ReID
    try:
        emb = reid.embed(img)
        if emb is not None:
            feat["reid"] = emb.astype(np.float32)
    except Exception:
        pass

    # 人脸
    if face is not None and getattr(face, "ready", False):
        try:
            faces = face.detect(img)
            for fb in faces:
                fx1, fy1, fx2, fy2 = fb
                if (fx2 - fx1) < 30:
                    continue
                fcrop = img[fy1:fy2, fx1:fx2]
                emb = face.embed_face(fcrop)
                if emb is not None:
                    feat["face_emb"] = emb.astype(np.float32)
                    feat["face_conf"] = 1.0  # face.detect 无置信度时置1
                    break
        except Exception:
            pass
    return feat


# ────────────────────────────────────────────────────────────
# Stage 1: 时序去重
# ────────────────────────────────────────────────────────────
def stage1_temporal(items):
    """items 已按 frame 排序。相邻帧 姿态+外观 都很相似 → 保留前一帧"""
    kept = []
    dropped = 0
    for it in items:
        if kept:
            prev = kept[-1]
            # 姿态距离 (归一化 L2)
            pose_sim = True
            if it["kpts_norm"] is not None and prev["kpts_norm"] is not None:
                d = np.linalg.norm(it["kpts_norm"] - prev["kpts_norm"])
                pose_sim = d < CONFIG["TEMP_POSE_L2"]
            # 外观相似
            app_sim = False
            if it["reid"] is not None and prev["reid"] is not None:
                app_sim = float(np.dot(it["reid"], prev["reid"])) > CONFIG["TEMP_REID_SIM"]
            if pose_sim and app_sim:
                dropped += 1
                continue
        kept.append(it)
    return kept, dropped


# ────────────────────────────────────────────────────────────
# Stage 2: 姿态分组 + 组内去重
# ────────────────────────────────────────────────────────────
def stage2_pose_dedup(items):
    """按姿态分组，组内 ReID 相似 > 阈值 保留最清晰的"""
    groups = {g: [] for g in CONFIG["POSE_GROUPS"]}
    for it in items:
        groups[it["pose_view"]].append(it)
    kept = []
    dropped = 0
    for gname, gitems in groups.items():
        if not gitems:
            continue
        # 按清晰度降序，贪心去重
        gitems.sort(key=lambda x: -x["blur"])
        for it in gitems:
            dup = False
            for k in kept:
                if k["pose_view"] != gname:
                    continue
                if it["reid"] is not None and k["reid"] is not None:
                    if float(np.dot(it["reid"], k["reid"])) > CONFIG["POSE_REID_SIM"]:
                        dup = True
                        break
            if dup:
                dropped += 1
            else:
                kept.append(it)
    # kept 已混排，重新按 frame 排序
    kept.sort(key=lambda x: x["frame"])
    return kept, dropped, {g: len(v) for g, v in groups.items()}


# ────────────────────────────────────────────────────────────
# Stage 3: 人脸一致性校验 (需 ID 标签)
# ────────────────────────────────────────────────────────────
def stage3_face_check(items):
    """计算每人脸中心，标记不一致样本。返回 (kept, suspicious)"""
    # 先收集各 ID 的人脸中心
    face_centers = {}
    for it in items:
        if it.get("face_emb") is not None:
            pid = it.get("person_id")
            face_centers.setdefault(pid, []).append(it["face_emb"])
    centers = {}
    for pid, embs in face_centers.items():
        centers[pid] = np.mean(np.array(embs), axis=0)
    suspicious = []
    kept = []
    for it in items:
        if it.get("face_emb") is not None and it.get("person_id") in centers:
            sim = float(np.dot(it["face_emb"], centers[it["person_id"]]))
            if sim < CONFIG["FACE_CONSIST_SIM"]:
                suspicious.append(it)
                continue
        kept.append(it)
    return kept, suspicious


# ────────────────────────────────────────────────────────────
# Stage 4: 质量过滤
# ────────────────────────────────────────────────────────────
def stage4_quality(items):
    kept, discarded = [], []
    for it in items:
        h, w = it["h"], it["w"]
        aspect = w / h
        ok = True
        if h < CONFIG["MIN_BBOX_H"] or w < CONFIG["MIN_BBOX_W"]:
            ok = False
        elif not (CONFIG["ASPECT_MIN"] <= aspect <= CONFIG["ASPECT_MAX"]):
            ok = False
        elif it["kpts_visible"] < CONFIG["MIN_VISIBLE_KPTS"]:
            ok = False
        elif it["blur"] < CONFIG["MIN_LAPLACIAN_VAR"]:
            ok = False
        if ok:
            kept.append(it)
        else:
            discarded.append(it)
    return kept, discarded


# ────────────────────────────────────────────────────────────
# Stage 5: PK 采样 + 姿态均衡
# ────────────────────────────────────────────────────────────
def stage5_balance(items):
    """按 ID+姿态组统计，输出每个 (ID, 姿态) 的数量与过采样建议"""
    stats = {}   # pid → {pose: count}
    for it in items:
        pid = it.get("person_id", 0)
        pose = it.get("pose_view", "unknown")
        stats.setdefault(pid, {}).setdefault(pose, 0)
        stats[pid][pose] += 1

    # 过采样计划: (pid, pose, count, repeats)
    oversample = []
    for pid, poses in sorted(stats.items()):
        for gname, cnt in poses.items():
            if 0 < cnt < CONFIG["POSE_BALANCE_MIN"]:
                repeats = min(CONFIG["POSE_OVER_SAMPLE"],
                              max(1, CONFIG["POSE_BALANCE_MIN"] // cnt))
                oversample.append((pid, gname, cnt, repeats))
            else:
                oversample.append((pid, gname, cnt, 1))
    return stats, oversample


# ────────────────────────────────────────────────────────────
# 主流程
# ────────────────────────────────────────────────────────────
def process_id_items(name, items, pose, reid, face, out_root):
    """处理一个 ID（或一组未标注样本）的完整流水线"""
    print(f"\n{'─'*50}")
    print(f"[{name}] 输入 {len(items)} 张")
    print(f"{'─'*50}")

    # Stage 1 时序去重
    items.sort(key=lambda x: x["frame"])
    items, d1 = stage1_temporal(items)
    print(f"  Stage1 时序去重: {len(items)+d1} → {len(items)} (去 {d1})")

    # Stage 2 姿态分组去重
    items, d2, pose_stats = stage2_pose_dedup(items)
    print(f"  Stage2 姿态去重: {len(items)+d2} → {len(items)} (去 {d2})")
    print(f"    姿态分布: {pose_stats}")

    # Stage 3 人脸校验
    suspicious = []
    if face is not None:
        items, suspicious = stage3_face_check(items)
        print(f"  Stage3 人脸校验: 可疑 {len(suspicious)} 张")

    # Stage 4 质量过滤
    items, discarded = stage4_quality(items)
    print(f"  Stage4 质量过滤: {len(items)+len(discarded)} → {len(items)} (剔 {len(discarded)})")

    # 保存
    kept_dir = out_root
    os.makedirs(kept_dir, exist_ok=True)
    for it in items:
        cv2.imwrite(os.path.join(kept_dir, it["name"]), cv2.imread(it["path"]))
    if CONFIG["KEEP_DISCARD"] and discarded:
        d_dir = os.path.join(ROOT, "q_discard", name)
        os.makedirs(d_dir, exist_ok=True)
        for it in discarded:
            cv2.imwrite(os.path.join(d_dir, it["name"]), cv2.imread(it["path"]))
    if CONFIG["KEEP_DISCARD"] and suspicious:
        s_dir = os.path.join(ROOT, "suspicious", name)
        os.makedirs(s_dir, exist_ok=True)
        for it in suspicious:
            cv2.imwrite(os.path.join(s_dir, it["name"]), cv2.imread(it["path"]))
    return items, {"stage1": d1, "stage2": d2, "stage3": len(suspicious),
                   "stage4": len(discarded), "pose": pose_stats}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--labeled", action="store_true", help="处理 person_XX-姓名/body/ 标注目录")
    ap.add_argument("--unlabeled", action="store_true", help="处理 manual_body 未标注目录")
    ap.add_argument("--merge", action="store_true", help="先把 discard/dup 目录合回 manual_body")
    ap.add_argument("--save-json", action="store_true", help="导出特征到 dedup_features.npz")
    args = ap.parse_args()

    print("=" * 55)
    print("  FastReID 数据集多阶段去重与均衡")
    print(f"  阈值: {json.dumps(CONFIG, ensure_ascii=False)}")
    print("=" * 55)

    if args.merge:
        for sub in ["discard_body", "dup_discard"]:
            src = os.path.join(ROOT, sub)
            if os.path.isdir(src):
                for f in Path(src).glob("*.jpg"):
                    os.rename(str(f), os.path.join(MANUAL_DIR, f.name))
                os.rmdir(src)
        n = len(list(Path(MANUAL_DIR).glob("*.jpg")))
        print(f"[合并] manual_body 现有 {n} 张")

    pose, reid, face = load_models()

    if args.labeled:
        targets = []
        for d in sorted(Path(ROOT).glob("person_*/body")):
            pid_name = d.parent.name  # person_43-邓钦之
            targets.append((pid_name, sorted(d.glob("*.jpg"))))
    else:
        targets = [("manual_body", sorted(Path(MANUAL_DIR).glob("*.jpg")))]

    if not targets:
        print("无数据"); return

    total_in = sum(len(fs) for _, fs in targets)
    print(f"\n待处理: {total_in} 张, {len(targets)} 组")

    report = {}
    all_features = {}
    for name, files in targets:
        if not files:
            continue
        # 特征提取
        items = []
        t0 = time.time()
        for i, f in enumerate(files):
            feat = extract_features(f, pose, reid, face)
            if feat:
                items.append(feat)
            if (i + 1) % 1000 == 0:
                print(f"  [{name}] 特征 {i+1}/{len(files)} ({time.time()-t0:.0f}s)")
        print(f"  [{name}] 特征提取完成 {len(items)} 张 ({time.time()-t0:.0f}s)")

        if args.save_json:
            all_features[name] = items

        # 流水线
        out_root = os.path.join(CLEAN_DIR, name)
        kept, st = process_id_items(name, items, pose, reid, face, out_root)
        report[name] = {"in": len(files), "out": len(kept), **st}

    # 汇总
    print(f"\n{'='*55}")
    print("  完成!")
    for name, r in report.items():
        print(f"  {name}: {r['in']} → {r['out']} ({r['in']-r['out']} 去除)")
    print(f"  干净输出: {CLEAN_DIR}")
    with open(REPORT_OUT, "w") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    print(f"  报告: {REPORT_OUT}")

    # Stage 5: train_list (标注数据才有 person_id)
    if args.labeled:
        # 重新对干净目录评估姿态并生成列表
        clean_items = []
        for name, fs in targets:
            pid = int(name.split("_")[1].split("-")[0])
            for p in sorted(Path(os.path.join(CLEAN_DIR, name)).glob("*.jpg")):
                img = cv2.imread(str(p))
                if img is None:
                    continue
                h, w = img.shape[:2]
                scale = 640 / max(h, w)
                small = cv2.resize(img, (int(w * scale), int(h * scale)))
                res = pose(small, classes=[0], conf=POSE_CONF, verbose=False)
                view = "unknown"
                for r in res:
                    if r.keypoints is not None:
                        for kp in r.keypoints:
                            xy = kp.xy.cpu().numpy()[0] / scale
                            cf = kp.conf.cpu().numpy()[0]
                            view = classify_view(xy, cf)
                            break
                    break
                clean_items.append({
                    "path": str(p), "person_id": pid, "pose_view": view,
                })
        stats, oversample = stage5_balance(clean_items)
        with open(LIST_OUT, "w") as f:
            for it in clean_items:
                f.write(f"{it['path']} {it['person_id']} {it['pose_view']}\n")
        print(f"\n[PK采样] 生成 {LIST_OUT} ({len(clean_items)} 行)")
        for pid, poses in sorted(stats.items()):
            print(f"  ID {pid}: {poses}")
        print(f"  过采样建议 (少样本姿态组):")
        for pid, gname, cnt, rep in oversample:
            if rep > 1:
                print(f"    ID {pid} {gname}: {cnt} 张 → x{rep}")


if __name__ == "__main__":
    main()
