# -*- coding: utf-8 -*-
"""exp63: 几何动画 (geom_v1) 的 视频JEPA + 文字对齐
   - 图像 CNN d=192 → 一个 episode 取 4 随机帧的 z 平均 = z_video
   - 文字 char-GPT d=192 L=2 T=64 → z_text
   - loss = InfoNCE(text ↔ video) + 0.5 * InfoNCE(同episode两帧)
   - val: 240 episodes, text→video 240 选 1
"""
import numpy as np, torch, torch.nn as nn, torch.nn.functional as F
import torch_directml, math, os, json, time, argparse

p = argparse.ArgumentParser()
p.add_argument("--steps", type=int, default=2000)
p.add_argument("--bs", type=int, default=64)
p.add_argument("--tau", type=float, default=0.1)
p.add_argument("--lr", type=float, default=1e-3)
p.add_argument("--d", type=int, default=192)
p.add_argument("--eval_every", type=int, default=200)
p.add_argument("--tag", type=str, default="g1")
p.add_argument("--resume", type=str, default="")
p.add_argument("--lamvid", type=float, default=0.5)
args = p.parse_args()

device = torch_directml.device(); torch.manual_seed(0); np.random.seed(0)
ROOT = r"C:\DS\数字生命"
D = np.load(os.path.join(ROOT, "data", "geom_v1.npz"))
frames = D["frames"]; text_nl = D["text_nl"]
N = len(frames); print("N", N, frames.shape, flush=True)

rng = np.random.default_rng(0)
perm = rng.permutation(N); ntr = 960
tri = perm[:ntr]; vai = perm[ntr:]
print("train", len(tri), "val", len(vai), flush=True)

chars = sorted(set("".join(text_nl.tolist())))
w2i = {c: i + 2 for i, c in enumerate(chars)}; Vv = len(chars) + 2
T = 64
X = np.zeros((N, T), np.int32); LX = np.zeros(N, np.int32)
for i, s in enumerate(text_nl):
    e = [w2i.get(c, 1) for c in s]; X[i, :len(e)] = e; LX[i] = len(e)
print("vocab", Vv, "textlen", LX.min(), LX.max(), flush=True)


class Block(nn.Module):
    def __init__(self, d, nh=4):
        super().__init__(); self.nh = nh
        self.ln1 = nn.LayerNorm(d); self.qkv = nn.Linear(d, 3 * d); self.proj = nn.Linear(d, d)
        self.ln2 = nn.LayerNorm(d); self.fc1 = nn.Linear(d, 4 * d); self.fc2 = nn.Linear(4 * d, d)

    def forward(self, x):
        B, T_, C = x.shape; h = self.ln1(x)
        qkv = self.qkv(h).reshape(B, T_, 3, self.nh, C // self.nh).permute(2, 0, 3, 1, 4)
        q, k, v = qkv[0], qkv[1], qkv[2]
        att = (q @ k.transpose(-2, -1)) / math.sqrt(C // self.nh)
        mask = torch.triu(torch.ones(T_, T_, device=x.device, dtype=torch.bool), 1)
        att = att.masked_fill(mask, float("-inf")).softmax(-1)
        y = (att @ v).transpose(1, 2).reshape(B, T_, C)
        x = x + self.proj(y); x = x + self.fc2(F.gelu(self.fc1(self.ln2(x))))
        return x


class TextEnc(nn.Module):
    def __init__(self, V, d=192, L=2, T=64):
        super().__init__()
        self.te = nn.Embedding(V, d); self.pe = nn.Embedding(T, d)
        self.blocks = nn.ModuleList([Block(d) for _ in range(L)]); self.ln = nn.LayerNorm(d)

    def forward(self, idx):
        x = self.te(idx) + self.pe(torch.arange(idx.shape[1], device=idx.device))
        for b in self.blocks: x = b(x)
        return self.ln(x)


class ImgEnc(nn.Module):
    def __init__(self, d=192):
        super().__init__()
        self.net = nn.Sequential(
            nn.Conv2d(3, 32, 4, 2, 1), nn.ReLU(),
            nn.Conv2d(32, 64, 4, 2, 1), nn.ReLU(),
            nn.Conv2d(64, 128, 4, 2, 1), nn.ReLU(),
            nn.Conv2d(128, 256, 4, 2, 1), nn.ReLU(),
            nn.AdaptiveAvgPool2d(1), nn.Flatten(), nn.Linear(256, d))

    def forward(self, x): return self.net(x)


tenc = TextEnc(Vv, args.d, 2, T).to(device)
ienc = ImgEnc(args.d).to(device)
allp = list(tenc.parameters()) + list(ienc.parameters())
print("params", sum(q.numel() for q in allp), flush=True)
opt = torch.optim.AdamW(allp, lr=args.lr, weight_decay=1e-4)


def to_img(x):
    # x: numpy uint8 (n,4,64,64,3) -> torch (n*4,3,64,64) float /255
    t = torch.from_numpy(np.ascontiguousarray(x)).float().permute(0, 1, 4, 2, 3).reshape(-1, 3, 64, 64) / 255.0
    return t.to(device)


def text_z(ix):
    x = torch.from_numpy(X[ix]).to(device); l = torch.from_numpy(LX[ix]).to(device)
    h = tenc(x)
    return h[torch.arange(len(ix), device=device), (l - 1).clamp(min=0)]


def video_z(ix, k=4):
    n = len(ix)
    ts = np.random.randint(0, 16, (n, k))
    im = frames[ix[:, None], ts]             # (n,k,64,64,3)
    z = ienc(to_img(im)).view(n, k, -1)       # (n,k,d)
    return z.mean(1)


def eval_ret(nrep=1):
    tenc.eval(); ienc.eval(); outs = []
    with torch.no_grad():
        for _ in range(nrep):
            ix = np.array(vai)
            zt = text_z(ix)
            n = len(ix); zs = []
            for j in range(0, n, 64):
                jj = ix[j:j + 64]
                im = frames[jj]  # (m,16,64,64,3)
                m = len(jj)
                z = ienc(to_img(im)).view(m, 16, -1).mean(1)
                zs.append(z)
            zv = torch.cat(zs)
            sim = F.normalize(zt.float(), dim=-1) @ F.normalize(zv.float(), dim=-1).T / args.tau
            tg = torch.arange(len(ix), device=device)
            outs.append([float((sim.argmax(1) == tg).float().mean()),
                         float(sim.topk(5, dim=-1).indices.eq(tg[:, None]).any(-1).float().mean())])
    tenc.train(); ienc.train()
    return round(float(np.mean([o[0] for o in outs])), 4), round(float(np.mean([o[1] for o in outs])), 4)


outdir = os.path.join(ROOT, "exp63"); os.makedirs(outdir, exist_ok=True)
ckpt = os.path.join(outdir, args.tag + ".pt"); cpath = os.path.join(outdir, args.tag + "_curve.json"); ppath = os.path.join(outdir, args.tag + "_curve.png")
curve = []; STEP0 = 0
if args.resume and os.path.exists(args.resume):
    ck = torch.load(args.resume, map_location="cpu"); tenc.load_state_dict(ck["tenc"]); ienc.load_state_dict(ck["ienc"]); opt.load_state_dict(ck["opt"])
    STEP0 = ck["step"]; curve = ck.get("curve", []); print("resumed", STEP0, flush=True)


def draw():
    try:
        from PIL import Image, ImageDraw, ImageFont
        W, H = 900, 480; im = Image.new("RGB", (W, H), "white"); dr = ImageDraw.Draw(im)
        font = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 18)
        st = [c[0] for c in curve]; a1 = [c[1] for c in curve]; a5 = [c[2] for c in curve]
        x0, y0, x1, y1 = 80, 50, 860, 400; mx = max(1, max(st))
        for j in range(0, 101, 20):
            yy = y1 - j / 100 * (y1 - y0); dr.line([x0, yy, x1, yy], fill=(230, 230, 230))
            dr.text((x0 - 6, yy - 9), f"{j}%", font=font, fill=(90, 90, 90), anchor="ra")
        for ys, col in ((a1, (31, 119, 180)), (a5, (255, 127, 14))):
            P = [(x0 + s / mx * (x1 - x0), y1 - v * (y1 - y0)) for s, v in zip(st, ys)]
            dr.line(P, fill=col, width=3)
        dr.text((W / 2, 12), f"exp63 {args.tag}: text↔video retrieval (geom_v1, 240选1)", font=font, fill=(0, 0, 0), anchor="ma")
        dr.text((W / 2, H - 28), "step", font=font, fill=(0, 0, 0), anchor="ma")
        im.save(ppath)
    except Exception as e:
        print("plot", e)


t0 = time.time()
for s in range(STEP0, args.steps + 1):
    if s % args.eval_every == 0:
        a1, a5 = eval_ret(); curve.append([s, a1, a5]); json.dump(curve, open(cpath, "w")); draw()
        print(f"step {s} val240 top1 {a1:.4f} top5 {a5:.4f} ({time.time()-t0:.0f}s)", flush=True)
        torch.save({"tenc": tenc.state_dict(), "ienc": ienc.state_dict(), "opt": opt.state_dict(), "step": s, "curve": curve}, ckpt)
    if s == args.steps: break
    ix = np.random.choice(tri, args.bs, replace=False)
    zt = text_z(ix)
    # video z: 4 random frames mean; keep stacked for temporal loss
    n = args.bs; k = 4
    ts = np.random.randint(0, 16, (n, k))
    im = frames[ix[:, None], ts]
    zf = ienc(to_img(im)).view(n, k, -1)
    zv = zf.mean(1)
    sim = F.normalize(zt.float(), dim=-1) @ F.normalize(zv.float(), dim=-1).T / args.tau
    tg = torch.arange(args.bs, device=device)
    la = 0.5 * (F.cross_entropy(sim.float().cpu(), tg.cpu()) + F.cross_entropy(sim.T.float().cpu(), tg.cpu()))
    # temporal: first two frames of each episode as two views
    sim2 = F.normalize(zf[:, 0].float(), dim=-1) @ F.normalize(zf[:, 1].float(), dim=-1).T / args.tau
    lv = 0.5 * (F.cross_entropy(sim2.float().cpu(), tg.cpu()) + F.cross_entropy(sim2.T.float().cpu(), tg.cpu()))
    loss = la + args.lamvid * lv
    opt.zero_grad(); loss.backward(); opt.step()
    if s % 100 == 0: print(f"  step {s} loss {loss.item():.4f} align {la.item():.4f} vid {lv.item():.4f} ({time.time()-t0:.0f}s)", flush=True)

print("final val", eval_ret(), flush=True)
