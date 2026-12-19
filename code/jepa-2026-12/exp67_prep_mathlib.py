# -*- coding: utf-8 -*-
"""exp67 prep: mathlib-tactics → transition (state_before, tactic, state_after), T=256 filter
   - state_before = "\n\n".join(goals[].pp); state_after = "\n\n".join(goalsAfter); tactic = ppTac
   - keep sb/sa non-empty; len<=256; tactic<=64
   - split by module (90/10)
   - save to data\mathlib_tactics\filtered_T256.parquet
"""
import glob, os, time
import numpy as np
import pyarrow as pa, pyarrow.parquet as pq

ROOT = r"C:\DS\数字生命"
D = os.path.join(ROOT, "data", "mathlib_tactics")
files = sorted(glob.glob(os.path.join(D, "part-*.parquet")))
print("files", len(files), flush=True)

SB = []; SA = []; TA = []; MOD = []
nrow = 0; nempty = 0
t0 = time.time()
for i, f in enumerate(files):
    t = pq.read_table(f, columns=["goals", "goalsAfter", "ppTac", "module"])
    for r in t.to_pylist():
        nrow += 1
        g = "\n\n".join(x["pp"] for x in (r["goals"] or []))
        a = "\n\n".join(r["goalsAfter"] or [])
        c = r["ppTac"] or ""
        mod = r["module"] or ""
        if not a: nempty += 1
        if not g or not a or not c: continue
        if len(g) <= 256 and len(a) <= 256 and len(c) <= 64:
            SB.append(g); SA.append(a); TA.append(c); MOD.append(mod)
    if i % 32 == 0: print("part", i, "kept", len(SB), f"{time.time()-t0:.0f}s", flush=True)

print("rows", nrow, "emptyAfter", nempty, "kept", len(SB), flush=True)
mods = sorted(set(MOD)); print("modules", len(mods), flush=True)
rng = np.random.default_rng(0); mp = rng.permutation(len(mods))
nval = max(1, int(0.1 * len(mods))); valset = set(mods[i] for i in mp[:nval])
is_val = np.array([m in valset for m in MOD])
print("split: train", int((~is_val).sum()), "val", int(is_val.sum()), flush=True)

out = os.path.join(D, "filtered_T256.parquet")
pq.write_table(pa.table({"sb": SB, "sa": SA, "ta": TA, "module": MOD,
                         "is_val": pa.array(is_val.astype(np.int32))}), out)
print("saved", out, os.path.getsize(out) / 1e6, "MB", flush=True)
print("chars", sum(len(x) for x in SB) + sum(len(x) for x in SA) + sum(len(x) for x in TA), flush=True)
