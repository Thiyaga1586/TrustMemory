"""Sentence-vector providers and durable, versioned cache for derived shared text."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import threading
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from typing import Protocol


class EmbeddingProvider(Protocol):
    model_id: str

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


# Explicit domain vocabulary for reproducible offline demonstrations. This is a
# handcrafted semantic encoder (not a trained sentence transformer).
CONCEPTS = (
    ("index", "indexed", "btree", "lookup", "selective", "search", "filter", "customer"),
    ("slow", "latency", "speed", "faster", "accelerate", "performance", "sluggish"),
    ("write", "insert", "update", "mutation", "maintenance", "overhead"),
    ("statistics", "analyze", "planner", "estimate", "cardinality", "stale"),
    ("lock", "locked", "busy", "contention", "transaction", "blocking"),
    ("retry", "backoff", "attempt", "wait", "delay", "temporary", "transient"),
    ("cache", "memoize", "reuse", "repeat", "repeated", "identical"),
    ("expiry", "ttl", "expire", "invalidate", "invalidation", "freshness"),
    ("correct", "correctness", "unchanged", "equivalent", "results", "rows"),
)


class DomainEmbeddingProvider:
    model_id = "trustmemory-domain-concepts-v1"

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            tokens = set(re.findall(r"[a-z0-9]+", text.lower()))
            vectors.append([float(bool(tokens.intersection(group))) for group in CONCEPTS])
        return vectors


class SentenceTransformerProvider:
    """Load an explicitly configured local model on CPU. No implicit download."""

    def __init__(self, model: str, revision: str):
        self.model_id = f"{model}@{revision}"
        self._model = model
        self._revision = revision
        self._encoder = None
        self._lock = threading.Lock()
        self._failed = False

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        with self._lock:
            if self._failed:
                raise RuntimeError("local sentence transformer unavailable")
            if self._encoder is None:
                try:
                    from sentence_transformers import SentenceTransformer

                    self._encoder = SentenceTransformer(
                        self._model,
                        revision=self._revision,
                        device="cpu",
                        local_files_only=True,
                        trust_remote_code=False,
                    )
                except Exception:
                    self._failed = True
                    raise
            return self._encoder.encode(
                list(texts), normalize_embeddings=True, show_progress_bar=False
            ).tolist()


def configured_provider() -> EmbeddingProvider | None:
    kind = os.environ.get("MEMORY_EMBEDDING_PROVIDER", "domain").lower()
    if kind == "domain":
        return DomainEmbeddingProvider()
    if kind == "sentence-transformer":
        return SentenceTransformerProvider(
            os.environ.get("MEMORY_EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2"),
            os.environ.get("MEMORY_EMBEDDING_REVISION", "main"),
        )
    if kind == "lexical":
        return None
    raise ValueError("Unknown MEMORY_EMBEDDING_PROVIDER")


def valid_vector(values: Sequence[float]) -> bool:
    return bool(values) and all(math.isfinite(value) for value in values) and any(values)


def cosine(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != len(right) or not valid_vector(left) or not valid_vector(right):
        return 0.0
    return min(
        1.0, max(0.0, sum(a * b for a, b in zip(left, right)) / (math.hypot(*left) * math.hypot(*right)))
    )


class EmbeddingCache:
    """A separate disposable derived-data store avoids writes in read snapshots."""

    def __init__(self, path: str):
        self.path = Path(f"{path}.embeddings.sqlite3")

    def get(self, provider: EmbeddingProvider, lesson_id: str, version: int, text: str) -> list[float]:
        digest = hashlib.sha256(text.encode()).hexdigest()
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS embeddings (lesson_id TEXT, version INTEGER, model TEXT, hash TEXT, vector TEXT, PRIMARY KEY (lesson_id, version, model))"
            )
            row = db.execute(
                "SELECT vector FROM embeddings WHERE lesson_id=? AND version=? AND model=? AND hash=?",
                (lesson_id, version, provider.model_id, digest),
            ).fetchone()
            if row is not None:
                try:
                    vector = json.loads(row[0])
                    if valid_vector(vector):
                        return vector
                except (ValueError, TypeError):
                    pass
            vector = provider.embed([text])[0]
            if not valid_vector(vector):
                return []
            db.execute(
                "INSERT OR REPLACE INTO embeddings VALUES (?,?,?,?,?)",
                (lesson_id, version, provider.model_id, digest, json.dumps(vector, allow_nan=False)),
            )
            return vector
