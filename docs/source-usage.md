# 源搜索可用度统计

## 目标

每次搜索真正返回资源后，给对应源计数 +1；`/config` 下发源列表时按计数降序排列，让常用/有效源优先被客户端搜索。

## 存储

- 数据库：`data/source-usage.db`（SQLite，Docker 已挂载 `data/` 目录，随容器持久化）。
- 表：`source_usage(source_key, success_count, last_success_at)`。
- 兼容顺序：Node 22 内置 `node:sqlite` → 项目已有 `node-sqlite3-wasm` → 数据库不可用时降级为不落库（只告警，不影响搜索与 `/config`）。
- 单测可用 `DRPYS_SOURCE_USAGE_DB` 覆盖数据库路径。

## 写入时机

`scripts/python/get_play_url.py` 在本轮搜索真正拿到播放链接后，把成功的源上报到：

```text
POST /api/admin/source-usage/increment
body: {"sources": ["4K影视[优](DS)", "荐片[优](DS)"]}
```

服务端给每个源计数 +1；空结果、搜索失败、只有分类/详情请求都不计数。`parse=1` 表示仍需二次解析，这类结果视为无效，对应源不上报。上报失败只写日志，不影响本次搜索结果。

计数标识同时记录 API 模块名与源文件名，因此 `/config` 中的 `name` / `title` / `key` / `api` / `ext` 都可匹配到。调试接口：`GET /api/admin/source-usage`。

## `/config` 排序

生成 `sites` 后先保持原有自然排序/订阅排序，再按可用度做**稳定降序**排序：

- 有成功计数的源按次数从高到低前置；
- 未命中的源保持原顺序，不会因为计数为 0 而互相打乱；
- 标题相关性仍由客户端负责，服务端只决定同等条件下的源优先级。

如需关闭该排序，设置环境变量：

```env
enable_source_usage_sort=0
```

## Python 搜索工具

`scripts/python/get_play_url.py` 按 `/config` 顺序遍历源，并只保留 `parse=0` 的直链结果；`parse=1` 需要二次解析的结果不会输出，也不会计入可用度。

`--limit` 表示“目标有效源数量”：达到该数量的源取到直链后立即停止；不足则继续遍历，直到达到目标或所有可用源都搜完。标题相关性仍在单个源内部用于挑选候选。

`--check` 可用性检测会携带源返回的请求头。Emby 链接若因 URL 中的 `api_key` 参数被 CDN/WAF 拦截（403），且请求头里带 `X-Emby-Token` 或 `X-Emby-Authorization`，会自动去掉该查询参数、改用请求头鉴权重试，避免把实际可播放的链接误判为不可用；没有 Emby 鉴权头时不会做这个重试。

## 维护

- 数据库文件已加入 `.gitignore`，不会误提交运行数据。
- 公共逻辑在 `utils/sourceUsage.js`；写入点在 `controllers/api.js`；排序接入点在 `controllers/config.js`。
- 单测：`tests/unit/source-usage.test.js`。
