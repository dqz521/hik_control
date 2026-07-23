"""
双开玻璃门状态检测模块
通过计算机视觉分析 RTSP 视频流中的门缝区域来判断门是否打开
支持旋转 ROI（适配摄像头倾斜角度）
"""
import cv2
import numpy as np
from datetime import datetime
from collections import deque


class GlassDoorDetector:
    """双开玻璃门开关状态检测器"""

    def __init__(self):
        # ROI 配置（比例值，相对于画面尺寸）
        # x, y: 旋转前的正交框左上角
        # w, h: 框宽高
        # angle: 顺时针旋转角度（度），10度表示框从左到右向右倾斜
        self.roi_config = {
            "center_gap": {"x": 0.73, "y": 0.10, "w": 0.03, "h": 0.50, "angle": 10},
            "left_door":  {"x": 0.66, "y": 0.19, "w": 0.08, "h": 0.05, "angle": 31},
            "right_door": {"x": 0.76, "y": 0.35, "w": 0.13, "h": 0.05, "angle": 33},
        }

        # 状态
        self.is_open = False
        self.confidence = 0.0

        # 历史平滑（避免抖动）
        self.score_history = deque(maxlen=10)

        # 参考帧（关门状态下的基准，首次自动采集）
        self.reference_frame = None
        self.reference_collected = False
        self.calibration_frames = 0
        self.calibration_needed = 30  # 采集30帧作为参考

        # 前一帧 ROI（用于运动检测）
        self.prev_gap_roi = None
        self.prev_left_roi = None
        self.prev_right_roi = None

        # 夜晚灰阶模式检测
        self.night_mode = False              # 当前是否为夜晚灰阶模式
        self.night_mode_history = deque(maxlen=15)  # 15帧平滑确认

    def reset_calibration(self):
        """重置校准参考帧"""
        self.reference_frame = None
        self.reference_collected = False
        self.calibration_frames = 0
        self.prev_gap_roi = None
        self.prev_left_roi = None
        self.prev_right_roi = None
        self.night_mode = False
        self.night_mode_history.clear()

    def detect(self, frame):
        """
        检测门是否打开
        返回: (is_open: bool, confidence: float, debug_frame: np.ndarray, scores: dict)
        """
        h, w = frame.shape[:2]
        debug_frame = frame.copy()

        # 获取旋转 ROI 参数
        rois = self._get_rois(w, h)

        # 提取门缝 ROI（旋转后）
        gap_roi = self._extract_rotated_roi(frame, *rois["center_gap"])

        # 提取左/右门扇 ROI（旋转后）
        left_roi = self._extract_rotated_roi(frame, *rois["left_door"])
        right_roi = self._extract_rotated_roi(frame, *rois["right_door"])

        # 调试：画旋转 ROI 框（黄色=门缝，绿色=门扇）
        for name, (cx, cy, rw, rh, angle) in rois.items():
            color = (0, 255, 255) if name == "center_gap" else (0, 255, 0)
            # 用 RotatedRect 画旋转矩形
            rect = ((cx, cy), (rw, rh), angle)
            box = cv2.boxPoints(rect)
            box = np.int32(box)
            cv2.drawContours(debug_frame, [box], 0, color, 2)
            cv2.putText(debug_frame, name, (int(cx - rw//2), int(cy - rh//2) - 5),
                       cv2.FONT_HERSHEY_SIMPLEX, 0.4, color, 1)

        # ---- 方法1: 边缘密度检测 ----
        edge_score = self._edge_density_score(gap_roi)

        # ---- 方法2: 像素方差（开门后背景与门面不同）----
        variance_score = self._variance_score(gap_roi)

        # ---- 方法3: 参考帧差异（如果有的话）----
        diff_score = 0.5
        if self.reference_collected and self.reference_frame is not None:
            cx, cy, rw, rh, angle = rois["center_gap"]
            ref_roi = self._extract_rotated_roi(
                self.reference_frame, cx, cy, rw, rh, angle)
            diff_score = self._diff_score(gap_roi, ref_roi)
        else:
            self._collect_reference(frame)

        # ---- 方法4: 门缝黑线检测（关门时双开门中间有明显竖黑线）----
        seam_score = self._dark_seam_score(gap_roi)

        # ---- 方法5: 运动检测（开门有人通过时 ROI 变化剧烈）----
        motion_score = self._motion_score(gap_roi)

        # ---- 方法6: 门扇白色块检测（左+右门扇）----
        door_panel_score = self._door_panel_disappear_score(
            left_roi, right_roi)

        # ---- 检测是否为夜晚灰阶模式 ----
        is_night = self._detect_night_mode(frame)

        # ==== 根据模式选择评分公式 ====
        if is_night:
            # 夜晚灰阶模式：门缝黑线和边缘判断权重大大提高
            # 开门时：门扇间出现深色缝隙(seam高)，背景边缘增多(edge相对高)
            # 关门时：均匀灰阶门面，seam和edge都极低
            edge_night = min(edge_score / 0.30, 1.0)  # 放大边缘信号
            raw_score = ((1-seam_score) * 0.45 +
                         (1-edge_night) * 0.40 +
                         motion_score * 0.05 +
                         diff_score * 0.05 +
                         variance_score * 0.05)
        else:
            # 白天模式：原有六项加权
            raw_score = ((1.0 - seam_score) * 0.35 +
                         door_panel_score * 0.25 +
                         motion_score * 0.10 +
                         diff_score * 0.10 +
                         variance_score * 0.05 +
                         (1.0 - edge_score) * 0.15)

        # 历史平滑
        self.score_history.append(raw_score)
        smooth_score = np.mean(self.score_history) if self.score_history else raw_score

        # 阈值判断
        threshold = 0.45
        self.is_open = smooth_score > threshold
        self.confidence = abs(smooth_score - threshold) * 2

        # 调试信息绘制
        status_color = (0, 255, 0) if self.is_open else (0, 0, 255)
        status_text = f"DOOR: {'OPEN' if self.is_open else 'CLOSED'} ({self.confidence:.1%})"
        cv2.putText(debug_frame, status_text, (10, h - 40),
                   cv2.FONT_HERSHEY_SIMPLEX, 0.7, status_color, 2)

        # 评分条
        bar_w = 200
        bar_h = 16
        bar_x, bar_y = w - bar_w - 10, h - 40
        cv2.rectangle(debug_frame, (bar_x, bar_y), (bar_x+bar_w, bar_y+bar_h),
                     (60, 60, 60), -1)
        cv2.rectangle(debug_frame, (bar_x, bar_y),
                     (bar_x+int(bar_w*min(float(smooth_score), 1.0)), bar_y+bar_h),
                     status_color, -1)
        cv2.putText(debug_frame, f"score: {smooth_score:.2f}", (bar_x, bar_y-5),
                   cv2.FONT_HERSHEY_SIMPLEX, 0.4, (200, 200, 200), 1)

        # 六项子评分显示
        sub_text = (
            f"seam:{seam_score:.2f} panel:{door_panel_score:.2f} "
            f"mot:{motion_score:.2f} diff:{diff_score:.2f}"
        )
        cv2.putText(debug_frame, sub_text, (bar_x, bar_y + bar_h + 15),
                   cv2.FONT_HERSHEY_SIMPLEX, 0.35, (180, 180, 180), 1)
        sub_text2 = f"var:{variance_score:.2f} edge:{edge_score:.2f}"
        cv2.putText(debug_frame, sub_text2, (bar_x, bar_y + bar_h + 30),
                   cv2.FONT_HERSHEY_SIMPLEX, 0.35, (180, 180, 180), 1)

        # 校准状态
        if not self.reference_collected:
            cv2.putText(debug_frame, "CALIBRATING...", (w//2-80, 60),
                       cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 200, 255), 2)

        # 夜晚模式标识
        if self.night_mode:
            cv2.putText(debug_frame, "NIGHT MODE", (10, 60),
                       cv2.FONT_HERSHEY_SIMPLEX, 0.5, (200, 150, 255), 1, cv2.LINE_AA)

        return (bool(self.is_open), float(self.confidence), debug_frame,
                {"seam": float(seam_score), "motion": float(motion_score),
                 "diff": float(diff_score), "variance": float(variance_score),
                 "edge": float(edge_score), "panel": float(door_panel_score),
                 "night": 1.0 if self.night_mode else 0.0})

    def _get_rois(self, w, h):
        """根据画面尺寸计算旋转 ROI 参数 (cx, cy, rw, rh, angle)"""
        rois = {}
        for name, cfg in self.roi_config.items():
            rx = int(cfg["x"] * w)
            ry = int(cfg["y"] * h)
            rw = int(cfg["w"] * w)
            rh = int(cfg["h"] * h)
            angle = cfg.get("angle", 0)
            cx = rx + rw // 2
            cy = ry + rh // 2
            rois[name] = (cx, cy, rw, rh, angle)
        return rois

    def draw_rois(self, frame):
        """在任意帧上绘制三个检测 ROI 框"""
        h, w = frame.shape[:2]
        rois = self._get_rois(w, h)
        for name, (cx, cy, rw, rh, angle) in rois.items():
            color = (0, 255, 255) if name == "center_gap" else (0, 255, 0)
            rect = ((cx, cy), (rw, rh), angle)
            box = cv2.boxPoints(rect)
            box = np.int32(box)
            cv2.drawContours(frame, [box], 0, color, 2)
            cv2.putText(frame, name, (int(cx - rw // 2), int(cy - rh // 2) - 5),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.4, color, 1)
        return frame

    def _extract_rotated_roi(self, frame, cx, cy, rw, rh, angle):
        """
        从画面中提取旋转后的 ROI 区域
        返回与旋转框对齐的正交图像
        """
        if frame is None or frame.size == 0:
            return np.zeros((rh, rw, 3), dtype=np.uint8)

        # 获取旋转矩形的最小外接矩形
        rect = ((cx, cy), (rw, rh), angle)
        box = cv2.boxPoints(rect)
        box = np.int32(box)

        # 外接矩形的边界
        x_min = max(0, np.min(box[:, 0]))
        y_min = max(0, np.min(box[:, 1]))
        x_max = min(frame.shape[1], np.max(box[:, 0]))
        y_max = min(frame.shape[0], np.max(box[:, 1]))

        if x_max <= x_min or y_max <= y_min:
            return np.zeros((rh, rw, 3), dtype=np.uint8)

        # 用 getRectSubPix 提取旋转区域
        try:
            rotated = cv2.getRectSubPix(frame, (rw, rh), (float(cx), float(cy)))
            # 再旋转回来（抵消 ROI 角度）
            M = cv2.getRotationMatrix2D((rw/2, rh/2), angle, 1.0)
            rotated = cv2.warpAffine(rotated, M, (rw, rh),
                                     borderMode=cv2.BORDER_REPLICATE)
            return rotated
        except Exception:
            return np.zeros((rh, rw, 3), dtype=np.uint8)

    def _edge_density_score(self, roi):
        """
        计算 ROI 内的边缘密度
        关门时门缝处有连续垂直边缘（高密度）
        开门时背景透出，边缘可能减少或分散
        返回 0~1，越高表示边缘越多（更可能是关门）
        """
        if roi.size == 0:
            return 0.5

        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        # Canny 边缘检测
        edges = cv2.Canny(gray, 50, 150)
        # 计算边缘像素比例
        edge_ratio = np.count_nonzero(edges) / edges.size
        # 归一化（经验阈值：关门时约 3-8% 边缘，开门时可能更低或更高取决于背景）
        return min(edge_ratio * 15, 1.0)

    def _variance_score(self, roi):
        """
        计算 ROI 像素方差
        玻璃门面通常较均匀（低方差），背景通常更复杂（高方差）
        返回 0~1，越高表示变化越大（更可能是开门）
        """
        if roi.size == 0:
            return 0.5

        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        # 标准差
        std = np.std(gray)
        # 归一化（经验值：门面 std ~20-40，背景 ~50-80）
        return min(std / 80.0, 1.0)

    def _diff_score(self, roi, ref_roi):
        """
        与参考帧（关门状态）比较差异
        返回 0~1，越高差异越大（更可能是开门）
        """
        if roi.shape != ref_roi.shape:
            return 0.5

        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        ref_gray = cv2.cvtColor(ref_roi, cv2.COLOR_BGR2GRAY)

        # 结构相似性简化版：MSE
        mse = np.mean((gray.astype(float) - ref_gray.astype(float)) ** 2)
        # MSE 归一化
        return min(mse / 5000.0, 1.0)

    def _collect_reference(self, full_frame):
        """采集关门参考帧（保存完整画面以便后续旋转提取）"""
        if full_frame is None or full_frame.size == 0:
            return
        self.calibration_frames += 1
        if self.calibration_frames >= self.calibration_needed and not self.reference_collected:
            self.reference_frame = full_frame.copy()
            self.reference_collected = True
            print("[DoorDetector] 参考帧已采集（假设当前为关门状态）")

    def _dark_seam_score(self, roi):
        """
        门缝黑线检测 —— 双开玻璃门关闭时中间有明显的垂直暗线
        核心思路：
          1. 逐列计算平均亮度，找到最暗的那一列
          2. 计算该列与相邻列的亮度对比度
          3. 对比度越高 = 黑线越明显 = 门关闭的信号越强
        返回 0~1，越高表示黑线越明显（更可能是关门）
        """
        if roi.size == 0:
            return 0.0

        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        h, w = gray.shape

        if w < 3:
            return 0.0

        # 1. 逐列计算平均亮度
        col_means = np.mean(gray, axis=0)  # shape: (w,)

        # 2. 找到最暗的列
        min_col_idx = int(np.argmin(col_means))
        min_val = float(col_means[min_col_idx])

        # 3. 计算该列两侧邻域的平均亮度（排除最暗列本身）
        margin = max(2, w // 6)
        left_start = max(0, min_col_idx - margin)
        left_end = max(0, min_col_idx - 2)
        right_start = min(w, min_col_idx + 2)
        right_end = min(w, min_col_idx + margin)

        neighbors = []
        if left_end > left_start:
            neighbors.extend(col_means[left_start:left_end])
        if right_end > right_start:
            neighbors.extend(col_means[right_start:right_end])

        if len(neighbors) == 0:
            return 0.0

        surround_mean = float(np.mean(neighbors))

        # 4. 对比度 = (周围亮度 - 缝亮度) / 周围亮度
        if surround_mean < 10:
            return 0.0
        contrast = (surround_mean - min_val) / surround_mean
        contrast = max(0.0, contrast)

        # 5. 归一化到 0~1（经验：对比度 0.15+ 表示明显黑线）
        return min(contrast / 0.25, 1.0)

    def _motion_score(self, roi):
        """
        运动检测 —— 开门有人通过时 ROI 区域与上一帧差异巨大
        核心思路：
          1. 与上一帧做帧差
          2. 统计变化像素占比
          3. 变化越大 → 有人/物通过 → 门开了
        返回 0~1，越高表示运动越多（更可能是开门）
        """
        if roi.size == 0:
            return 0.0

        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)

        if self.prev_gap_roi is None or self.prev_gap_roi.shape != gray.shape:
            self.prev_gap_roi = gray.copy()
            return 0.0

        # 帧差
        diff = cv2.absdiff(gray, self.prev_gap_roi)

        # 二值化：阈值 30（排除光照微小波动）
        _, thresh = cv2.threshold(diff, 30, 255, cv2.THRESH_BINARY)

        # 变化像素比例
        changed_ratio = np.count_nonzero(thresh) / thresh.size

        # 保存当前帧给下一轮
        self.prev_gap_roi = gray.copy()

        # 归一化：2% 以上变化即认为有明显运动
        return min(changed_ratio / 0.05, 1.0)

    def _door_panel_disappear_score(self, left_roi, right_roi):
        """
        门扇白色块检测 —— 直接检测白色像素比例
        核心思路：关门时玻璃门扇上有大量白色/高亮反光块，
        开门后门扇移出 ROI 区域，白色像素大幅减少 → 背景露出。
        
        算法：
        1. 计算左/右门扇 ROI 中亮度>160 的白色像素比例
        2. 白色比例越高 = 门扇还在原位 = 关门状态
        3. 白色比例越低 = 门扇已移开 = 开门状态
        4. 结合左右门扇取平均
        
        返回 0~1，越高表示门开了（白色像素少）
        """
        def white_ratio(roi):
            """计算 ROI 中白色/高亮像素的比例"""
            if roi is None or roi.size == 0:
                return 0.0
            gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
            # 亮度 > 160 视为白色反光块（降低阈值以捕获更多反光）
            return np.count_nonzero(gray > 160) / gray.size

        # 当前帧白色比例
        cur_left = white_ratio(left_roi)
        cur_right = white_ratio(right_roi)
        cur_avg = (cur_left + cur_right) / 2.0

        # 白色比例 → 开关门映射
        # 白色比例 >= 15% → 大量白块 = 关门 → score = 0
        # 白色比例 = 0%  → 无白块 = 开门 → score = 1
        # 中间线性映射
        max_white = 0.15  # 15% 白块即视为关门
        normalized = min(cur_avg / max_white, 1.0)
        base_score = 1.0 - normalized  # 反转：白块多→低分（关门），白块少→高分（开门）

        # 运动加成：如果左右门扇 ROI 内有运动，说明门扇正在移动
        motion_bonus = 0.0
        if self.prev_left_roi is not None and self.prev_right_roi is not None:
            left_gray = cv2.cvtColor(left_roi, cv2.COLOR_BGR2GRAY)
            right_gray = cv2.cvtColor(right_roi, cv2.COLOR_BGR2GRAY)
            if (left_gray.shape == self.prev_left_roi.shape and
                    right_gray.shape == self.prev_right_roi.shape):
                left_diff = cv2.absdiff(left_gray, self.prev_left_roi)
                right_diff = cv2.absdiff(right_gray, self.prev_right_roi)
                _, left_thresh = cv2.threshold(left_diff, 30, 255, cv2.THRESH_BINARY)
                _, right_thresh = cv2.threshold(right_diff, 30, 255, cv2.THRESH_BINARY)
                left_change = np.count_nonzero(left_thresh) / left_thresh.size
                right_change = np.count_nonzero(right_thresh) / right_thresh.size
                avg_change = (left_change + right_change) / 2.0
                motion_bonus = min(avg_change / 0.10, 0.3)

        # 保存当前帧
        self.prev_left_roi = cv2.cvtColor(left_roi, cv2.COLOR_BGR2GRAY).copy()
        self.prev_right_roi = cv2.cvtColor(right_roi, cv2.COLOR_BGR2GRAY).copy()

        # 综合：白色块检测（80%）+ 运动加成（20%），上限 1.0
        score = base_score * 0.8 + motion_bonus * 0.2
        return min(score, 1.0)

    def _detect_night_mode(self, frame):
        """
        夜晚灰阶模式检测 —— 判断当前画面是否为无补光的灰阶画面
        
        算法：
        1. 计算画面整体饱和度（HSV S通道均值）
        2. 计算 BGR 三通道的标准差比值（灰阶时三通道值接近）
        3. 饱和度极低 + 通道差异小 → 夜晚灰阶模式
        4. 15帧历史平滑避免误判
        
        返回: True=夜晚灰阶模式, False=白天模式
        """
        if frame is None or frame.size == 0:
            return self.night_mode  # 保持之前状态

        h, w = frame.shape[:2]
        # 缩放画面加速计算
        small = cv2.resize(frame, (w // 4, h // 4))

        # 方法1: HSV 饱和度均值
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        sat_mean = np.mean(hsv[:, :, 1])  # S 通道均值

        # 方法2: BGR 三通道均值差异（灰阶时 B≈G≈R）
        b_mean = np.mean(small[:, :, 0])
        g_mean = np.mean(small[:, :, 1])
        r_mean = np.mean(small[:, :, 2])
        # 三通道标准差 → 越小越接近灰阶
        channel_std = np.std([b_mean, g_mean, r_mean])

        # 灰阶判断：饱和度<10 且 通道差异<5
        is_gray = (sat_mean < 10.0) and (channel_std < 5.0)

        # 15帧平滑（需要连续多帧确认）
        self.night_mode_history.append(1 if is_gray else 0)
        night_ratio = sum(self.night_mode_history) / len(self.night_mode_history)
        self.night_mode = (night_ratio > 0.7)  # 70%以上帧为灰阶→确认夜晚

        return self.night_mode
