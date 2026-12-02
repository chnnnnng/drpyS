# 自动化源可用性检测

> 状态：已实施（Python 批量检测脚本 + 可视化插件 + cron 计划任务）
> 日期：2026-11-28

## 1. 组成

| 层 | 文件 | 作用 |
|----|------|------|
| Python 客户端 | `scripts/python/drpys_client.py` | dotenv 读取、Basic Auth、JSON GET/POST，供脚本复用 |
| 检测脚本 | `scripts/python/auto_source_checker.py` | 枚举全部源 → 逐个 `verify-flow` → 批量启用/停用 → 输出报告 |
| 控制器 | `controllers/auto-source-checker.js` | 启动/停止检测、查询进度、读写 cron 配置、读取报告 |
| 静态应用 | `apps/auto-source-checker/` | 可视化面板：运行参数、进度日志、结果筛选、cron 设置/关闭 |

入口地址：`/apps/auto-source-checker/index.html`（受全局 Basic Auth 保护）。

## 2. 检测链路

```
GET  /api/admin/sources                 → 枚举 js/dr2/catvod/php/py 源与当前停用清单
POST /api/admin/sources/verify-flow     → 逐个真实走首页/分类/详情/搜索（可选播放）
POST /api/admin/sources/enabled         → healthy/partial 启用，dead 停用（每批 ≤200）
```

- `verify-flow` 在服务端进程内单飞互斥，并发请求会返回 409，因此脚本按源顺序调用，并对 409 做退避重试。
- `dr2` 没有独立 `/api` 路由，`verify-flow` 返回不支持，脚本记为 `skipped`，不影响其他源。
- **专用源跳过**：`push_agent` 等只认专用入口（如 `ac=vod&ids=<分享链接>`）的源不适用标准链路，会被流程验证误判为 `partial`，在严格模式下遭误停用（曾导致 `push://` 网盘分享无法解析）。脚本内置 `NEVER_VERIFY` 名单，命中者记为 `skipped`，**既不检测也不改动其启用状态**。
- verdict 由服务端计算：`okSteps/totalSteps >= 0.75` 为 `healthy`，`>=1` 为 `partial`，否则 `dead`。
- 默认 `partial` 视为可用；`--strict` 下 `partial` 也计入停用。
- `--dry-run` 只检测并生成报告，不改源启用状态。

## 3. Python 脚本用法

```bash
# 试运行（推荐先验证）
python3 scripts/python/auto_source_checker.py --dry-run

# 只查 JS 源，限制 20 个，输出纯 JSON
python3 scripts/python/auto_source_checker.py --engine js --limit 20 --json

# 严格模式 + 保存报告
python3 scripts/python/auto_source_checker.py --strict --report data/auto-source-checker/report.json
```

凭据优先级：命令行参数 > 环境变量 `DRPYS_HOST` / `DRPYS_ADMIN_USER` / `DRPYS_ADMIN_PASS` > `.env`（`API_AUTH_NAME` / `API_AUTH_CODE`）。管理 API 使用 Basic Auth，脚本日志统一写 stderr，`--json` 时 stdout 仅输出报告 JSON。

## 4. 插件 API（管理鉴权）

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/admin/auto-source-checker/config` | 读取 cron 配置与运行参数 |
| POST | `/api/admin/auto-source-checker/config` | 保存 cron 配置；`enabled=true` 时必须提供合法 cron |
| POST | `/api/admin/auto-source-checker/run` | 启动一次检测；已有任务运行时返回 409 |
| GET | `/api/admin/auto-source-checker/status` | 查询任务状态、进度与最近日志 |
| POST | `/api/admin/auto-source-checker/stop` | 向 Python 子进程发送 SIGTERM |
| GET | `/api/admin/auto-source-checker/report` | 读取最近一次报告 JSON |

配置落盘：`data/auto-source-checker/config.json`；报告落盘：`data/auto-source-checker/report.json`。Docker 部署时 `docker-compose.yml` 已挂载 `./drpy-node/data:/app/data`，容器重建后 cron 设置与报告仍保留。

## 5. cron 计划任务

- 使用项目已有依赖 `cron`，6 段表达式（秒 分 时 日 月 周），默认 `0 0 3 * * *`（每天 03:00，Asia/Shanghai）。
- 面板「保存计划设置」启用并立即重排任务；「关闭计划任务」停止定时任务但不影响手动运行。
- cron 触发时复用当前保存的运行参数，不经过 HTTP，因此无需额外鉴权。
- 服务重启时会从 `config.json` 恢复计划任务。

## 6. 验证

```bash
python3 -m unittest -q \
  scripts/python/drpys_client_test.py \
  scripts/python/get_play_url_test.py \
  scripts/python/auto_source_checker_test.py
npm run check
```
