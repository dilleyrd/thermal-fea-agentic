"""3F: one way to write a study revision, the same in Python and in the browser."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from thermalfea.study.revision_label import parse_selector, rev_change, rev_name
from thermalfea.study.run_identity import ordered_runs
from thermalfea.study.workbench_engineering import (
    ENGINEERING_INSTRUCTION_ID,
    ENGINEERING_SYSTEM_PROMPT,
    SCOPED_INSTRUCTION_ID,
    SCOPED_SYSTEM_PROMPT,
    engineering_tool_catalog,
    instruction_version,
    make_engineering_source,
    scoped_tool_catalog,
)

CASES = json.loads((Path(__file__).parents[1] / "data" / "revision_labels.json").read_text("utf-8"))


@pytest.mark.parametrize(("number", "text"), CASES["labels"])
def test_a_revision_is_written_as_rev_and_its_number(number: object, text: str) -> None:
    assert rev_name(number) == text


@pytest.mark.parametrize(("before", "after", "text"), CASES["changes"])
def test_a_change_names_the_baseline_first(before: object, after: object, text: str) -> None:
    assert rev_change(before, after) == text


@pytest.mark.parametrize(("given", "number"), CASES["selectors"])
def test_a_selector_field_accepts_both_spellings_and_no_other_text(
        given: object, number: int | None) -> None:
    assert parse_selector(given) == number


def test_revisions_sort_by_number_and_not_as_text() -> None:
    assert [rev_name(n) for n in sorted([10, 2, 0, 1])] == ["Rev0", "Rev1", "Rev2", "Rev10"]


def test_runs_are_listed_by_revision_whatever_the_record_order() -> None:
    record = {"runs": {k: {"run_id": k, "revision": n, "submitted": t} for k, n, t in (
        ("a", 10, 9.0), ("b", 2, 8.0), ("c", 1, 1.0), ("d", 2, 2.0), ("e", None, None))}}
    assert [r["run_id"] for r in ordered_runs(record)] == ["e", "c", "d", "b", "a"]


def test_the_header_says_what_the_revision_means() -> None:
    def head(rev: int, **more: object) -> str:
        return make_engineering_source({"study_key": "s-1", "saved_revision": rev, **more}).header()
    blank = head(0)
    assert "Study revision Rev0. No approved model exists yet. A draft may be present." in blank
    runs = [{"run_id": "run-a", "revision": 1, "role": "baseline"},
            {"run_id": "run-b", "revision": 2, "role": "comparison"}]
    for text in (head(3), head(3, grants={"mesh": True, "results": runs})):
        assert "Study revision Rev3 is the current approved model" in text
        assert "A draft based on Rev3 may be present and is not part of it." in text
    assert "run-a (Rev1); run-b (Rev2)" in head(3, grants={"results": runs})
    assert "Use the supplied scope for access." in head(0, grants={"mesh": True})


def test_the_instructions_separate_a_revision_from_a_radius_and_are_versioned() -> None:
    for prompt in (ENGINEERING_SYSTEM_PROMPT, SCOPED_SYSTEM_PROMPT):
        assert "A radius such as r, r0 or R1 is a dimension of the model" in prompt
    assert instruction_version(ENGINEERING_INSTRUCTION_ID) == "workbench-engineering-system/3f"
    assert instruction_version(SCOPED_INSTRUCTION_ID) == "workbench-engineering-system/3f-scoped"
    assert engineering_tool_catalog().snapshot["schema_version"].endswith("/4")
    assert scoped_tool_catalog({"mesh": True}).snapshot["schema_version"].endswith("/4-scoped")
