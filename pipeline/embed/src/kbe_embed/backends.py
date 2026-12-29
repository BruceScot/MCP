"""Model backends. 'st' = sentence-transformers on CUDA/CPU (BGE-M3 + bge-reranker-v2-m3); 'hash' = no-model stub."""

from __future__ import annotations

import hashlib
import logging
import math
import queue
import re
import threading
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Any, Protocol

log = logging.getLogger("kbe.embed")


class Embedder(Protocol):
    name: str
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class Reranker(Protocol):
    name: str

    def score(self, query: str, docs: list[str]) -> list[float]: ...


_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+|[一-鿿]")


class HashEmbedder:
    """Deterministic feature hashing; for tests and wiring checks only (no semantic quality)."""

    def __init__(self, dim: int = 1024):
        self.name, self.dim = "hash", dim

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            v = [0.0] * self.dim
            for w in _WORD.findall(t.lower()):
                h = int.from_bytes(hashlib.blake2b(w.encode(), digest_size=8).digest(), "little")
                v[h % self.dim] += 1.0 if (h >> 63) == 0 else -1.0
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out


class HashReranker:
    name = "hash"

    def score(self, query: str, docs: list[str]) -> list[float]:
        q = set(_WORD.findall(query.lower()))
        return [len(q & set(_WORD.findall(d.lower()))) / (len(q) or 1) for d in docs]


def pick_device(device: str) -> str:
    if device != "auto":
        return device
    try:
        import torch

        return "cuda" if torch.cuda.is_available() else "cpu"
    except ImportError:  # pragma: no cover
        return "cpu"


def use_fp16(dev: str, fp16: bool) -> bool:
    """FP16 only where the GPU computes it fast: Volta (7.0) and newer. Pascal cards (Quadro P4000, GTX 10xx: 6.x)
    run FP16 far slower than FP32, so they get FP32 (twice the memory: about 5 GB for both models)."""
    if not (fp16 and dev.startswith("cuda")):
        return False
    import torch

    cap = torch.cuda.get_device_capability(dev)
    if cap < (7, 0):
        log.info("GPU compute capability %d.%d: FP16 is slow on it, using FP32", *cap)
        return False
    return True


class StEmbedder:  # pragma: no cover - needs torch + model files (verified on the GPU machine)
    def __init__(self, model: str, device: str = "auto", max_length: int = 8192, fp16: bool = True):
        from sentence_transformers import SentenceTransformer

        dev = pick_device(device)
        log.info("loading embedding model %s on %s", model, dev)
        self.model = SentenceTransformer(model, device=dev)
        self.model.max_seq_length = max_length
        if use_fp16(dev, fp16):
            self.model.half()
        self.name = model
        dim = getattr(self.model, "get_embedding_dimension", None) or self.model.get_sentence_embedding_dimension
        self.dim = int(dim())  # renamed in sentence-transformers 6
        self._lock = threading.Lock()  # one GPU, one batch at a time

    def embed(self, texts: list[str]) -> list[list[float]]:
        with self._lock:
            vecs = self.model.encode(
                texts, batch_size=16, normalize_embeddings=True, convert_to_numpy=True, show_progress_bar=False
            )
        return [v.astype(float).tolist() for v in vecs]


class StReranker:  # pragma: no cover - needs torch + model files
    def __init__(self, model: str, device: str = "auto", max_length: int = 1024, fp16: bool = True):
        from sentence_transformers import CrossEncoder

        dev = pick_device(device)
        log.info("loading rerank model %s on %s", model, dev)
        self.model = CrossEncoder(model, device=dev, max_length=max_length)
        if use_fp16(dev, fp16):
            self.model.model.half()
        self.name = model
        self._lock = threading.Lock()

    def score(self, query: str, docs: list[str]) -> list[float]:
        with self._lock:
            scores = self.model.predict([(query, d) for d in docs], batch_size=16, show_progress_bar=False)
        return [float(s) for s in scores]


class HashSparse:
    """Test stub: lower-cased words with term-frequency weights."""

    name = "hash-sparse"

    def encode(self, texts: list[str]) -> list[dict[str, float]]:
        import re

        out = []
        for t in texts:
            words = [w.lower() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]*|[一-鿿]", t)]
            n = len(words) or 1
            w: dict[str, float] = {}
            for x in words:
                w[x] = round(min(w.get(x, 0.0) + 4.0 / n, 1.0), 4)
            out.append(w)
        return out


class M3Sparse:  # pragma: no cover - needs FlagEmbedding + the BGE-M3 model files
    """BGE-M3 lexical (sparse) weights via FlagEmbedding: {token: weight}. Loads the model a second time next to
    the dense one (about 1.1 GB more GPU memory in fp16, 2.2 GB in fp32)."""

    def __init__(self, model: str, device: str = "auto", fp16: bool = True):
        from FlagEmbedding import BGEM3FlagModel

        dev = pick_device(device)
        log.info("loading BGE-M3 sparse head %s on %s", model, dev)
        self.model = BGEM3FlagModel(model, use_fp16=use_fp16(dev, fp16), devices=[dev])
        self.name = model
        self._lock = threading.Lock()

    def encode(self, texts: list[str]) -> list[dict[str, float]]:
        with self._lock:
            res = self.model.encode(texts, batch_size=16, return_dense=False, return_sparse=True)
        out = []
        for lw in res["lexical_weights"]:
            toks = self.model.convert_id_to_token(lw) if hasattr(self.model, "convert_id_to_token") else lw
            out.append({str(k): round(float(v), 4) for k, v in toks.items()})
        return out


@dataclass
class Models:
    embedder: Embedder | None
    reranker: Reranker | None
    sparse: object | None = None


def load(
    embed_model: str | None, rerank_model: str | None, device: str = "auto", fp16: bool = True, sparse: bool = False
) -> Models:
    emb = rer = sp = None
    if embed_model:
        emb = HashEmbedder() if embed_model == "hash" else StEmbedder(embed_model, device, fp16=fp16)
    if rerank_model:
        rer = HashReranker() if rerank_model == "hash" else StReranker(rerank_model, device, fp16=fp16)
    if sparse and embed_model:
        sp = HashSparse() if embed_model == "hash" else M3Sparse(embed_model, device, fp16=fp16)
    return Models(emb, rer, sp)


class MainThreadRunner:
    """Runs every model call on the thread that loaded the models: the main thread.

    On the P4000 site machine (Windows, Python 3.15, torch 2.14) torch crashed with an access violation when the
    BGE-M3 forward pass ran on a worker thread, while the same call on the main thread worked; transformers'
    threaded weight loading crashed the same way. One thread also means one batch at a time on the one GPU.
    """

    def __init__(self) -> None:
        self._jobs: queue.Queue[tuple[Callable[..., Any], tuple[Any, ...], Future]] = queue.Queue()

    def call(self, fn: Callable[..., Any], *args: Any) -> Any:
        """From any thread: run fn(*args) on the model thread and wait for the result."""
        fut: Future = Future()
        self._jobs.put((fn, args, fut))
        return fut.result()

    def adopt(self, models: Models) -> None:
        """Route the models' work through this runner."""
        for obj, name in ((models.embedder, "embed"), (models.reranker, "score"), (models.sparse, "encode")):
            if obj is not None:
                fn = getattr(obj, name)
                setattr(obj, name, lambda *a, _fn=fn: self.call(_fn, *a))

    def run_while(self, alive: Callable[[], bool]) -> None:
        """On the main thread: do the queued model calls while alive() (the HTTP server thread runs)."""
        while alive():
            try:
                fn, args, fut = self._jobs.get(timeout=0.2)
            except queue.Empty:
                continue
            if not fut.set_running_or_notify_cancel():
                continue
            try:
                fut.set_result(fn(*args))
            except BaseException as exc:  # noqa: BLE001 - handed to the waiting request (HTTP 500 there)
                fut.set_exception(exc)
