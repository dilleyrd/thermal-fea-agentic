"""E24: the owner review record is independent of automated qualification and approvals."""

from __future__ import annotations

from pathlib import Path

import pytest

from thermalfea.core.errors import ModelError
from thermalfea.study import review


def test_e24_partial_review_round_trip_and_no_inferred_acceptance(tmp_path: Path):
    rec = review.blank({"commit": "abc1234", "version": "0.2.0"}, reviewer="owner")
    assert {i["outcome"] for i in rec["investigations"].values()} == {"Not evaluated"}
    review.set_outcome(rec, "U01", "Pass", by="owner", observed="333.33 W, 33.33 K",
                       evidence=["u01.tfstudy run-1"])
    review.set_outcome(rec, "U03", "Blocked", by="owner",
                       observed="needed a developer to pick the seat")
    review.set_outcome(rec, "U04", "Fail", by="owner", observed="baseline lost")
    with pytest.raises(ModelError, match="only the engineering owner"):
        review.set_outcome(rec, "U02", "Pass", by="automated tests")
    with pytest.raises(ModelError, match="unconditional acceptance"):
        review.dispose(rec, decision="accepted", owner="owner",
                       technical_qualification_complete=True)
    with pytest.raises(ModelError, match="limited acceptance"):
        review.dispose(rec, decision="accepted_limited", owner="owner",
                       technical_qualification_complete=True)
    path = review.save(rec, tmp_path / "owner-review.json")
    back = review.load(path)
    inv = back["investigations"]
    assert inv["U01"]["outcome"] == "Pass" and inv["U01"]["evidence"] == ["u01.tfstudy run-1"]
    assert inv["U03"]["outcome"] == "Blocked" and inv["U04"]["outcome"] == "Fail"
    assert inv["U05"]["outcome"] == "Not evaluated"
    assert back["disposition"]["decision"] is None  # nothing inferred
    assert back["automated_qualification"]["reference"] is None
    html = review.to_html(back)
    assert "U05" in html and "Blocked" in html and "the automated test results" in html.lower()
