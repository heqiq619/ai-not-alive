# -*- coding: utf-8 -*-
"""exp66: 文字/数学——把「预测下一个表示」当主目标 + 多视角对齐 + frompred 防塌
   从 exp65 nx1.pt（shared text encoder）初始化；词表扩到全数据并集（LeanDojo 的 ✝ ⊢ …）
   tasks: leannext .45 / txtnext .15 / opus .15 / leanalign .10 / frompred .15
"""
import numpy as np, torch, torch.nn as nn, torch.nn.functional as F
import torch_directml, math, os, json, time, argparse
import pyarrow.parquet as pq

p = argparse.ArgumentParser()
p.add_argument("--steps", type=int, default=1200)
p.add_argument("--bs", type=int, default=64)
p.add_argument("--tau", type=float, default=0.1)
p.add_argument("--lr", type=float, default=1e-3)
p.add_argument("--d", type=int, default=256)
p.add_argument("--L", type=int, default=4)
p.add_argument("--eval_every", type=int, default=100)
p.add_argument("--tag", type=str, default="tn1")
p.add_argument("--init", type=str, default=r"C:\DS\数字生命\exp65\nx1.pt")
p.add_argument("--lamdec", type=float, default=1.0)
p.add_argument("--resume", type=str, default="")
args = p.parse_args()

device = torch_directml.device(); torch.manual_seed(0); np.random.seed(0)
ROOT = r"C:\DS\数字生命"

print("loading opus...", flush=True)
tt = pq.read_table(os.path.join(ROOT, "data", "opus100", "train.parquet"))["translation"].to_pylist()
OP = [(r["en"], r["zh"]) for r in tt if len(r["en"]) <= 64 and len(r["zh"]) <= 64 and r["en"] and r["zh"]]
del tt
vt = pq.read_table(os.path.join(ROOT, "data", "opus100", "validation.parquet"))["translation"].to_pylist()
OPV = [(r["en"], r["zh"]) for r in vt if len(r["en"]) <= 64 and len(r["zh"]) <= 64 and r["en"] and r["zh"]]
del vt
print("opus", len(OP), "val", len(OPV), flush=True)

print("loading lean nl<->formal...", flush=True)
lt = pq.read_table(os.path.join(ROOT, "data", "leanworkbook", "wkbk_1009.parquet"))
lnl = lt.column("natural_language_statement").to_pylist(); lfs = lt.column("formal_statement").to_pylist()
LN = [(a, b) for a, b in zip(lnl, lfs) if len(a) <= 256 and len(b) <= 256 and a and b]
del lt, lnl, lfs
lperm = np.random.default_rng(0).permutation(len(LN)); lntr = int(0.9 * len(LN))
LNTR = [LN[i] for i in lperm[:lntr]]; LNVA = [LN[i] for i in lperm[lntr:]]
del LN
print("lean", len(LNTR), len(LNVA), flush=True)

print("loading geom texts (vocab only)...", flush=True)
G = np.load(os.path.join(ROOT, "data", "geom_v1.npz"))
gnl = G["text_nl"].tolist(); gfm = G["text_formula"].tolist()
del G

print("loading leandojo transitions...", flush=True)
t = pq.read_table(os.path.join(ROOT, "data", "leandojo", "train.parquet"))
ttt = t.column("traced_tactics").to_pylist(); fns = t.column("full_name").to_pylist(); fps = t.column("file_path").to_pylist()
SB = []; SA = []; TA = []; ID = []
for i, lst in enumerate(ttt):
    tid = (fps[i] or "") + "::" + (fns[i] or "")
    for d in (lst or []):
        a = d.get("state_before") or ""; b = d.get("state_after") or ""; c = d.get("tactic") or ""
        if a and b and c and a != "no goals" and b != "no goals" and len(a) <= 256 and len(b) <= 256 and len(c) <= 64:
            SB.append(a); SA.append(b); TA.append(c); ID.append(tid)
del t, ttt, fns, fps
print("leandojo transitions", len(SB), flush=True)

uid = sorted(set(ID)); rng = np.random.default_rng(0); rng.shuffle(uid)
nval = max(1, int(0.1 * len(uid))); valids = set(uid[:nval])
istr = np.array([i for i, x in enumerate(ID) if x not in valids])
isva = np.array([i for i, x in enumerate(ID) if x in valids])
print("ids", len(uid), "valids", nval, "train", len(istr), "val", len(isva), flush=True)


# ---------- vocab: union (full) + old vocab for mapping ----------
def chars_of(pairs):
    out = set()
    for a, b in pairs: out.update(a); out.update(b)
    return out

chars = chars_of(OP); chars |= chars_of(OPV); chars |= chars_of(LNTR); chars |= chars_of(LNVA)
chars |= chars_of(list(zip(SB, TA))); chars |= chars_of(list(zip(SA, TA)))
chars.update("".join(gnl)); chars.update("".join(gfm))
# old (exp64/65) vocab = was built from a subset
old = set()
for a, b in OP[:20000]: old.update(a); old.update(b)
old.update("".join(a + b for a, b in LNTR[:3000])); old.update("".join(gnl)); old.update("".join(gfm))
old_chars = sorted(old)
chars = sorted(chars | old)
w2i = {c: i + 2 for i, c in enumerate(chars)}; Vv = len(chars) + 2
print("vocab new", Vv, "old", len(old_chars) + 2, flush=True)


def enc_pairs(pairs, T):
    n = len(pairs)
    X1 = np.zeros((n, T), np.int32); X2 = np.zeros((n, T), np.int32)
    L1 = np.zeros(n, np.int32); L2 = np.zeros(n, np.int32)
    for i, (a, b) in enumerate(pairs):
        e = [w2i.get(c, 1) for c in a]; f = [w2i.get(c, 1) for c in b]
        X1[i, :len(e)] = e; X2[i, :len(f)] = f; L1[i] = len(e); L2[i] = len(f)
    return X1, X2, L1, L2


def mk(seqs, T):
    X = np.zeros((len(seqs), T), np.int32); Ls = np.zeros(len(seqs), np.int32)
    for i, s in enumerate(seqs):
        e = [w2i.get(c, 1) for c in s]; X[i, :len(e)] = e; Ls[i] = len(e)
    return X, Ls


print("encoding...", flush=True)
OP_E, OP_Z, OP_LE, OP_LZ = enc_pairs(OP, 64)
OPV_E, OPV_Z, OPV_LE, OPV_LZ = enc_pairs(OPV, 64)
LN_A, LN_B, LN_LA, LN_LB = enc_pairs(LNTR, 256)
LNV_A, LNV_B, LNV_LA, LNV_LB = enc_pairs(LNVA, 256)
XSB, LSB = mk(SB, 256); XSA, LSA = mk(SA, 256); XTA, LTA = mk(TA, 64)
print("encoded", OP_E.shape, LN_A.shape, XSB.shape, XTA.shape, flush=True)


# ---------- models ----------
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


class Dec(nn.Module):
    def __init__(self, d, T, V, h=256):
        super().__init__()
        self.pos = nn.Parameter(torch.randn(T, d) * 0.02)
        self.l1 = nn.Linear(2 * d, h); self.l2 = nn.Linear(h, V)

    def forward(self, z):
        B = z.shape[0]
        x = torch.cat([z.unsqueeze(1).expand(-1, self.pos.shape[0], -1),
                       self.pos.unsqueeze(0).expand(B, -1, -1)], -1)
        return self.l2(F.gelu(self.l1(x)))


te = TextEnc(Vv, args.d, args.L, 256).to(device)
pred = nn.Sequential(nn.Linear(2 * args.d, args.d), nn.GELU(), nn.Linear(args.d, args.d)).to(device)
lm_head = nn.Linear(args.d, Vv).to(device)
dec = Dec(args.d, 256, Vv).to(device)

# init from exp65 (expand vocab)
ck = torch.load(args.init, map_location="cpu")
sd = dict(ck["te"]); oldW = sd["te.weight"]
newW = torch.empty(Vv, args.d); nn.init.normal_(newW, 0, 0.02)
for i, c in enumerate(old_chars): newW[w2i[c]] = oldW[i + 2]
newW[0] = oldW[0]; newW[1] = oldW[1]
sd["te.weight"] = newW
te.load_state_dict(sd)
pred.load_state_dict(ck["pred"])
old_lw = ck["lm_head"]["weight"]; old_lb = ck["lm_head"]["bias"]
new_lw = torch.empty(Vv, args.d); nn.init.normal_(new_lw, 0, 0.02); new_lb = torch.zeros(Vv)
for i, c in enumerate(old_chars): new_lw[w2i[c]] = old_lw[i + 2]; new_lb[w2i[c]] = old_lb[i + 2]
new_lw[0] = old_lw[0]; new_lb[0] = old_lb[0]; new_lw[1] = old_lw[1]; new_lb[1] = old_lb[1]
with torch.no_grad():
    lm_head.weight.copy_(new_lw); lm_head.bias.copy_(new_lb)
print("inited from", args.init, flush=True)

allp = list(te.parameters()) + list(pred.parameters()) + list(lm_head.parameters()) + list(dec.parameters())
print("params", sum(q.numel() for q in allp), flush=True)
opt = torch.optim.AdamW(allp, lr=args.lr, weight_decay=0.01)


def lastz(X, L, ix):
    h = te(torch.from_numpy(X[ix]).to(device))
    ll = torch.from_numpy(L[ix]).to(device)
    return h[torch.arange(len(ix), device=device), (ll - 1).clamp(min=0)]


def nce(a, b):
    sim = F.normalize(a.float(), dim=-1) @ F.normalize(b.float(), dim=-1).T / args.tau
    tg = torch.arange(len(a), device=a.device)
    return 0.5 * (F.cross_entropy(sim.float().cpu(), tg.cpu()) + F.cross_entropy(sim.T.float().cpu(), tg.cpu()))


def dec_ce(zhat, X, L):
    lgt = dec(zhat)  # (B,256,V)
    v = torch.arange(256)[None, :] < torch.from_numpy(L)[:, None]
    return F.cross_entropy(lgt[v.to(device)].float().cpu(), torch.from_numpy(X)[v].long().cpu())


def eval_all():
    te.eval(); pred.eval(); lm_head.eval(); dec.eval()
    out = {}
    with torch.no_grad():
        ii = np.random.choice(isva, 256, replace=False)
        zb = lastz(XSB, LSB, ii); zt = lastz(XTA, LTA, ii); zs = lastz(XSA, LSA, ii)
        zh = pred(torch.cat([zb, zt], -1))
        sim = (F.normalize(zh.float(), dim=-1) @ F.normalize(zs.float(), dim=-1).T / args.tau).cpu()
        tg = torch.arange(256)
        out["ln1"] = round(float((sim.argmax(1) == tg).float().mean()), 4)
        out["ln5"] = round(float(sim.topk(5, dim=-1).indices.eq(tg[:, None]).any(-1).float().mean()), 4)
        sc = (F.normalize(zb.float(), dim=-1) @ F.normalize(zs.float(), dim=-1).T).cpu()
        out["copy"] = round(float((sc.argmax(1) == tg).float().mean()), 4)
        jc = np.random.choice(isva, 64, replace=False)
        zbc = lastz(XSB, LSB, jc); ztc = lastz(XTA, LTA, jc)
        zhc = pred(torch.cat([zbc, ztc], -1))
        out["ce"] = round(float(dec_ce(zhc, XSA[jc], LSA[jc]).item()), 4)

        za = None; accs = []
        for _ in range(2):
            jj = np.random.choice(len(OPV_E), 256, replace=False)
            za = lastz(OPV_E, OPV_LE, jj); zb2 = lastz(OPV_Z, OPV_LZ, jj)
            sim = (F.normalize(za.float(), dim=-1) @ F.normalize(zb2.float(), dim=-1).T / args.tau).cpu()
            accs.append(float((sim.argmax(1) == tg).float().mean()))
        out["opus"] = round(float(np.mean(accs)), 4)

        jj = np.random.choice(len(LNV_A), 256, replace=False)
        za = lastz(LNV_A, LNV_LA, jj); zb2 = lastz(LNV_B, LNV_LB, jj)
        sim = (F.normalize(za.float(), dim=-1) @ F.normalize(zb2.float(), dim=-1).T / args.tau).cpu()
        out["leana"] = round(float((sim.argmax(1) == tg).float().mean()), 4)

        cor = 0; tot = 0
        for ARR in (OPV_E, OPV_Z, LNV_A, LNV_B):
            j2 = np.random.choice(len(ARR), 64, replace=False)
            xx = torch.from_numpy(ARR[j2]).to(device)
            h = te(xx); lg = lm_head(h[:, :-1]).float().cpu()
            tv = torch.from_numpy(ARR[j2][:, 1:]).long(); mm = tv != 0
            cor += int((lg.argmax(-1)[mm] == tv[mm]).sum()); tot += int(mm.sum())
        out["txtn"] = round(cor / max(tot, 1), 4)
    te.train(); pred.train(); lm_head.train(); dec.train()
    return out


outdir = os.path.join(ROOT, "exp66"); os.makedirs(outdir, exist_ok=True)
ckpt = os.path.join(outdir, args.tag + ".pt"); cpath = os.path.join(outdir, args.tag + "_curve.json"); ppath = os.path.join(outdir, args.tag + "_curve.png")
curve = []; STEP0 = 0
if args.resume and os.path.exists(args.resume):
    ck2 = torch.load(args.resume, map_location="cpu")
    te.load_state_dict(ck2["te"]); pred.load_state_dict(ck2["pred"]); lm_head.load_state_dict(ck2["lm_head"]); dec.load_state_dict(ck2["dec"])
    opt.load_state_dict(ck2["opt"]); STEP0 = ck2["step"]; curve = ck2.get("curve", []); print("resumed", STEP0, flush=True)


def draw():
    try:
        from PIL import Image, ImageDraw, ImageFont
        W, H = 900, 480; im = Image.new("RGB", (W, H), "white"); dr = ImageDraw.Draw(im)
        font = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 18)
        st = [c[0] for c in curve]; a = [c[1] for c in curve]; b = [c[2] for c in curve]; c3 = [c[3] for c in curve]; c4 = [c[4] for c in curve]; c5 = [c[5] for c in curve]
        x0, y0, x1, y1 = 80, 50, 860, 400; mx = max(1, max(st))
        for j in range(0, 101, 20):
            yy = y1 - j / 100 * (y1 - y0); dr.line([x0, yy, x1, yy], fill=(230, 230, 230))
            dr.text((x0 - 6, yy - 9), f"{j}%", font=font, fill=(90, 90, 90), anchor="ra")
        for ys, col in ((a, (31, 119, 180)), (b, (255, 127, 14)), (c3, (44, 160, 44)), (c4, (214, 39, 40)), (c5, (148, 103, 189))):
            P = [(x0 + s / mx * (x1 - x0), y1 - v * (y1 - y0)) for s, v in zip(st, ys)]
            dr.line(P, fill=col, width=3)
        dr.text((W / 2, 12), f"exp66 {args.tag}: leannext top1/top5, opus, leanalign, txtnext", font=font, fill=(0, 0, 0), anchor="ma")
        dr.text((W / 2, H - 28), "step", font=font, fill=(0, 0, 0), anchor="ma")
        im.save(ppath)
    except Exception as e:
        print("plot", e)


t0 = time.time()
for s in range(STEP0, args.steps + 1):
    if s % args.eval_every == 0:
        ev = eval_all(); curve.append([s, ev["ln1"], ev["ln5"], ev["opus"], ev["leana"], ev["txtn"]])
        json.dump(curve, open(cpath, "w")); draw()
        print(f"step {s} ln {ev['ln1']:.4f}/{ev['ln5']:.4f} copy {ev['copy']:.4f} ce {ev['ce']:.3f} opus {ev['opus']:.4f} leana {ev['leana']:.4f} txtn {ev['txtn']:.4f} ({time.time()-t0:.0f}s)", flush=True)
        torch.save({"te": te.state_dict(), "pred": pred.state_dict(), "lm_head": lm_head.state_dict(), "dec": dec.state_dict(), "opt": opt.state_dict(), "step": s, "curve": curve}, ckpt)
    if s == args.steps: break
    task = np.random.choice(["leannext", "txtnext", "opus", "leanalign", "frompred"], p=[0.45, 0.15, 0.15, 0.10, 0.15])
    if task == "leannext":
        ix = np.random.choice(istr, args.bs, replace=False)
        zb = lastz(XSB, LSB, ix); zt = lastz(XTA, LTA, ix); zs = lastz(XSA, LSA, ix)
        zh = pred(torch.cat([zb, zt], -1))
        loss = nce(zh, zs) + args.lamdec * dec_ce(zh, XSA[ix], LSA[ix])
    elif task == "txtnext":
        src = np.random.choice(["opus", "lean"], p=[0.6, 0.4])
        if src == "opus": ARR = OP_E if np.random.rand() < 0.5 else OP_Z
        else: ARR = LN_A if np.random.rand() < 0.5 else LN_B
        ii = np.random.choice(len(ARR), args.bs, replace=False)
        xx = torch.from_numpy(ARR[ii]).to(device); h = te(xx)
        lg = lm_head(h[:, :-1]).float().cpu(); tv = torch.from_numpy(ARR[ii][:, 1:]).long(); mm = tv != 0
        loss = F.cross_entropy(lg[mm], tv[mm])
    elif task == "opus":
        ix = np.random.choice(len(OP_E), args.bs, replace=False)
        za = lastz(OP_E, OP_LE, ix); zb = lastz(OP_Z, OP_LZ, ix)
        loss = nce(za, zb)
    elif task == "leanalign":
        ix = np.random.choice(len(LN_A), args.bs, replace=False)
        za = lastz(LN_A, LN_LA, ix); zb = lastz(LN_B, LN_LB, ix)
        loss = nce(za, zb)
    else:  # frompred: 从 z 还原原文
        ix = np.random.choice(istr, args.bs, replace=False)
        if np.random.rand() < 0.5: X, L = XSB, LSB
        else: X, L = XSA, LSA
        z = lastz(X, L, ix)
        loss = dec_ce(z, X[ix], L[ix])
    opt.zero_grad(); loss.backward(); opt.step()
    if s % 100 == 0: print(f"  step {s} {task} loss {loss.item():.4f} ({time.time()-t0:.0f}s)", flush=True)

print("final", eval_all(), flush=True)
