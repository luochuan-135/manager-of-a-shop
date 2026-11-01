# C Holdout40 一次性验收协议（C4）

- 协议写入时间：**2026-10-28（运行前）**
- 阶段：C4（C 阶段唯一一次 holdout 验收）
- 性质：**只读验收**。运行前冻结；运行后只允许写报告与哈希，不得修改任何代码 / prompt / config / 数据集 / split。
- 本轮不进入 D，不运行 B5 holdout（B5 holdout 已消耗）。

## 1. 冻结输入与哈希（运行前校验）

| 对象 | 路径 | sha256 | 备注 |
| --- | --- | --- | --- |
| C 数据集 | `eval/dataset/nl2sql_C_120.jsonl` | `8e01f35079203d53b6d2c7d33c953b6c628d4e7f4f571350307d32ccdcc177b8` | 120 题 |
| C 划分 | `eval/split_C_dev80_holdout40.json` | `3f788649b4036b335feaee45f0661e1b81d87b07391c671f47821ec99ff32883` | dev80 + holdout40 |
| C 版本锁 | `eval/C_VERSION_LOCK.json` | `2df76afd5425033d50417460cf30db10120081112800208d93032bdd8cad133d` | version=`C3`，stage=`C`，`c_holdout_run=false` |
| 冻结 prompt | `prompts/generate_sql.prompt` | `56f4c198fcc93a43092e2a881ed2a3494e6e332c8c2cc1a17273c059fcf8062a` | C3.2 规则 11 |
| 冻结配置 | `conf/app_config.yaml` | `49e186d9f817a01eac830addbb91b605943e84dfdd5acc6525eb88d12677ee7b` | 与 B5 版本锁一致 |

**准入规则**：上述哈希任一与记录不一致 → 立即停止，不运行。

## 2. C holdout40 题号清单（40 题）

```
C002 C004 C005 C006 C010 C011 C012 C013 C014 C016
C020 C023 C024 C027 C028 C029 C030 C032 C033 C035
C040 C041 C043 C044 C045 C047 C048 C050 C051 C052
C055 C056 C059 C060 C061 C064 C065 C067 C069 C070
```

题型/行为构成（来自 split 文件）：case_type = vague 10 / ambiguous_column 10 / no_value 10 / multi_turn 10（standard 0）；expected_behavior = answer 10 / clarify 9 / default 5 / correct_column 6 / no_data 10；多轮 Turn1 期望 clarify 2 / answer 8。

## 3. 运行命令（唯一一次）

```powershell
$env:PYTHONIOENCODING='utf-8'; $env:PYTHONPATH=(Get-Location).Path
.venv\Scripts\python.exe eval\run_eval_C.py --split C_holdout40 --allow-holdout --rounds 1 --tag c4_holdout
```

**执行口径说明（运行前已确认）**：`eval/run_eval_C.py` 的 CLI 实际不接受 `--rounds`（`--help` 已核验），runner 本身固定单轮（`meta.rounds=1`、`--timeout` 默认 180s、`--limit/--ids` 不使用）。因此实际命令为去掉不受支持 `--rounds 1` 的等价形式，其余参数与上式一致，**不添加任何其它覆盖**：

```powershell
$env:PYTHONIOENCODING='utf-8'; $env:PYTHONPATH=(Get-Location).Path
.venv\Scripts\python.exe eval\run_eval_C.py --split C_holdout40 --allow-holdout --tag c4_holdout
```

- 输出：`eval/reports/c4_holdout_<timestamp>.json` 与同名 `.md`
- 只跑一次；若基础设施错误导致进程崩溃（非模型结果），记录后停止并询问用户，**不自行重跑**。

## 4. 预期（以 C dev80 c3_final2 为参照）

| 指标 | C dev80 c3_final2 |
| --- | --- |
| 严格 EA | 0.9524（60/63） |
| 语义 EA | 0.9524 |
| date_format | 0 |
| 行为符合率 | 0.7500（answer 58/58、clarify 0/10、default 0/3、correct_column 2/2、no_data 0/7） |
| 多轮 Turn1 / Final / 全轮 | 0.5 / 1.0 / 0.5 |
| P@k / Context Precision | 0.8611 / 0.8611 |
| Schema Token | 457.5 |
| Token/query | 1261.8 |
| LLM calls | 1.14 |
| P99 | 4996.1 ms |

行为层预期：**clarify 与 no_data 仍为 0**（B5/C 冻结版无澄清器、无 no-data 文本通道）；default 可能仍不按 default 口径。

**参考门槛（仅验收参考，不作调参依据）**：严格 EA ≥ 0.85 且无执行错误（predicted_exec_error / graph_error 为 0）。

## 5. 单题权重

- holdout40 共 40 题：单题权重 **2.5pp**（1/40）。
- holdout 内 sorting 5 题：单题权重约 **20.0pp**；结论必须结合题数与题型证据，不可只看 EA 百分比。

## 6. 一次性声明

1. 本协议**写于 C holdout 运行之前**，运行后不得修改本协议内容。
2. **C holdout40 只运行一次**（`c_holdout_runs_total=1`）；运行后不再运行第二次，也不以任何形式（`--ids`/`--limit`/`all`）复用其结果做调参。
3. **结果不得用于回改** prompt / 阈值 / 召回策略 / 清理项 / 代码；若发现缺陷只做只读归因，留待 D 阶段或另行立项。
4. 失败只读归因，不回改。
5. 本阶段输出三选一结论：**进入 D / 回退 C 某项 / 暂停**。
