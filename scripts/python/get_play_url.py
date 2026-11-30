#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
根据资源名称关键词，自动获取 drpys 的播放链接。

调用链：/config（拿可用源）→ /api/<源>?wd=关键词（搜索）→ ac=detail（详情）
→ flag/play（lazy 播放解析）。

用法示例：
    python scripts/python/get_play_url.py 新闻联播
    python scripts/python/get_play_url.py 新闻联播 --source 央视频 --json
    python scripts/python/get_play_url.py 庆余年 --source 央视频 --source 央视大全 --check
    python scripts/python/get_play_url.py 新闻联播 --sub tv --limit 1
    python scripts/python/get_play_url.py 庆余年 --sub pan,tv --max-sites 0 --limit 10
    python scripts/python/get_play_url.py 庆余年 --sub all/tv/pan --json

--source 可重复或用逗号分隔，指定多个源；--sub 可重复或用逗号/斜杠分隔多个订阅码。
标题相关性比较会忽略标点/空格，并把「第五季」与「第5季」视为同一关键词；
同样相关的候选按 /config 返回顺序取源（服务端按搜索可用度排序）；
输出链接按候选源均分，避免单一源占满 max-links 导致其他源完全不出现。
--limit 指目标有效源数量：按 /config 顺序遍历源，达到该数量即停止；不足则搜完所有可用源。
只处理可直接播放的链接（parse=0），需要二次解析的结果不会输出也不会计数。
--check 每个源只检查一条代表链接，同源其他链接复用该结果；--only-ok 同步按源过滤。
检查会携带源返回的请求头；Emby 链接若因 api_key 查询参数被 WAF 拦截（403），
且带 X-Emby-Token/X-Emby-Authorization，会自动去掉该参数用请求头鉴权重试。
只有拿到可直接播放的链接（parse=0）才把源上报服务端计数，供 /config 按可用度排序。

密码优先取命令行参数 / 环境变量 / drpy-node/.env（也兼容根目录 .env）。
退出码：0=拿到链接，1=没有结果，2=参数或请求配置错误。
"""

import argparse
import concurrent.futures
import difflib
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen

try:  # 作为 scripts.python.get_play_url 导入时用相对导入；直接执行脚本时用平铺导入
    from .drpys_client import (
        DEFAULT_HOST, PROJECT_ROOT, http_json, log, read_env_file, report_source_usage,
        safe_url, with_params,
    )
except ImportError:  # pragma: no cover - 直接运行脚本的入口分支
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from drpys_client import (
        DEFAULT_HOST, PROJECT_ROOT, http_json, log, read_env_file, report_source_usage,
        safe_url, with_params,
    )


def normalize_headers(value) -> dict:
    """把 header / headers 字段统一成 dict，兼容 JSON 字符串。"""
    if not value:
        return {}
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {"原始值": value}
        if isinstance(parsed, dict):
            return parsed
        return {"原始值": value}
    return {"原始值": str(value)}


def extract_headers(*values) -> dict:
    """按传入顺序合并请求头，后者覆盖前者。"""
    merged = {}
    for value in values:
        if isinstance(value, dict):
            merged.update(value)
        elif value:
            merged.update(normalize_headers(value))
    return merged


def split_values(values, lower: bool = False) -> list:
    """把可重复/逗号分隔的参数拆成去重列表。"""
    result = []
    for raw in values or []:
        for item in str(raw).split(","):
            item = item.strip()
            if lower:
                item = item.lower()
            if item and item not in result:
                result.append(item)
    return result


def parse_sources(values) -> list:
    """--source 可重复或逗号分隔，统一拆成小写关键词列表。"""
    return split_values(values, lower=True)


def parse_subs(values) -> list:
    """--sub 可重复，或用逗号/斜杠分隔；订阅码区分大小写，保留原样。"""
    result = []
    for raw in values or []:
        for item in re.split(r"[,/]", str(raw)):
            item = item.strip()
            if item and item not in result:
                result.append(item)
    return result


def normalize_extend(ext) -> str:
    """把 /config 的 ext 转成 API 的 extend 查询值；对象必须序列化为 JSON。"""
    if isinstance(ext, (dict, list)):
        return json.dumps(ext, ensure_ascii=False)
    return str(ext or "")


def is_direct_link(item: dict) -> bool:
    """判断是否可直接播放的链接：必须有 url 且 parse 不为 1。"""
    if not item or not item.get("url"):
        return False
    parse = item.get("parse", 0)
    if parse is None or parse is False:
        return True
    if isinstance(parse, str):
        return parse.strip().lower() in ("", "0", "false", "no")
    return parse == 0


def check_links_by_source(links: list, timeout: float, check_func=None) -> int:
    """每个源只检查第一条代表链接，结果回填给同源所有链接，返回实际检查次数。"""
    checker = check_func or check_link
    result_by_source = {}
    for item in links:
        source = item.get("source") or ""
        if source not in result_by_source:
            result_by_source[source] = checker(
                item.get("url", ""), item.get("headers") or {}, timeout
            )
        # 复制一份，避免调用方修改某条链接的检查结果时影响同源其他链接
        item["check"] = dict(result_by_source[source])
    return len(result_by_source)


def _probe_url(url: str, request_headers: dict, timeout: float, started: float) -> dict:
    """对单个 URL 做 HEAD→GET 探测；HTTPError 会保留真实状态码。"""
    last_error = "未知错误"
    last_status = None
    for method in ("HEAD", "GET"):
        request = Request(url, headers=request_headers, method=method)
        try:
            with urlopen(request, timeout=timeout) as response:
                if method == "GET":
                    response.read(1)
                status = getattr(response, "status", None) or response.getcode()
            return {
                "ok": 200 <= status < 400,
                "status": status,
                "error": None,
                "ms": int((time.monotonic() - started) * 1000),
            }
        except HTTPError as exc:
            last_error = f"HTTP {exc.code}"
            last_status = exc.code
            # HEAD 失败不代表资源不可达，统一降级到 GET 再试一次
            if method == "HEAD":
                continue
        except Exception as exc:
            last_error = str(exc)
            if method == "HEAD":
                continue
        break
    return {
        "ok": False,
        "status": last_status,
        "error": last_error,
        "ms": int((time.monotonic() - started) * 1000),
    }


def _has_emby_token(headers: dict) -> bool:
    """是否带了 Emby 鉴权头；只有带鉴权头时去掉 api_key 才是安全的。"""
    lowered = {str(key).lower() for key in (headers or {})}
    return bool(lowered & {"x-emby-token", "x-emby-authorization"})


def _strip_query_param(url: str, name: str) -> str:
    """去掉查询参数中指定字段（大小写不敏感）；无变化时返回原串。"""
    parts = urlsplit(url)
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    kept = [(key, value) for key, value in pairs if key.lower() != name.lower()]
    if len(kept) == len(pairs):
        return url
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(kept), parts.fragment))


def check_link(url: str, headers: dict, timeout: float) -> dict:
    """轻量可达性检查：先 HEAD，不支持再 GET 读 1 字节。

    Emby 链接的 api_key 查询参数常被 CDN/WAF 拦截（403），但带 X-Emby-Token
    请求头时去掉该参数反而能直接播放，因此 403 时用它做一次兜底重试。
    """
    if not isinstance(url, str) or not url.lower().startswith(("http://", "https://")):
        return {"ok": None, "status": None, "error": "非 HTTP(S) 链接，跳过", "ms": None}

    started = time.monotonic()
    request_headers = {"User-Agent": "drpys-play-finder/1.0", "Range": "bytes=0-1023"}
    request_headers.update(headers or {})

    result = _probe_url(url, request_headers, timeout, started)
    # 403 且带 Emby 鉴权头时，尝试移除被 WAF 拦截的 api_key 查询参数
    if result.get("status") == 403 and _has_emby_token(headers):
        retry_url = _strip_query_param(url, "api_key")
        if retry_url != url:
            log(f"api_key 疑似被拦截，改用 Emby 请求头鉴权重试：{safe_url(retry_url)}")
            retried = _probe_url(retry_url, request_headers, timeout, started)
            if retried.get("ok"):
                return retried
    return result


def api_url(api: str, extend: str = "", **params) -> str:
    """给 drpys API 加参数；模板源的 ext 必须作为 extend 回传。"""
    if extend:
        params.setdefault("extend", extend)
    return with_params(api, **params)


def fetch_sites(host: str, pwd: str, admin_user: str, admin_pass: str, timeout: float,
                sub: str = "") -> list:
    """从 /config 拉取源列表；sub 会交给服务端按订阅规则过滤。"""
    url = with_params(host.rstrip("/") + "/config", pwd=pwd)
    if sub:
        url = with_params(url, sub=sub)
    data = http_json(url, timeout=timeout, admin_auth=(admin_user, admin_pass))
    sites = data.get("sites") or []
    if not isinstance(sites, list):
        raise RuntimeError("/config 返回的 sites 不是数组")
    return [site for site in sites if isinstance(site, dict) and site.get("api")]


# 标题归一化时剔除的标点/空白：全角冒号、空格、括号、书名号等都不应影响相关性
_TITLE_NOISE_RE = re.compile(r"[\s:：·・\-—_（）()\[\]【】{},，.。!！?？'\"…]+")
_CN_NUMERALS = {
    "零": "0", "〇": "0", "一": "1", "二": "2", "两": "2", "三": "3", "四": "4",
    "五": "5", "六": "6", "七": "7", "八": "8", "九": "9", "十": "10",
}


def normalize_title(text: str) -> str:
    """归一化标题/关键词：NFKC + 去标点空白 + 第X季/部/集中文数字转阿拉伯数字。

    例：'风骚律师: 第5季' 与 '风骚律师第五季' 都归一化为 '风骚律师第5季'。
    """
    value = unicodedata.normalize("NFKC", str(text or "")).lower()
    value = _TITLE_NOISE_RE.sub("", value)

    def replace_numeral(match):
        numeral = match.group(1)
        return "第" + _CN_NUMERALS.get(numeral, numeral) + match.group(2)

    return re.sub(r"第([零〇一二两三四五六七八九十]+)([季部集篇])", replace_numeral, value)


def title_score(title: str, keyword: str) -> int:
    """相关性评分：完全相等 > 前缀匹配 > 包含 > 其他。"""
    text = normalize_title(title)
    word = normalize_title(keyword)
    if not word:
        return 3
    if text == word:
        return 0
    if text.startswith(word):
        return 1
    if word in text:
        return 2
    return 3


def candidate_sort_key(title: str, keyword: str) -> tuple:
    """候选排序键：评分优先，其次归一化后的字符串相似度，最后短标题优先。"""
    text = normalize_title(title)
    word = normalize_title(keyword)
    similarity = difflib.SequenceMatcher(None, text, word).ratio()
    return (title_score(title, keyword), -similarity, len(text), str(title or ""))


def link_caps(max_links: int, candidate_count: int) -> list:
    """把链接配额均分给候选源，避免第一个源就吃满 max_links 导致其他源完全不出现。"""
    if candidate_count <= 0 or max_links <= 0:
        return []
    base, extra = divmod(max_links, candidate_count)
    return [
        base + (1 if index < extra else 0)
        for index in range(candidate_count)
        if base > 0 or index < extra
    ]


def search_one(site: dict, keyword: str, timeout: float) -> tuple:
    """搜索单个源；搜索为空时回退到该源首页列表并按标题过滤。

    返回 (源名, api, extend, 列表, 错误, 搜索响应 headers)。
    """
    api = site["api"]
    extend = normalize_extend(site.get("ext"))
    source_name = str(site.get("name") or site.get("title") or site.get("key") or api)
    try:
        data = http_json(api_url(api, extend, wd=keyword, quick=0, pg=1), timeout=timeout)
        if not isinstance(data, dict):
            data = {}
        response_headers = extract_headers(data.get("headers"), data.get("header"))
        items = data.get("list") or []
        if not items:
            home = http_json(api_url(api, extend), timeout=timeout)
            if not isinstance(home, dict):
                home = {}
            response_headers.update(extract_headers(home.get("headers"), home.get("header")))
            items = [
                item for item in (home.get("list") or [])
                if keyword.lower() in str(item.get("vod_name") or "").lower()
            ]
        return source_name, api, extend, [item for item in items if isinstance(item, dict)], None, response_headers
    except Exception as exc:  # 单源失败不影响其他源
        return source_name, api, extend, [], str(exc), {}


def parse_play_items(vod: dict) -> list:
    """把 vod_play_from / vod_play_url 拆成 (线路, 分集名, 播放ID)。"""
    flags = str(vod.get("vod_play_from") or "").split("$$$")
    groups = str(vod.get("vod_play_url") or "").split("$$$")
    items = []
    for index, group in enumerate(groups):
        flag = flags[index] if index < len(flags) else ""
        for entry in group.split("#"):
            if "$" not in entry:
                continue
            play_title, play_id = entry.split("$", 1)
            if play_id:
                items.append((flag, play_title, play_id))
    return items


def resolve_links(site_name: str, api: str, vod_id: str, title: str,
                  timeout: float, max_links: int, search_headers: dict = None,
                  extend: str = "") -> list:
    """取详情并把每个播放项换成真实链接。"""
    detail = http_json(api_url(api, extend, ac="detail", ids=vod_id), timeout=timeout)
    if not isinstance(detail, dict):
        return []
    vod_list = detail.get("list") or [{}]
    vod = vod_list[0] if isinstance(vod_list, list) and vod_list else {}
    results = []
    for flag, play_title, play_id in parse_play_items(vod):
        if len(results) >= max_links:
            break
        try:
            played = http_json(api_url(api, extend, flag=flag, play=play_id), timeout=timeout)
        except Exception as exc:
            log(f"{site_name} / {play_title} 播放解析失败：{exc}")
            continue
        if not isinstance(played, dict):
            continue
        url = played.get("url")
        if not url:
            continue
        headers = extract_headers(
            search_headers,
            vod.get("headers"),
            vod.get("header"),
            played.get("headers"),
            played.get("header"),
        )
        item = {
            "source": site_name,
            "title": title,
            "vod_id": vod_id,
            "play_from": flag,
            "play_title": play_title,
            "play_id": play_id,
            "parse": played.get("parse", 0),
            "url": url,
            "headers": headers,
            "check": None,
        }
        # 需要二次解析的结果不算有效播放链接，直接丢弃
        if is_direct_link(item):
            results.append(item)
    return results


def build_source_candidates(items: list, keyword: str, source_name: str, api: str,
                            extend: str, response_headers: dict) -> list:
    """把单个源的搜索结果去重并按标题相关性排序。"""
    candidates = {}
    for item in items or []:
        if not isinstance(item, dict):
            continue
        vod_id = str(item.get("vod_id") or "")
        title = str(item.get("vod_name") or "")
        if not vod_id or not title:
            continue
        key = (title, vod_id)
        if key not in candidates:
            candidates[key] = {
                "source": source_name,
                "api": api,
                "extend": extend,
                "title": title,
                "vod_id": vod_id,
                "headers": extract_headers(
                    response_headers, item.get("headers"), item.get("header")
                ),
            }
    return sorted(candidates.values(), key=lambda value: candidate_sort_key(value["title"], keyword))


def collect_source_links(candidates: list, keyword: str, timeout: float, cap: int,
                         resolve_func=None) -> list:
    """按顺序解析一个源的候选，返回直链（最多 cap 条）。"""
    resolver = resolve_func or resolve_links
    links = []
    for candidate in candidates:
        if len(links) >= cap:
            break
        try:
            links.extend(resolver(
                candidate["source"], candidate["api"], candidate["vod_id"], candidate["title"],
                timeout, cap - len(links), candidate["headers"], candidate.get("extend", ""),
            ))
        except Exception as exc:
            log(f"{candidate['source']} / {candidate['title']} 取详情失败：{exc}")
    # 双保险：即使自定义 resolver 混入了待二次解析结果，也不会计入有效直链
    return [item for item in links if is_direct_link(item)]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="自动获取 drpys 影视资源的播放链接")
    parser.add_argument("keyword", help="资源名称关键词，例如：新闻联播")
    parser.add_argument("-s", "--source", action="append", help="限定源：源名/标题/接口中包含该文本；可重复或逗号分隔多个")
    parser.add_argument("--sub", action="append", help="订阅码：如 all/tv/pan；可重复或用逗号/斜杠分隔多个，按服务端订阅规则筛源")
    parser.add_argument("--host", help=f"服务地址，默认 {DEFAULT_HOST}")
    parser.add_argument("--pwd", help="API 密码，默认读环境变量或 .env")
    parser.add_argument("--admin-user", help="管理用户名，默认读 .env 的 API_AUTH_NAME")
    parser.add_argument("--admin-pass", help="管理密码，默认读 .env 的 API_AUTH_CODE")
    parser.add_argument("--env-file", help="指定 .env 文件路径")
    parser.add_argument("--max-sites", type=int, default=30, help="不指定源时最多搜索多少个源，0 表示全部，默认 30")
    parser.add_argument("--workers", type=int, default=8, help="并发搜索线程数，默认 8")
    parser.add_argument("--timeout", type=float, default=20.0, help="单次请求超时秒数，默认 20")
    parser.add_argument("--limit", type=int, default=5, help="最多从多少个源获取有效直链，默认 5；不足则继续遍历，直到达到该数量或搜完所有源")
    parser.add_argument("--max-links", type=int, default=20, help="最多输出多少个播放链接，默认 20")
    parser.add_argument("--check", action="store_true", help="对播放链接做轻量 HEAD/GET 可达性检查")
    parser.add_argument("--check-timeout", type=float, default=10.0, help="可达性检查超时秒数，默认 10")
    parser.add_argument("--only-ok", action="store_true", help="配合 --check，只输出检查通过的链接")
    parser.add_argument("--json", action="store_true", help="以 JSON 数组输出（日志仍写 stderr）")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if (args.timeout <= 0 or args.workers <= 0 or args.limit <= 0
            or args.max_links <= 0 or args.check_timeout <= 0):
        log("参数错误：timeout/workers/limit/max-links/check-timeout 必须大于 0")
        return 2
    if args.max_sites < 0:
        log("参数错误：max-sites 不能小于 0")
        return 2

    env_path = Path(args.env_file) if args.env_file else (PROJECT_ROOT / "drpy-node" / ".env")
    if not env_path.exists():
        env_path = PROJECT_ROOT / ".env"
    env = read_env_file(env_path)

    host = args.host or os.getenv("DRPYS_HOST") or DEFAULT_HOST
    pwd = args.pwd or os.getenv("DRPYS_API_PWD") or env.get("API_PWD") or ""
    admin_user = args.admin_user or os.getenv("DRPYS_ADMIN_USER") or env.get("API_AUTH_NAME") or "admin"
    admin_pass = args.admin_pass or os.getenv("DRPYS_ADMIN_PASS") or env.get("API_AUTH_CODE") or ""
    if not pwd:
        log("缺少 API 密码：请用 --pwd、DRPYS_API_PWD 或 .env 的 API_PWD 提供")
        return 2

    subs = parse_subs(args.sub)
    sites = []
    seen_sites = set()
    sub_codes = subs or [""]
    for sub in sub_codes:
        try:
            fetched = fetch_sites(host, pwd, admin_user, admin_pass, args.timeout, sub)
        except Exception as exc:
            if not sub:
                log(f"拉取源列表失败：{exc}")
                return 2
            log(f"订阅码 {sub} 拉取源列表失败：{exc}")
            continue
        for site in fetched:
            key = (site.get("api"), normalize_extend(site.get("ext")),
                   site.get("name"), site.get("key"))
            if key in seen_sites:
                continue
            seen_sites.add(key)
            sites.append(site)
        if sub:
            log(f"订阅码 {sub}：{len(fetched)} 个源")
    if subs and not sites:
        log(f"订阅码 {', '.join(subs)} 没有匹配到任何源")
        return 1
    if subs:
        log(f"订阅码合计 {len(sites)} 个源：{', '.join(subs)}")

    source_keys = parse_sources(args.source)
    if source_keys:
        sites = [
            site for site in sites
            if any(key in json.dumps(site, ensure_ascii=False).lower() for key in source_keys)
        ]
        log(f"指定源关键词：{', '.join(source_keys)}")
    else:
        sites = [site for site in sites if site.get("searchable")]
        if args.max_sites:
            sites = sites[:args.max_sites]
    if not sites:
        log("没有匹配的可用源，试试 --source 指定源名或调大 --max-sites")
        return 1

    log(f"将在 {len(sites)} 个源中搜索：{args.keyword}，目标 {args.limit} 个有效源")
    links = []
    success_sources = []
    searched = 0
    caps = link_caps(args.max_links, args.limit)

    # 按 /config 顺序分批并发搜索：达到目标有效源数就停止，不足则继续遍历。
    # 同批次内仍按配置顺序处理，保证服务端按可用度排好的优先级生效。
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        for start in range(0, len(sites), args.workers):
            batch = sites[start:start + args.workers]
            futures = [pool.submit(search_one, site, args.keyword, args.timeout) for site in batch]
            for future in futures:
                searched += 1
                source_name, api, extend, items, error, response_headers = future.result()
                if error:
                    log(f"{source_name} 搜索失败：{error}")
                candidates = build_source_candidates(
                    items, args.keyword, source_name, api, extend, response_headers
                )
                if not candidates:
                    continue

                success_index = len(success_sources)
                cap = caps[success_index] if success_index < len(caps) else 1
                remaining = args.max_links - len(links)
                # 即使输出额度用完，也解析 1 条来判断该源是否有效，但不再追加到结果里
                cap = min(cap, remaining) if remaining > 0 else 1
                source_links = collect_source_links(
                    candidates, args.keyword, args.timeout, cap
                )
                if not source_links:
                    continue

                success_sources.append(source_name)
                added = source_links[:max(0, args.max_links - len(links))]
                links.extend(added)
                log(f"已从第 {len(success_sources)} 个有效源取到直链：{source_name}（{len(added)} 条）")
                if len(success_sources) >= args.limit:
                    break
            if len(success_sources) >= args.limit:
                break

    if len(success_sources) >= args.limit:
        log(f"已达到目标：{len(success_sources)} 个有效源，停止搜索")
    else:
        log(f"已遍历 {searched} 个源，获得 {len(success_sources)} 个有效源")
    if not links:
        log("搜索到了资源，但没有拿到可直接播放的链接（可能是源失效或需要二次解析）")
        return 1

    # 只把本轮产出直链（parse=0）的源上报给服务端计数；需要二次解析的源视为无效。
    # 上报失败不影响本次结果展示。
    report_sources = sorted(set(success_sources))
    try:
        report_source_usage(host, report_sources, args.timeout, (admin_user, admin_pass))
    except Exception as exc:
        log(f"上报源可用度失败（不影响本次搜索）：{exc}")

    if args.check:
        checked_sources = check_links_by_source(links, args.check_timeout)
        log(f"已检查 {checked_sources} 个源的代表链接（同源链接复用检查结果）")
        if args.only_ok:
            links = [item for item in links if item["check"]["ok"] is True]
            if not links:
                log("没有检查通过的播放链接")
                return 1

    if args.json:
        print(json.dumps(links, ensure_ascii=False, indent=2))
    else:
        print(f"关键词：{args.keyword}，共 {len(links)} 个播放链接，来自 {len(success_sources)} 个有效源\n")
        for index, item in enumerate(links, 1):
            print(f"{index}. [{item['source']}] {item['title']}")
            print(f"   ID：{item['vod_id']}")
            print(f"   线路：{item['play_from'] or '-'} / 分集：{item['play_title']}")
            print(f"   地址：{item['url']}")
            if item.get("headers"):
                print(f"   请求头：{json.dumps(item['headers'], ensure_ascii=False)}")
            if item.get("check") is not None:
                check = item["check"]
                if check["status"] is not None:
                    print(f"   可用性：HTTP {check['status']}（{check['ms']}ms，{'通过' if check['ok'] else '失败'}）")
                else:
                    print(f"   可用性：{check['error'] or '失败'}")
            print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
