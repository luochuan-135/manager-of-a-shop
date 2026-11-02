# Gitee CI（Gitee Go）配置说明

> 关键事实：**Gitee 不会执行 `.github/workflows`**（那是 GitHub Actions 语法）。本仓库同时保留两种入口：
> - `.github/workflows/daily_gate_light.yml`：留给未来的 GitHub 镜像仓库；
> - `.workflow/daily-gate-light.yml`：给 **Gitee Go** 用（本文件未在 Gitee 后台验证过，见下方“待验证项”）。

## 1. 为什么不是 GitHub Actions

仓库已推送到 `https://gitee.com/jiangluo-river/manager-of-a-shop.git`。Gitee 的流水线是 **Gitee Go**（`.workflow/*.yml`），插件与语法都和 GitHub Actions 不同。

## 2. 启用步骤（Gitee 网页）

1. 打开仓库 → 顶部 **服务** / **流水线（Gitee Go）** 入口（部分账号需先开通，免费额度足够本场景）。
2. 新建流水线：选择 **导入 YAML**（或可视化新建后粘贴），指向 `.workflow/daily-gate-light.yml`。
3. 触发器选择 **定时**（cron `10 10 * * ?`）；若界面显示时区为 UTC，改成 `10 2 * * ?`。
4. 保存并执行一次“手动运行”，确认日志里 `python3 eval/ci_check_reports.py` 输出 `[PASS] 轻量校验通过`。
5. **不要**把该流水线设为合并阻断（required），先观察一周。

## 3. 待验证项（首次启用时必须核对）

1. **插件标识**：`shell@agent` 是社区常用写法，若界面提示插件不存在，请在可视化编辑器里选“Shell / 脚本执行”插件，然后把实际 `step:` 值回填 `YAML`。
2. **脚本字段**：不同插件可能要求 `script:` / `commands:` / `args:`；以界面生成的 YAML 为准。
3. **cron 时区**：Gitee 服务端时区未确认；以“10:10 北京时间”为准做一次对时（连续两天看触发时间）。
4. **运行镜像**：默认镜像可能没有 `python3`；若无，改成 `python`，或在流水线里加一步安装（本校验脚本只依赖标准库）。

## 4. 备选：GitHub 镜像（推荐用于真正的 Actions）

1. 在 GitHub 新建空仓库（不勾 README）。
2. Gitee 仓库 → 管理 → **仓库镜像管理** → 添加推送镜像（目标 GitHub，需 GitHub PAT）。
3. 镜像推送后，GitHub 侧 `.github/workflows/daily_gate_light.yml` 会自动生效（`schedule` + `workflow_dispatch`）。
4. 该方案不改代码，最贴近你最初“GitHub Actions”的设想。

## 5. 本地等价（任何平台都能跑）

```powershell
.venv\Scripts\python.exe eval\ci_check_reports.py   # 期望 exit 0
```
