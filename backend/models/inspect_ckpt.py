import torch
print("Loading checkpoint...")
ckpt = torch.load(
    r"C:\crestron\coding\hik_control\backend\models\skeletongait_grew.pt",
    map_location="cpu", weights_only=True
)
sd = ckpt["model"]
print(f"Total keys: {len(sd)}")

# 统计各组件
from collections import defaultdict
components = defaultdict(list)
shapes = {}
for k, v in sd.items():
    parts = k.split(".")
    comp = parts[0] if len(parts) > 0 else "root"
    components[comp].append(k)
    shapes[k] = tuple(v.shape)

for comp in sorted(components):
    keys = components[comp]
    print(f"\n{comp}: {len(keys)} params")
    # 首尾各2个
    for k in keys[:2]:
        print(f"  {k}: {shapes[k]}")
    if len(keys) > 4:
        print(f"  ...")
    for k in keys[-2:]:
        print(f"  {k}: {shapes[k]}")
