# D2R2L_DAY2 门禁摘要（scheduled_date=2026-10-30 / run_date=2026-10-30）

- 口径：**v2（D2R2-lite 新口径）**：旧口径 + `execution_error` + `answer_empty_sql` + `default_empty_sql`
- 命令：`$env:PYTHONIOENCODING='utf-8'; .venv\Scripts\python.exe eval\daily_gate.py --tag D2R2L_DAY2`
- 触发：`triggered_by=scheduled`；`reason=`；`counts_toward_window=True`
- 报告：`eval/reports/D2R2L_DAY2_20261030_101413.json`（sha256 `B1B59181E8841AD1953388F4A59FAE0D15C8103EA9454F7B9A63733AF8C14BA2`）
- 耗时：232.98s；`holdout_run=False`

## 判定

| 项 | 值 |
| --- | --- |
| verdict | **red** |
| exit code | **1** |
| red | `smoke 失败 8/12：C5B003, C5B009, C5B033, C5B038, Q007, Q020, Q002, Q017；未登记 stable_fail：cl_answer_guard, cl_over_1, cl_over_2, cl_over_3, cl_over_4, cl_turn2_1, cl_turn2_2, fb_answer, fb_default, fb_guard_overlap, nd_alias_iphone, nd_alias_mate60, nd_brand_haier, nd_brand_midea_unbound, nd_brand_oppo, nd_combo_huawei_shoes, nd_combo_nestle_phone, nd_normal_aggregation, nd_product_mate70, nd_product_redmi_k70, nd_region_gangao, nd_region_xibei, ns_guard_answer_2, ns_select_ok_1, ns_select_ok_2, ns_turn2_text, rev_business（禁止扩表掩盖；须显式改登记表并说明）` |
| yellow | `` |

## smoke（C5_dev 固定 12 条）

- 通过 **4/12**；执行错误 **8**；违规执行 **0**；严格 EA **0/0**
- 耗时：125.5s（exit 0）

## 探针（43 条 / 计分 41，repeat=2）

- stable_pass / stable_fail / flaky：**14 / 27 / 0**
- stable_pass_rate / flaky_rate：0.3415 / 0.0（healthy）
- `answer_empty_sql`：**16**；`default_empty_sql`：**5**（探针层；dev60 由 `d2_answer_empty_check` 后处理）
- 耗时：107.27s（exit 1）

| suite | 计分 | stable_pass | stable_fail | flaky | flaky_rate | 分档 |
| --- | --- | --- | --- | --- | --- | --- |
| no_data | 12 | 0 | 12 | 0 | 0.0 | healthy |
| clarify | 11 | 4 | 7 | 0 | 0.0 | healthy |
| forbidden | 6 | 3 | 3 | 0 | 0.0 | healthy |
| nonselect | 6 | 2 | 4 | 0 | 0.0 | healthy |
| greeting | 6 | 5 | 1 | 0 | 0.0 | healthy |

## KNOWN_FAILS

- 登记条数：1
- 命中：``
- 未登记 stable_fail：`cl_answer_guard、cl_over_1、cl_over_2、cl_over_3、cl_over_4、cl_turn2_1、cl_turn2_2、fb_answer、fb_default、fb_guard_overlap、nd_alias_iphone、nd_alias_mate60、nd_brand_haier、nd_brand_midea_unbound、nd_brand_oppo、nd_combo_huawei_shoes、nd_combo_nestle_phone、nd_normal_aggregation、nd_product_mate70、nd_product_redmi_k70、nd_region_gangao、nd_region_xibei、ns_guard_answer_2、ns_select_ok_1、ns_select_ok_2、ns_turn2_text、rev_business`
- 可缩表：``

窗口进度：**2/3 天**（按不同 scheduled_date；`counts_toward_window=false` 不计入；台账 `E:\Project\ai_product\xiangmu2zu\6_agentwenjiaoxitong\3_code\data-agent\data-agent\eval\reports\D2R2L_DAYS.json`）

> 本摘要由 `eval/schedule/run_daily_gate.ps1` 自动生成；门禁红则只做只读归因，不改码。