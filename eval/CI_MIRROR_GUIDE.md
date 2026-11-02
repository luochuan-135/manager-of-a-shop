# Gitee → GitHub 镜像 + GitHub Actions 落地指南

> 主方案：Gitee 推送镜像到 GitHub，`.github/workflows` 直接生效（代码零改动）。
> 备选：Gitee Go（需在后台核对插件/时区）。
> 铁律：**本地 `schtasks` 两个任务绝不关闭**——真实端到端（WMI 拉 Docker → 四服务 → 12 smoke + 41 探针）只有本机跑；云端只校验台账。

## 0. 当前仓库状态（2026-11-02 09:20）

| 项 | 值 |
| --- | --- |
| Gitee | `https://gitee.com/jiangluo-river/manager-of-a-shop.git`，`origin/master` = `74cf3f6`，工作区干净 |
| 默认分支 | 本地/Gitee 为 `master`；**GitHub 空仓库默认是 `main`，镜像后必须在 Settings 里把默认分支改成 `master`**（见 §1.1） |
| 工作流 | `.github/workflows/daily_gate_light.yml`：`cron '10 2 * * *'`（UTC 02:10 = 北京 10:10）+ `workflow_dispatch` + `upload-artifact@v4` |
| 仓库体积 | 约 **65MB**（不含 `.venv`/`.git`），镜像推送可接受 |

## 1. 在 GitHub 建空仓库（必做）

已确认你的仓库地址：`https://github.com/luochuan-135/manager-of-a-shop`（当前 **0 提交、空仓库**，符合要求）。

1. 打开 <https://github.com/new>。
2. 名称与 Gitee 同名：`manager-of-a-shop`。
3. 可见性：Private 或 Public 均可（Private 需 PAT 有 `repo`）。
4. **不要**勾选 `Add a README` / `.gitignore` / `license` —— 必须完全空仓库。

### 1.1 默认分支（关键，容易被漏）

GitHub 空仓库提示的 `git branch -m main` 只是建议；**我们的镜像会推 `master`**。首次镜像完成后，务必到
**Settings → General → Default branch** 把默认分支改成 **`master`**（或镜像完成后 GitHub 自动把首个分支设为默认）。
否则 `schedule` 与 `workflow_dispatch` 都不会运行——Actions 只在**默认分支**上生效。

## 2. 生成 PAT（关键：作用域必须含 `workflow`）

路径：GitHub 右上头像 → **Settings** → 左栏最底 **Developer settings** → **Personal access tokens** → **Tokens (classic)** → **Generate new token (classic)**。

勾选：

| Scope | 为什么必须 |
| --- | --- |
| `repo` | 推送代码/分支 |
| **`workflow`** | **推送 `.github/workflows/*.yml` 必需**；漏勾会报 `refusing to allow a Personal Access Token to create or update workflow`，整个镜像失败 |
| `admin:repo_hook`（可选） | 仅当你要在 GitHub 侧建 Webhook 反向触发时用；纯 Push 镜像不需要 |

有效期按需（建议 90 天，到期前换新）。生成后**只显示一次**，先复制保存。

> 更安全的选择：Fine-grained token，选目标仓库 + `Contents: Read and write` + `Workflows: Read and write` + `Metadata: Read`。

## 3. 在 Gitee 配镜像（推送到 GitHub）

路径：Gitee 仓库页 → **管理** → 左侧 **仓库镜像管理**（部分版本叫「镜像仓库」/「仓库镜像」）→ **添加镜像**。

参数：

| 字段 | 填法 |
| --- | --- |
| 镜像方向 | **Push**（Gitee → GitHub） |
| 镜像仓库地址 | `https://github.com/<你的账号>/manager-of-a-shop.git` |
| 私人令牌 | 上一步的 GitHub PAT（用户名可留空或用 GitHub 账号名） |
| 自动同步 | 勾选（Gitee 侧推送后自动镜像；最短间隔 **5 分钟**） |

保存后点 **更新镜像 / 立即同步** 触发首次全量同步。

**注意**：镜像会**强制覆盖** GitHub 目标仓库的分支与标签——**不要在 GitHub 上直接改代码**，所有改动只在 Gitee/本地提交。

## 4. 验证 GitHub Actions（镜像完成后）

1. GitHub 仓库 → **Actions** 标签页。
2. 首次可能需要点 **I understand my workflows, go ahead and enable them**（镜像仓库的 Actions 默认可能未启用）。
3. 左侧选 `daily-gate-light` → 右侧 **Run workflow** → 选 `master` → **Run**。
4. 预期日志：
   ```text
   最新有效记录：scheduled_date=2026-11-02；tag=D2R2L_20261102；verdict=green
   rolling_window：size=3；days=['2026-10-31','2026-11-01','2026-11-02']；... healthy=True
   [PASS] 轻量校验通过
   ```
5. **Artifacts** 里应出现 `daily-gate-ledger`（台账 + 最新报告）。

## 5. 定时触发与对时

- `cron '10 2 * * *'` 是 **UTC**，即北京时间 10:10；GitHub 的定时任务在高峰期可能延迟 5–15 分钟，属正常。
- 若要改时间，直接改 yml 的 cron（保持 UTC 换算）。
- 定时任务只在**默认分支**（master）上生效。

## 6. 排障速查

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| 镜像失败，提示 `workflow` | PAT 缺 `workflow` scope | 重新生成 PAT（`repo` + `workflow`） |
| GitHub 上没看到 `.github/workflows` | 镜像未同步 / 分支未推送 | Gitee 点“更新镜像”，等 5 分钟后再看 |
| Actions 页面无 `daily-gate-light` | Actions 未启用或默认分支不是 master | Settings → Actions → General → Allow；确认默认分支 |
| 运行报“台账缺失” | 镜像时漏了 `eval/reports/` | 检查 `.gitignore` 是否误排除 `eval/reports/*.json` |
| Run workflow 按钮灰 | 工作流不在默认分支 | 先确保 master 已镜像 |

## 7. Gitee Go 备选（核对项）

- 插件：可视化里加“Shell 脚本执行”步骤，切 YAML 看自动生成的 `step:` 值（常见 `shell@agent`）。
- 时区：cron 若按 UTC，则北京 10:10 → `10 2 * * ?`；若按本地时区则 `10 10 * * ?`。连续两天对时确认。
- 运行镜像若无 `python3`，改用 `python` 或加一步安装（校验脚本仅标准库）。

## 8. 不变项

- 本地 `Text2SQL_DailyGate`（10:00）与 `Text2SQL_DailyGate_ONLOGON` 都是**真实端到端**入口，保留。
- 云端只做“台账/报告校验”，不启动 Docker、不跑 agent，不做 required check（先观察一周）。
