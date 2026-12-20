"""用真实 Caddy 和仅监听本机的模拟上游验证响应。缺少 Caddy 时明确跳过。"""
import gzip
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import os
import shutil
import socket
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest


ASSET = "/static/js/index.B9VuHhD9.js"
BODY = b"const hello = 'static';\n" * 100


class Upstream(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path
        self.send_response(404 if "missing" in path else 200)
        mime = "application/octet-stream" if path.endswith(".woff2") else "text/javascript"
        self.send_header("Content-Type", "text/html" if "fallback" in path else mime)
        self.send_header("Cache-Control", "public, max-age=123")
        self.send_header("Content-Length", str(len(BODY)))
        self.end_headers()
        self.wfile.write(BODY)

    do_POST = do_GET

    def log_message(self, *args):
        pass


@unittest.skipUnless(shutil.which("caddy"), "需要 caddy 可执行文件")
class SpeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        upstream = HTTPServer(("127.0.0.1", 0), Upstream)
        Thread(target=upstream.serve_forever, daemon=True).start()
        cls.addClassCleanup(upstream.server_close)
        cls.addClassCleanup(upstream.shutdown)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            cls.port = sock.getsockname()[1]
        config = (Path(__file__).resolve().parents[2] / "deploy/Caddyfile").read_text()
        config = config.replace("app:8501", f"127.0.0.1:{upstream.server_port}")
        config = config.replace("{$SITE_DOMAIN} {", f"http://127.0.0.1:{cls.port} {{\n\tbind 127.0.0.1")
        Path(tmp.name, "Caddyfile").write_text(config)
        proc = subprocess.Popen(["caddy", "run", "--config", "Caddyfile"], cwd=tmp.name,
                                env={**os.environ, "XDG_DATA_HOME": tmp.name, "XDG_CONFIG_HOME": tmp.name})
        cls.addClassCleanup(proc.wait, 5)
        cls.addClassCleanup(proc.terminate)
        for _ in range(80):
            if proc.poll() is not None:
                raise RuntimeError("请检查 Caddyfile 和 Caddy 版本")
            try:
                with socket.create_connection(("127.0.0.1", cls.port), timeout=1):
                    return
            except OSError:
                time.sleep(0.05)
        raise RuntimeError("测试代理未启动")

    def fetch(self, path, method="GET", encoding="gzip"):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            conn.request(method, path, headers={"Accept-Encoding": encoding})
            res = conn.getresponse()
            return res.headers, res.read()
        finally:
            conn.close()

    def test_static(self):
        headers, data = self.fetch(ASSET)
        self.assertEqual(headers.get_all("Cache-Control"), ["public, max-age=31536000, immutable"])
        self.assertIn("Accept-Encoding", headers["Vary"])
        self.assertEqual(headers["Content-Encoding"], "gzip")
        self.assertEqual(gzip.decompress(data), BODY)
        self.assertLess(len(data), len(BODY))
        self.assertEqual(self.fetch(ASSET, encoding="zstd")[0]["Content-Encoding"], "zstd")
        self.assertEqual(self.fetch(ASSET, encoding="identity")[1], BODY)

    def test_font(self):
        headers, data = self.fetch("/static/media/SourceSansVF-Upright.ttf.BsWL4Kly.woff2")
        self.assertEqual(headers["Content-Type"], "font/woff2")
        self.assertIn("immutable", headers["Cache-Control"])
        self.assertEqual(data, BODY)

    def test_private(self):
        for path in ("/", "/_stcore/health", "/_stcore/upload_file", "/media/example.abcdefgh.js",
                     "/static/media/bare.woff2", "/media/avatar.abcdefgh.woff2",
                     "/static/media/fallback.abcdefgh.woff2", "/static/js/unversioned.js", "/static/js/fallback.abcdefgh.js",
                     "/static/js/missing.abcdefgh.js"):
            with self.subTest(path=path):
                self.assertEqual(self.fetch(path)[0].get_all("Cache-Control"), ["private, no-store"])
        self.assertEqual(self.fetch(ASSET, method="POST")[0]["Cache-Control"], "private, no-store")
