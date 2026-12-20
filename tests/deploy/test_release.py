"""离线检查部署边界，实际代理和容器另行验证。"""
from hashlib import sha256
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import yaml

from deploy.preflight import ROOT, manifest
from deploy.release import DEPLOY_FILES, build
from yican.demo import request_origin


class ReleaseTests(unittest.TestCase):
    def test_allowlist_and_reproducible_package(self):
        with TemporaryDirectory() as tmp:
            path, digest = build(ROOT, Path(tmp))
            self.assertEqual(sha256(path.read_bytes()).hexdigest(), digest)
            self.assertEqual(build(ROOT, Path(tmp)), (path, digest))
            with tarfile.open(path) as archive:
                self.assertEqual(archive.getnames(), sorted(manifest(ROOT) + list(DEPLOY_FILES)))
                for entry in archive:
                    self.assertTrue(entry.isfile())
                    self.assertEqual(archive.extractfile(entry).read(), (ROOT / entry.name).read_bytes())

    def test_private_app(self):
        config = yaml.safe_load((ROOT / "compose.yaml").read_text())
        self.assertEqual(set(config["services"]), {"app"})
        app = config["services"]["app"]
        self.assertEqual(app["environment"]["MEAL_MODE"], "demo")
        self.assertNotIn("ports", app)
        self.assertTrue(app["read_only"])
        self.assertEqual(app["restart"], "unless-stopped")
        self.assertIn("quota:/app/.demo-data", app["volumes"])
        secrets = app["volumes"][1]
        self.assertTrue(secrets["read_only"])
        self.assertFalse(secrets["bind"]["create_host_path"])
        self.assertNotIn("DEMO_DASHSCOPE_API_KEY", app["environment"])
        docker = (ROOT / "Dockerfile").read_text()
        self.assertIn("USER 10001:10001", docker)
        self.assertIn("/_stcore/health", docker)
        self.assertNotIn("COPY . ", docker)
        self.assertIn("COPY yican/ yican/", docker.splitlines())
        self.assertNotIn("COPY m1/", docker)
        self.assertNotIn("COPY r01/", docker)

    def test_public_requires_proxy(self):
        services = yaml.safe_load((ROOT / "compose.https.yaml").read_text())["services"]
        self.assertNotIn("ports", services["app"])
        proxy = services["proxy"]
        self.assertEqual(set(proxy["ports"]), {"80:80", "443:443"})
        self.assertIn("SITE_DOMAIN:?", proxy["environment"]["SITE_DOMAIN"])
        self.assertEqual(proxy["depends_on"]["app"]["condition"], "service_healthy")
        config = (ROOT / "deploy/Caddyfile").read_text()
        self.assertIn("header_up X-Meal-Origin {remote_host}", config)
        self.assertIn("max_size 11MiB", config)

    def test_forwarded_source_only_when_configured(self):
        context = SimpleNamespace(ip_address="192.0.2.1", headers={"X-Meal-Origin": "192.0.2.2"})
        with patch.dict("os.environ", MEAL_BEHIND_CADDY="0"):
            self.assertEqual(request_origin(context), "192.0.2.1")
        with patch.dict("os.environ", MEAL_BEHIND_CADDY="1"):
            self.assertEqual(request_origin(context), "192.0.2.2")
            context.headers.clear()
            self.assertIsNone(request_origin(context))
