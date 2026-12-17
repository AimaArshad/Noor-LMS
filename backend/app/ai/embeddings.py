"""Text embeddings for the voice Q&A search index.

Model: ``intfloat/multilingual-e5-small`` (MIT licence, 384 dimensions,
100 languages incl. Urdu), run with ONNX Runtime on the CPU inside the
backend/worker process, with no GPU and no extra server.

* Full-precision ``onnx/model.onnx``: the 8-bit variant is smaller but
  slightly less accurate, and quality comes first.
* Loaded once per process and kept in memory (warmed when the worker starts).
* e5 needs prefixes: "passage: " for indexed text, "query: " for questions.
* Downloaded from Hugging Face on first use into ``HF_HOME`` (a Docker volume),
  so it is fetched only once.
"""

from __future__ import annotations

import logging
import threading
from functools import lru_cache
from typing import Protocol

from app.core.config import settings

logger = logging.getLogger(__name__)

MAX_TOKENS = 512


class Embedder(Protocol):
    dim: int

    def embed_passages(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class E5OnnxEmbedder:
    """multilingual-e5 via ONNX Runtime: mean pooling + L2 normalisation."""

    dim = 384

    def __init__(self, repo: str | None = None, threads: int | None = None) -> None:
        import onnxruntime as ort
        from huggingface_hub import hf_hub_download
        from tokenizers import Tokenizer

        repo = repo or settings.EMBEDDING_MODEL
        model_path = hf_hub_download(repo, "onnx/model.onnx")
        tok_path = hf_hub_download(repo, "onnx/tokenizer.json")

        self.tokenizer = Tokenizer.from_file(tok_path)
        self.tokenizer.enable_truncation(MAX_TOKENS)
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("<pad>") or 1, pad_token="<pad>")

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads or settings.EMBEDDING_THREADS
        self.session = ort.InferenceSession(model_path, sess_options=opts, providers=["CPUExecutionProvider"])
        self.input_names = {i.name for i in self.session.get_inputs()}
        self._lock = threading.Lock()  # one ONNX run at a time per process

    def _embed(self, texts: list[str]) -> list[list[float]]:
        import numpy as np

        out: list[list[float]] = []
        for start in range(0, len(texts), 16):
            batch = self.tokenizer.encode_batch(texts[start : start + 16])
            ids = np.array([e.ids for e in batch], dtype=np.int64)
            mask = np.array([e.attention_mask for e in batch], dtype=np.int64)
            feeds = {"input_ids": ids, "attention_mask": mask}
            if "token_type_ids" in self.input_names:
                feeds["token_type_ids"] = np.zeros_like(ids)
            with self._lock:
                hidden = self.session.run(None, feeds)[0]  # (batch, tokens, 384)
            summed = (hidden * mask[..., None]).sum(axis=1)
            mean = summed / np.clip(mask.sum(axis=1, keepdims=True), 1, None)
            norm = mean / np.clip(np.linalg.norm(mean, axis=1, keepdims=True), 1e-12, None)
            out.extend(norm.astype(float).tolist())
        return out

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return self._embed([f"passage: {t}" for t in texts]) if texts else []

    def embed_query(self, text: str) -> list[float]:
        return self._embed([f"query: {text}"])[0]


@lru_cache(maxsize=1)
def get_embedder() -> Embedder:
    """The process-wide embedder (loaded on first use, then kept in memory)."""
    return E5OnnxEmbedder()


def warm_up_embedder() -> bool:
    try:
        get_embedder().embed_query("warm up")
        logger.info("Embedding model %s is loaded and warm", settings.EMBEDDING_MODEL)
        return True
    except Exception:
        logger.exception("Could not load the embedding model %s", settings.EMBEDDING_MODEL)
        return False
