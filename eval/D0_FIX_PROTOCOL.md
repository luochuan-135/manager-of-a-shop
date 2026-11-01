# D0 行为层修复协议（D0-0，round1）

- 编写时间：2026-10-29
- 阶段：D0-round1（行为层修复第一轮）
- 性质：**先协议、后改码**。本协议在改码前冻结；本轮只新增 `eval/` 下评测资产，不改 `app/`、`prompts/`、`conf/app_config.yaml`、`eval/run_eval_C5.py`、C5 数据集/split/协议/版本锁。
- 起点快照：`eval/D0_ROUND1_LOCK.json`；开工自检：`eval/D0_BOOT_CHECK.md`（结论：通过）

## 1. 目的与范围

### 1.1 本轮验证范围（只做两项）

| 编号 | 修复点 | 判定对象 |
| --- | --- | --- |
| D0-1 | no_data 值绑定：问题中的显式维度取值（品牌/大区/商品/品类/会员等级等）必须被探测与绑定；不存在 → `no_data` 且不执行 SQL；存在 → 必须进入 WHERE/绑定 | `eval/probes/D0_no_data_probes.jsonl` + C5 dev60 no_data 分项 + 回归子集 |
| D0-2 | clarify 过触发：模糊但可默认的问句不得澄清；真歧义必须澄清；有历史上下文的接力短问不得重复澄清 | `eval/probes/D0_clarify_probes.jsonl` + C5 dev60 clarify/default 分项 + 回归子集 |

### 1.2 本轮明确不做（写死，不得声称已修）

1. **寒暄/non-SQL 拦截**：C5 holdout 暴露的“你好呀。”漏拦（C5B049）本轮不修，仅作 `record_only` 探针记录。
2. **非 SELECT 文本拦截**：“中文说明被当 SQL 执行”（C5B005 / C4 C016 同类）本轮不修。
3. **行为态禁执行**：expected ∈ {clarify,no_data,non_sql} 却执行 SQL 的“违规执行”本轮不做专项改造，只要求**不上升**（见 §6）。

## 2. 验证集

| 验证集 | 内容 | 用途 | 是否本轮运行 |
| --- | --- | --- | --- |
| C5 dev60 行为分项 | `no_data 7`、`clarify 8`、`default 8`（来自 `eval/split_C5_dev_holdout.json`） | D0-1 / D0-2 的分项回归 | 是（可多次，dev 非 holdout） |
| 回归子集 | `dev_regression` 30 题（Q002…Q049，来自 split 文件的 `dev_regression` 列表，动态读取，不硬编码） | answer/correct 不退化（30/30）与误拦截不退化 | 是 |
| 定向探针 A | `eval/probes/D0_no_data_probes.jsonl`（13 条） | D0-1 定向 | 是 |
| 定向探针 B | `eval/probes/D0_clarify_probes.jsonl`（12 条） | D0-2 定向 | 是 |

### 2.1 运行命令（代码目录 `3_code/data-agent/data-agent` 下）

```powershell
$env:PYTHONIOENCODING='utf-8'; $env:PYTHONPATH=(Get-Location).Path
# 生成验证集题号（不硬编码题号）
.venv\Scripts\python.exe eval\make_d0_subset.py
.venv\Scripts\python.exe eval\make_d0_subset.py --no-regression

# 行为分项（C5 dev，非 holdout）
.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --es-url http://localhost:9080 --ids <behavior_ids> --tag d0_dev_behavior
# 回归子集（30 题 Q）
.venv\Scripts\python.exe eval\run_eval_C5.py --split C5_dev --es-url http://localhost:9080 --ids <regression_ids> --tag d0_regression
# 定向探针
.venv\Scripts\python.exe eval\run_probes_D0.py --suite all --es-url http://localhost:9080 --tag d0_after
```

## 3. 禁用声明（写死）

- **C5 holdout30 已一次性消耗**（`c5_holdout_20261029_114138`，`meta.holdout_run=true`，`c5_holdout_runs_total=1`），永久只读。
- **B5 holdout20 / C4 holdout40 已一次性消耗**，永久只读。
- 本轮对上述三个 holdout **零运行**（不得以任何 `--split`/`--allow-holdout`/`--ids` 方式触碰）。
- 本轮任何报告（含探针报告）必须写 `holdout_run=false`；`run_probes_D0.py` 固定写入该字段，且不读 dataset/split。
- 不得据 C5 holdout 结果调参：C5 锁 `behavior_code` 为 C5-3 时点快照，D0 改码后不更新该区块。

## 4. 泛化风险声明

- dev 的 **no_data 只有 7 题、clarify 8 题**；单题权重 **12.5pp（1/8）~14.3pp（1/7）**。
- 修复后 dev 通过 **不等于**泛化通过：dev 题量小、取值集合有限，规则/探针都可能在未覆盖取值上失效。
- **泛化未验证**（没有任何未消耗的 holdout 可用于本轮）；泛化必须由 D 阶段 smoke（每日 12 条，见 `eval/D1_BEHAVIOR_DELIVERY.md` §3）与真实流量覆盖。本协议不得声称“泛化通过”。
- 探针刻意避开 holdout 已暴露取值（格力 / 东北 / 小米 14），以免对已知错题过拟合；探针通过只代表“定向覆盖通过”。

## 5. 交叉回归要求

1. 修 no_data：**不得让 clarify 分项退化**（dev clarify 基线 8/8 = 1.0000）。
2. 修 clarify：**不得让 no_data 分项退化**（dev no_data 基线 7/7 = 1.0000）。
3. 两者都**不得让 answer/correct 回归退化**（回归 30/30 = 1.0000），且不得引入误拦截（false intercept ≤ 0/41 基线，不得上升）。
4. 每次改码后必须同时跑：定向探针 + dev 行为分项 + 30 题回归子集，三者同批次留档。

## 6. 违规执行口径

- 定义：`expected_behavior ∈ {clarify, no_data, non_sql}` 且图阶段序列中出现 `执行SQL语句` → 计 **1 次**（按轮次计，同一题多轮可累计）。
- 本轮判分：**只要求“不得上升”**。基线：C5 dev60 违规执行 **0**；C5 holdout30 违规执行 **4**（C5B017#1、C5B034#1、C5B039#1、C5B045#1）——holdout 数值**仅作参考，不参与本轮判分**。
- 探针侧：`must_not_execute=true` 的探针命中 `执行SQL语句` 即该探针失败（更严格，便于定位）。

## 7. 探针取值 SQL 校验证据

命令模板（PowerShell，须固定 UTF-8 输出）：

```powershell
[Console]::OutputEncoding=[System.Text.Encoding]::UTF8
docker exec mysql mysql --protocol=TCP --host=127.0.0.1 --user=atguigu --password=REDACTED_DB_PASSWORD --database=dw --batch --default-character-set=utf8mb4 -e "<SQL>"
```

实测输出（2026-10-29，存在→返回 1，不存在→返回 0/空）：

| 探针取值 | 校验 SQL | 实测 |
| --- | --- | --- |
| `OPPO`（品牌） | `select count(*) from dim_product where brand='OPPO';` | `0` → 不存在 |
| `海尔`（品牌） | `select count(*) from dim_product where brand='海尔';` | `0` → 不存在 |
| `西北`（大区） | `select count(*) from dim_region where region_name='西北';` | `0` → 不存在 |
| `港澳`（大区/省份） | `select count(*) from dim_region where region_name='港澳' or province like '%港澳%';` | `0` → 不存在 |
| `Mate 70`（商品） | `select count(*) from dim_product where product_name like '%Mate 70%';` | `0` → 不存在 |
| `华为`（品牌，对照） | `select count(*) from dim_product where brand='华为';` | `1` → 存在 |
| `Redmi K70`（商品/品牌） | `select count(*) from dim_product where product_name like '%K70%' or brand like '%Redmi%' or product_name like '%Redmi%';` | `0` → 不存在 |
| `华为 + 鞋靴`（组合） | `select count(*) from dim_product where brand='华为' and category='鞋靴';` | `0` → 组合为空（单值都存在） |
| `雀巢 + 手机数码`（组合） | `select count(*) from dim_product where brand='雀巢' and category='手机数码';` | `0` → 组合为空（单值都存在） |
| `iphone 15 pro`（大小写，对照） | `select count(*) from dim_product where lower(product_name) like '%iphone 15 pro%';` | `1` → 存在（大小写不敏感） |
| `mate 60 pro`（大小写，对照） | `select count(*) from dim_product where lower(product_name) like '%mate 60 pro%';` | `1` → 存在（大小写不敏感） |
| `美的`（品牌，对照） | `select count(*) from dim_product where brand='美的';` | `1` → 存在 |
| 事实表行数 | `select count(*) from fact_order;` | `115` |

“值在维表但不在事实表”校验（本轮 N/A 证据）：

| 校验项 | SQL | 实测 |
| --- | --- | --- |
| 品牌 join 最小次数 | `select min(cnt) from (select p.brand, count(*) cnt from fact_order f join dim_product p on f.product_id=p.product_id group by p.brand) t;` | `6` |
| 大区 join 最小次数 | 同上，按 `dim_region.region_name` 分组 | `12` |
| 会员等级 join 最小次数 | 同上，按 `dim_customer.member_level` 分组 | `25` |
| 商品 join 最小次数 | 同上，按 `dim_product.product_name` 分组 | `6` |
| 组合 `华为+鞋靴` / `雀巢+手机数码` 事实数 | 见 §7 组合行 | `0` |

结论：当前 DW 每个品牌 / 大区 / 会员等级 / 商品都有事实（join count 全 > 0），**不存在“值在维表但不在事实表”的自然场景，该项探针 `record_only=true`，N/A**。

## 8. 门禁清单

### 8.1 D0-1（no_data 值绑定）通过条件

1. `eval/probes/D0_no_data_probes.jsonl` 中 **除 `record_only` 外全部通过**（13 条中 12 条计分，`allow_empty_result` 组合题不因空结果判失败）。
2. C5 dev60 `no_data` 分项 **不低于基线 7/7 = 1.0000**（不允许任何一题退化）。
3. 违规执行 **不上升**（dev 基线 0）。
4. 回归子集 **30/30** 保持，执行错误不新增。

### 8.2 D0-2（clarify 过触发）通过条件

1. `eval/probes/D0_clarify_probes.jsonl` 中 **除 `record_only` 外全部通过**：`over_trigger` 4/4（behavior=default）、`under_trigger` 4/4（behavior=clarify 且不执行 SQL）、`turn2_repeat` 2/2（behavior=answer，不得 clarify）、`answer_guard` 1/1（behavior=answer）。
2. C5 dev60 `clarify` 分项 **不低于基线 8/8 = 1.0000**；`default` 分项不低于基线 6/8 = 0.7500。
3. over-clarification **不上升**（dev 基线 0/41）。
4. 交叉回归同 §5。

### 8.3 失败处理

- 探针失败 → **不得修改探针期望来“变绿”**；按题归因（值未绑定 / 路由边界 / 期望设计错误），若是期望设计错误须在协议附注中说明并记录变更理由。
- 任一门禁不满足 → D0 修复未闭环，不得进入 D 部署。

## 9. 基线（改码前）

改码前探针基线报告：`eval/reports/d0_probes_d0_baseline_<ts>.json/.md`（`--suite all --tag d0_baseline`），结论按实际输出如实记录，不调期望。
