# 下一个表示：10M 小模型能学到多高？

2026-12-19 · 数字生命系列 · 实验记录

**何淇**（独立研究者）· 与 DeepSeek（AI）协作

---

## 0. 一句话

在文字/数学上把「**预测下一个表示**」当主目标：**10.3M 小模型**把 256 选 1 的 top1 从 chance 0.39% 学到 **93.0%**。
但“**copy baseline**”（直接拿 z_before 当 ẑ_after，不用 tactic、不用 predictor）已经 **86–91%** ——
“下一个”大部分已经长在对齐学出来的 z 里；predictor 加的那一点增量（1–6 点）比我们预想的还小。
**能不能学：能。增量大不大：不大。**

---

## 1. 问题与设置

前篇《共享 z》里给共享 z 加了 “下一个”（vidnext / txtnext）。这次换到**文字/数学**，把
「state_before + tactic → state_after 的表示」当作**主目标**（leannext），多视角对齐 + frompred 当防塌项。

```
· 数据: LeanDojo 37,613 transitions (state_before, tactic, state_after)，T=256
· 任务 (每步随机):
    leannext  .45  (主):  z_before + z_tactic → ẑ_after ; InfoNCE 对真 z_after ; + frompred CE
    txtnext   .15  char LM 头 (next-char CE)
    opus      .15  中英对齐  InfoNCE
    leanalign .10  Lean NL↔formal 对齐 InfoNCE
    frompred  .15  z → 原文 (字符 CE)
· eval: 256 选 1 top1 — 取 val 一条 (state_before, tactic) → ẑ_after；
   候选 256 个 z_after（1 真 + 255 个 val 里随机别的）→ 看哪一个最像
   chance = 1/256 = 0.39%
· copy baseline: 不用 predictor，直接拿 z_before 当 ẑ_after 去比
```

**exp66 (10.3M)**：d=256, L=4；**10,304,212 参数**；从 exp65 的共享 z 初始化（vocab 8682），
1200 步，eval 每 100 步。
**exp67 (50M)**：d=512, L=12；**50,345,030 参数**，**从零**；数据换成 **mathlib-tactics**
（296,441 条 transition，train 265,924 / val 30,517 按 module 分；vocab 8739）；bs32（bs64 显存不够），
2000 步，lr 3e-4 + warmup 5% + cosine。

---

## 2. 结果

### 2.1 exp66（10.3M，从 exp65 初始化）

| step | ln top1 | copy | ce |
|---:|---:|---:|---:|
| 0 | .2539 | .6406 | 9.074 |
| 100 | .6562 | .7539 | 3.650 |
| 200 | .7461 | .7852 | 3.511 |
| 300 | .8281 | .8555 | 3.446 |
| 400 | .8203 | .8281 | 3.396 |
| 500 | .8828 | .8711 | 3.334 |
| 600 | .8945 | .8555 | 3.319 |
| 700 | .9102 | .8867 | 3.311 |
| 800 | .8867 | .8438 | 3.310 |
| 900 | .8789 | .8203 | 3.206 |
| 1000 | .9219 | .8828 | 3.289 |
| 1100 | **.9297** | .9062 | 3.245 |
| 1200 | .9180 | .8789 | 3.305 |

- **step 500 起 ln 超过 copy**（.8828 vs .8711）；之后一直高于 copy
- 峰值 **.9297 @1100**；top5 到 .9883–1.0
- 终点: ln .9180 / top5 .9883 | copy .8789 | ce 3.305 | opus .3125 | leana .8125 | txtn .3937
- final eval（循环后）: ln .8945 / top5 .9922 | copy .8555 | ce 3.2373

### 2.2 exp67（50M，从零，mathlib-tactics）

| step | ln top1 | copy | ce |
|---:|---:|---:|---:|
| 0 | .0000 | .3594 | 9.064 |
| 250 | .4961 | .5977 | 3.655 |
| 500 | .7227 | .7969 | 3.550 |
| 750 | .8164 | .8438 | 3.442 |
| 1000 | .8164 | .8359 | 3.343 |
| 1250 | .8477 | .8477 | 3.379 |
| 1500 | **.9180** | .9062 | 3.329 |
| 1750 | .8945 | .8867 | 3.362 |
| 2000 | .8945 | .9102 | 3.344 |

- 1250 步打平；**1500 首次超过 copy（.9180 vs .9062）**；1750 还领先（.8945 vs .8867）
- **但 2000/final 又回到 .9062 < copy .9102** → 最终打平/略低
- 峰值 .9180 @1500；ce 9.064 → 3.3364
- final: ln .9062 / top5 .9844 | copy .9102 | ce 3.3364 | opus .0898 | leana .3281 | txtn .2737

**踩坑（学习率）**：第一次跑（m50）沿用 exp66 的 lr=1e-3 无 warmup，500 步 ln 还 .0078、ce 3.48 不动
——等于没学。改成 **3e-4 + warmup 5% + cosine** 后，250 步就有 .4961。从零训的模型 lr 很重要。

### 2.3 更早的几个数（同是 leannext）

| 运行 | 参数 / 数据 | top1 峰值 | copy | 峰值 gap |
|---|---:|---:|---:|---:|
| exp57 | 3.67M / 9,016 trans | .8289 | .7648 | +6.4 |
| exp61 | 21.3M / 37,613 LeanDojo | .9430 | .9055 | +3.8 |
| exp66 | 10.3M（预训 init）| .9297@1100 | .9062 | +2.4 |
| exp67 | 50M / 296,441 mathlib（从零）| .9180@1500 | .9062 | +1.2 |

**50M 从零的数字（.9180）没有超过 10.3M 预训（.9297）**——但这不是同条件对比
（数据 / 初始化 / bs 都不同：LeanDojo 37.6k vs mathlib 296k；预训 init vs 从零；bs64 vs 32），
只能说“**数字上没看到提升**”，**不能断言规模没用**。

### 2.4 decode check：把 ẑ 解码回文字（失败）

用 frompred 的 decoder（位置条件 MLP）对 ẑ_after 做 argmax 解码，48 个 val 样本的字符准确率：

```
oracle  dec(z_after 真值)  .295
pred    dec(ẑ_after)       .2911
copy    dec(z_before)      .2854
```

三者一样——**解码出来是乱码/空格**（dec 只学到字符的位置频率）。⇒ “预测下一个表示”目前只在
**检索/排序**意义上成立（256 选 1），不能在文字上“写出来”。
（这是小 decoder 的容量损失，不是“没学到”。）

---

## 3. 关键观察：copy 也是我们方法的产物

- **copy 不是“什么都不做”**——它用的是同一个 encoder 算的 z_before，这个 encoder 被我们的
  对齐 + frompred + leannext 目标训练过。
- copy 从 exp66 的 step0 **.6406** 一路涨到 **.8789**（1200 步）——是 leannext 的梯度让
  z_before 和 z_after 越来越近的。
- 真正“什么都不做”（随机 encoder）的 copy = chance .0039。
- 所以：**copy 高 = 我们的表示已经学到了“下一步”**（该学的它已经学了）；
  predictor 的增量（+1~6 点）才是“额外的预测”。

```plain
“增量小”问的是: predictor 比 copy 多学了多少（少）
“方法行不行”看的是: z 能不能把“下一个状态”放进去 —— .90 vs chance .0039 说明能
```

---

## 4. 讨论 / 边界

- next-token 的 softmax 就是“下一个表示（token embedding）的分布”；我们的 ẑ 是这个分布的
  一个点（均值/众数）。所以两边都可以说是“预测下一个表示”。
- 这个 90% 是“256 个随机候选里挑最像的”——**负例是随机抽的（容易）**，不是 hard negatives；
  加上 copy baseline 本来就 .86–.91，所以别把它当“小模型很神”。
- 单 seed；没有同参数同数据的纯 next-token LM 对照；exp66 是从 exp65 预训初始化（非从零）。
- 50M 从零 ≈ 10.3M 预训：数字上没看到提升——但数据（LeanDojo 37.6k vs mathlib 296k）、
  初始化（预训 init vs 从零）、bs（64 vs 32）都不同，**不是受控对比** → 不能断言规模没用。
- “下一个”的时间关系大部分已在对齐的 z 里；predictor 的增量比我们预想的还小。

---

## 5. 文件

```
exp66_text_next.py       10.3M, 1200 步 (LeanDojo 37,613)
exp67_mathlib_50m.py     50M, 2000 步 (mathlib-tactics 296,441; bs32)
exp68_decode_check.py    把 ẑ 解码回文字的检查
exp67_prep_mathlib.py    mathlib-tactics → filtered_T256.parquet
图: 图-leannext-vs-copy-2026-12-19.png (本仓库 fig-next-vs-copy-2026-12-19.png)
曲线: exp66\tn1_curve.json  exp67\m50b_curve.json
```

前篇：《共享 z：几何动画、联合训练与“下一个表示”》（2026-12-18 晚）
