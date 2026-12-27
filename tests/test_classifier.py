"""End-to-end classifier tests using the mock cases."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from engine import classify_issue

CASES = Path(__file__).resolve().parent.parent / "benchmarks" / "cases"
NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)


def _load(name: str) -> dict:
    return json.loads((CASES / name).read_text(encoding="utf-8"))


def _classify(name: str) -> dict:
    return classify_issue(_load(name), now=NOW)


@pytest.mark.parametrize("name,expected", [
    ("green_available.json", "green"),
    ("green_with_benign_comments.json", "green"),
    ("red_assigned.json", "red"),
    ("red_open_pr.json", "red"),
    ("red_merged_pr.json", "red"),
    ("red_closed_issue.json", "red"),
    ("red_maintainer_working.json", "red"),
    ("yellow_ownership_claim.json", "yellow"),
    ("yellow_maintainer_hold.json", "yellow"),
    ("yellow_closed_unmerged_pr.json", "yellow"),
    ("gray_stale.json", "gray"),
    ("gray_invalid_schema.json", "gray"),
    ("gray_retrieval_failed.json", "gray"),
])
def test_mock_case_status(name, expected):
    result = _classify(name)
    assert result["status"] == expected, (
        f"{name}: got {result['status']}, reasons={result['reasons']}"
    )


def test_result_has_expected_keys():
    result = _classify("green_available.json")
    assert set(result) == {
        "status", "reasons", "next_action", "evidence_urls", "signals",
    }


def test_green_has_next_action():
    result = _classify("green_available.json")
    assert "PR" in result["next_action"] or "open" in result["next_action"].lower()


def test_red_assigned_next_action():
    result = _classify("red_assigned.json")
    assert "assigned" in result["next_action"].lower()


def test_red_merged_pr_next_action():
    result = _classify("red_merged_pr.json")
    assert "merged" in result["next_action"].lower()


def test_red_open_pr_next_action():
    result = _classify("red_open_pr.json")
    assert "working" in result["next_action"].lower()


def test_yellow_hold_next_action():
    result = _classify("yellow_maintainer_hold.json")
    assert "wait" in result["next_action"].lower() or "discussion" in result["next_action"].lower()


def test_gray_invalid_schema_mentions_invalid():
    result = _classify("gray_invalid_schema.json")
    assert any("invalid" in r.lower() for r in result["reasons"])


def test_gray_retrieval_failed_mentions_retrieval():
    result = _classify("gray_retrieval_failed.json")
    assert any("retrieval failed" in r.lower() for r in result["reasons"])


def test_gray_stale_mentions_days():
    result = _classify("gray_stale.json")
    assert any("days old" in r for r in result["reasons"])


# ---------------------------------------------------------------------------
# Priority tests
# ---------------------------------------------------------------------------

def test_red_beats_yellow():
    ev = _load("yellow_ownership_claim.json")
    ev["issue"]["assignees"] = ["bob"]  # adds red signal
    result = classify_issue(ev, now=NOW)
    assert result["status"] == "red"


def test_yellow_beats_stale():
    ev = _load("yellow_ownership_claim.json")
    ev["issue"]["updated_at"] = "2026-08-01T00:00:00Z"
    ev["issue"]["created_at"] = "2026-07-01T00:00:00Z"
    # remove comment timestamp so staleness applies to the yellow claim too
    ev["comments"][0]["created_at"] = "2026-08-02T00:00:00Z"
    result = classify_issue(ev, now=NOW)
    assert result["status"] == "yellow"


def test_partial_retrieval_green_with_no_signals_is_gray():
    ev = _load("green_available.json")
    ev["retrieval_status"] = "partial"
    result = classify_issue(ev, now=NOW)
    assert result["status"] == "gray"
    assert any("partial" in r.lower() for r in result["reasons"])


def test_partial_retrieval_with_red_still_red():
    ev = _load("red_assigned.json")
    ev["retrieval_status"] = "partial"
    result = classify_issue(ev, now=NOW)
    assert result["status"] == "red"


# ---------------------------------------------------------------------------
# Structure / signals / URLs
# ---------------------------------------------------------------------------

def test_signals_have_required_shape():
    result = _classify("red_maintainer_working.json")
    assert result["signals"]
    for sig in result["signals"]:
        assert {"kind", "source", "author", "text", "url", "created_at"} <= set(sig)


def test_evidence_urls_include_issue_url():
    result = _classify("red_assigned.json")
    assert any("/issues/103" in u for u in result["evidence_urls"])


def test_evidence_urls_deduped():
    result = _classify("red_maintainer_working.json")
    assert len(result["evidence_urls"]) == len(set(result["evidence_urls"]))


def test_multiple_red_signals_all_reported():
    ev = _load("red_open_pr.json")
    ev["issue"]["assignees"] = ["bob"]
    result = classify_issue(ev, now=NOW)
    kinds = {s["kind"] for s in result["signals"]}
    assert "assigned" in kinds and "open_linked_pr" in kinds


def test_errors_field_preserved_on_retrieval_failed():
    result = _classify("gray_retrieval_failed.json")
    assert any("404" in r for r in result["reasons"])


def test_classify_accepts_custom_max_age():
    ev = _load("green_available.json")
    # updated 2026-12-10, NOW is 2026-12-20 => 10 days; threshold 5 => stale
    result = classify_issue(ev, now=NOW, max_age_days=5)
    assert result["status"] == "gray"
    kinds = {s["kind"] for s in result["signals"]}
    assert "stale" in kinds


def test_classify_issue_is_deterministic():
    a = classify_issue(_load("yellow_ownership_claim.json"), now=NOW)
    b = classify_issue(_load("yellow_ownership_claim.json"), now=NOW)
    assert a == b
# --- classify_if_complete ---

def test_classify_if_complete_complete_passthrough():
    from engine.classifier import classify_if_complete
    ev = _load("green_available.json")
    out = classify_if_complete(ev, now=NOW)
    assert out["status"] == "green"


def test_classify_if_complete_failed_is_gray():
    from engine.classifier import classify_if_complete
    ev = _load("gray_retrieval_failed.json")
    out = classify_if_complete(ev, now=NOW)
    assert out["status"] == "gray"
    assert any("retrieval failed" in r.lower() for r in out["reasons"])


def test_classify_if_complete_partial_no_signals_is_gray():
    from engine.classifier import classify_if_complete
    ev = _load("green_available.json")
    ev["retrieval_status"] = "partial"
    out = classify_if_complete(ev, now=NOW)
    assert out["status"] == "gray"
    assert any("partial" in r.lower() for r in out["reasons"])


def test_classify_if_complete_never_raises_on_garbage():
    from engine.classifier import classify_if_complete
    out = classify_if_complete({"nonsense": True})
    assert out["status"] == "gray"
    assert set(out) == {"status", "reasons", "next_action", "evidence_urls", "signals"}
