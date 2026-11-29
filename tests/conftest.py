"""Suite-wide test settings."""

from __future__ import annotations

import hashlib

import pytest


class _TinyEmbedder:
    """Deterministic 16-dim hashing embedder: lets pipeline tests exercise chat indexing without downloading the
    real embedding model into every temporary data directory. RAG tests install their own fakes on top of this."""

    name = "test-tiny-16"
    dim = 16

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * self.dim
        for tok in text.lower().split():
            v[int(hashlib.md5(tok.encode()).hexdigest(), 16) % self.dim] += 1.0
        n = sum(x * x for x in v) ** 0.5 or 1.0
        return [x / n for x in v] if any(v) else [1.0] + [0.0] * (self.dim - 1)

    def embed_documents(self, texts):
        return [self._vec(t) for t in texts]

    def embed_query(self, text):
        return self._vec(text)


@pytest.fixture(autouse=True)
def _no_model_downloads(monkeypatch):
    try:
        from resurge.rag import embed
    except Exception:  # noqa: BLE001 - the 'rag' extra is optional
        return
    monkeypatch.setattr(embed, "_OVERRIDE", _TinyEmbedder())


@pytest.fixture(autouse=True)
def _guardrail_models_off(monkeypatch):
    """Model guardrails make network calls; tests that need them install a fake gateway (tests/test_guardrails.py)."""
    monkeypatch.setenv("RESURGE_GUARDRAILS", "off")


@pytest.fixture(autouse=True)
def _market_data_off(monkeypatch):
    """The investor view calls Wikidata and SEC EDGAR; tests of it use a fake transport (tests/test_markets.py)."""
    monkeypatch.setenv("RESURGE_MARKET_DATA", "off")


@pytest.fixture(autouse=True)
def _indexnow_off(monkeypatch):
    """Telling IndexNow about the site is a network call; tests/test_discovery.py checks it with a fake transport."""
    monkeypatch.setenv("RESURGE_INDEXNOW", "off")
