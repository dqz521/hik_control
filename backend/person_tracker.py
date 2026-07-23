# -*- coding: utf-8 -*-
"""
人员追踪模块 - 人体检测、追踪、门线跨越判定
使用 OpenCV HOG + 背景减除 + 质心追踪
"""
import time
from collections import deque
from datetime import datetime

import cv2
import numpy as np

import person_db


class PersonTracker:
    """人体检测与追踪器（门线跨越统计）"""

    def __init__(self):
        self.hog = cv2.HOGDescriptor()
        self.hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())

        self.bg_subtractor = cv2.createBackgroundSubtractorMOG2(
            history=500, varThreshold=36, detectShadows=True)

        # 追踪对象: {track_id: {...}}
        self.tracks = {}
        self.next_track_id = 1
        self.track_timeout = 2.0

        # 门线参数（顺时针旋转45°，Y轴上移）
        self.door_line_ratio = 0.234
        self.door_line_angle = 45     # 顺时针旋转角度（度）
        self.cross_zone_margin = 0.10

        # 进出事件
        self.recent_events = deque(maxlen=20)

        # 帧节流
        self.frame_count = 0
        self.detect_interval = 10

        # 坐标缩放
        self._scale_x = 1.0
        self._scale_y = 1.0

        self._last_detected_count = -1

    def _door_line_y(self, x, w, h):
        """计算旋转门线在给定 x 处的 y 坐标"""
        center_y = h * self.door_line_ratio
        slope = np.tan(np.radians(self.door_line_angle))
        return center_y + (x - w / 2) * slope

    def _door_line_endpoints(self, w, h):
        """获取旋转门线的两端点（上端缩短，不从左边缘开始）"""
        x_start = int(w * 0.20)  # 左端从20%处开始（缩短上端）
        y_left = self._door_line_y(x_start, w, h)
        y_right = self._door_line_y(w, w, h)
        return (x_start, int(y_left)), (w, int(y_right))

    def process_frame(self, frame, original_frame=None):
        """
        处理视频帧：检测人体、追踪、判断门线跨越
        frame: 缩小后的帧（480x270）
        original_frame: 原始分辨率帧（未使用，保留接口兼容）
        返回: (None, events)
        """
        h, w = frame.shape[:2]
        events = []

        self.frame_count += 1

        if original_frame is not None:
            self._scale_x = original_frame.shape[1] / w
            self._scale_y = original_frame.shape[0] / h
        else:
            self._scale_x = 1.0
            self._scale_y = 1.0

        # 每 N 帧检测一次
        if self.frame_count % self.detect_interval == 0:
            detected = self._detect_persons(frame)
            if len(detected) != self._last_detected_count:
                if detected:
                    print(f"[Tracker] 检测到 {len(detected)} 人")
                self._last_detected_count = len(detected)
            self._update_tracks(detected)

        # 门线跨越判定
        events = self._check_crossings(h, w)

        # 清理过期
        self._cleanup_tracks()

        return None, events

    def _detect_persons(self, frame):
        """检测帧中的人体，返回 [(x, y, w, h, conf), ...]"""
        persons = []

        # HOG 行人检测（提高 hitThreshold 减少误检）
        try:
            hog_persons, weights = self.hog.detectMultiScale(
                frame, winStride=(8, 8), padding=(16, 16), scale=1.05,
                hitThreshold=1.5)
            for i, (x, y, w, h) in enumerate(hog_persons):
                if w > 40 and h > 80 and weights[i] > 1.0:
                    persons.append((x, y, w, h, 0.8))
        except Exception:
            pass

        # 背景减除补充（提高面积阈值）
        fg_mask = self.bg_subtractor.apply(frame)
        fg_mask = cv2.morphologyEx(fg_mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        fg_mask = cv2.morphologyEx(fg_mask, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))

        contours, _ = cv2.findContours(fg_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for cnt in contours:
            area = cv2.contourArea(cnt)
            if area > 4000:
                x, y, cw, ch = cv2.boundingRect(cnt)
                if cw > 40 and ch > 80:
                    overlap = False
                    for (hx, hy, hw, hh, _) in persons:
                        if self._iou((x, y, cw, ch), (hx, hy, hw, hh)) > 0.3:
                            overlap = True
                            break
                    if not overlap:
                        persons.append((x, y, cw, ch, 0.6))

        return persons

    def _iou(self, box1, box2):
        x1, y1, w1, h1 = box1
        x2, y2, w2, h2 = box2
        xi1, yi1 = max(x1, x2), max(y1, y2)
        xi2, yi2 = min(x1 + w1, x2 + w2), min(y1 + h1, y2 + h2)
        inter = max(0, xi2 - xi1) * max(0, yi2 - yi1)
        union = w1 * h1 + w2 * h2 - inter
        return inter / union if union > 0 else 0

    def _update_tracks(self, detected_persons):
        """将检测结果与现有追踪匹配"""
        now = time.time()
        matched = set()

        for dp in detected_persons:
            x, y, w, h, conf = dp
            centroid = (x + w // 2, y + h // 2)

            best_tid = None
            best_dist = float('inf')

            for tid, track in self.tracks.items():
                if tid in matched:
                    continue
                tc = track["centroid"]
                dist = np.sqrt((centroid[0] - tc[0]) ** 2 + (centroid[1] - tc[1]) ** 2)
                if dist < best_dist and dist < 150:
                    best_dist = dist
                    best_tid = tid

            if best_tid is not None:
                track = self.tracks[best_tid]
                track["bbox"] = (x, y, w, h)
                track["centroid"] = centroid
                track["last_seen"] = now
                track["path"].append(centroid)
                matched.add(best_tid)
            else:
                tid = self.next_track_id
                self.next_track_id += 1
                self.tracks[tid] = {
                    "centroid": centroid,
                    "bbox": (x, y, w, h),
                    "last_seen": now,
                    "first_seen": now,
                    "direction": None,
                    "crossed": False,
                    "zone": None,
                    "path": deque(maxlen=30),
                }
                self.tracks[tid]["path"].append(centroid)

    def _check_crossings(self, frame_h, frame_w):
        """基于人体 bbox 中心点跨越旋转门线判定进出"""
        zone_margin = int(frame_h * self.cross_zone_margin)
        events = []

        for tid, track in list(self.tracks.items()):
            if track["crossed"]:
                continue

            cx, cy = track["centroid"]
            # 旋转门线在该 x 处的 y
            line_y = self._door_line_y(cx, frame_w, frame_h)

            current_zone = "outside" if cy < (line_y - zone_margin) else (
                "inside" if cy > (line_y + zone_margin) else "middle")
            prev_zone = track.get("zone")
            track["zone"] = current_zone

            if prev_zone and prev_zone != current_zone:
                if prev_zone == "outside" and current_zone == "inside":
                    track["crossed"] = True
                    direction = "enter"
                elif prev_zone == "inside" and current_zone == "outside":
                    track["crossed"] = True
                    direction = "exit"
                else:
                    continue

                track["direction"] = direction
                event = self._create_event(tid, track, direction)
                if event:
                    events.append(event)
                    self.recent_events.append(event)
                print(f"[Tracker] Track#{tid} {direction}")

        return events

    def _create_event(self, tid, track, direction):
        """创建进出事件并写入数据库"""
        now = datetime.now()
        person_name = f"人员#{tid}"

        try:
            record_id = person_db.insert_access_record(
                person_id=None,
                person_name=person_name,
                direction=direction,
                confidence=0.85,
                face_photo_path=None,
                is_stranger=1
            )

            if direction == "enter":
                person_db.upsert_daily_personnel()
            else:
                person_db.upsert_daily_personnel_exit()

            return {
                "id": record_id,
                "type": direction,
                "person_id": None,
                "person_name": person_name,
                "is_stranger": True,
                "direction": direction,
                "timestamp": now.strftime("%Y-%m-%d %H:%M:%S"),
            }
        except Exception as e:
            print(f"[Tracker] 事件写入失败: {e}")
            return None

    def _cleanup_tracks(self):
        now = time.time()
        expired = [tid for tid, t in self.tracks.items()
                   if now - t["last_seen"] > self.track_timeout]
        for tid in expired:
            del self.tracks[tid]

    # ================================================================
    # 主帧叠加：人体框 + 方向箭头 + 门线（轻量）
    # ================================================================
    def overlay_bodies(self, frame):
        """在原始帧上叠加人体框和方向箭头"""
        h, w = frame.shape[:2]
        sx, sy = self._scale_x, self._scale_y

        # 旋转门线
        pt1, pt2 = self._door_line_endpoints(w, h)
        cv2.line(frame, pt1, pt2, (0, 255, 255), 1, cv2.LINE_AA)

        for tid, track in self.tracks.items():
            x, y, bw, bh = track["bbox"]
            # 映射到原帧坐标
            ox, oy = int(x * sx), int(y * sy)
            ow, oh = int(bw * sx), int(bh * sy)

            direction = track.get("direction")
            if direction == "enter":
                color = (0, 255, 100)
            elif direction == "exit":
                color = (0, 100, 255)
            else:
                color = (200, 200, 200)

            cv2.rectangle(frame, (ox, oy), (ox + ow, oy + oh), color, 2)

            # track_id 标签
            label = f"#{tid}"
            cv2.putText(frame, label, (ox, oy - 6),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 1, cv2.LINE_AA)

            # 方向箭头（跨越后显示）
            if direction:
                cx = ox + ow // 2
                cy_arrow = oy + oh // 2
                if direction == "enter":
                    cv2.arrowedLine(frame, (cx, cy_arrow - 20), (cx, cy_arrow + 20),
                                    (0, 255, 100), 2, tipLength=0.4)
                else:
                    cv2.arrowedLine(frame, (cx, cy_arrow + 20), (cx, cy_arrow - 20),
                                    (0, 100, 255), 2, tipLength=0.4)

        return frame

    # ================================================================
    # 调试帧：全量门线调试信息
    # ================================================================
    def generate_debug_frame(self, frame):
        """生成门线调试帧：区域着色 + 旋转门线 + 框 + 轨迹 + 箭头 + 参数面板"""
        h, w = frame.shape[:2]
        debug = frame.copy()
        sx, sy = self._scale_x, self._scale_y

        # 旋转门线端点（上端缩短）
        x_start = int(w * 0.20)
        y_left = int(self._door_line_y(x_start, w, h))
        y_right = int(self._door_line_y(w, w, h))
        zone_margin = int(h * self.cross_zone_margin)

        # 区域着色（旋转门线的上方=outside，下方=inside）
        overlay = debug.copy()
        pts_out = np.array([(x_start, 0), (w, 0), (w, y_right - zone_margin), (x_start, y_left - zone_margin)], np.int32)
        cv2.fillPoly(overlay, [pts_out], (255, 100, 0))
        pts_in = np.array([(x_start, y_left + zone_margin), (w, y_right + zone_margin), (w, h), (x_start, h)], np.int32)
        cv2.fillPoly(overlay, [pts_in], (0, 150, 0))
        pts_mid = np.array([(x_start, y_left - zone_margin), (w, y_right - zone_margin),
                            (w, y_right + zone_margin), (x_start, y_left + zone_margin)], np.int32)
        cv2.fillPoly(overlay, [pts_mid], (0, 255, 255))
        debug = cv2.addWeighted(overlay, 0.15, debug, 0.85, 0)

        # 区域标签
        cv2.putText(debug, "OUTSIDE", (x_start + 5, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 150, 50), 1)
        cv2.putText(debug, "MIDDLE", (x_start + 5, (y_left + y_right) // 2), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)
        cv2.putText(debug, "INSIDE", (x_start + 5, h - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 200, 50), 1)

        # 旋转门线（粗，缩短上端）
        cv2.line(debug, (x_start, y_left), (w, y_right), (0, 255, 255), 3, cv2.LINE_AA)
        cv2.putText(debug, f"DOOR LINE angle={self.door_line_angle}° ratio={self.door_line_ratio:.3f}",
                    (x_start + 10, min(y_left, y_right) - 10),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 255, 255), 1)

        # zone 边界线（旋转，缩短）
        cv2.line(debug, (x_start, y_left - zone_margin), (w, y_right - zone_margin), (255, 100, 0), 1, cv2.LINE_AA)
        cv2.line(debug, (x_start, y_left + zone_margin), (w, y_right + zone_margin), (0, 150, 0), 1, cv2.LINE_AA)

        # 人体框 + 轨迹 + 箭头
        for tid, track in self.tracks.items():
            x, y, bw, bh = track["bbox"]
            ox, oy = int(x * sx), int(y * sy)
            ow, oh = int(bw * sx), int(bh * sy)

            direction = track.get("direction")
            zone_state = track.get("zone", "?")

            if direction == "enter":
                color = (0, 255, 100)
            elif direction == "exit":
                color = (0, 100, 255)
            else:
                color = (255, 255, 255)

            # 检测框
            cv2.rectangle(debug, (ox, oy), (ox + ow, oy + oh), color, 2)

            # 标签
            label = f"#{tid} [{zone_state}]"
            if direction:
                label += f" {direction}"
            cv2.putText(debug, label, (ox, oy - 8),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.4, color, 1)

            # 质心
            cx, cy = int(track["centroid"][0] * sx), int(track["centroid"][1] * sy)
            cv2.circle(debug, (cx, cy), 4, color, -1)

            # 轨迹
            path = track["path"]
            if len(path) >= 2:
                pts = np.array([(int(px * sx), int(py * sy)) for px, py in path], np.int32)
                pts = pts.reshape((-1, 1, 2))
                cv2.polylines(debug, [pts], False, color, 1, cv2.LINE_AA)

            # 方向箭头
            if direction:
                if direction == "enter":
                    cv2.arrowedLine(debug, (cx, cy - 25), (cx, cy + 25),
                                    (0, 255, 100), 3, tipLength=0.35)
                else:
                    cv2.arrowedLine(debug, (cx, cy + 25), (cx, cy - 25),
                                    (0, 100, 255), 3, tipLength=0.35)

        # 参数面板（右上角）
        panel_lines = [
            f"door_line_ratio: {self.door_line_ratio:.2f}",
            f"cross_zone_margin: {self.cross_zone_margin:.2f}",
            f"detect_interval: {self.detect_interval}",
            f"active_tracks: {len(self.tracks)}",
            f"frame_count: {self.frame_count}",
            f"scale: {sx:.2f}x{sy:.2f}",
        ]
        py = 15
        for line in panel_lines:
            cv2.putText(debug, line, (w - 260, py),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.4, (200, 200, 200), 1)
            py += 18

        # 标题
        cv2.putText(debug, "TRACKER DEBUG", (10, h - 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)

        return debug

    # ================================================================
    # 查询接口
    # ================================================================
    def get_tracked_persons(self):
        """获取当前追踪中的人员"""
        result = []
        for tid, track in self.tracks.items():
            x, y, bw, bh = track["bbox"]
            result.append({
                "track_id": tid,
                "person_id": None,
                "person_name": f"人员#{tid}",
                "bbox": [int(x), int(y), int(bw), int(bh)],
                "direction": track.get("direction"),
                "zone": track.get("zone"),
                "is_stranger": True,
            })
        return result

    def get_recent_events(self):
        return list(self.recent_events)
