"""使用构造文件验证候选包边界，不读取真实密钥、日记、照片。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from deploy.preflight import ROOT, manifest, stage


class PackageTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "src"
        self.dest = Path(folder.name) / "out"
        self.root.mkdir()
        self.rules = self.root / ".dockerignore"
        self.rules.write_text("**\n!app.py\n")
        (self.root / "app.py").write_text("pass")

    def test_only_selected_files(self):
        for path in (".env", ".env.example", "r01/.env", "r01/.env.example", ".streamlit/secrets.toml", ".git/config",
                     "r01/results/raw.json", "r01/samples/photos/meal.jpg", ".local/journal.sqlite3",
                     ".demo-data/quota.sqlite", "README.md", "deploy/secrets/server.key"):
            f = self.root / path
            f.parent.mkdir(exist_ok=True, parents=True)
            f.write_text("demo")
        self.assertEqual(stage(self.root, self.dest), ["app.py"])
        self.assertEqual(list(self.dest.iterdir()), [self.dest / "app.py"])

    def test_reject_expanded_scope(self):
        for rules in ("!app.py", "**\n!.env", "**\n!r01/**", "**\n!../app.py",
                      "**\n!yican/*.py", "**\n!yican/secret.py"):
            with self.subTest(rules=rules), self.assertRaises(ValueError):
                self.rules.write_text(rules)
                manifest(self.root)

    def test_reject_secret_without_echo(self):
        fake = "sk-" + "a" * 32
        (self.root / "app.py").write_text(fake)
        with self.assertRaises(ValueError) as caught:
            stage(self.root, self.dest)
        self.assertNotIn(fake, str(caught.exception))

    def test_reject_directory_symlink(self):
        self.rules.write_text("**\n!yican/config.py\n")
        (self.root / "config.py").write_text("pass")
        (self.root / "yican").symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):
            stage(self.root, self.dest)

    def test_repository_manifest(self):
        files = manifest(ROOT)
        self.assertIn("app.py", files)
        self.assertIn("yican/config.py", files)
        self.assertIn("yican/data/sr_legacy.json", files)
        # 页面拆分后，即使漏了某个包入口，Python 也可能通过命名空间包导入。
        # 只检查清单是否完整，绝不把新发现的文件自动加入发布包。
        expected = {path.relative_to(ROOT).as_posix()
                    for path in (ROOT / "yican").rglob("*")
                    if path.suffix in {".py", ".css", ".json"} and path.is_file()}
        self.assertEqual({name for name in files if name.startswith("yican/")}, expected)
        self.assertFalse(any(path.startswith(("experiments/", "r01/", "deploy/", "tests/", "yican/tests/")) for path in files))
