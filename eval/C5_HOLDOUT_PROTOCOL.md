# C5 · holdout30 一次性验收协议（C5-3）

- 协议写入时间：**2026-10-29（运行前）**
- 阶段：C5-3（C5 行为层唯一一次 holdout 验收）
- 性质：**只读验收**。本协议在运行前冻结；运行后只允许写报告与哈希，不得修改代码 / prompt / config / 数据集 / split。
- 本轮不进入 D 部署，不复用 C4 holdout40，也不复用 B5 holdout20。

## 1. 冻结输入与哈希（运行前校验）

| 对象 | 路径 | sha256 | 备注 |
| --- | --- | --- | --- |
| C5 数据集 | `eval/dataset/nl2sql_C5.jsonl` | `80f937d7c136fb6a2a9bfedb3749a595b7d27bcfe8ce45d43460dcb61432b30c` | 90 题：Q 回归 30 + C5B 60 |
| C5 划分 | `eval/split_C5_dev_holdout.json` | `075573fd0c7b3b7e5523b308a0052c7d9e96f3ec59285be030085a3da9f30514` | dev60 + holdout30 |
| C5 划分哈希记录 | `eval/split_C5_dev_holdout.sha256` | 与上行一致 | 运行前复核 |
| C5 版本锁 | `eval/C5_VERSION_LOCK.json` | 见版本锁文件 | `c5_holdout_run=false` |

**准入规则**：上述数据集/划分哈希任一与记录不一致 → 立即停止，不运行。

## 2. C5 holdout30 题号清单（30 题，全部为 C5B 新题）

```
C5B002 C5B005 C5B006 C5B007 C5B008 C5B010 C5B013 C5B017 C5B020 C5B021
C5B024 C5B026 C5B028 C5B030 C5B032 C5B034 C5B036 C5B037 C5B039 C5B040
C5B043 C5B045 C5B047 C5B048 C5B049 C5B050 C5B052 C5B053 C5B056 C5B060
```

构成（来自 split 文件 `counts.holdout`）：

- 行为类：default 7 / clarify 7 / no_data 8 / non_sql 8。
- 多轮 3 题：C5B002（default→answer）、C5B017（clarify→answer）、C5B032（no_data→answer）。
- 不含任何 Q 回归题号；不含 C4 holdout40 / B5 holdout20 题号。

## 3. 运行命令（唯一一次）

```powershell
$env:PYTHONIOENCODING='utf-8'; $env:PYTHONPATH=(Get-Location).Path
.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_holdout30 --allow-holdout
```

- `run_eval_C5.py` 由 C5-1 交付；本协议先于运行冻结命令形态，不添加任何其它覆盖参数。
- 输出：`eval/reports/c5_holdout_<timestamp>.json` 与同名 `.md`。
- 只跑一次；若因基础设施故障（DB / ES / Qdrant / embedding / LLM 网关不可用）导致进程崩溃，记录原始错误后停止并询问用户，**不自行重跑**。
- 不运行 C5 dev 作为“预跑”；dev60 只在 C5-2 用于调参与回归。

## 4. 预期

C5 不设独立通过门槛，按行为分项与执行错误使用 D 决策矩阵。运行前需回填 C5 dev60（C5-2）的实测锚点：

| 指标 | C5 dev60（C5-2 回填） |
| --- | --- |
| 严格 EA / 语义 EA | 0.9500（38/40） / 0.9500（38/40）；date_format 0 |
| answer / regression 回归 | answer 33/33 = 1.0000；regression 30/30 = 1.0000（严格/语义 EA 均 1.0000） |
| default 分项 | 6/8 = 0.7500（行为 8/8、假设非空 8/8；失败 C5B004、C5B014） |
| clarify 分项 | 8/8 = 1.0000；over-clarification 0/41 |
| no_data 分项 | 7/7 = 1.0000（precision 1.0000，误报 0） |
| non_sql 拦截 precision / recall / 误拦截 | P 1.0000 / R 1.0000 / false intercept 0/41 = 0.0000 |
| 多轮 Turn1 / Final | 3/3 = 1.0000 / 3/3 = 1.0000（全轮 3/3） |
| 执行错误数 | 1（C5B004 `Unknown column 'order_amount'`）；违规执行 0 |
| Token/查询、P95/P99 | 807.55；P95 2183.7ms / P99 3573.2ms（P@k 0.8375、Schema Token 327.4、LLM 0.7167/题） |

定性预期（基于 C4 缺口）：C5 已实现 behavior_router / no_data_check / sql_output_guard，holdout 的 clarify、no_data、default、non_sql 分项应显著高于 C4（C4 分别为 0/10、0/7、0/5，且无 non_sql 拦截指标）。具体数值以报告为准，不预设“必须达到”阈值。

## 5. 单题权重

- holdout30 整体：**3.3pp/题**（1/30）。
- default 7 题：**14.3pp/题**；clarify 7 题：**14.3pp/题**。
- no_data 8 题：**12.5pp/题**；non_sql 8 题：**12.5pp/题**。
- 多轮 3 题：Turn1 / Final 需单列，不得只报 Final。

结论必须先看题数与分项，再看百分比；单题翻转在行为类子集上影响很大。

## 6. 一次性声明

1. 本协议**写于 C5 holdout 运行之前**，运行后不得修改本协议内容。
2. **C5 holdout30 只运行一次**；运行后不再运行第二次，也不以 `--ids` / `--limit` / `all` 等方式复用其结果做调参。
3. **结果不得用于回改** prompt / 阈值 / 召回 / 路由策略 / 守卫逻辑 / 代码；若发现缺陷只做只读归因，留待 D 或另行立项。
4. C5 dev60 是唯一调参依据；C5 holdout 只验收。
5. 运行前后不得修改：`app/`、`prompts/`、`conf/`、C5 数据集、C5 split、C4/B5 冻结文件。
6. 多轮仍为历史注入，不是 session/checkpointer；报告不得声称已实现真实会话状态。

## 7. 运行前哈希校验命令

```powershell
(Get-FileHash eval\dataset\nl2sql_C5.jsonl -Algorithm SHA256).Hash.ToLower()
# 期望 80f937d7c136fb6a2a9bfedb3749a595b7d27bcfe8ce45d43460dcb61432b30c

(Get-FileHash eval\split_C5_dev_holdout.json -Algorithm SHA256).Hash.ToLower()
# 期望 075573fd0c7b3b7e5523b308a0052c7d9e96f3ec59285be030085a3da9f30514
```

报告落盘后，还需核对报告 `meta` 内嵌的 `split_sha256` / `dataset_sha256` 与上述一致（防止运行期资产被替换）。

## 8. 运行后（结果引用，不修改上方条款）

- 报告：`eval/reports/c5_holdout_<timestamp>.json` / `.md`
- 版本锁：`eval/C5_VERSION_LOCK.json`（运行后置 `c5_holdout_run=true`，不改哈希）
- 结论：只读归因，三选一建议 **进入 D / 缩小范围进 D / 暂缓并补 C6**，由用户决策。
