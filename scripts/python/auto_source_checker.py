#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
批量检测 drpys 源可用性，并自动启用可用源、停用失效源。

调用链：
  GET  /api/admin/sources                → 枚举全部源与当前停用清单
  POST /api/admin/sources/verify-flow    → 逐个真实走首页/分类/详情/搜索链路
  POST /api/admin/sources/enabled        → 批量启用 healthy/partial、停用 dead

注意：verify-flow 服务端单飞互斥，必须顺序调用；脚本内置 409 退避重试。
专用源（如 push_agent）不适用标准协议链路，会跳过检测且不改动其启用状态。

用法示例：
  python scripts/python/auto_source_checker.py --dry-run
  python scripts/python/auto_source_checker.py --engine js --limit 20 --json
  python scripts/python/auto_source_checker.py --strict --report data/auto-source-checker/report.json

退出码：0=检测完成，1=运行中出现致命错误，2=参数/凭据错误。
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

try:  # 作为 scripts.python.auto_source_checker 导入时用相对导入；直接执行脚本时平铺导入
    from .drpys_client import (
        DEFAULT_HOST, PROJECT_ROOT, HttpJsonError, http_json, log, read_env_file,
    )
except ImportError:  # pragma: no cover - 直接运行脚本的入口分支
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from drpys_client import (
        DEFAULT_HOST, PROJECT_ROOT, HttpJsonError, http_json, log, read_env_file,
    )

# 与 utils/sourceState.js 的 SOURCE_ENGINES 保持一致
ENGINE_DIRS = {
    "js": "spider/js",
    "dr2": "spider/js_dr2",
    "catvod": "spider/catvod",
    "php": "spider/php",
    "py": "spider/py",
}
USABLE_VERDICTS = {"healthy", "partial"}

# 专用源（非标准协议）：它们只接受 ac=vod&ids=<分享链接> 这类专用入口，
# 标准「首页/分类/详情/搜索」链路对它不成立，流程验证会误判为 partial，
# 在 --strict 下被停用。push_agent 是网盘推送代理，被停用会导致 push:// 分享链接
# 无法解析成播放直链，因此这里直接跳过检测：不验证，也不改动其启用状态。
# 值为源文件名去扩展名后的模块名。
NEVER_VERIFY = {"push_agent"}


def is_never_verify(source: dict) -> bool:
    """纯函数：是否为不参与流程检测的专用源（按文件名去扩展名判断）。"""
    name = str((source or {}).get("name") or "")
    return Path(name).stem in NEVER_VERIFY


def partition_never_verify(sources: list) -> tuple:
    """拆分为 (待检测, 跳过)。

    跳过项生成统一的 skipped 结果，既让报告可见，也保证 plan_changes 不会改动它。
    """
    pending, skipped = [], []
    for source in sources:
        if is_never_verify(source):
            skipped.append({
                "path": source["path"], "engine": source["engine"],
                "name": source["name"], "verdict": "skipped",
                "okSteps": 0, "totalSteps": 4, "costMs": None,
                "error": "专用源不参与流程检测，保持现有启用状态", "change": None,
            })
        else:
            pending.append(source)
    return pending, skipped


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="批量检测 drpys 源并自动启用可用源、停用失效源")
    parser.add_argument("--host", help=f"服务地址，默认 {DEFAULT_HOST}")
    parser.add_argument("--admin-user", help="管理用户名，默认读 .env 的 API_AUTH_NAME")
    parser.add_argument("--admin-pass", help="管理密码，默认读 .env 的 API_AUTH_CODE")
    parser.add_argument("--env-file", help="指定 .env 文件路径")
    parser.add_argument("--engine", help="只检测指定引擎，逗号分隔：js,dr2,catvod,php,py；默认全部")
    parser.add_argument("--limit", type=int, default=0, help="最多检测多少个源，0 表示全部")
    parser.add_argument("--timeout-ms", type=int, default=10000, help="verify-flow 每步超时毫秒，默认 10000")
    parser.add_argument("--search-keyword", default="爱", help="流程验证使用的搜索关键词，默认「爱」")
    parser.add_argument("--verify-play", action="store_true", help="额外验证播放解析（不计入 verdict）")
    parser.add_argument("--strict", action="store_true", help="严格模式：partial 也视为不可用并停用")
    parser.add_argument("--dry-run", action="store_true", help="只检测并生成报告，不修改源启用状态")
    parser.add_argument("--retry", type=int, default=3, help="遇到 verify-flow 并发互斥(409)时的重试次数")
    parser.add_argument("--report", help="报告 JSON 输出路径")
    parser.add_argument("--json", action="store_true", help="stdout 仅输出 JSON 报告（日志仍写 stderr）")
    return parser


def load_credentials(args):
    """返回 (host, (admin_user, admin_pass))；缺管理密码返回 None。"""
    env_path = Path(args.env_file) if args.env_file else (PROJECT_ROOT / "drpy-node" / ".env")
    if not env_path.exists():
        env_path = PROJECT_ROOT / ".env"
    env = read_env_file(env_path)
    host = args.host or os.getenv("DRPYS_HOST") or DEFAULT_HOST
    admin_user = args.admin_user or os.getenv("DRPYS_ADMIN_USER") or env.get("API_AUTH_NAME") or "admin"
    admin_pass = args.admin_pass or os.getenv("DRPYS_ADMIN_PASS") or env.get("API_AUTH_CODE") or ""
    if not admin_pass:
        log("缺少管理密码：请用 --admin-pass、DRPYS_ADMIN_PASS 或 .env 的 API_AUTH_CODE 提供")
        return None
    return host, (admin_user, admin_pass)


def admin_json(host: str, auth: tuple, path: str, *, timeout: float,
               body: dict = None) -> dict:
    """调用管理 API；POST 传 body，GET 不传。"""
    url = host.rstrip("/") + path
    return http_json(
        url,
        timeout=timeout,
        method="POST" if body is not None else "GET",
        body=body,
        admin_auth=auth,
    )


def parse_engine_filter(raw: str) -> set:
    """--engine 逗号分隔；空值表示全部。未知引擎忽略并提示。"""
    if not raw:
        return set()
    wanted = {item.strip().lower() for item in raw.split(",") if item.strip()}
    unknown = wanted - set(ENGINE_DIRS)
    if unknown:
        log(f"忽略未知引擎：{', '.join(sorted(unknown))}")
    return wanted & set(ENGINE_DIRS)


def list_sources(host: str, auth: tuple, timeout: float, engines: set) -> tuple:
    """返回 (sources, disabled)；sources 项含 path/engine/name。"""
    data = admin_json(host, auth, "/api/admin/sources", timeout=timeout)
    if not isinstance(data, dict):
        raise RuntimeError("/api/admin/sources 返回格式不正确")
    sources = []
    for engine, dirname in ENGINE_DIRS.items():
        if engines and engine not in engines:
            continue
        for name in (data.get(engine) or []):
            if isinstance(name, str) and name and not name.startswith("_"):
                sources.append({"path": f"{dirname}/{name}", "engine": engine, "name": name})
    disabled = set(item for item in (data.get("disabled") or []) if isinstance(item, str))
    return sources, disabled


def is_usable(verdict: str, strict: bool = False) -> bool:
    """healthy 始终可用；partial 默认可用，严格模式下视为不可用。"""
    return verdict == "healthy" or (verdict == "partial" and not strict)


def verify_source(host: str, auth: tuple, source: dict, options: dict,
                  timeout: float, retry: int, sleep_func=time.sleep) -> dict:
    """顺序验证单个源；返回统一结构，失败不中断整批。"""
    payload = {"path": source["path"], "options": options}
    result = {
        "path": source["path"], "engine": source["engine"], "name": source["name"],
        "verdict": "skipped", "okSteps": 0, "totalSteps": 4,
        "costMs": None, "error": None, "change": None,
    }
    for attempt in range(retry + 1):
        try:
            resp = admin_json(
                host, auth, "/api/admin/sources/verify-flow",
                timeout=timeout, body=payload,
            )
        except HttpJsonError as exc:
            if exc.status == 409 and attempt < retry:
                delay = 2 * (attempt + 1)
                log(f"{source['path']} 遇到并发验证，{delay}s 后重试（{attempt + 1}/{retry}）")
                sleep_func(delay)
                continue
            detail = exc.data.get("error") if isinstance(exc.data, dict) else None
            result["error"] = detail or str(exc)
            return result
        except Exception as exc:
            result["error"] = str(exc)
            return result

        data = resp.get("data") if isinstance(resp, dict) and resp.get("success") else None
        if not isinstance(data, dict):
            result["error"] = (resp or {}).get("error") if isinstance(resp, dict) else "响应格式不正确"
            return result
        result.update({
            "verdict": data.get("verdict") or "unknown",
            "okSteps": data.get("okSteps", 0),
            "totalSteps": data.get("totalSteps", 4),
            "costMs": data.get("costMs"),
        })
        return result
    return result


def plan_changes(results: list, disabled: set, strict: bool = False) -> tuple:
    """根据 verdict 与当前停用状态计算待启用/待停用路径，并回填 change。"""
    enable, disable = [], []
    for item in results:
        verdict = item.get("verdict")
        if verdict == "skipped":
            continue
        if is_usable(verdict, strict):
            if item["path"] in disabled:
                enable.append(item["path"])
                item["change"] = "enable"
        elif verdict == "dead" or (verdict == "partial" and strict):
            # 严格模式下 partial 也视为不可用，需要一并停用
            if item["path"] not in disabled:
                disable.append(item["path"])
                item["change"] = "disable"
    return enable, disable


def apply_changes(host: str, auth: tuple, paths: list, enabled: bool,
                  timeout: float, chunk_size: int = 200) -> tuple:
    """分批调用 sources/enabled；返回 (updated, skipped)。"""
    updated, skipped = 0, []
    for index in range(0, len(paths), chunk_size):
        chunk = paths[index:index + chunk_size]
        resp = admin_json(
            host, auth, "/api/admin/sources/enabled",
            timeout=timeout, body={"paths": chunk, "enabled": enabled},
        )
        data = resp.get("data") if isinstance(resp, dict) and resp.get("success") else {}
        updated += int((data or {}).get("updated") or 0)
        skipped.extend((data or {}).get("skipped") or [])
    return updated, skipped


def write_report(path: str, report: dict) -> None:
    """落盘报告 JSON；父目录不存在时自动创建。"""
    report_path = Path(path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def main() -> int:
    args = build_parser().parse_args()
    if args.limit < 0 or args.retry < 0:
        log("参数错误：limit/retry 不能小于 0")
        return 2
    timeout_ms = min(max(args.timeout_ms, 3000), 30000)
    # verify-flow 最多 4 步串行，每步独立超时；HTTP 客户端超时要覆盖整条链路
    timeout = max(30.0, (timeout_ms * 5) / 1000 + 10)

    credentials = load_credentials(args)
    if not credentials:
        return 2
    host, auth = credentials
    engines = parse_engine_filter(args.engine)

    started = time.monotonic()
    try:
        sources, disabled = list_sources(host, auth, timeout, engines)
    except Exception as exc:
        log(f"拉取源列表失败：{exc}")
        return 1
    sources, never_verified = partition_never_verify(sources)
    if args.limit:
        sources = sources[:args.limit]
    total = len(sources)
    log(f"待检测 {total} 个源（已停用 {len(disabled)} 个，超时 {timeout_ms}ms/步）"
        + (f"，跳过 {len(never_verified)} 个专用源" if never_verified else ""))

    options = {
        "searchKeyword": args.search_keyword,
        "perStepTimeoutMs": timeout_ms,
        "verifyPlay": bool(args.verify_play),
    }
    results = []
    for index, source in enumerate(sources, 1):
        item = verify_source(host, auth, source, options, timeout, args.retry)
        results.append(item)
        log(f"进度 {index}/{total} {item['verdict']} {item['path']}"
            + (f"（{item['error']}）" if item["error"] else ""))
    # 专用源（如 push_agent）不参与流程检测，报告里以 skipped 呈现且不改动启用状态
    for item in never_verified:
        log(f"跳过 {item['path']}（{item['error']}）")
    results.extend(never_verified)

    enable_paths, disable_paths = plan_changes(results, disabled, args.strict)
    changed = {"enabled": 0, "disabled": 0, "skippedPaths": []}
    if args.dry_run:
        for item in results:
            if item["change"]:
                changed[item["change"]] += 1
        log(f"试运行：将启用 {len(enable_paths)} 个、停用 {len(disable_paths)} 个源")
    else:
        if enable_paths:
            updated, skipped = apply_changes(host, auth, enable_paths, True, timeout)
            changed["enabled"] = updated
            changed["skippedPaths"].extend(skipped)
            log(f"已启用 {updated} 个源")
        if disable_paths:
            updated, skipped = apply_changes(host, auth, disable_paths, False, timeout)
            changed["disabled"] = updated
            changed["skippedPaths"].extend(skipped)
            log(f"已停用 {updated} 个源")

    verdicts = {"healthy": 0, "partial": 0, "dead": 0, "skipped": 0, "unknown": 0}
    for item in results:
        key = item["verdict"] if item["verdict"] in verdicts else "unknown"
        verdicts[key] += 1
    report = {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "elapsedMs": int((time.monotonic() - started) * 1000),
        "host": host,
        "options": {
            "engine": args.engine or "all",
            "limit": args.limit,
            "timeoutMs": timeout_ms,
            "searchKeyword": args.search_keyword,
            "verifyPlay": bool(args.verify_play),
            "strict": bool(args.strict),
            "dryRun": bool(args.dry_run),
        },
        "total": total,
        "verdicts": verdicts,
        "changed": changed,
        "sources": results,
    }
    if args.report:
        write_report(args.report, report)
        log(f"报告已保存：{args.report}")
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        print(f"检测完成：{total} 个源；" + "、".join(f"{k}={v}" for k, v in verdicts.items()))
        print(f"已启用 {changed['enabled']} 个、停用 {changed['disabled']} 个")
    return 0


if __name__ == "__main__":
    sys.exit(main())
