import paramiko, time
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

def run(cmd, t=30):
    i, o, e = c.exec_command(cmd, timeout=t)
    o.channel.settimeout(t)
    try:
        return o.read().decode()
    except:
        return "[timeout]"

# 1. 重启摄像头
print("=== 重启摄像头... ===")
print(run("cd /opt/hik_control/backend && .venv/bin/python3 -c \"import requests;from requests.auth import HTTPDigestAuth;r=requests.put('http://192.168.0.15/ISAPI/System/reboot',data='<System><reboot>true</reboot></System>'.encode(),auth=HTTPDigestAuth('admin','asdASD321'),timeout=5,headers={'Content-Type':'application/xml'});print('reboot:',r.status_code,r.text[:200])\""))
print("等待摄像头重启 30s...")
time.sleep(30)

# 2. 验证重启后编码
print("\n=== 重启后编码验证 ===")
print(run("cd /opt/hik_control/backend && timeout 15 .venv/bin/python3 -c \"import cv2; cap=cv2.VideoCapture('rtsp://admin:asdASD321@192.168.0.15:554/Streaming/Channels/101',cv2.CAP_FFMPEG); print('fourcc:',int(cap.get(cv2.CAP_PROP_FOURCC)).to_bytes(4,'little').decode()); print('w:',cap.get(3),'h:',cap.get(4)); cap.release()\""))
c.close()
