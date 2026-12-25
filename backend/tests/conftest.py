from __future__ import annotations

import os

import pytest

# The semantic-embedding tests load model weights from the local cache. Without
# this, fastembed also asks the Hugging Face Hub whether a newer copy exists,
# which is a network call the suite has no reason to make. Tests that need the
# weights skip when they are not cached.
os.environ.setdefault("HF_HUB_OFFLINE", "1")

from app.config import IndexBackend, Settings


@pytest.fixture
def settings(tmp_path) -> Settings:
    """Settings isolated from the developer's own .env and data directory."""
    return Settings(
        _env_file=None,
        env="test",
        index=IndexBackend.LOCAL,
        local_index_path=tmp_path / "test_index.sqlite3",
    )
