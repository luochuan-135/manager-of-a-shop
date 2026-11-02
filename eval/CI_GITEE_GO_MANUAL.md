# CI 落地手册（免翻墙版：Gitee Go 主方案 / GitHub 备选）

> 2026-11-02 实测：本机 **GitHub 不可达**（`api.github.com`/`github.com` 均 000），**Gitee 可达**（200），且未配置代理。
> 所以「Gitee → GitHub 镜像」在当前网络下无法使用（你本人也上不去 GitHub）。**主方案改为 Gitee Go**；GitHub 方案仅作日后有代理时的备选。

## 0. 一句话结论

| 方案 | 是否需要翻墙 | 谁来做 | 状态 |
| --- | --- | --- | --- |
| **Gitee Go（主）** | 不需要 | **你在 Gitee 网页点 3 步**（我代码已备好） | 待启用 |
| GitHub Actions（备） | **需要**（本机 000） | 你建仓库+PAT，再配镜像 | 暂缓 |
| 本地校验 | 不需要 | 已自动化（`ci_check_reports.py` exit 0） | 已完成 |

代码侧已就绪并推送：`.workflow/daily-gate-light.yml`（Gitee Go）、`eval/ci_check_reports.py`（校验器）、`.github/workflows/daily_gate_light.yml`（GitHub 备选）。

---

## 1. Gitee Go 启用（你只需这 3 步）

> **实测结论（2026-11-02）：暂缓。** 两次构建均失败：
> - #1 `1m17s`，#2 `4s`；任务详情显示 `agents not available, message: 未知错误！`、`主机状态：暂无数据`；
> - 即平台**没有分配执行主机**（免费额度/主机组限制），与 YAML、Python、脚本无关。
> - 结论：云端轻量校验退回本地 `eval/ci_check_reports.py`（已 exit 0）；`.workflow/` 与 `.github/workflows/` 保留作工程规范展示，等平台有可用主机再启用。

### 步骤 1：开通 / 进入流水线

1. 打开 <https://gitee.com/jiangluo-river/manager-of-a-shop>（已登录）。
2. 仓库顶部右侧点 **服务**（部分账号显示为 **流水线** 或 **Gitee Go**）。
3. 若提示未开通：按页面指引开通（免费账号有赠送额度，够本场景：每次运行约 10 秒）。

### 步骤 2：导入 YAML

1. 点 **新建流水线** → 选 **导入已有 YAML**（或“从代码库导入”）。
2. 文件选 `.workflow/daily-gate-light.yml`（仓库里已有）。
3. 保存。

> 若界面没有“导入 YAML”，就用可视化编辑：添加一个阶段 → 添加一个任务 → 选 **Shell / 脚本执行** 插件，
> 脚本填 `python eval/ci_check_reports.py`，保存后切到 YAML 模式，把实际 `step:` 值告诉我（我回填到仓库文件）。

### 步骤 3：手动跑一次

点 **运行 / 立即构建**，等结果。预期日志：

```text
最新有效记录：scheduled_date=2026-11-02；tag=D2R2L_20261102；verdict=green
rolling_window：size=3；days=['2026-10-31','2026-11-01','2026-11-02']；... healthy=True
[PASS] 轻量校验通过（仅代表台账/报告未触发红，不等价于端到端门禁）
```

退出码 0 = 通过；1 = 红/台账缺失/非法。

### 步骤 4：定时（可选，先手动跑通再开）

`.workflow/daily-gate-light.yml` 已带 `cron: '10 10 * * ?'`。若平台按 UTC，改成 `10 2 * * ?`（= 北京 10:10）。
首次启用后**连续两天对时**（看实际触发时间），再定稿。

### 常见失败

| 现象 | 处理 |
| --- | --- |
| `step` 插件不存在 | 可视化里换成实际 Shell 插件，回填 `step:` 值 |
| `python: command not found` | 脚本已做 `python3/python` 自动探测；仍失败则加一步安装 Python |
| 读不到台账 | 确认 `eval/reports/D2R2L_DAYS.json` 已在 master 分支（已提交） |
| 定时不触发 | 先确认手动能跑；再确认 cron 时区；平台定时可能有延迟 |

---

## 2. GitHub 备选（等你有代理时再做）

1. 用代理访问 <https://github.com/new> 建 **空** 仓库 `manager-of-a-shop`（不勾 README/gitignore/license）。
2. `https://github.com/settings/tokens` → **Tokens (classic)** → 勾 **`repo` + `workflow`**（缺 `workflow` 会拒绝推送 `.github/workflows`）。
3. **Gitee → 管理 → 仓库镜像管理 → 添加镜像**：方向 **Push**、地址 `https://github.com/luochuan-135/manager-of-a-shop.git`、填 PAT、勾自动同步；首次点 **更新镜像**（最短间隔 5 分钟）。
4. 镜像后 **Settings → General → Default branch** 改成 **`master`**（GitHub 空仓库默认 `main`，不改 Actions 不会跑）。
5. Actions 页 → 启用 workflows → 选 `daily-gate-light` → **Run workflow**。
6. 注意：镜像会**强制覆盖** GitHub 分支/标签，别在 GitHub 改代码。

> 当前本机 `api.github.com` / `github.com` 均 **000**，此方案现在不可用。

---

## 3. 不变项（重要）

- **本地 `Text2SQL_DailyGate`（每日 10:00）与 `Text2SQL_DailyGate_ONLOGON` 绝不关闭**：真实端到端（WMI 拉 Docker → 四服务 → 12 smoke + 41 探针）只有本机能跑；云端只读台账。
- 云端流水线**不做 required check**（不阻断合并），先观察一周。
- 台账/报告必须提交并推送到 Gitee，云端才读得到（当前 `master` 已包含）。
