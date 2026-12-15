"""Shared fixtures for the Specification 02 tests (real operations and real solves)."""

from __future__ import annotations

from pathlib import Path

import pytest

from thermalfea.study import open_study


@pytest.fixture
def study(tmp_path: Path):
    st = open_study(tmp_path / "study", create=True, title="test study")
    yield st
    st.close()
