#!/usr/bin/env python3
"""
海康 NVR DS-7908N-R4 录像回放批量下载

用法(在远端服务器):
  cd /opt/hik_control/backend
  .venv/bin/python3 ../deploy/download_nvr_recordings.py

输出:
  /opt/hik_control/finetune_data/videos/
    CH3_20260730_0850-0910.mp4
    CH3_20260730_1730-1735.mp4
    ...
"""

import subprocess, os, sys
from datetime import datetime, timedelta, date

# ============================================================
NVR_IP = "192.168.0.29"
NVR_USER = "admin"
NVR_PASS = "asdASD321"
TRACK_ID = 301          # CH3 (前台)
CHANNEL_NAME = "CH3"
OUTPUT_DIR = "/opt/hik_control/finetune_data/videos"
TIME_WINDOWS = [
    ("08:50", "09:10", 1200),   # 20分钟
    ("17:30", "17:35", 300),    # 5分钟
]
WORK_DAYS = 5           # 最近 N 个工作日
# ============================================================

def get_workdays(n):
    days = []
    d = date.today()
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    return list(reversed(days))


def download(track, start_ts, end_ts, output, duration=None):
    """ffmpeg RTSP 回放下载"""
    url = (f"rtsp://{NVR_USER}:{NVR_PASS}@{NVR_IP}:554"
           f"/Streaming/tracks/{track}"
           f"?starttime={start_ts}Z&endtime={end_ts}Z")
    
    cmd = (f"ffmpeg -y -rtsp_transport tcp "
           f"-i '{url}' "
           f"-c:v copy -an "
           f"{'-t ' + str(duration) + ' ' if duration else ''}"
           f"'{output}'")

    try:
        r = subprocess.run(cmd, shell=True, capture_output=True,
                           timeout=int(duration or 1800) + 60)
        if os.path.isfile(output) and os.path.getsize(output) > 1024:
            return os.path.getsize(output) / 1024 / 1024
        stderr = r.stderr.decode()[-300:] if r.stderr else ""
        if "Invalid data" in stderr:
            print(f"\n  NO_RECORDING (NVR 未录制该时段)")
        else:
            print(f"\n  ERROR: {stderr[-150:]}")
        return 0


def main():
    print("=" * 60)
    print(f"NVR 录像下载 → CH3 (Track {TRACK_ID})")
    print(f"时间窗口: {TIME_WINDOWS}")
    print(f"工作日: 最近 {WORK_DAYS} 天")
    print(f"输出: {OUTPUT_DIR}")
    print("=" * 60)

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    days = get_workdays(WORK_DAYS)
    total_mb = 0

    for day in days:
        date_str = day.strftime("%Y%m%d")
        print(f"\n{day} ({date_str}):")
        
        for start_t, end_t, duration in TIME_WINDOWS:
            out_name = f"{CHANNEL_NAME}_{date_str}_{start_t.replace(':', '')}-{end_t.replace(':', '')}.mp4"
            out_path = os.path.join(OUTPUT_DIR, out_name)

            if os.path.isfile(out_path) and os.path.getsize(out_path) > 1024:
                mb = os.path.getsize(out_path) / 1024 / 1024
                print(f"  {start_t}-{end_t}: 已有 {mb:.1f}MB (跳过)")
                total_mb += mb
                continue

            start_ts = f"{date_str}T{start_t.replace(':', '')}00"
            end_ts = f"{date_str}T{end_t.replace(':', '')}00"
            print(f"  {start_t}-{end_t}: 下载中...", end="", flush=True)

            mb = download(TRACK_ID, start_ts, end_ts, out_path, duration)
            total_mb += mb
            print(f" {mb:.1f}MB" if mb > 0 else " FAIL")

    print(f"\n完成! 总计: {total_mb:.1f}MB")
    print(f"文件在: {OUTPUT_DIR}/")


if __name__ == "__main__":
    main()
