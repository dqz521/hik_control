#!/bin/bash
# 海康 NVR RTSP 回放批量下载
# 用法: bash /opt/hik_control/deploy/download_nvr.sh

USER="admin"; PASS="asdASD321"; NVR="192.168.0.29"; TRACK="301"
OUTDIR="/opt/hik_control/finetune_data/videos"
mkdir -p "$OUTDIR"

# 最近5个工作日
DATES=(
  "20260728" "20260729" "20260730" "20260731" "20260801"
)

for D in "${DATES[@]}"; do
  echo "=== $D ===" >> /tmp/nvr_dl.log

  # 08:50-09:10 (20分钟)
  F="$OUTDIR/CH3_${D}_0850-0910.mp4"
  if [ -s "$F" ]; then
    echo "  skip: $(du -h "$F" | cut -f1)" >> /tmp/nvr_dl.log
  else
    echo "  downloading 0850-0910..." >> /tmp/nvr_dl.log
    URL="rtsp://${USER}:${PASS}@${NVR}:554/Streaming/tracks/${TRACK}?starttime=${D}T085000Z&endtime=${D}T091000Z"
    ffmpeg -y -rtsp_transport tcp -i "$URL" -c:v copy -an -t 1200 "$F" 2>> /tmp/nvr_dl.log
    echo "  done: $(du -h "$F" 2>/dev/null | cut -f1)" >> /tmp/nvr_dl.log
  fi

  # 17:30-17:35 (5分钟)
  F="$OUTDIR/CH3_${D}_1730-1735.mp4"
  if [ -s "$F" ]; then
    echo "  skip: $(du -h "$F" | cut -f1)" >> /tmp/nvr_dl.log
  else
    echo "  downloading 1730-1735..." >> /tmp/nvr_dl.log
    URL="rtsp://${USER}:${PASS}@${NVR}:554/Streaming/tracks/${TRACK}?starttime=${D}T173000Z&endtime=${D}T173500Z"
    ffmpeg -y -rtsp_transport tcp -i "$URL" -c:v copy -an -t 300 "$F" 2>> /tmp/nvr_dl.log
    echo "  done: $(du -h "$F" 2>/dev/null | cut -f1)" >> /tmp/nvr_dl.log
  fi
done

echo "ALL DONE" >> /tmp/nvr_dl.log
du -sh "$OUTDIR" >> /tmp/nvr_dl.log
