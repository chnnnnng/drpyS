#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""get_play_url.py 纯函数最小测试（无第三方依赖）。"""

import importlib.util
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

MODULE_PATH = Path(__file__).with_name("get_play_url.py")
spec = importlib.util.spec_from_file_location("get_play_url", MODULE_PATH)
get_play_url = importlib.util.module_from_spec(spec)
spec.loader.exec_module(get_play_url)


class FakeResponse:
    """模拟 urlopen 的响应上下文。"""

    def __init__(self, status=200, body=b"ok"):
        self.status = status
        self.body = body

    def read(self, size=-1):
        return self.body if size < 0 else self.body[:size]

    def getcode(self):
        return self.status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class GetPlayUrlTest(unittest.TestCase):
    def test_with_params_escapes_chinese_path_and_merges_query(self):
        url = get_play_url.with_params("http://127.0.0.1:5757/api/央视频?pwd=p", wd="新闻", flag="A&B")
        parts = urlsplit(url)
        self.assertTrue(url.isascii(), url)
        self.assertEqual(parts.path, "/api/%E5%A4%AE%E8%A7%86%E9%A2%91")
        query = parse_qs(parts.query)
        self.assertEqual(query["pwd"], ["p"])
        self.assertEqual(query["wd"], ["新闻"])
        self.assertEqual(query["flag"], ["A&B"])

    def test_parse_play_items_splits_flags_and_episodes(self):
        vod = {
            "vod_play_from": "线路A$$$线路B",
            "vod_play_url": "第1集$id1#第2集$id2$$$高清$id3",
        }
        self.assertEqual(
            get_play_url.parse_play_items(vod),
            [("线路A", "第1集", "id1"), ("线路A", "第2集", "id2"), ("线路B", "高清", "id3")],
        )

    def test_title_score_prefers_exact_match(self):
        self.assertLess(
            get_play_url.title_score("庆余年", "庆余年"),
            get_play_url.title_score("庆余年 第一季", "庆余年"),
        )
        self.assertLess(
            get_play_url.title_score("庆余年 第一季", "庆余年"),
            get_play_url.title_score("某剧", "庆余年"),
        )

    def test_title_score_normalizes_punctuation_and_chinese_numeral(self):
        keyword = "风骚律师第5季"
        self.assertEqual(get_play_url.title_score("风骚律师: 第5季", keyword), 0)
        self.assertEqual(get_play_url.title_score("风骚律师 第五季", keyword), 0)
        self.assertEqual(get_play_url.title_score("风骚律师第5季", keyword), 0)
        self.assertEqual(get_play_url.title_score("风骚女子", keyword), 3)
        self.assertEqual(
            get_play_url.normalize_title("风骚律师: 第5季"),
            get_play_url.normalize_title(keyword),
        )

    def test_candidate_sort_key_ranks_relevant_title_before_short_irrelevant_one(self):
        keyword = "风骚律师第5季"
        titles = [
            "荐片[优](DS)|风骚女子",
            "阅读助手 ᵈᶻ[书](PHP)|潮骚",
            "4K影视[优](DS)|风骚律师: 第5季",
            "荐片[优](DS)|风骚律师 第一季",
        ]
        ordered = sorted(titles, key=lambda value: get_play_url.candidate_sort_key(
            value.split("|", 1)[1], keyword
        ))
        self.assertIn("4K影视", ordered[0])
        self.assertLess(ordered.index(titles[2]), ordered.index(titles[3]))
        self.assertLess(ordered.index(titles[2]), ordered.index(titles[0]))

    def test_link_caps_spread_quota_across_sources(self):
        self.assertEqual(get_play_url.link_caps(20, 5), [4, 4, 4, 4, 4])
        self.assertEqual(get_play_url.link_caps(5, 8), [1, 1, 1, 1, 1])
        self.assertEqual(get_play_url.link_caps(20, 6), [4, 4, 3, 3, 3, 3])
        self.assertEqual(get_play_url.link_caps(20, 0), [])

    def test_read_env_file_handles_spaces_and_quotes(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text("# 注释\nAPI_PWD = 'unit-test-pwd'\nAPI_AUTH_NAME=admin\n", encoding="utf-8")
            env = get_play_url.read_env_file(path)
        self.assertEqual(env["API_PWD"], "unit-test-pwd")
        self.assertEqual(env["API_AUTH_NAME"], "admin")

    def test_extract_headers_merges_dict_and_json_string(self):
        value = get_play_url.extract_headers(
            {"User-Agent": "搜索头", "A": "1"},
            '{"B": 2, "A": "来自详情"}',
            {"A": "播放头"},
        )
        self.assertEqual(value, {"User-Agent": "搜索头", "A": "播放头", "B": 2})

    def test_api_url_includes_extend_for_template_sites(self):
        url = get_play_url.api_url(
            "http://127.0.0.1:5757/api/Emby%5B%E4%BC%98%5D?pwd=p",
            "H4sIAAAAAAAAAB==",
            wd="关键词",
        )
        query = parse_qs(urlsplit(url).query)
        self.assertEqual(query["pwd"], ["p"])
        self.assertEqual(query["wd"], ["关键词"])
        self.assertEqual(query["extend"], ["H4sIAAAAAAAAAB=="])

    def test_parse_sources_supports_repeat_and_comma(self):
        values = get_play_url.parse_sources(["央视频", "央视大全,央视频", " BBC "])
        self.assertEqual(values, ["央视频", "央视大全", "bbc"])

    def test_parse_subs_preserves_case_and_splits_slash(self):
        values = get_play_url.parse_subs(["tv", "pan,tv", " Pan ", "all/tv/pan"])
        self.assertEqual(values, ["tv", "pan", "Pan", "all"])

    def test_normalize_extend_serializes_dict(self):
        ext = {"host": "https://example.com", "key": "abc"}
        self.assertEqual(
            get_play_url.normalize_extend(ext),
            '{"host": "https://example.com", "key": "abc"}',
        )
        self.assertEqual(get_play_url.normalize_extend("H4sIAAAAAAAAAB=="), "H4sIAAAAAAAAAB==")

    def test_fetch_sites_passes_sub_to_config(self):
        original = get_play_url.http_json
        seen = []

        def fake_http_json(url, *, timeout, admin_auth=None):
            seen.append((url, admin_auth, timeout))
            return {"sites": [{"api": "http://api", "name": "源"}]}

        get_play_url.http_json = fake_http_json
        try:
            sites = get_play_url.fetch_sites(
                "http://host/", "pwd", "admin", "pass", 1, "tv"
            )
        finally:
            get_play_url.http_json = original

        self.assertEqual(len(sites), 1)
        url, admin_auth, timeout = seen[0]
        query = parse_qs(urlsplit(url).query)
        self.assertEqual(query["pwd"], ["pwd"])
        self.assertEqual(query["sub"], ["tv"])
        self.assertEqual(admin_auth, ("admin", "pass"))
        self.assertEqual(timeout, 1)

    def test_build_parser_accepts_repeated_source_and_sub(self):
        args = get_play_url.build_parser().parse_args([
            "庆余年", "-s", "央视频", "--source", "央视大全,咪咕",
            "--sub", "tv", "--sub", "pan,all", "--check",
        ])
        self.assertEqual(args.source, ["央视频", "央视大全,咪咕"])
        self.assertEqual(args.sub, ["tv", "pan,all"])
        self.assertTrue(args.check)
        self.assertFalse(args.only_ok)

    def test_check_link_falls_back_to_get_and_sends_headers(self):
        calls = []
        original = get_play_url.urlopen

        def fake_urlopen(request, timeout):
            calls.append({
                "method": request.get_method(),
                "url": request.full_url,
                "headers": {key.lower(): value for key, value in request.header_items()},
                "timeout": timeout,
            })
            if request.get_method() == "HEAD":
                raise get_play_url.HTTPError(request.full_url, 405, "No HEAD", {}, None)
            return FakeResponse(status=206)

        get_play_url.urlopen = fake_urlopen
        try:
            result = get_play_url.check_link("http://example.com/a.m3u8", {"X-Token": "abc"}, 3)
        finally:
            get_play_url.urlopen = original

        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], 206)
        self.assertEqual([call["method"] for call in calls], ["HEAD", "GET"])
        self.assertEqual(calls[1]["headers"]["x-token"], "abc")
        self.assertEqual(calls[1]["timeout"], 3)

    def test_check_link_retries_without_api_key_when_emby_token_present(self):
        calls = []
        original = get_play_url.urlopen

        def fake_urlopen(request, timeout):
            calls.append({
                "method": request.get_method(),
                "url": request.full_url,
                "headers": {key.lower(): value for key, value in request.header_items()},
            })
            if request.get_method() == "HEAD":
                raise get_play_url.HTTPError(request.full_url, 405, "No HEAD", {}, None)
            if "api_key=" in request.full_url:
                raise get_play_url.HTTPError(request.full_url, 403, "Forbidden", {}, None)
            return FakeResponse(status=206)

        get_play_url.urlopen = fake_urlopen
        try:
            result = get_play_url.check_link(
                "http://example.com/stream?api_key=secret&Static=true",
                {"X-Emby-Token": "token123"}, 3,
            )
        finally:
            get_play_url.urlopen = original

        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], 206)
        get_urls = [call["url"] for call in calls if call["method"] == "GET"]
        self.assertEqual(len(get_urls), 2)
        self.assertIn("api_key=secret", get_urls[0])
        self.assertNotIn("api_key", get_urls[1])
        self.assertIn("Static=true", get_urls[1])
        self.assertEqual(calls[-1]["headers"]["x-emby-token"], "token123")

    def test_check_link_keeps_403_status_without_emby_token(self):
        calls = []
        original = get_play_url.urlopen

        def fake_urlopen(request, timeout):
            calls.append(request.full_url)
            raise get_play_url.HTTPError(request.full_url, 403, "Forbidden", {}, None)

        get_play_url.urlopen = fake_urlopen
        try:
            result = get_play_url.check_link(
                "http://example.com/stream?api_key=secret", {"X-Token": "abc"}, 3,
            )
        finally:
            get_play_url.urlopen = original

        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], 403)
        self.assertEqual(result["error"], "HTTP 403")
        # 没有 Emby 鉴权头时不应去掉 api_key 重试，只有 HEAD + GET 两次请求
        self.assertEqual(len(calls), 2)

    def test_strip_query_param_is_case_insensitive_and_noop_without_param(self):
        url = "http://example.com/stream?API_KEY=secret&Static=true"
        self.assertEqual(
            get_play_url._strip_query_param(url, "api_key"),
            "http://example.com/stream?Static=true",
        )
        self.assertEqual(
            get_play_url._strip_query_param("http://example.com/a?x=1", "api_key"),
            "http://example.com/a?x=1",
        )

    def test_collect_source_links_keeps_direct_only_and_respects_cap(self):
        def fake_resolve(name, api, vod_id, title, timeout, cap, headers, extend):
            return [
                {"source": name, "url": "http://a/1.m3u8", "parse": 0},
                {"source": name, "url": "http://a/2.m3u8", "parse": 1},
            ][:cap]

        candidates = get_play_url.build_source_candidates(
            [{"vod_id": "v1", "vod_name": "风骚律师第5季"}],
            "风骚律师第5季", "源A", "http://api", "", {},
        )
        links = get_play_url.collect_source_links(
            candidates, "风骚律师第5季", 5, 1, resolve_func=fake_resolve
        )
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]["url"], "http://a/1.m3u8")
        self.assertEqual(links[0]["parse"], 0)

    def test_build_source_candidates_sorts_by_title_relevance(self):
        candidates = get_play_url.build_source_candidates(
            [
                {"vod_id": "v1", "vod_name": "风骚女子"},
                {"vod_id": "v2", "vod_name": "风骚律师第5季"},
            ],
            "风骚律师第5季", "源A", "http://api", "", {},
        )
        self.assertEqual([item["vod_id"] for item in candidates], ["v2", "v1"])

    def test_is_direct_link_excludes_parse_required_results(self):
        self.assertTrue(get_play_url.is_direct_link({"url": "http://a/1.m3u8", "parse": 0}))
        self.assertTrue(get_play_url.is_direct_link({"url": "http://a/1.m3u8", "parse": "0"}))
        self.assertTrue(get_play_url.is_direct_link({"url": "http://a/1.m3u8"}))
        self.assertFalse(get_play_url.is_direct_link({"url": "http://a/1.m3u8", "parse": 1}))
        self.assertFalse(get_play_url.is_direct_link({"url": "http://a/1.m3u8", "parse": "1"}))
        self.assertFalse(get_play_url.is_direct_link({"parse": 0}))

    def test_check_links_by_source_checks_only_one_per_source(self):
        calls = []

        def fake_check(url, headers, timeout):
            calls.append((url, headers, timeout))
            return {"ok": url.startswith("http://a"), "status": 200, "error": None, "ms": 1}

        links = [
            {"source": "源A", "url": "http://a/1.m3u8", "headers": {"A": "1"}},
            {"source": "源A", "url": "http://a/2.m3u8", "headers": {"A": "2"}},
            {"source": "源B", "url": "http://b/1.m3u8", "headers": {"B": "1"}},
        ]
        count = get_play_url.check_links_by_source(links, 7, check_func=fake_check)

        self.assertEqual(count, 2)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], ("http://a/1.m3u8", {"A": "1"}, 7))
        self.assertEqual(calls[1], ("http://b/1.m3u8", {"B": "1"}, 7))
        self.assertEqual(links[0]["check"], links[1]["check"])
        self.assertTrue(links[0]["check"]["ok"])
        self.assertFalse(links[2]["check"]["ok"])
        links[1]["check"]["ok"] = False
        self.assertTrue(links[0]["check"]["ok"])

    def test_search_one_sends_extend_and_keeps_response_headers(self):
        original = get_play_url.http_json
        seen_urls = []

        def fake_http_json(url, *, timeout, admin_auth=None):
            seen_urls.append(url)
            return {
                "headers": {"Top": "v"},
                "list": [{"vod_id": "1", "vod_name": "关键词"}],
            }

        get_play_url.http_json = fake_http_json
        try:
            result = get_play_url.search_one(
                {"api": "http://api", "name": "源", "ext": "GZIPext"}, "关键词", 1
            )
        finally:
            get_play_url.http_json = original

        self.assertEqual(result[2], "GZIPext")
        self.assertEqual(result[3][0]["vod_id"], "1")
        self.assertEqual(result[5], {"Top": "v"})
        self.assertEqual(parse_qs(urlsplit(seen_urls[0]).query)["extend"], ["GZIPext"])

    def test_resolve_links_keeps_headers_from_all_stages(self):
        original = get_play_url.http_json
        seen_urls = []

        def fake_http_json(url, *, timeout, admin_auth=None):
            seen_urls.append(url)
            query = parse_qs(urlsplit(url).query)
            if query.get("ac") == ["detail"]:
                return {"list": [{
                    "vod_play_from": "线路A",
                    "vod_play_url": "第1集$id1",
                    "headers": {"H1": "v1"},
                    "header": {"H2": "v2"},
                }]}
            return {"url": "http://example.com/a.m3u8", "headers": {"H3": "v3"}}

        get_play_url.http_json = fake_http_json
        try:
            links = get_play_url.resolve_links(
                "测试源", "http://api", "vid", "标题", 1, 5, {"S": "search"}, "GZIPext"
            )
        finally:
            get_play_url.http_json = original

        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]["headers"], {
            "S": "search", "H1": "v1", "H2": "v2", "H3": "v3",
        })
        self.assertTrue(all(
            parse_qs(urlsplit(url).query).get("extend") == ["GZIPext"] for url in seen_urls
        ))


if __name__ == "__main__":
    unittest.main()
