# C5 开工自检（C5_BOOT_CHECK）

> 时间：2026-10-29  
> 结论：**通过**（C5 holdout 未运行；C4/B5 冻结文件未改）

## 1. 服务状态

| 服务 | 状态 | 端口 |
| --- | --- | --- |
| mysql | Up | 3307 |
| elasticsearch | Up | 9200 |
| qdrant | Up | 6333 |
| embedding (TEI) | Up | 8081 |

同机还有 ragflow/neo4j 容器运行，与本项目无端口冲突（3307/9200/6333/8081 均被本项目占用）。

## 2. 版本锁

| 文件 | sha256 | mtime |
| --- | --- | --- |
| `eval/B_VERSION_LOCK.json` | `6D1FB0CDA95AD854F14DAF3A2FEDA083A0C0D0D2C6AFDD10EE63A0DBB94462D1` | 2026-10-28 20:56:09 |
| `eval/C_VERSION_LOCK.json` | `865B0F4D38597B994716ED37AF0572CC01EFB82DC54E84133E9F21F99036CA17` | 2026-10-28 22:39:46 |

与上一轮冻结值一致。

## 3. C4 holdout 只读证据

| 文件 | sha256 | mtime |
| --- | --- | --- |
| `eval/dataset/nl2sql_C_120.jsonl` | `8E01F350…C177B8` | 2026-10-28 21:29:04 |
| `eval/split_C_dev80_holdout40.json` | `3F788649…F32883` | 2026-10-28 21:37:43 |
| `eval/reports/c4_holdout_20261028_223600.json` | `778F2D42…D65CBE` | 2026-10-28 22:36:00 |

自 C4 运行后未被修改；C4 holdout 已消耗，C5 不复用。

## 4. 工作区

- 当前目录不是 git 仓库（`git status` 返回 not a repository）；无法用 git diff 校验，改用文件 sha256/mtime 冻结。
- 未发现 C5 数据集/split/协议/holdout 文件（`*C5*` 搜索结果为空）。
- C5 holdout 未运行过。

## 5. 结论

- 服务：通过
- 版本锁：通过
- C4 holdout 只读：通过
- C5 未提前执行：通过
- 工作区：无 git，已用哈希冻结

**允许进入 C5-0。**
