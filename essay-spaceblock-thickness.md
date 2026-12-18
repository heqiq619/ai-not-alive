# 时空块、切法与厚度
## 多视角 JEPA 的一条路线

2026-12-18

> 何淇 · 与 DeepSeek（AI）协作
> 数字生命系列 · 实验记录
>
> DOI: [10.5281/zenodo.25387134](https://doi.org/10.5281/zenodo.25387134)
>
> 续篇（2026-12-18 晚）：[《共享 z：几何动画、联合训练与“下一个表示”》](essay-shared-z.md)

---

## 0. 一句话

把数据看成**时空块**：视角是它的**切法**，上下文窗口是它的**厚度**。
切片厚了、条件熵小了，预测没有信息可拿 → 让模型去**找关系**（多视角对齐），
而不是去预测下一帧；防塌靠的是**「从预测的 ẑ 能还原数据」**。
小规模、跨模态（CIFAR-10、MetaWorld 双相机、中英、Lean）的实验有一批。

---

## 1. 图景：时空块、切法、厚度

- **数据 = 时空块**。一张照片是它的一个薄切片（厚度 = 1 帧）；一段视频是厚一点的块。
- **视角 = 切法**：
  · 沿空间切 → 同一时刻的两个相机 / 两个 crop；
  · 沿时间切 → 相邻两帧 / 一个过程的两端。
- **厚度 = 上下文**（我们的 T / clip 窗口）。
- **条件熵**：切片越厚，`H(下一帧 | 切片)` 越小。
  切得薄 → 下一帧模糊 → 预测有东西可学；切得厚 → 信息已在块里 → 预测没有余地。
- ⇒ 与其“预测”，不如“**找关系**”：把同一块的不同切法对齐起来。
  **多视角对齐** 是主信号；**预测**只在薄处（短 context / 跳步）才有信息。

两个后果（在这一天的实验里都能看到）：

1. **数据多 / 厚 → “预测”的增量小**（copy 基线抬高，gap 收窄）；
2. **图/视频容易塌，文字不容易**：文字离散 + 负对够用；图/视频需要「能还原」当锚。

---

## 2. 方法

```
双视角:
  view1, view2  = 同一个东西的两种切法（crop/flip、两个相机、中英翻译对、NL↔Lean）
  z1 = enc(view1), z2 = enc(view2)

  InfoNCE : 正对 = 同一内容的两次观察；负对 = batch 里其他样本      （关系）
  frompred: pred(z1) → ẑ2 ;  dec(ẑ2) → view2 的数据（像素 / 字符）  （防塌锚）
  过程   : z(state_before)+z(tactic) → ẑ_after   ~  z_after       （下一步）
```

- **无词表**：主目标是 **表示对表示**（z 对 z），不是词表上的 softmax。
  decoder 的字符 CE（frompred）是带梯度的**辅助目标**（restoration anchor），不是 next-token 预测。
- **目标一直在变**：目标就是模型自己的另一个表示（z2、z_after），随训练动。
- **frompred** = 从预测出的 ẑ 还原数据：塌了就画不出/写不出 → 被 MSE/CE 罚。

---

## 3. 实验

### 3.1 CIFAR-10：frompred + InfoNCE（10 epoch）

- 小 CNN encoder 1,196,544 参数（conv64→128→256，AdaPool → Linear 192）
- predictor 192-MLP；decoder 192→512→512→3072（3×32×32 像素）
- 增强：pad4 reflect → 随机 crop 32 → 水平翻转 → 归一化
- 评估：冻结 encoder 的线性 probe（只用评估）；50k train / 10k test

| 变体（10 epoch，同 encoder） | probe |
|---|---:|
| SIGReg-lite 单独 | 24.8% |
| 从自己的 z 还原（autoencoder） | 44.8% |
| 只重建不预测（lampred=0） | 44.84% |
| **frompred（从预测的 ẑ 还原）** | **49.44%** |
| feature 还原（encoder penultimate，detach） | 23.5%（塌） |
| **frompred + InfoNCE** | **57.17%** |
| 对照：去掉 frompred 的 rc（pred-MSE + InfoNCE） | 50.98% |

- frompred + InfoNCE 1 epoch 就到 48.0%（frompred 基线 39.87%）。
- 10-epoch 曲线：48.0 → 51.65 → 53.74 → 55.05 → 54.57 → 56.11 → 56.40 → 57.68 → 56.00 → 57.17。
- 去掉 frompred 后 zstd .034（扁平）→ 续到 20 epoch 也只有 50.22%（回不来）。
- 教学版 I-JEPA（100 epoch, ViT）52.7%：encoder 1,196,160 参数 vs 我们 1,196,544（差不多大）。**不同 setup，不作严格比较。**

**1-epoch 消融（基线 frompred 39.87%）**：lrsched 40.87 · wd .05 39.93 ·
RandomResizedCrop 39.34 · smooth-L1+LN 38.99 · 去掉 pred-MSE 36.91 · EMA 37.06 ·
masking 34.84 · 多尺度（像素）39.62 · delta 37.70 · delta+多尺度 39.27 · 在线聚类 40.09
（只有 InfoNCE 48.0 是大涨；其余噪声/负。）

### 3.2 MetaWorld：3D 虚拟机器人，双相机（0.74M CNN）

- MetaWorld MT10，10 个任务，scripted policy；10×30 episodes = 300；21,326 帧 64×64。
- 双相机 = corner(1) / corner2(2)（同一帧的两个视角）。
- episode-level split：train 17,079 / val 4,247 帧。
- 小 CNN 740,448 参数，d=192，InfoNCE τ=.1，bs 256，4000 步。

| 组（4000 步） | 配置 | val256 top1 | full-val (4247) |
|---|---:|---:|---:|
| 基线 | 纯 InfoNCE，lr 1e-3 常数 | 2300 步**塌**（塌前 82.2%）| — |
| **A** | **+frompred**，lr 1e-3 常数 | **87.73%**（top5 98.52%）| **.485 / .8667** |
| B | lr 日程 3e-4 + clip，无 frompred | step 400 塌 | .0005/.0021 |
| C | frompred + lr 日程 + clip | step 2100 **NaN** | 塌 |
| D | frompred + lr 日程，无 clip | 峰值 56.6% → 47.2% | .1100/.3167 |
| E | frompred + clip 1.0，lr1e-3 | 1800 84.9% → 1900 NaN | 塌 |

- **frompred 是防塌的锚**（无它 → 塌）；**clip 在 DirectML 上疑似 NaN 元凶**（D 无 clip 全程无 NaN）。
- 动作标签没有存 → 从 obs 用 scripted policy 重算，补成 `act`（21,326×4）。

### 3.3 中英文本（OPUS-100，20M）

- OPUS-100 en-zh：1,000,000 句对 → 长度 T=64 过滤 → 532,948；val 734 / test 726。
- 字符级词表 6,000（+pad+unk，覆盖 99.98%）。
- d=512，L=6，T=64 → **22,020,096 参数**；bs 256，InfoNCE τ=.1。
- lr 3e-4，warmup+cosine；**停在 step 12000 / 30000**（曲线变平台）。

| | top1 | top5 |
|---|---:|---:|
| val (734) | 64.99% | 79.02% |
| test (726) | 68.73% | 81.96% |

- 诊断：zstd .964，有效秩 53/512；不是长度捷径（length-only 配对 .03%）。
- 缩放（Tatoeba 小数据）：d64 19.5% → d128 32.6% → d256 38.3% →（OPUS 20M）68.7%（test）。
- next-char 线性 probe（冻结的 d256 模型）：25.6% / CE 4.14（多数类 13.2%）→ 时间信息隐含在“比较”里。
- 加 next-char 的辅助项没更好：纯 InfoNCE 39.3% vs +embedding 37.1% vs +CE 36.9%（1000 步）。
- **文字没塌**（不需要 frompred）。

### 3.4 Lean：自然语言 ↔ 形式化（math1，3.2M）

- Lean Workbook：25,214 条 NL↔Lean → T=256 过滤 → 22,801 对；字符级词表 317。
- d=256，L=4，T=256 → 约 3.2M；bs 64，InfoNCE，lr 1e-3，3000 步。
- **final val top1 92.66% / top5 98.52%**（256 选 1）。
- 曲线：250 .4422 → 500 .6430 → 750 .7859 → 1000 .8422 → 1750 .8867 → 2250 .9156 → 3000 .9016。

### 3.5 Lean 过程预测：state_before + tactic → state_after 的表示

```
输入: state_before 的文字 (+ tactic) → encoder → z
预测: predictor([z_before ; z_tactic]) → ẑ_after
目标: InfoNCE(ẑ_after, z_after)   （256选1；“下一步的表示”）
对照: copy-zb baseline = 拿 z_before 直接当 ẑ_after（什么也不做）
```

| 数据集 / 模型 | 步数 | pred top1 | copy baseline | final val |
|---|---:|---:|---:|---:|
| Lean Workbook 9,016 trans.，3.67M | 3000 | .8258 (peak) | .7648 | top1 .8289 / top5 .9875 |
| 同上 + frompred，20M (exp58) | 2000 | .8250 | .7500 | 停 |
| **LeanDojo 37,613 trans.，21.3M (exp61, +frompred)** | **1250** | **.9430** | **.9055** | top5 .9953 |

- exp57 curve（3.67M）：250 .6930 → 500 .7836 → 1000 .7984 → 1500 .8141 → 2000 .8258 → 3000 .8016。
- exp61：数据 ×4.2 → top1 .829 → .943（**+11 点**）。
- **但 gap 随数据变小**：9,016 数据 step250 gap +6.3 点 → 37,613 数据 step250 gap +0.5；到 1000 步 gap +2.2。
  —— 数据多了，encoder 自己就学好了（copy baseline .63→.92），"预测"的增量被稀释。

### 3.6 零样本 LLM 当 encoder（Qwen2.5-0.5B，对抗性对照）

- 同一 256 对 Lean NL↔formal 检索：last-token 0.39% / mean-pool 2.34%（chance 0.39%）。
- 我们的 3.2M math1：92.66%。
- ⇒ 现成 LLM 的 hidden 不是“对齐 encoder”；要再用（投影/LoRA/训练）。

### 3.7 “厚度 / 数据 → gap” 的小结

- 数据 9,016 → 37,613：pred .829 → .943，copy baseline .765 → .906。
- gap（pred − copy）:+6.3（9k, step250）→ +0.5（37.6k, step250）→ +2.2（37.6k, step1000）。
- 和“**切片越厚 → 条件熵越小 → 预测越没信息**”的图景一致。

---

## 4. 讨论

### 4.1 语言 = “关系”自己的轨迹（LLM 在做什么）

- 语言描述的**不只是“块”**：它还描述块里的**物体/关系**，以及这些关系**在时间上的变化**。
- 简单说：**语言 = 切片里的“关系”在时间上留下的轨迹**（关系自己的轨迹）。
  - 例：“一朵花” = 切片里的一个物体（一个关系）；
    “一朵花正在绽放” = 它的轨迹（带着动作 = 一种关系）。
  - 语言可以描述：① 切片本身（静态的关系）② 它的轨迹（时间上的变化）。
- **LLM 的 next-token = 沿这条“关系的轨迹”往下预测**。
  - 文字的下一个词**始终不确定（高熵）** → 预测在文字里一直有信息；
    这跟“厚视频切片 → 下一帧几乎定死”正好相反。
  - 文字还能“回头”：前后文可以互相对上，不只有单向的下一帧。
- **我们的 JEPA = 在表示空间里找“同一块的不同切法”的关系**；
  文字也是切法的一种（同一内容的另一种说法：中英、NL↔Lean）。
- 合起来：**LLM 学“关系的轨迹”上的时间关系，JEPA 找块里的（空间/多视角）关系** —— 互补。
- 他们的说法：next-token 是 bad-view JEPA（同一个文档的 prefix↔continuation）——同义。

- **“找关系” vs “预测”**：多视角对齐是主信号；预测只在薄切片有信息。
  数据一大，copy baseline 抬高，预测的增量被稀释（图景的预言）。
- **多视角对齐数据**是瓶颈：中英平行语料、NL↔Lean、state→下一步、双相机……
  干净的对齐数据少；弱视角（caption 不全）会限表示。
- **文字 vs 视频**：文字是“时空块的一条轨迹”（还能回头），next-token 在文字里始终有信息（高熵）；
  视频厚切后下一帧几乎定死 → 预测没信息，适合“找关系”。
- **文字要“从细到粗”**：像素→patch→部件→物体→关系→场景；每一层对应粒度的文字。
  静态（单帧）dense 标注并不贵（Visual Genome 10.8 万图 / 380 万 region 描述）。
- 相关工作：LeCun & Balestriero, *Proving and Improving the Platonic Representation Hypothesis with JEPAs*
  (arXiv:2610.39302) —— “good views = 同一个 scene 的两次观察”；
  LLM-JEPA (arXiv:2509.14252)；leJEPA 的 SIGReg；DINO-WM、V-JEPA 2-AC。
- 语言模型 ↔ 我们的 z：可做 projector + soft token（z→LLM 的 hidden size）、
  或把我们的损失加进 LLM 的训练；零样本 hidden 不行（3.6）。

## 5. 边界

- 单 seed、小规模（0.74M–22M 参数）；很多设置不同，不能直接互比。
- 没有与 SimCLR / MAE / DINO 等标准方法的同台对照。
- “时空块/厚度”是**定性的图景**，只有 gap 变小的观察，未成定量定律。
- frompred 的字符 CE 是“辅助目标”（带梯度），不是“检验”。
- “无词表”=目标不是词表分类；输入仍用字符级 tokenizer。

## 6. 数据来源与复现

数据都是公开的：

- CIFAR-10 — https://www.cs.toronto.edu/~kriz/cifar.html
- MetaWorld（MT10）— https://github.com/Farama-Foundation/Metaworld
- OPUS-100（en–zh）— https://huggingface.co/datasets/Helsinki-NLP/opus-100
- Lean Workbook — https://huggingface.co/datasets/InternLM/Lean-Workbook
- LeanDojo-filtered — https://huggingface.co/datasets/LLParallax/LeanDojo-filtered
- Qwen2.5-0.5B（零样本对照）— https://huggingface.co/Qwen/Qwen2.5-0.5B

本系列的记录与代码（本仓库）：

- 夜间的后续实验脚本：`code/jepa-2026-12/`（exp62–65：几何动画 → 文字↔视频 → 共享 z → 下一个表示）
- 本文的后续篇：[《共享 z：几何动画、联合训练与“下一个表示”》](essay-shared-z.md)
- 本文对应的实验（exp31–61）的脚本与曲线在作者本地的实验目录，未随本文上传；本文给出了数字与曲线节点。

本文用到的实验编号：

```
CIFAR-10:  exp31..exp42 (frompred / InfoNCE)
MetaWorld: exp53 (collect) / exp54..55 (双相机 InfoNCE + frompred)
文本:      exp45..51 (Tatoeba -> OPUS-100 20M), exp52 (next-char probe)
Lean:      exp56 (NL↔formal), exp57/58/61 (过程预测), exp60 (Qwen 零样本)
```
