#!/usr/bin/env python3
"""
监控 build_reid_dataset.py 进度

用法:
  python monitor_build.py [--ssh root@192.168.0.77] [--interval 5]

  不带 --ssh 则在 LXC 202 上本地运行
"""

import subprocess, re, time, sys, os


def local(cmd):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True).stdout.strip()


def monitor(ssh_host=None, interval=5):
    prefix = f"ssh {ssh_host} " if ssh_host else ""

    def run(cmd):
        return local(f"{prefix}{cmd}")

    try:
        # 单次快照
        log_file = "/opt/hik_control/logs/build_reid_dataset.log"
        lines = []

        # 进程状态
        ps = run("ps aux | grep 'build_reid_dataset' | grep -v grep")
        if not ps:
            done = run(f"grep -c '全部完成' {log_file}")
            if done and int(done) > 0:
                lines.append("✅ 数据集构建已完成!")
                result = run(f"grep -A10 '全部完成' {log_file}")
                lines.append(result)
                print("\n".join(lines))
                return
            else:
                lines.append("⚠️ 进程未运行，可能已崩溃")
                lines.append(run(f"tail -20 {log_file}"))
                print("\n".join(lines))
                return

        cpu_mem = ps.split()
        cpu_pct = cpu_mem[2] if len(cpu_mem) > 2 else "?"
        mem_pct = cpu_mem[3] if len(cpu_mem) > 3 else "?"

        current_video = run(f"grep '\\[视频\\]' {log_file} | tail -1") or "初始化中..."
        progress = run(f"grep -E '帧.*\\|' {log_file} | tail -3")
        completed = run(f"grep -c '结果:' {log_file}") or "0"
        total_videos = run(f"ls /opt/hik_control/finetune_data/videos/*.mp4 2>/dev/null | wc -l") or "8"
        gpu = run("nvidia-smi --query-gpu=utilization.gpu,memory.used --format=csv,noheader 2>/dev/null") or "N/A"

        body_count = run("find /opt/hik_control/finetune_data -path '*/body/*.jpg' 2>/dev/null | wc -l") or "0"
        face_count = run("find /opt/hik_control/finetune_data -path '*/face/*.jpg' 2>/dev/null | wc -l") or "0"
        manual_b = run(f"ls /opt/hik_control/finetune_data/manual_body/*.jpg 2>/dev/null | wc -l") or "0"
        manual_f = run(f"ls /opt/hik_control/finetune_data/manual_face/*.jpg 2>/dev/null | wc -l") or "0"
        persons = run("ls -d /opt/hik_control/finetune_data/person_* 2>/dev/null | wc -l") or "0"
        reid_files = run(f"ls /opt/hik_control/finetune_data/reid/*.json 2>/dev/null | wc -l") or "0"

        now = time.strftime("%H:%M:%S")
        lines.append("=" * 58)
        lines.append(f"  build_reid_dataset 进度  |  {now}")
        lines.append("=" * 58)
        lines.append(f"  状态: 运行中  CPU:{cpu_pct}%  MEM:{mem_pct}%")
        lines.append(f"  GPU:  {gpu}")
        lines.append(f"  进度: {completed}/{total_videos} 个视频")
        lines.append(f"  {current_video}")
        lines.append("-" * 58)
        for line in progress.split("\n"):
            if line.strip():
                lines.append(f"  {line.strip()}")
        lines.append("-" * 58)
        lines.append(f"  已标注人员: {persons}  已标注body: {body_count}  已标注face: {face_count}")
        lines.append(f"  manual_body: {manual_b}  manual_face: {manual_f}  ReID JSON: {reid_files}")
        lines.append("=" * 58)

        if interval > 0:
            lines.append(f"\n  持续刷新中 (间隔 {interval}s, Ctrl+C 退出)")
            lines.append(f"  日志: tail -f {log_file}")

        print("\n".join(lines))

        if interval <= 0:
            return

        while True:
            time.sleep(interval)
            # 重新调用自己刷新
            monitor(ssh_host, interval=0)
            return

    except KeyboardInterrupt:
        print("\n已退出监控。数据集继续在后台运行。")
        print(f"查看: ssh root@192.168.0.77 'tail -f {log_file}'")


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--ssh", default=None, help="SSH host, e.g. root@192.168.0.77")
    p.add_argument("--interval", type=int, default=5, help="刷新间隔(秒)")
    args = p.parse_args()

    if args.ssh is None:
        # 检查是否在 LXC 202 上
        hostname = local("hostname")
        if "hik" not in hostname.lower():
            print("未检测到 LXC 202，请用 --ssh root@192.168.0.77")
            sys.exit(1)

    monitor(args.ssh, args.interval)
