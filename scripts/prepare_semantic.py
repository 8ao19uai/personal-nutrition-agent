"""显式下载固定版本的模型，不读取日记或环境中的模型密钥。"""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from yican.semantic import FILES, MODEL_DIR, REVISION, encoder


def main():
    MODEL_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(dir=MODEL_DIR) as tmp:
        for name, digest in FILES.items():
            target = MODEL_DIR / name
            if target.is_file() and sha256(target.read_bytes()).hexdigest() == digest:
                continue
            remote = "onnx/" + name if name.endswith(".onnx") else name
            url = f"https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/{REVISION}/{remote}"
            with urlopen(url, timeout=90) as response:
                data = response.read(30_000_000)
            if sha256(data).hexdigest() != digest:
                raise SystemExit(f"{name} 校验失败，未替换原文件")
            staging = Path(tmp) / name
            staging.write_bytes(data)
            staging.replace(target)
    encoder()
    print("本机中文向量模型已核验并加载。")


if __name__ == "__main__":
    main()
