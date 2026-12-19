"""本地中文语义向量：BAAI/bge-small-zh-v1.5（ONNX，不依赖 fastembed 包）。

模型来自本地 fastembed 缓存快照（Qdrant 打包的 ONNX），默认位于
``<repo>/.cache/bge-small-zh-v1.5``；也可用 ``AURALHEART_BGE_MODEL_DIR`` 覆盖。
与 fastembed 的文本处理器一致：tokenizer 截断 512，取 last_hidden_state 的 CLS 位，
再 L2 归一化。模型缺失时由调用方降级为关键词检索（不抛异常迫使聊天失败）。
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime as ort  # type: ignore[import-untyped]
from tokenizers import Tokenizer  # type: ignore[import-untyped]

MODEL_NAME = "BAAI/bge-small-zh-v1.5"
MODEL_DIM = 512
DEFAULT_MODEL_DIR = Path(__file__).resolve().parents[3] / ".cache" / "bge-small-zh-v1.5"
ENV_MODEL_DIR = "AURALHEART_BGE_MODEL_DIR"


def resolve_model_dir(explicit: str | Path | None = None) -> Path | None:
    """显式参数 > 环境变量 > 仓库 .cache 默认。

    目录需同时有 model_optimized.onnx 与 tokenizer.json。
    """
    candidates: list[Path] = []
    if explicit is not None:
        candidates.append(Path(explicit))
    env = os.environ.get(ENV_MODEL_DIR, "").strip()
    if env:
        candidates.append(Path(env))
    candidates.append(DEFAULT_MODEL_DIR)
    for candidate in candidates:
        if (candidate / "model_optimized.onnx").is_file() and (
            candidate / "tokenizer.json"
        ).is_file():
            return candidate
    return None


class BgeSmallZhEmbedder:
    """512 维中文 embedding；加载一次 ONNX session，逐条编码。"""

    model_name = MODEL_NAME
    dim = MODEL_DIM

    def __init__(self, model_dir: str | Path | None = None) -> None:
        resolved = resolve_model_dir(model_dir)
        if resolved is None:
            raise FileNotFoundError("找不到 bge-small-zh-v1.5 本地模型（AURALHEART_BGE_MODEL_DIR）")
        self.model_dir = resolved
        self._tokenizer = Tokenizer.from_file(str(resolved / "tokenizer.json"))
        self._tokenizer.enable_truncation(max_length=512)
        self._session: Any = ort.InferenceSession(
            str(resolved / "model_optimized.onnx"), providers=["CPUExecutionProvider"]
        )
        self._input_names = {item.name for item in self._session.get_inputs()}

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """返回与 texts 对应的单位长度向量；模型输出 (batch, seq, 512) 取 CLS 位。"""
        vectors: list[list[float]] = []
        for text in texts:
            encoding = self._tokenizer.encode(text or "")
            feeds: dict[str, Any] = {"input_ids": np.array([encoding.ids], dtype=np.int64)}
            if "attention_mask" in self._input_names:
                feeds["attention_mask"] = np.array([encoding.attention_mask], dtype=np.int64)
            if "token_type_ids" in self._input_names:
                feeds["token_type_ids"] = np.array([encoding.type_ids], dtype=np.int64)
            output = self._session.run(None, feeds)[0]
            vector = np.asarray(output[0, 0] if output.ndim == 3 else output[0], dtype=np.float32)
            norm = float(np.linalg.norm(vector))
            if norm <= 0:
                norm = 1.0
            vectors.append((vector / norm).astype(float).tolist())
        return vectors
