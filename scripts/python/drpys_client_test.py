import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from scripts.python import drpys_client


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class DrpysClientTest(unittest.TestCase):
    def test_read_env_file_handles_spaces_and_quotes(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text("# 注释\nAPI_PWD = 'unit-test-pwd'\nAPI_AUTH_NAME=admin\n", encoding="utf-8")
            env = drpys_client.read_env_file(path)
        self.assertEqual(env["API_PWD"], "unit-test-pwd")
        self.assertEqual(env["API_AUTH_NAME"], "admin")

    def test_with_params_escapes_chinese_path_and_merges_query(self):
        url = drpys_client.with_params(
            "http://host/api/央视频?pwd=p&keep=1", wd="新闻联播", pwd="new"
        )
        parts = urlsplit(url)
        self.assertEqual(parts.path, "/api/%E5%A4%AE%E8%A7%86%E9%A2%91")
        query = parse_qs(parts.query)
        self.assertEqual(query["pwd"], ["new"])
        self.assertEqual(query["keep"], ["1"])
        self.assertEqual(query["wd"], ["新闻联播"])

    def test_http_json_get_sends_admin_basic_auth(self):
        seen = {}
        original = drpys_client.urlopen

        def fake_urlopen(request, timeout):
            seen["url"] = request.full_url
            seen["headers"] = request.headers
            seen["timeout"] = timeout
            return FakeResponse(b'{"ok": true}')

        drpys_client.urlopen = fake_urlopen
        try:
            data = drpys_client.http_json(
                "http://host/api/admin/sources", timeout=3,
                admin_auth=("admin", "pass"),
            )
        finally:
            drpys_client.urlopen = original
        self.assertEqual(data, {"ok": True})
        self.assertEqual(seen["timeout"], 3)
        self.assertIn("authorization", {k.lower() for k in seen["headers"]})

    def test_http_json_post_serializes_body(self):
        seen = {}
        original = drpys_client.urlopen

        def fake_urlopen(request, timeout):
            seen["method"] = request.get_method()
            seen["data"] = request.data
            seen["content_type"] = request.headers.get("Content-type")
            return FakeResponse(b'{"success": true}')

        drpys_client.urlopen = fake_urlopen
        try:
            data = drpys_client.http_json(
                "http://host/api/admin/sources/enabled", timeout=3,
                method="POST", body={"paths": ["spider/js/a.js"], "enabled": False},
            )
        finally:
            drpys_client.urlopen = original
        self.assertEqual(data, {"success": True})
        self.assertEqual(seen["method"], "POST")
        self.assertIn(b"spider/js/a.js", seen["data"])
        self.assertIn("application/json", seen["content_type"])

    def test_report_source_usage_posts_unique_sources_with_admin_auth(self):
        seen = {}
        original = drpys_client.urlopen

        def fake_urlopen(request, timeout):
            seen["url"] = request.full_url
            seen["method"] = request.get_method()
            seen["data"] = request.data
            seen["auth"] = request.headers.get("Authorization")
            return FakeResponse(b'{"success": true}')

        drpys_client.urlopen = fake_urlopen
        try:
            data = drpys_client.report_source_usage(
                "http://host/", ["源A", "源A", "源B"], timeout=3,
                admin_auth=("admin", "pass"),
            )
        finally:
            drpys_client.urlopen = original
        self.assertEqual(data, {"success": True})
        self.assertEqual(seen["url"], "http://host/api/admin/source-usage/increment")
        self.assertEqual(seen["method"], "POST")
        self.assertIn('"源A"'.encode("utf-8"), seen["data"])
        self.assertIn('"源B"'.encode("utf-8"), seen["data"])
        self.assertTrue(seen["auth"].startswith("Basic "))

    def test_http_json_error_keeps_status_and_parsed_body(self):
        original = drpys_client.urlopen

        def fake_urlopen(request, timeout):
            raise HTTPError(request.full_url, 409, "Conflict", {},
                            io.BytesIO(b'{"error": "busy"}'))

        drpys_client.urlopen = fake_urlopen
        try:
            with self.assertRaises(drpys_client.HttpJsonError) as ctx:
                drpys_client.http_json("http://host/api", timeout=3)
        finally:
            drpys_client.urlopen = original
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(ctx.exception.data, {"error": "busy"})


if __name__ == "__main__":
    unittest.main()
