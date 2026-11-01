# B5 · holdout20 唯一一次验收协议

- 撰写时间（运行前）：2026-10-28 20:51:55
- 撰写位置：`eval/HOLDOUT_PROTOCOL.md`
- 状态：**本文件在 holdout 运行之前写入**，运行后仅追加结果引用，不修改本协议的准入条件与判定口径。

---

## 1. 冻结资产

| 资产 | 路径 | sha256 |
| --- | --- | --- |
| 划分文件 | `eval/split_dev30_holdout20.json` | `c04d47f4e06a594c614a30fc590a03724e78cd395048eadb71fbc50f2763f3d6` |
| 评测集 | `eval/dataset/nl2sql_dev_50.jsonl` | `6118835cefe4b962ffc70e47cd1af6a6fe209de2b52172bcdfb06ed38724e871` |

### holdout20 题号（20 题，顺序取自数据集原始顺序）

```
Q001 Q005 Q009 Q010 Q013 Q014 Q019 Q022 Q026 Q028 Q029 Q034 Q035 Q036 Q039 Q040 Q043 Q045 Q047 Q050
```

分布（来自划分文件 `counts.holdout`）：single_table 3 / multi_join 3 / aggregation 3 / sorting 4 / time_filter 4 / nested_subquery 3。

dev30 = 其余 30 题（Q002…Q049 中扣除上述 20 题），holdout 与 dev 无交集、并集为全集 50 题。

---

## 2. 运行命令（唯一一次）

```powershell
$env:PYTHONIOENCODING='utf-8'
$env:PYTHONPATH=(Get-Location).Path
.venv\Scripts\python.exe eval\run_eval.py --split holdout20 --allow-holdout --rounds 1 --tag b5_holdout
```

约束：

- 不加 `--ablate`、不加任何 CLI 覆盖参数；使用 `conf/app_config.yaml` 的 **B4 final 默认配置**。
- 默认配置快照：`schema_render_mode=compact`、`max_examples=3`、`column_score_threshold=0.7`、`column_limit=5`、`metric_score_threshold=0.6`、`metric_limit=5`；`skip_metric_recall/skip_filter_metric/skip_keyword_extend/skip_filter_table=true`，`skip_value_recall=false`。
- 只跑 `--rounds 1`，**不重复启动第二次**。若 Shell 超时转后台，等待其自然结束。
- 仅当进程因**基础设施故障**（DB / Qdrant / ES / embedding / LLM 网关不可用）崩溃而非模型产出结果时：记录原始错误 → 停止 → 询问用户是否允许修复基础设施后重跑；不得自行重跑。

---

## 3. 预期指标（来自 dev30 B4 final，仅作对照锚点）

| 指标 | dev30 B4 final |
| --- | --- |
| EA | 1.0000（30/30） |
| Token / query | 1063.7 |
| generate_sql input | 1020.8 |
| Schema Token（cl100k_base 代理） | 483.5 |
| Precision@k | 0.9000 |
| Context Table Precision | 0.8833 |
| P99 延迟 | 2068.7 ms |
| LLM 调用均值 | 1.00 |

### 验收参考门槛（仅作验收参考，**不作调参依据**）

- EA ≥ 0.90（即 20 题中 ≥ 18 题正确）
- 预测执行错误数 = 0（failure_type 中无 `exec_error` / 执行异常类）

说明：holdout 与 dev30 为不同题目，指标差值是**泛化波动**的度量，不得解释为“优化收益”，也不得据此回改任何 prompt / 阈值 / 召回 / 代码。

---

## 4. 一次性声明

1. 本协议文件写于 holdout 运行**之前**。
2. holdout20 在 B 阶段**只运行一次**（A2 / B1 / B2 / B3 / B4 期间 holdout 运行次数为 0）。
3. 本次 holdout 结果**不得用于回改** prompt、阈值（column/metric）、召回开关（ablation）、schema 渲染配置或任何代码。
4. 若结果低于门槛：只做**只读归因**（基于报告内已有字段：failure_type、predicted_sql、error、gold_tables、context_tables），并输出三选一建议 —— **进入 C / 回退 B / 暂停**。
5. 三选一建议由用户决策；本协议不授权自动进入 C / D，也不授权二次 holdout。
6. 运行前后不得修改：prompt 文件、`conf/app_config.yaml`、`eval/run_eval.py`、评测集与划分文件。

---

## 5. 单题权重（结论解读口径）

| 口径 | 单题权重 | 说明 |
| --- | --- | --- |
| holdout20 整体 | **5 pp / 题** | 1/20 = 5% |
| holdout20 中 sorting 子集 | **25 pp / 题** | sorting 仅 4 题，1/4 = 25% |
| holdout20 中 time_filter 子集 | 25 pp / 题 | time_filter 仅 4 题 |
| dev30 整体 | 3.33 pp / 题 | 1/30 ≈ 3.33% |
| dev30 中 sorting 子集 | 25 pp / 题 | sorting 4 题 |

解读规则：**先看错题数与题型分布，再看 EA 百分比**。sorting / time_filter 子集各仅 4 题，任何 1 题翻转都会带来 25pp 的子集波动，不足以单独支撑“能力退化”结论。

---

## 6. 哈希校验命令

```powershell
# 运行前（必须全部一致，不一致立即停止，不运行 holdout）
(Get-FileHash eval\split_dev30_holdout20.json -Algorithm SHA256).Hash.ToLower()
# 期望 c04d47f4e06a594c614a30fc590a03724e78cd395048eadb71fbc50f2763f3d6

(Get-FileHash eval\dataset\nl2sql_dev_50.jsonl -Algorithm SHA256).Hash.ToLower()
# 期望 6118835cefe4b962ffc70e47cd1af6a6fe209de2b52172bcdfb06ed38724e871
```

报告落盘后，还需核对报告 `meta` 内嵌的 `split_sha256` / `dataset_sha256` 与上述一致（防止运行期资产被替换）。

---

## 7. 运行前校验记录（本协议写入时）

| 校验项 | 实测 | 期望 | 结果 |
| --- | --- | --- | --- |
| split sha256 | `c04d47f4e06a594c614a30fc590a03724e78cd395048eadb71fbc50f2763f3d6` | 同左 | ✅ 一致 |
| dataset sha256 | `6118835cefe4b962ffc70e47cd1af6a6fe209de2b52172bcdfb06ed38724e871` | 同左 | ✅ 一致 |
| split 文件自校验行 | `split_dev30_holdout20.sha256` 内容与实测一致 | — | ✅ |
| holdout 题号数量 | 20 | 20 | ✅ |

结论：资产已冻结，允许执行唯一一次 holdout20 验收。

---

## 8. 运行后（结果引用，不修改上方条款）

- 报告：`eval/reports/b5_holdout_<timestamp>.json` / `.md`
- 验收结论：见 `4_eval/B5_Holdout验收报告.md`
- 版本冻结：见 `eval/B_VERSION_LOCK.json`
