# -*- coding: utf-8 -*-
"""draw: 预测下一个表示 (leannext top1) vs copy baseline — exp66 (10.3M) and exp67 m50b (50M, from scratch)"""
import re
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = r"C:\DS\数字生命"
plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "Arial"]
plt.rcParams["axes.unicode_minus"] = False


def parse_log(path):
    d = {}
    for line in open(path, encoding="utf-16", errors="ignore"):
        m = re.match(r"step (\d+) ln ([\d.]+)/([\d.]+) copy ([\d.]+)", line.strip())
        if m:
            d[int(m.group(1))] = (float(m.group(2)), float(m.group(3)), float(m.group(4)))
    steps = sorted(d)
    return (np.array(steps), np.array([d[s][0] for s in steps]),
            np.array([d[s][1] for s in steps]), np.array([d[s][2] for s in steps]))


e66 = parse_log(ROOT + r"\exp66\tn1_log.txt")
e67 = parse_log(ROOT + r"\exp67\m50b_log.txt")

fig, axs = plt.subplots(1, 2, figsize=(16, 7.0), dpi=150)
plt.subplots_adjust(top=0.80, bottom=0.15, left=0.06, right=0.985, wspace=0.16)

panels = [
    (axs[0], e66, "exp66 · 10.3M · 从 exp65 初始化", "#1f77b4", "#a6cee3", 500,
     "step 500 首超 copy（.883 vs .871）\n峰值 .9297 @1100 · 终点 .9180 > .8789"),
    (axs[1], e67, "exp67 · m50b · 50M · 从零（mathlib-tactics 296k）", "#d62728", "#fcae91", 1500,
     "step 1500 首超 copy（.918 vs .906）\n峰值 .9180@1500 · 终点 .9062 < .9102"),
]

for ax, dat, name, c1, c5, first_exceed, note in panels:
    s, ln1, ln5, cp = dat
    ax.plot(s, ln1, "-o", color=c1, lw=2.4, ms=4, label="ln top1（预测下一个表示）")
    ax.plot(s, cp, "--", color="#7f7f7f", lw=2.0, label="copy baseline（不用 tactic/predictor）")
    ax.plot(s, ln5, ":", color=c5, lw=1.8, label="ln top5")
    ax.axhline(0.0039, color="#cccccc", lw=1.0, ls=(0, (2, 3)))

    i = list(s).index(first_exceed)
    ax.scatter([s[i]], [ln1[i]], s=90, facecolors="none", edgecolors="black", zorder=5, lw=1.8)
    ax.axvline(s[i], color=c1, alpha=0.18, lw=5, zorder=0)

    ax.text(0.025, 0.975, note, transform=ax.transAxes, va="top", ha="left",
            fontsize=9.5, bbox=dict(facecolor="white", alpha=0.85, edgecolor="#cccccc", boxstyle="round,pad=0.35"))

    ax.set_title(name, fontsize=12.5, pad=8)
    ax.set_xlabel("训练步数 (step)", fontsize=11)
    ax.set_ylabel("256 选 1 top1", fontsize=11)
    ax.set_ylim(0, 1.02)
    ax.set_xlim(-0.02 * s.max(), s.max() * 1.02)
    ax.grid(alpha=0.25)
    ax.legend(fontsize=8.5, loc="lower right", framealpha=0.9)

fig.suptitle("预测下一个表示（leannext） vs  copy baseline  —  256 选 1 top1（chance 0.39%）",
             fontsize=16, y=0.965)
fig.text(0.5, 0.905, "copy baseline = 把 z_before 直接当成下一步的 z_after（不用 tactic / predictor）",
         ha="center", fontsize=10.5, color="#555555")
fig.text(0.5, 0.03, "exp66：LeanDojo 37,613 条（T=256）；exp67：mathlib-tactics 296,441 条（T=256）",
         ha="center", fontsize=9.5, color="#666666")

out = ROOT + r"\图-leannext-vs-copy-2026-12-19.png"
fig.savefig(out, dpi=150)
print("saved", out)
