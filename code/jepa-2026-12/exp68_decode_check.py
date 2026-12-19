# -*- coding: utf-8 -*-
"""exp68: decode check — 把 exp66 的 ẑ_after 用 frompred dec 解码回文字，跟真正的 state_after 比。
   对照: dec(z_after)(oracle) / dec(z_before)(copy) / dec(ẑ_after)(predicted)
"""
import numpy as np, torch, torch.nn as nn, torch.nn.functional as F
import torch_directml, math, os, time
import pyarrow.parquet as pq

device = torch_directml.device(); torch.manual_seed(0); np.random.seed(0)
ROOT = r"C:\DS\数字生命"

print("loading texts for vocab...", flush=True)
tt = pq.read_table(os.path.join(ROOT, "data", "opus100", "train.parquet"))["translation"].to_pylist()
OP = [(r["en"], r["zh"]) for r in tt if len(r["en"]) <= 64 and len(r["zh"]) <= 64 and r["en"] and r["zh"]]
del tt
vt = pq.read_table(os.path.join(ROOT, "data", "opus100", "validation.parquet"))["translation"].to_pylist()
OPV = [(r["en"], r["zh"]) for r in vt if len(r["en"]) <= 64 and len(r["zh"]) <= 64 and r["en"] and r["zh"]]
del vt
lt = pq.read_table(os.path.join(ROOT, "data", "leanworkbook", "wkbk_1009.parquet"))
lnl = lt.column("natural_language_statement").to_pylist(); lfs = lt.column("formal_statement").to_pylist()
LN = [(a, b) for a, b in zip(lnl, lfs) if len(a) <= 256 and len(b) <= 256 and a and b]
del lt, lnl, lfs
lperm = np.random.default_rng(0).permutation(len(LN)); lntr = int(0.9 * len(LN))
LNTR = [LN[i] for i in lperm[:lntr]]; LNVA = [LN[i] for i in lperm[lntr:]]
del LN
G = np.load(os.path.join(ROOT, "data", "geom_v1.npz"))
gnl = G["text_nl"].tolist(); gfm = G["text_formula"].tolist()
del G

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
uid = sorted(set(ID)); rng = np.random.default_rng(0); rng.shuffle(uid)
nval = max(1, int(0.1 * len(uid))); valids = set(uid[:nval])
isva = np.array([i for i, x in enumerate(ID) if x in valids])
print("val", len(isva), flush=True)


def chars_of(pairs):
    out = set()
    for a, b in pairs: out.update(a); out.update(b)
    return out


chars = chars_of(OP); chars |= chars_of(OPV); chars |= chars_of(LNTR); chars |= chars_of(LNVA)
chars |= chars_of(list(zip(SB, TA))); chars |= chars_of(list(zip(SA, TA)))
chars.update("".join(gnl)); chars.update("".join(gfm))
old = set()
for a, b in OP[:20000]: old.update(a); old.update(b)
old.update("".join(a + b for a, b in LNTR[:3000])); old.update("".join(gnl)); old.update("".join(gfm))
chars = sorted(chars | old)
w2i = {c: i + 2 for i, c in enumerate(chars)}; Vv = len(chars) + 2
print("vocab", Vv, flush=True)


def mk(seqs, T):
    X = np.zeros((len(seqs), T), np.int32); Ls = np.zeros(len(seqs), np.int32)
    for i, s in enumerate(seqs):
        e = [w2i.get(c, 1) for c in s]; X[i, :len(e)] = e; Ls[i] = len(e)
    return X, Ls


XSB, LSB = mk(SB, 256); XSA, LSA = mk(SA, 256); XTA, LTA = mk(TA, 64)
print("arrays ready", flush=True)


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


te = TextEnc(Vv, 256, 4, 256).to(device)
pred = nn.Sequential(nn.Linear(512, 256), nn.GELU(), nn.Linear(256, 256)).to(device)
dec = Dec(256, 256, Vv).to(device)
ck = torch.load(os.path.join(ROOT, "exp66", "tn1.pt"), map_location="cpu")
te.load_state_dict(ck["te"]); pred.load_state_dict(ck["pred"]); dec.load_state_dict(ck["dec"])
te.eval(); pred.eval(); dec.eval()
print("loaded exp66 tn1 step", ck.get("step"), flush=True)


def lastz(X, L, ix):
    h = te(torch.from_numpy(X[ix]).to(device))
    ll = torch.from_numpy(L[ix]).to(device)
    return h[torch.arange(len(ix), device=device), (ll - 1).clamp(min=0)]


def to_text(ids, ln):
    out = []
    for row, l in zip(ids, ln):
        s = []
        for t_ in row[:l]:
            if t_ >= 2: s.append(chars[int(t_) - 2])
            elif t_ == 1: s.append("?")
        out.append("".join(s))
    return out


def char_acc(a, b):
    n = min(len(a), len(b)); m = max(len(a), len(b))
    if m == 0: return 1.0 if n == 0 else 0.0
    c = sum(1 for i in range(n) if a[i] == b[i])
    return c / m


rng2 = np.random.default_rng(1)
samp = rng2.choice(isva, 48, replace=False)
res = {"oracle_sa": [], "pred": [], "copy_sb": []}
examples = []
with torch.no_grad():
    for j in range(0, len(samp), 16):
        ix = samp[j:j + 16]
        zb = lastz(XSB, LSB, ix); zt = lastz(XTA, LTA, ix); zs = lastz(XSA, LSA, ix)
        zh = pred(torch.cat([zb, zt], -1))
        for name, z in [("oracle_sa", zs), ("pred", zh), ("copy_sb", zb)]:
            lg = dec(z)  # (B,256,V)
            ids = lg.argmax(-1).cpu().numpy()
            s = to_text(ids, LSA[ix])
            for k in range(len(ix)):
                res[name].append(char_acc(s[k], SA[int(ix[k])]))
                if name == "pred" and len(examples) < 4:
                    examples.append((ix[k], SA[int(ix[k])], s[k], TA[int(ix[k])], SB[int(ix[k])]))

for k in ["oracle_sa", "pred", "copy_sb"]:
    print(k, "char_acc mean", round(float(np.mean(res[k])), 4), flush=True)

print("=== examples ===")
for i, (row, true, decd, tac, sb) in enumerate(examples):
    print("---", i, "idx", row)
    print("TACTIC:", tac[:200])
    print("TRUE:", true[:700].replace("\n", "\\n"))
    print("DEC :", decd[:700].replace("\n", "\\n"))
print("done", flush=True)
