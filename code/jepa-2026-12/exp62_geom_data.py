# -*- coding: utf-8 -*-
"""exp62: 生成 2D 几何动画数据 —— 圆上匀速运动的点 P
   1200 段 × 16 帧 × 64×64；精确状态 (x,y)；文字描述 (自然语言 + 公式)。
   参数: 圆心 (cx,cy) ∈ {24..40}², 半径 r ∈ {12,16,20,24}, 角速度 ω (度/帧, ±),
        初始角 φ0.
"""
import numpy as np, math
from PIL import Image, ImageDraw

rng = np.random.default_rng(0)
N = 1200; T = 16; S = 64

frames = np.zeros((N, T, S, S, 3), np.uint8)
states = np.zeros((N, T, 2), np.float32)     # (x, y)
params = np.zeros((N, 5), np.float32)         # cx, cy, r, omega, phi0
texts_nl = []
texts_formula = []

for i in range(N):
    cx = int(rng.integers(24, 41)); cy = int(rng.integers(24, 41))
    r = int(rng.choice([12, 16, 20, 24]))
    omega = float(rng.choice([-1, 1]) * rng.choice([3, 5, 8, 12, 16, 20, 25]))
    phi0 = float(rng.uniform(0, 360))
    params[i] = [cx, cy, r, omega, phi0]
    direction = "逆时针" if omega > 0 else "顺时针"

    for t in range(T):
        ang = math.radians(phi0 + omega * t)
        x = cx + r * math.cos(ang); y = cy + r * math.sin(ang)
        states[i, t] = [x, y]
        im = Image.new("RGB", (S, S), (10, 10, 14))
        d = ImageDraw.Draw(im)
        # circle track (dim)
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(55, 55, 70), width=1)
        # center
        d.ellipse([cx - 1, cy - 1, cx + 1, cy + 1], fill=(140, 140, 160))
        # radius line
        d.line([cx, cy, x, y], fill=(70, 70, 95), width=1)
        # point P
        d.ellipse([x - 3, y - 3, x + 3, y + 3], fill=(90, 220, 255))
        frames[i, t] = np.asarray(im)

    texts_nl.append(f"点P在以（{cx}，{cy}）为圆心、半径{r}的圆上{direction}匀速圆周运动，"
                    f"初始角度{phi0:.1f}°，每帧转过{abs(omega):.0f}°。")
    texts_formula.append(f"x(t)={cx}+{r}·cos({phi0:.1f}°+({omega:.0f}°)·t), "
                         f"y(t)={cy}+{r}·sin({phi0:.1f}°+({omega:.0f}°)·t)")

print("frames", frames.shape, frames.nbytes / 1e6, "MB")
print("texts", texts_nl[0]); print("       ", texts_formula[0])
print("states", states[0, :3], "params", params[0])

out = r"C:\DS\数字生命\data\geom_v1.npz"
np.savez(out, frames=frames, states=states, params=params,
         text_nl=np.array(texts_nl), text_formula=np.array(texts_formula))
print("saved", out)

# 保存一张示例图 (第0段第0帧) 便于查看
Image.fromarray(frames[0, 0]).resize((256, 256), Image.NEAREST).save(
    r"C:\DS\数字生命\data\geom_v1_sample.png")
