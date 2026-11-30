"""Sentence-transformer embeddings on the shared device choice (packages/trellis-accel)."""
from __future__ import annotations

import logging
import threading

from sentence_transformers import SentenceTransformer

from resource_explorer.config import get_config

logger = logging.getLogger(__name__)

_model: SentenceTransformer | None = None
#: Serialises the model's creation and every encode in this process. The one SentenceTransformer is shared by every
#: thread that embeds (web request threads, the run queue, the scheduler, the shared sync pool), and running it from
#: two threads at once is not safe on Apple's GPU: RE on Rocky segfaulted inside encode when two narrative-docs presses
#: ran together (2026-11-30). A plain Lock: nothing calls back into this module while holding it.
_MODEL_LOCK = threading.Lock()


def _resolve_device(device: str) -> str:
    """The shared device choice (packages/trellis-accel): this setting when it is not "auto", else TRELLIS_DEVICE,
    else an NVIDIA or AMD GPU, then Apple's GPU, then the CPU. A device this PyTorch cannot use raises
    trellis_accel.DeviceUnavailable with a sentence, instead of failing later inside torch."""
    from trellis_accel import pick_device

    choice = pick_device(device, purpose="embeddings")
    logger.info(f"embeddings: device {choice.device} ({choice.reason})")
    return choice.device


def get_embedding_model() -> SentenceTransformer:
    global _model
    if _model is None:
        with _MODEL_LOCK:
            if _model is None:  # checked again under the lock: a thread that waited finds the model made
                cfg = get_config().embeddings
                device = _resolve_device(cfg.device)
                try:
                    # Prefer cached model to avoid HF Hub network calls on every load
                    model = SentenceTransformer(cfg.model, device=device, local_files_only=True)
                except Exception:
                    model = SentenceTransformer(cfg.model, device=device)
                _model = model  # published only once complete
    return _model


def embed(texts: list[str]) -> list[list[float]]:
    model = get_embedding_model()  # outside the lock: the Lock is not re-entrant
    with _MODEL_LOCK:
        return model.encode(texts, convert_to_numpy=True).tolist()


def embed_one(text: str) -> list[float]:
    return embed([text])[0]


def embed_texts(texts: list[str]) -> list[list[float]]:
    """Alias for embed() used by MultiCollectionStore."""
    return embed(texts)
