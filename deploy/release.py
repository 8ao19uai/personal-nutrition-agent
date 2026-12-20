"""生成仅含运行白名单和部署配置的压缩包。绝不遍历整个开发目录。"""
import gzip
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import argparse

from deploy.preflight import ROOT, SECRET, stage

DEPLOY_FILES = (".dockerignore", "Dockerfile", "compose.yaml", "compose.https.yaml", "deploy/Caddyfile")


def build(root, output):
    with TemporaryDirectory() as folder:
        clean = Path(folder)
        names = stage(root, clean)
        for name in DEPLOY_FILES:
            source = root / name
            if source.is_symlink() or source.parent.is_symlink() or not source.is_file():
                raise ValueError(f"无效部署配置 {name}")
            data = source.read_bytes()
            if SECRET.search(data):
                raise ValueError(f"发现疑似密钥，停止打包 {name}")
            target = clean / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        # 固定文件名、权限和时间，不带本地用户名或绝对路径。
        stream = BytesIO()
        with tarfile.open(fileobj=stream, mode="w") as archive:
            for name in sorted(names + list(DEPLOY_FILES)):
                data = (clean / name).read_bytes()
                info = tarfile.TarInfo(name)
                info.size = len(data)
                info.mode = 0o644
                archive.addfile(info, BytesIO(data))
        payload = gzip.compress(stream.getvalue(), mtime=0)
        digest = sha256(payload).hexdigest()
        output.mkdir(exist_ok=True, parents=True, mode=0o700)
        path = output / f"yican-{digest[:12]}.tar.gz"
        if not path.exists():
            with path.open("xb") as f:
                f.write(payload)
        if path.is_symlink() or sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("发布包校验失败")
        return path, digest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / ".dist")
    path, digest = build(ROOT, parser.parse_args().output)
    print(f"{digest}  {path}")
