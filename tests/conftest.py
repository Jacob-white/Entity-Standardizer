"""Shared pytest fixtures for test environment isolation and SQLite handle cleanup."""

from __future__ import annotations

import os
from typing import Iterator

import pytest

_ENV_PREFIXES = ("ENTITY_STANDARDIZER_", "ADDRESS_STANDARDIZER_")
_EXACT_ENV_KEYS = ("SPATIAL_DB_PATH",)


def _tracked_env_snapshot() -> dict[str, str]:
    return {
        k: v
        for k, v in os.environ.items()
        if k.startswith(_ENV_PREFIXES) or k in _EXACT_ENV_KEYS
    }


@pytest.fixture(autouse=True)
def _isolate_env_vars() -> Iterator[None]:
    """Ensure ENTITY_STANDARDIZER_*/ADDRESS_STANDARDIZER_*/SPATIAL_DB_PATH env edits never leak across tests."""
    before = _tracked_env_snapshot()
    try:
        yield
    finally:
        for k in list(os.environ):
            if (k.startswith(_ENV_PREFIXES) or k in _EXACT_ENV_KEYS) and k not in before:
                os.environ.pop(k, None)
        for k, v in before.items():
            os.environ[k] = v


@pytest.fixture(autouse=True, scope="session")
def _cleanup_reference_provider_session() -> Iterator[None]:
    """Close any cached GeoNames reference SQLite connection at session teardown."""
    try:
        yield
    finally:
        from entity_standardizer.address.reference.validation import _close_env_provider_cache

        _close_env_provider_cache()
