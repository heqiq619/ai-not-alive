# -*- coding: utf-8 -*-
"""exp64: 共享 z —— 一个 text encoder 多任务 (中英 / Lean / 几何文字) + 几何视频 encoder 对齐进同一个 z
   任务: opus(nce), lean(nce), geom_text(nl<->formula), geom_video(text<->video)
"""
import numpy as np, torch, torch.nn as nn, torch.nn.functional as F
import torch_directml, math, os, json, time, argparse
from collections import Counter
import pyarrow.parquet as pq

p = argparse.ArgumentParser()
p.add_argument("--steps", type=int, default=2000)
p.add_argument("--bs", type=int, default=64)
p.add_argument("--tau", type=float, default=0.1)
p.add_argument("--lr", type=float, default=1e-3)
p.add_argument("--d", type=int, default=256)
p.add_argument("--L", type=int, default=4)
p.add_argument("--eval_every", type=int, default=250)
p.add_argument("--tag", type=str, default="sz1")
p.add_argument("--resume", type=str, default="")
args = p.parse_args()

device = torch_directml.device(); torch.manual_seed(0); np.random.seed(0)
ROOT = r"C:\DS\数字生命"

# ---------------- data ----------------
print("loading opus...", flush=True)
tt = pq.read_table(os.path.join(ROOT, "data", "opus100", "train.parquet"))["translation"].to_pylist()
OP = [(r["en"], r["zh"]) for r in tt if len(r["en"]) <= 64 and len(r["zh"]) <= 64 and r["en"] and r["zh"]]
del tt
vt = pq.read_table(os.path.join(ROOT, "data", "opus100", "validation.parquet"))["translation"].to_pylist()
OPV = [(r["en"], r["zh"]) for r in vt if len(r["en"]) <= 64 and len(r["zh"]) <= 64 and r["en"] and r["zh"]]
del vt
print("opus", len(OP), "val", len(OPV), flush=True)

print("loading lean...", flush=True)
lt = pq.read_table(os.path.join(ROOT, "data", "leanworkbook", "wkbk_1009.parquet"))
lnl = lt.column("natural_language_statement").to_pylist(); lfs = lt.column("formal_statement").to_pylist()
LN = [(a, b) for a, b in zip(lnl, lfs) if len(a) <= 256 and len(b) <= 256 and a and b]
del lt, lnl, lfs
rng0 = np.random.default_rng(0)
lperm = rng0.permutation(len(LN)); lntr = int(0.9 * len(LN)); LNTR = [LN[i] for i in lperm[:lntr]]; LNVA = [LN[i] for i in lperm[lntr:]]
del LN
print("lean", len(LNTR), len(LNVA), flush=True)

print("loading geom...", flush=True)
G = np.load(os.path.join(ROOT, "data", "geom_v1.npz"))
gfr = G["frames"]; gnl = G["text_nl"].tolist(); gfm = G["text_formula"].tolist()
gperm = np.random.default_rng(0).permutation(len(gnl)); gtr = gperm[:960]; gva = gperm[960:]
print("geom", len(gnl), gfr.shape, flush=True)

# unified vocab
chars = set()
for a, b in OP[:20000]: chars.update(a); chars.update(b)
chars.update("".join(a + b for a, b in LNTR[:3000]))
chars.update("".join(gnl)); chars.update("".join(gfm))
chars = sorted(chars)
w2i = {c: i + 2 for i, c in enumerate(chars)}; Vv = len(chars) + 2
print("vocab", Vv, flush=True)


def enc_pairs(pairs, T):
    n = len(pairs)
    X1 = np.zeros((n, T), np.int32); X2 = np.zeros((n, T), np.int32)
    L1 = np.zeros(n, np.int32); L2 = np.zeros(n, np.int32)
    for i, (a, b) in enumerate(pairs):
        e = [w2i.get(c, 1) for c in a]; f = [w2i.get(c, 1) for c in b]
        X1[i, :len(e)] = e; X2[i, :len(f)] = f; L1[i] = len(e); L2[i] = len(f)
    return X1, X2, L1, L2


print("encoding...", flush=True)
OP_E, OP_Z, OP_LE, OP_LZ = enc_pairs(OP, 64)
OPV_E, OPV_Z, OPV_LE, OPV_LZ = enc_pairs(OPV, 64)
LN_A, LN_B, LN_LA, LN_LB = enc_pairs(LNTR, 256)
LNV_A, LNV_B, LNV_LA, LNV_LB = enc_pairs(LNVA, 256)
G_A, G_B, G_LA, G_LB = enc_pairs([(gnl[i], gfm[i]) for i in range(len(gnl))], 64)
print("encoded", OP_E.shape, LN_A.shape, G_A.shape, flush=True)


# ---------------- model ----------------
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
    def __init__(self, V, d=256, L=4, T=256):
        super().__init__()
        self.te = nn.Embedding(V, d); self.pe = nn.Embedding(T, d)
        self.blocks = nn.ModuleList([Block(d) for _ in range(L)]); self.ln = nn.LayerNorm(d)

    def forward(self, idx):
        x = self.te(idx) + self.pe(torch.arange(idx.shape[1], device=idx.device))
        for b in self.blocks: x = b(x)
        return self.ln(x)


class ImgEnc(nn.Module):
    def __init__(self, d=256):
        super().__init__()
        self.net = nn.Sequential(
            nn.Conv2d(3, 32, 4, 2, 1), nn.ReLU(), nn.Conv2d(32, 64, 4, 2, 1), nn.ReLU(),
            nn.Conv2d(64, 128, 4, 2, 1), nn.ReLU(), nn.Conv2d(128, 256, 4, 2, 1), nn.ReLU(),
            nn.AdaptiveAvgPool2d(1), nn.Flatten(), nn.Linear(256, d))

    def forward(self, x): return self.net(x)


te = TextEnc(Vv, args.d, args.L, 256).to(device)
ie = ImgEnc(args.d).to(device)
allp = list(te.parameters()) + list(ie.parameters())
print("params", sum(q.numel() for q in allp), flush=True)
opt = torch.optim.AdamW(allp, lr=args.lr, weight_decay=0.01)


def tz(X, Ls, bs=128):
    outs = []
    with torch.no_grad():
        for i in range(0, len(X), bs):
            h = te(torch.from_numpy(X[i:i + bs]).to(device))
            ln = torch.from_numpy(Ls[i:i + bs]).to(device)
            outs.append(h[torch.arange(len(ln), device=device), (ln - 1).clamp(min=0)].cpu())
    return torch.cat(outs)


def nce(a, b):
    sim = F.normalize(a.float(), dim=-1) @ F.normalize(b.float(), dim=-1).T / args.tau
    tg = torch.arange(len(a), device=a.device)
    return 0.5 * (F.cross_entropy(sim.float().cpu(), tg.cpu()) + F.cross_entropy(sim.T.float().cpu(), tg.cpu()))


def eval_all():
    te.eval(); ie.eval()
    out = {}
    with torch.no_grad():
        # opus: sample 256 from val, 3 reps
        accs = []
        for _ in range(3):
            ii = np.random.choice(len(OPV_E), 256, replace=False)
            za = tz(OPV_E[ii], OPV_LE[ii]); zb = tz(OPV_Z[ii], OPV_LZ[ii])
            sim = F.normalize(za, dim=-1) @ F.normalize(zb, dim=-1).T / args.tau
            tg = torch.arange(256)
            accs.append(float((sim.argmax(1) == tg).float().mean()))
        out["opus"] = round(float(np.mean(accs)), 4)
        # lean: sample 256 from val, 2 reps
        accs = []
        for _ in range(2):
            ii = np.random.choice(len(LNV_A), 256, replace=False)
            za = tz(LNV_A[ii], LNV_LA[ii]); zb = tz(LNV_B[ii], LNV_LB[ii])
            sim = F.normalize(za, dim=-1) @ F.normalize(zb, dim=-1).T / args.tau
            tg = torch.arange(256)
            accs.append(float((sim.argmax(1) == tg).float().mean()))
        out["lean"] = round(float(np.mean(accs)), 4)
        # geom text->video: 240 val episodes
        zv = []
        for j in range(0, len(gva), 32):
            jj = gva[j:j + 32]
            im = torch.from_numpy(gfr[jj]).float().permute(0, 1, 4, 2, 3).reshape(-1, 3, 64, 64) / 255.0
            zv.append(ie(im.to(device)).view(len(jj), 16, -1).mean(1).cpu())
        zv = torch.cat(zv)
        za = tz(G_A[gva], G_LA[gva])
        sim = F.normalize(za, dim=-1) @ F.normalize(zv, dim=-1).T / args.tau
        tg = torch.arange(len(gva))
        out["gvid"] = round(float((sim.argmax(1) == tg).float().mean()), 4)
    te.train(); ie.train()
    return out


outdir = os.path.join(ROOT, "exp64"); os.makedirs(outdir, exist_ok=True)
ckpt = os.path.join(outdir, args.tag + ".pt"); cpath = os.path.join(outdir, args.tag + "_curve.json"); ppath = os.path.join(outdir, args.tag + "_curve.png")
curve = []; STEP0 = 0
if args.resume and os.path.exists(args.resume):
    ck = torch.load(args.resume, map_location="cpu"); te.load_state_dict(ck["te"]); ie.load_state_dict(ck["ie"]); opt.load_state_dict(ck["opt"])
    STEP0 = ck["step"]; curve = ck.get("curve", []); print("resumed", STEP0, flush=True)


def draw():
    try:
        from PIL import Image, ImageDraw, ImageFont
        W, H = 900, 480; im = Image.new("RGB", (W, H), "white"); dr = ImageDraw.Draw(im)
        font = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 18)
        st = [c[0] for c in curve]; cols = [c[1] for c in curve]; cols2 = [c[2] for c in curve]; cols3 = [c[3] for c in curve]
        x0, y0, x1, y1 = 80, 50, 860, 400; mx = max(1, max(st))
        for j in range(0, 101, 20):
            yy = y1 - j / 100 * (y1 - y0); dr.line([x0, yy, x1, yy], fill=(230, 230, 230))
            dr.text((x0 - 6, yy - 9), f"{j}%", font=font, fill=(90, 90, 90), anchor="ra")
        for ys, col in ((cols, (31, 119, 180)), (cols2, (255, 127, 14)), (cols3, (44, 160, 44))):
            P = [(x0 + s / mx * (x1 - x0), y1 - v * (y1 - y0)) for s, v in zip(st, ys)]
            dr.line(P, fill=col, width=3)
        dr.text((W / 2, 12), f"exp64 {args.tag}: shared z (blue opus, orange lean, green geom-video)", font=font, fill=(0, 0, 0), anchor="ma")
        dr.text((W / 2, H - 28), "step", font=font, fill=(0, 0, 0), anchor="ma")
        im.save(ppath)
    except Exception as e:
        print("plot", e)


t0 = time.time()
for s in range(STEP0, args.steps + 1):
    if s % args.eval_every == 0:
        ev = eval_all(); curve.append([s, ev["opus"], ev["lean"], ev["gvid"]])
        json.dump(curve, open(cpath, "w")); draw()
        print(f"step {s} opus {ev['opus']:.4f} lean {ev['lean']:.4f} gvid {ev['gvid']:.4f} ({time.time()-t0:.0f}s)", flush=True)
        torch.save({"te": te.state_dict(), "ie": ie.state_dict(), "opt": opt.state_dict(), "step": s, "curve": curve}, ckpt)
    if s == args.steps: break
    task = np.random.choice(["opus", "lean", "geom"], p=[0.5, 0.3, 0.2])
    if task == "opus":
        ix = np.random.choice(len(OP_E), args.bs, replace=False)
        za = te(torch.from_numpy(OP_E[ix]).to(device)); la = torch.from_numpy(OP_LE[ix]).to(device)
        zb = te(torch.from_numpy(OP_Z[ix]).to(device)); lb = torch.from_numpy(OP_LZ[ix]).to(device)
        za = za[torch.arange(args.bs, device=device), (la - 1).clamp(min=0)]
        zb = zb[torch.arange(args.bs, device=device), (lb - 1).clamp(min=0)]
        loss = nce(za, zb)
    elif task == "lean":
        ix = np.random.choice(len(LN_A), args.bs, replace=False)
        za = te(torch.from_numpy(LN_A[ix]).to(device)); la = torch.from_numpy(LN_LA[ix]).to(device)
        zb = te(torch.from_numpy(LN_B[ix]).to(device)); lb = torch.from_numpy(LN_LB[ix]).to(device)
        za = za[torch.arange(args.bs, device=device), (la - 1).clamp(min=0)]
        zb = zb[torch.arange(args.bs, device=device), (lb - 1).clamp(min=0)]
        loss = nce(za, zb)
    else:
        # half: text nl<->formula ; half: text<->video
        if np.random.rand() < 0.5:
            ix = np.random.choice(gtr, args.bs, replace=False)
            za = te(torch.from_numpy(G_A[ix]).to(device)); la = torch.from_numpy(G_LA[ix]).to(device)
            zb = te(torch.from_numpy(G_B[ix]).to(device)); lb = torch.from_numpy(G_LB[ix]).to(device)
            za = za[torch.arange(args.bs, device=device), (la - 1).clamp(min=0)]
            zb = zb[torch.arange(args.bs, device=device), (lb - 1).clamp(min=0)]
            loss = nce(za, zb)
        else:
            ix = np.random.choice(gtr, args.bs, replace=False)
            ts = np.random.randint(0, 16, (args.bs, 4))
            im = torch.from_numpy(gfr[ix[:, None], ts]).float().permute(0, 1, 4, 2, 3).reshape(-1, 3, 64, 64) / 255.0
            zv = ie(im.to(device)).view(args.bs, 4, -1).mean(1)
            za = te(torch.from_numpy(G_A[ix]).to(device)); la = torch.from_numpy(G_LA[ix]).to(device)
            za = za[torch.arange(args.bs, device=device), (la - 1).clamp(min=0)]
            loss = nce(za, zv)
    opt.zero_grad(); loss.backward(); opt.step()
    if s % 100 == 0: print(f"  step {s} {task} loss {loss.item():.4f} ({time.time()-t0:.0f}s)", flush=True)

print("final", eval_all(), flush=True)
