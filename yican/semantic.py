"""可选的本机语义检索。仅给出相似线索，菜品归属和属性证据始终查 SQLite。"""
import atexit
from functools import lru_cache
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

MODEL_DIR = Path(__file__).resolve().parents[1] / ".local" / "bge-small-zh-v1.5"
REVISION = "75c43b069aac4d136ba6bc1122f995fedcfd2781"
FILES = {
    "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
    "model_quantized.onnx": "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc",
}
DIM = 512
COLLECTION = "dish_names"


@lru_cache(maxsize=1)
def encoder():
    # 普通记录、访客和离线单测均不要求安装向量依赖。这里绝不隐式下载。
    for name, expected in FILES.items():
        if sha256((MODEL_DIR / name).read_bytes()).hexdigest() != expected:
            raise ValueError("本机向量模型校验失败")
    import onnxruntime as ort
    from tokenizers import Tokenizer

    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    model = ort.InferenceSession(str(MODEL_DIR / "model_quantized.onnx"), options,
                                 providers=["CPUExecutionProvider"])
    return Tokenizer.from_file(str(MODEL_DIR / "tokenizer.json")).compile(), model


def embed(text):
    import numpy as np

    tokenizer, model = encoder()
    tokens = tokenizer.encode(text)
    if len(tokens) > 512:
        raise ValueError("描述过长，保留结构化检索")
    inputs = {"input_ids": tokens.ids, "attention_mask": tokens.attention_mask,
              "token_type_ids": tokens.type_ids}
    # 中文 BGE 的首位置向量代表整句。归一化后用余弦相似度比较。
    vector = model.run(None, {k: np.array([v], dtype=np.int64) for k, v in inputs.items()})[0][0, 0]
    length = np.linalg.norm(vector)
    if vector.shape != (DIM,) or not np.isfinite(length) or length <= 0:
        raise ValueError("无效向量")
    return (vector / length).tolist()


class LocalIndex:
    """进程内复用一个小型临时索引。所有读写串行，切换日记或版本时重建。"""
    def __init__(self):
        self.lock = Lock()
        self.folder = None
        self.client = None
        self.snapshot = None

    def _open(self):
        # 这个版本的 Lite 在缺少 HOME 时会直接中止子进程。先让调用方安全回退。
        if not os.getenv("HOME"):
            raise RuntimeError("本机语义检索需要 HOME 目录")
        from pymilvus import MilvusClient

        self.folder = TemporaryDirectory(prefix="yican-")
        self.path = str(Path(self.folder.name) / "names.db")
        self.client = MilvusClient(uri=self.path, timeout=5)

    def _close(self):
        self.snapshot = None
        if self.folder is None:
            return
        try:
            if self.client is not None:
                self.client.close()
            from milvus_lite.server_manager import server_manager_instance
            server_manager_instance.release_server(self.path)
        finally:
            self.client = None
            self.folder.cleanup()
            self.folder = None

    def clear(self):
        with self.lock:
            self._close()

    def _refresh(self, snapshot, names):
        if self.snapshot == snapshot:
            return
        data = [{"id": i, "vector": embed(name)} for i, name in enumerate(names)]
        if self.client is None:
            self._open()
        elif self.snapshot is not None:
            self.client.drop_collection(COLLECTION, timeout=5)
        self.client.create_collection(COLLECTION, dimension=DIM, metric_type="COSINE",
                                      consistency_level="Strong", timeout=5)
        # 只写向量和本次快照内的序号，无档口、原文、营养值和凭据。
        self.client.insert(COLLECTION, data=data, timeout=5)
        self.snapshot = snapshot

    def rebuild(self, book):
        self._run(book, None)

    def search(self, book, text):
        return self._run(book, text)

    def _run(self, book, text):
        with self.lock:
            rows = book.dishes()
            if not rows:
                self._close()
                return {}
            snapshot = (book.journal.path.resolve(), tuple((k, v) for k, _, v in rows))
            entries = [(key, version, name) for key, dish, version in rows
                       for name in dict.fromkeys([dish.name, *dish.aliases])]
            try:
                if text is None:
                    self._close()
                self._refresh(snapshot, [name for _, _, name in entries])
                if text is None:
                    return {}
                query = embed(text)
                # 小型个人库先取回分数，再做档口过滤与截断，避免异店挤掉正确候选。
                hits = self.client.search(COLLECTION, [query], limit=len(entries), timeout=5)[0]
                if len(hits) != len(entries):
                    raise RuntimeError("索引快照不完整")
                scores = {}
                for hit in hits:
                    key, version, _ = entries[hit["id"]]
                    score = float(hit["distance"])
                    if not -1.001 <= score <= 1.001:
                        raise ValueError("相似度无效")
                    scores[key, version] = max(scores.get((key, version), -2), score)
                return scores
            except Exception:
                self._close()
                raise


index = LocalIndex()
atexit.register(index.clear)
