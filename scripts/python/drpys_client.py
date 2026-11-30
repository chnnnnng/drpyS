#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""drpys Python 工具共用客户端：dotenv 读取、日志、URL 拼装与 JSON 请求。"""

import base64
import json
import re
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_HOST = "http://127.0.0.1:5757"


class HttpJsonError(RuntimeError):
    """JSON 请求失败；保留 status/body/data 供调用方区分 409、业务错误等。"""

    def __init__(self, message, status=None, body="", data=None):
        super().__init__(message)
        self.status = status
        self.body = body
        self.data = data


def log(message: str) -> None:
    """日志统一写 stderr，保证 --json 输出是纯 JSON。"""
    print(f"[drpys] {message}", file=sys.stderr)


def read_env_file(path: Path) -> dict:
    """简单解析 dotenv（支持 KEY = value 等号带空格和单双引号）。"""
    result = {}
    if not path or not path.exists():
        return result
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        log(f"读取 {path} 失败：{exc}")
        return result
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$", line)
        if not match:
            continue
        key, value = match.groups()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        result[key] = value
    return result


def safe_url(url: str) -> str:
    """去掉 query，避免日志里泄漏 pwd。"""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", parts.fragment))


def with_params(url: str, **params) -> str:
    """在已有 query（通常已带 pwd）上合并参数。"""
    parts = urlsplit(url)
    pairs = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in params]
    pairs.extend((k, str(v)) for k, v in params.items())
    # 中文源名在路径里必须先转义，否则 urllib 会按 ascii 编码报错；保留已有的 % 转义。
    path = quote(parts.path, safe="/%")
    return urlunsplit((parts.scheme, parts.netloc, path, urlencode(pairs), parts.fragment))


def report_source_usage(host: str, sources, timeout: float, admin_auth=None) -> dict:
    """上报本轮搜索成功取到播放链接的源；失败由调用方降级处理。"""
    unique = []
    for value in sources or []:
        name = str(value or "").strip()
        if name and name not in unique:
            unique.append(name)
    url = host.rstrip("/") + "/api/admin/source-usage/increment"
    return http_json(
        url, timeout=timeout, method="POST", body={"sources": unique}, admin_auth=admin_auth
    )


def http_json(url: str, *, timeout: float, method: str = "GET", body=None, admin_auth=None):
    """GET/POST 一个 JSON 接口；admin_auth 为 (user, password) 时加 Basic 头。"""
    headers = {
        "User-Agent": "drpys-python-client/1.0",
        "Accept": "application/json",
    }
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json;charset=utf-8"
    if admin_auth:
        token = base64.b64encode(f"{admin_auth[0]}:{admin_auth[1]}".encode("utf-8")).decode("ascii")
        headers["Authorization"] = f"Basic {token}"
    request = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except HTTPError as exc:
        raw = exc.read()
        text = raw.decode("utf-8", "replace")[:500]
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            parsed = None
        raise HttpJsonError(
            f"HTTP {exc.code} {safe_url(url)}：{text}",
            status=exc.code, body=text, data=parsed,
        ) from exc
    except URLError as exc:
        raise HttpJsonError(f"请求失败 {safe_url(url)}：{exc.reason}") from exc
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HttpJsonError(f"响应不是 JSON {safe_url(url)}：{exc}") from exc
