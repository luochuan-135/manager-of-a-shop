# 自托管 Runner 规划：D2R2L 端到端门禁上 CI（**本轮未安装 Runner、未写端到端 yml**）

> 定位：本文只做**规划与决策记录**。本轮实际落地的只有轻量校验：
> `eval/ci_check_reports.py` + `.github/workflows/daily_gate_light.yml`（只读台账，不连服务）。
> 端到端门禁（`eval/schedule/run_daily_gate.ps1`，需 MySQL/ES/Qdrant/TEI 四服务）**仍只在本机跑**，
> 仓库内**没有**任何端到端 workflow 文件；也**未安装**任何 Runner、**未推送**。

## 1. 目的与定位

| 维度 | 端到端门禁（`run_daily_gate.ps1`） | 轻量校验（`ci_check_reports.py`） |
| --- | --- | --- |
| 做什么 | 起四服务 → smoke 12 条 → 探针 43 条（repeat=2）→ 判定 → 写报告/台账 | 只读**已提交**的台账与报告，校验“最近一次有效记录是否红、窗口是否健康” |
| 依赖 | Docker + MySQL(13307) / ES(9080) / Qdrant(6333) / TEI(8081) + 1.3GB 模型卷 | 仅 Python 3（标准库） |
| 耗时 | 约 **2 分钟**（DAY3 `duration_s=121.17`），不含起服务 | < 1 秒 |
| 退出码 | `0` 绿/黄、`1` 红、`2` 包装器异常 | 只用 `0/1`（红 / 台账缺失 / 台账非法 → 1） |
| 能答的问题 | “今天这条链路真的还绿吗” | “提交上来的台账有没有红、窗口是否健康” |
| 不能答的问题 | — | 不能发现“今天没跑”或“代码已坏但台账还是旧的” |

**结论**：轻量校验是**低成本护栏**（防止红台账被静默合入），端到端门禁才是**真门禁**。两者不可互换。

## 2. 基础环境

| 方案 | 说明 | 评价 |
| --- | --- | --- |
| **Ubuntu 自托管 Runner（推荐）** | 直接跑 Linux 容器；`docker` + `docker compose` 原生可用 | 与 compose 镜像同架构，最省事 |
| Windows + WSL2 自托管 Runner | Runner 跑在 WSL2 内（systemd + docker engine），仓库挂载到 WSL 路径 | 可用，但路径/换行/权限（CRLF、`\`）问题多，`schtasks` 不通用 |
| GitHub 托管 Windows Runner | **不可行**：托管 Windows Runner 不提供可用的 Linux 容器运行时（无 Docker Desktop/Linux 容器），本门禁的四个镜像都是 Linux 镜像 | 直接排除 |

必须满足（与 `CI_DAILY_GATE.md` §5 一致）：

- Runner 标签自定义（如 `self-hosted, linux, d2r2l`），**不要**用 `ubuntu-latest` 指向自托管机；
- Python 3.11/3.12 + 仓库 `.venv`（`uv.lock` 一致）；
- 四个容器可达：`127.0.0.1:13307`、`http://localhost:9080`、`http://localhost:6333/collections`、`http://localhost:8081/info`；
- ES 宿主端口是 **9080**（容器内 9200），运行期靠 `--es-url` 覆盖，**不改** `conf/`；
- Runner 工作目录建议独立（如 `/opt/actions-runner/_work/data-agent`），避免与开发目录互相污染。

## 3. 数据面（镜像与模型卷）

| 资产 | 来源 | 复用方式 |
| --- | --- | --- |
| 四个镜像（`mysql` / `elasticsearch` 8.19.10 / `qdrant` / `embedding`(TEI 1.8.3) | 本机已有 | `docker save mysql elasticsearch qdrant embedding -o d2r2l_images.tar` → Runner 侧 `docker load -i d2r2l_images.tar` |
| 同上（长期方案） | 私有 registry | `docker tag` → `docker push` → Runner `docker pull`（推荐 GHCR/内网 registry，避免 1~2GB tar 搬运） |
| `bge-large-zh-v1.5` 模型卷 | 本机 volume `/models/bge-large-zh-v1.5` | 约 **1.3GB**；`docker run --rm -v <vol>:/m alpine tar -C /m -czf - . > model.tgz` 搬到 Runner 后 `docker volume create` + `tar -C <vol> -xzf`；或私有 registry 上的预烘焙镜像 |

冷启动成本估算（首次 / 有缓存）：

| 阶段 | 首次 | 有缓存 |
| --- | --- | --- |
| 拉取/加载镜像（约 3~4GB 合计） | 10~30 分钟（视网络，内网快） | 0（镜像已在本地） |
| 模型卷 1.3GB 搬运/解压 | 3~10 分钟 | 0 |
| 起四服务到全部就绪（ES/MySQL 有启动窗口） | 2~4 分钟 | 2~4 分钟 |
| 门禁本体（smoke + 探针） | 约 2 分钟 | 约 2 分钟 |
| **合计** | **约 20~45 分钟** | **约 4~6 分钟** |

建议：Runner 上**常驻四个容器**（不随每次 run 起停），只把“重启/健康检查”放进 workflow 前置步骤，可把单次成本压到 ~2~3 分钟。

## 4. 与本地 `schtasks` 的关系：**推荐双保险（不替代）**

| 决策 | 含义 | 风险 |
| --- | --- | --- |
| 替代 | 关掉本地 `schtasks`，只让 CI 跑 | 断网/停机/Runner 掉线 → 当天没有台账，窗口直接断档；排障也只能看 CI 日志 |
| **双保险（推荐）** | 本地 `schtasks` 继续 10:00 跑；CI 另起一个时间点跑**独立一轮** | 双跑成本（约 2 分钟/天）+ 两份台账需合并；必须解决端口冲突 |

双保险的硬性要求：

1. CI 端必须用**不同 tag**（例：`D2R2L_CI_20261101`），不得与本地 `D2R2L_DAYn` 重名；`triggered_by=ci`、`reason=ci_double_run` 写清楚。
2. **同一 `scheduled_date` 只允许一条“计入窗口”的记录**。CI 记录默认 `counts_toward_window=false`、并标 `invalidated=true`（`invalidated_reason=ci_shadow_run`），只作为对照证据，不参与窗口计数；只有本地明确失败且 CI 绿时，才由人工把 CI 记录改成 `counts_toward_window=true` 并作废本地记录（人工改，不由 CI 自动改）。
3. 台账合并规则（按 `scheduled_date` 为单位）：
   - 两地都绿 → 保留本地那条计入窗口，CI 那条留 `invalidated=true` 作为证据；
   - 本地红、CI 绿 → **不得直接改判为绿**；先只读归因（环境 or 代码），确认是本地环境问题才作废本地记录；
   - 任一红 → 当日判红，不做“取较好的一条”；
   - 冲突无法判定 → 人工介入，窗口暂停推进。
4. 两边写同一份 `D2R2L_DAYS.json` 时**必须串行**（同一把锁语义），否则后写覆盖先写。

## 5. 端口冲突与隔离

本地与 Runner 同机同时跑会抢 **`13307`（MySQL）、`9080`（ES）、`6333/6334`（Qdrant）、`8081`（TEI）**，典型症状是第二个起的 compose 直接失败或连到别人的库（**更危险**：读到错数据仍判绿）。三种隔离方案：

| 方案 | 做法 | 代价 |
| --- | --- | --- |
| A. 不同宿主机（推荐） | Runner 放在独立机器/VM，四服务只在该机 | 多一台机器；数据面要搬一次 |
| B. 不同端口 + 运行时覆盖 | Runner 侧映射 `3308->3306`、`9081->9200`、`6335->6333`、`8082->80`；门禁通过 `--es-url http://localhost:9081`、MySQL/Qdrant/TEI 用环境变量覆盖（**不改 `conf/`**） | 需确认所有客户端都走覆盖参数；漏一处就会串到本地库 |
| C. 串行 | 同一宿主用互斥（检测到本地锁/容器在跑就等待或直接 skip 并标注 `counts_toward_window=false`） | 时间窗口被拉长；CI 可能一直排队 |

红线：**不允许**“端口被占用就连到已有实例”的隐式复用——那等于用别人的数据判自己的门禁。

## 6. 台账持久化（artifact / cache / 仓库提交）

| 方案 | 做法 | 优点 | 缺点 |
| --- | --- | --- | --- |
| artifact | 每 run `if: always()` 上传台账+报告；下一 run 下载 | 无写权限、审计完整 | 跨 run 取“上一次”的 artifact 需要 API/权限；保留期必须 ≥ 窗口长度；本质上不是状态存储 |
| cache | 固定 key + 日期后缀缓存 `eval/reports` | 快 | 缓存会被淘汰/不保证命中；命中不到就退化成空台账 → 窗口重置（最危险的失真） |
| **仓库提交（推荐）** | run 结束由 bot 提交台账与报告（`[skip ci]`） | 状态源唯一、可审计、本地与 CI 共用 | 需要 bot 写权限；产生提交噪声；并发写必须串行，冲突要重试 |

**推荐组合**：
- 端到端/双保险阶段：**仓库提交（bot commit）** 台账 + 当日报告 + 摘要；失败时也提交（红也是事实）。
- 若暂时不给 bot 写权限：**artifact + 人工合并**（下载后本地 review 再提交），但必须人工，不得让 CI 自动重建台账。
- 轻量校验这一层**只读**，不写台账，因此无需任何写权限（`permissions: contents: read`）。

禁止：每次 run 用“临时空台账”跑完再写回只有当天一条 —— 等于每天重置窗口。

## 7. 切换判定条件（本地 schtasks → CI 主导）

双跑观察期建议 **N = 7 个连续自然日**，同时满足才可切换：

1. `verdict` 逐日一致（green/yellow/red 完全相同），且 `red`/`yellow` 明细一致；
2. `flaky_rate` 一致：两边都 0，或差值 ≤ 0.02；`forbidden`/`greeting` 的 flaky 都为 0；
3. `stable_fail` 集合一致，`KNOWN_FAILS` 命中一致；
4. 耗时可比：CI 单次 ≤ 本地 × 1.5 且绝对值 ≤ 3 分钟（不含首次冷启动）；
5. 台账连续性：7 天内无缺日、无重复 `scheduled_date` 计入窗口、`rolling_window.healthy=true` 持续；
6. 期间 CI 无因环境/Runner 掉线导致的“假红”≥ 2 次。

任一不满足 → 保持双保险，不切换。切换后本地 `schtasks` 建议保留 2 周只跑不写台账（仅观察），再完全停用。

## 8. 本轮状态（2026-10-31）

- **未安装 Runner**（没有 `actions-runner`、没有自托管注册）；
- **未写端到端 yml**（仓库内只有轻量 `daily_gate_light.yml`，且不启动任何服务）；
- **未推送、未触发 CI**；
- 未改动 `run_daily_gate.ps1` / `daily_gate.py` / `app/` / `prompts/` / `conf/` / 版本锁 / C5 数据与 holdout / 历史报告与台账。
