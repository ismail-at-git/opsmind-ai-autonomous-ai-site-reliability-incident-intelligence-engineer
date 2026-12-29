"""The two local models: one turns text into vectors, the other scores a question and a passage.

They are loaded from disk only. `fetch-models` is the one command that downloads them.
"""

import hashlib
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

DIMENSIONS = 384
BATCH_SIZE = 16
THREADS = 2


@dataclass(frozen=True)
class Pinned:
    name: str
    revision: str
    weights_sha256: str

    @property
    def folder(self) -> str:
        return f"{self.name.replace('/', '--')}@{self.revision[:12]}"

    @property
    def label(self) -> str:
        return f"{self.name}@{self.revision[:12]}"


EMBEDDING = Pinned(
    "sentence-transformers/all-MiniLM-L6-v2",
    "1110a243fdf4706b3f48f1d95db1a4f5529b4d41",
    "53aa51172d142c89d9012cce15ae4d6cc0ca6895895114379cacb4fab128d9db",
)
RERANKER = Pinned(
    "cross-encoder/ms-marco-MiniLM-L6-v2",
    "233902d25c440f23af6f7d6e94d2946bac0bee0a",
    "821d1aa69520101d6e0737f78a042ae25b19e5cb9160701909d10434f4aeb0ae",
)
# Configuration, vocabulary and safetensors only: never code or pickled weights.
FILES = ["*.json", "vocab.txt", "model.safetensors", "1_Pooling/config.json"]


class ModelsMissing(Exception):
    """The models are not on this machine, or are not the expected ones."""


class Encoder(Protocol):
    label: str

    def count_tokens(self, text: str) -> int: ...
    def encode(self, texts: Sequence[str]) -> list[list[float]]: ...


class Reranker(Protocol):
    label: str

    def score(self, query: str, texts: Sequence[str]) -> list[float]: ...


def _load(directory: Path | None, model: Pinned) -> Path:
    if directory is None or not (directory / model.folder / "model.safetensors").is_file():
        raise ModelsMissing(f"{model.name} has not been downloaded")
    try:
        import torch
    except ModuleNotFoundError:
        raise ModelsMissing("the document search libraries are not installed") from None
    torch.set_num_threads(THREADS)
    return directory / model.folder


class SentenceEncoder:
    label = EMBEDDING.label

    def __init__(self, directory: Path | None) -> None:
        path = _load(directory, EMBEDDING)
        from sentence_transformers import SentenceTransformer

        self._model: Any = SentenceTransformer(
            str(path), device="cpu", local_files_only=True, trust_remote_code=False
        )

    def count_tokens(self, text: str) -> int:
        """Includes the two markers that the model adds."""
        return len(self._model.tokenizer(text, truncation=False, verbose=False)["input_ids"])

    def encode(self, texts: Sequence[str]) -> list[list[float]]:
        vectors = self._model.encode(
            list(texts), batch_size=BATCH_SIZE, normalize_embeddings=True, show_progress_bar=False
        )
        return [[float(value) for value in vector] for vector in vectors]


class PassageReranker:
    label = RERANKER.label

    def __init__(self, directory: Path | None) -> None:
        path = _load(directory, RERANKER)
        from sentence_transformers import CrossEncoder

        self._model: Any = CrossEncoder(
            str(path), device="cpu", local_files_only=True, trust_remote_code=False
        )

    def score(self, query: str, texts: Sequence[str]) -> list[float]:
        """Higher is more relevant. The numbers are not probabilities."""
        scores = self._model.predict(
            [(query, text) for text in texts], batch_size=BATCH_SIZE, show_progress_bar=False
        )
        return [float(score) for score in scores]


class LocalModels:
    """Loads each model on first use and keeps it for the life of the process."""

    def __init__(self, directory: Path | None) -> None:
        self._directory = directory
        self._lock = threading.Lock()
        self._encoder: Encoder | None = None
        self._reranker: Reranker | None = None

    def encoder(self) -> Encoder:
        with self._lock:
            if self._encoder is None:
                self._encoder = SentenceEncoder(self._directory)
            return self._encoder

    def reranker(self) -> Reranker:
        with self._lock:
            if self._reranker is None:
                self._reranker = PassageReranker(self._directory)
            return self._reranker


def fetch(directory: Path) -> None:
    """Download both models at their pinned revision and check the weights."""
    from huggingface_hub import snapshot_download

    for model in (EMBEDDING, RERANKER):
        target = directory / model.folder
        weights = target / "model.safetensors"
        if not weights.is_file():
            snapshot_download(
                model.name, revision=model.revision, local_dir=target, allow_patterns=FILES
            )
        with weights.open("rb") as file:
            found = hashlib.file_digest(file, "sha256").hexdigest()
        if found != model.weights_sha256:
            weights.unlink()
            raise ModelsMissing(f"{model.name}: the downloaded file is not the expected one")
