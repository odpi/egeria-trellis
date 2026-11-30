"""RE's embedding model is serialised per process (RE on Rocky segfaulted in encode, 2026-11-30, when two
narrative-docs presses ran on two request threads against the one shared SentenceTransformer).

`embeddings._MODEL_LOCK` guards the lazy creation (double-checked: built once) and every `encode`. Fakes only: no
sentence-transformers model, no torch, no trellis_accel device choice.
"""
from __future__ import annotations

import threading
import time

import pytest

from resource_explorer import embeddings

SLEEP = 0.05


class _Vectors:
    def __init__(self, rows):
        self._rows = rows

    def tolist(self):
        return [list(r) for r in self._rows]


class FakeModel:
    """`encode` raises if it is entered while another call is inside it (a re-entrancy detector)."""

    def __init__(self):
        self._inside = threading.Lock()
        self.calls = 0

    def encode(self, texts, convert_to_numpy=True):
        if not self._inside.acquire(blocking=False):
            raise RuntimeError("encode entered while another encode was running")
        try:
            self.calls += 1
            time.sleep(SLEEP)
            return _Vectors([[float(len(t)), float(i)] for i, t in enumerate(texts)])
        finally:
            self._inside.release()


@pytest.fixture
def fake(monkeypatch):
    """A fake SentenceTransformer class that counts constructions (each one slow) and records failures."""
    made = {"n": 0, "fail_local": False, "local_attempts": 0}
    model = FakeModel()

    def constructor(name, device=None, local_files_only=False):
        if local_files_only:
            made["local_attempts"] += 1
            if made["fail_local"]:
                raise OSError("not in the local cache")
        time.sleep(SLEEP)
        made["n"] += 1
        return model

    monkeypatch.setattr(embeddings, "SentenceTransformer", constructor)
    monkeypatch.setattr(embeddings, "_resolve_device", lambda device: "cpu")
    monkeypatch.setattr(embeddings, "_model", None)
    made["model"] = model
    return made


def _together(*fns):
    """Run each fn on its own thread, released together; return (results, errors)."""
    gate = threading.Barrier(len(fns))
    results, errors = [None] * len(fns), []

    def run(i, fn):
        gate.wait()
        try:
            results[i] = fn()
        except Exception as exc:  # noqa: BLE001 -- collected for the assertion
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(i, fn)) for i, fn in enumerate(fns)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    return results, errors


def test_two_threads_never_run_encode_at_once(fake):
    embeddings.get_embedding_model()                       # built first: this test is about encode alone
    a, b = ["one", "three"], ["fifteen", "x", "seven"]
    results, errors = _together(lambda: embeddings.embed(a), lambda: embeddings.embed(b))
    assert errors == []
    assert results == [[[3.0, 0.0], [5.0, 1.0]], [[7.0, 0.0], [1.0, 1.0], [5.0, 2.0]]]
    assert fake["model"].calls == 2


def test_the_model_is_built_once_when_two_threads_ask_at_once(fake):
    results, errors = _together(embeddings.get_embedding_model, embeddings.get_embedding_model)
    assert errors == []
    assert fake["n"] == 1
    assert results[0] is results[1] is fake["model"]


def test_embed_one_and_embed_texts_go_through_the_lock(fake):
    results, errors = _together(lambda: embeddings.embed_one("abcd"), lambda: embeddings.embed_texts(["ab", "abc"]))
    assert errors == []
    assert results == [[4.0, 0.0], [[2.0, 0.0], [3.0, 1.0]]]
    assert fake["n"] == 1


def test_outputs_unchanged(fake):
    assert embeddings.embed(["ab", "c"]) == [[2.0, 0.0], [1.0, 1.0]]
    assert embeddings.embed_one("abc") == [3.0, 0.0]
    assert embeddings.embed_texts(["a"]) == [[1.0, 0.0]]
    assert embeddings.embed([]) == []


def test_a_failed_local_load_falls_back_once(fake):
    fake["fail_local"] = True
    results, errors = _together(embeddings.get_embedding_model, embeddings.get_embedding_model)
    assert errors == []
    assert fake["local_attempts"] == 1 and fake["n"] == 1
    assert results[0] is results[1] is embeddings._model


def test_the_lock_is_a_plain_module_lock():
    assert type(embeddings._MODEL_LOCK) is type(threading.Lock())
