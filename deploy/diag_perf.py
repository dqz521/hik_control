# -*- coding: utf-8 -*-
"""一次性性能诊断：LXC 202 (hik_control) + PVE 宿主 192.168.1.3，纯只读"""
import sys
import paramiko

CT_HOST = "192.168.0.77"
PVE_HOST = "192.168.1.3"
USER = "root"
PASS = "aaaAAA111"

CT_CMDS = [
    ("uptime/loadavg", "uptime && cat /proc/loadavg && nproc"),
    ("内存", "free -h"),
    ("swap使用", "swapon --show 2>/dev/null; vmstat 1 2 | tail -2"),
    ("CPU占用TOP8", "ps aux --sort=-%cpu | head -9"),
    ("服务状态", "systemctl is-active hik_control; systemctl show hik_control -p NRestarts -p MainPID -p ExecMainStartTimestamp"),
    ("进程内存", "ps -o pid,rss,vsz,etime,cmd -C python3 2>/dev/null || ps aux | grep '[a]pp.py'"),
    ("GPU状态", "nvidia-smi"),
    ("GPU精简", "nvidia-smi --query-gpu=utilization.gpu,utilization.memory,memory.used,memory.total,power.draw,temperature.gpu --format=csv 2>&1"),
    ("磁盘", "df -h /opt /var"),
    ("日志尾部80行", "tail -n 80 /opt/hik_control/logs/backend.log"),
    ("日志异常关键字(近300行)", "tail -n 300 /opt/hik_control/logs/backend.log | grep -E '重连|断流|解码|超时|失败|error|Error|ERROR|掉帧|丢弃|Address' | tail -30"),
    ("日志帧率/处理耗时(近500行)", "tail -n 500 /opt/hik_control/logs/backend.log | grep -E 'fps|FPS|帧|ms/|处理' | tail -20"),
]

PVE_CMDS = [
    ("uptime/loadavg", "uptime && cat /proc/loadavg && nproc"),
    ("内存", "free -h"),
    ("top头部(iowait)", "top -bn1 | head -12"),
    ("CPU占用TOP10", "ps aux --sort=-%cpu | head -11"),
    ("LXC列表", "pct list"),
    ("VM列表", "qm list 2>/dev/null || echo 'no qm'"),
    ("各容器资源(pct status)", "for id in $(pct list 2>/dev/null | awk 'NR>1 && NF>0 {print $1}'); do echo \"--- CT $id\"; pct status $id 2>/dev/null; done"),
    ("CT202配置(cores/memory)", "grep -E 'cores|memory|swap|cpulimit' /etc/pve/lxc/202.conf 2>/dev/null || echo 'no 202.conf'"),
    ("CT200配置(cores/memory)", "grep -E 'cores|memory|swap|cpulimit' /etc/pve/lxc/200.conf 2>/dev/null || echo 'no 200.conf'"),
    ("宿主GPU", "nvidia-smi"),
    ("宿主GPU精简", "nvidia-smi --query-gpu=utilization.gpu,utilization.memory,memory.used,memory.total,power.draw --format=csv 2>&1"),
    ("宿主磁盘", "df -h / /var"),
]


def run(host, cmds, title=None):
    print("=" * 70)
    print(f"  {title or host}")
    print("=" * 70)
    try:
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        ssh.connect(host, username=USER, timeout=10,
                    allow_agent=True, look_for_keys=True)
    except Exception as e:
        print(f"!! 连接失败: {e}")
        return
    for label, cmd in cmds:
        print(f"\n--- [{label}] $ {cmd}")
        try:
            stdin, stdout, stderr = ssh.exec_command(cmd, timeout=30)
            out = stdout.read().decode(errors="replace").strip()
            err = stderr.read().decode(errors="replace").strip()
            if out:
                print(out)
            if err and not out:
                print(f"(stderr) {err}")
            elif err:
                print(f"(stderr) {err[:500]}")
            if not out and not err:
                print("(empty)")
        except Exception as e:
            print(f"!! 执行失败: {e}")
    ssh.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    run(CT_HOST, CT_CMDS, title=f"LXC 202 (hik_control) {CT_HOST}")
    print()
    run(PVE_HOST, PVE_CMDS, title=f"PVE 宿主 {PVE_HOST}")
