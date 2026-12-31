from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from benchmarks.evaluate import compute_metrics, expected_status_from_fixture_name
from engine.classifier import classify_if_complete, classify_issue

CASES = Path(__file__).resolve().parent.parent / "benchmarks" / "cases"
NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)


def _load(name: str) -> dict:
    return json.loads((CASES / name).read_text(encoding="utf-8"))


def test_all_four_statuses_covered():
    for filename, status in [
        ("green_available.json", "green"),
        ("yellow_ownership_claim.json", "yellow"),
        ("red_assigned.json", "red"),
        ("gray_stale.json", "gray"),
    ]:
        assert classify_if_complete(_load(filename), now=NOW)["status"] == status


def test_red_beats_yellow():
    ev = _load("yellow_ownership_claim.json")
    ev["issue"]["assignees"] = ["bob"]
    assert classify_issue(ev, now=NOW)["status"] == "red"


def test_yellow_beats_stale_gray():
    ev = _load("yellow_ownership_claim.json")
    ev["comments"][0]["created_at"] = "2026-08-01T00:00:00Z"
    ev["issue"]["updated_at"] = "2026-08-01T00:00:00Z"
    ev["issue"]["created_at"] = "2026-07-01T00:00:00Z"
    assert classify_issue(ev, now=NOW)["status"] == "yellow"


def test_invalid_schema_beats_red_signal():
    ev = _load("red_assigned.json")
    ev["issue"]["state"] = "invalid"
    result = classify_if_complete(ev, now=NOW)
    assert result["status"] == "gray"
    assert any("invalid" in r.lower() for r in result["reasons"])


def test_retrieval_failed_beats_all_other_signals():
    ev = _load("red_assigned.json")
    ev["retrieval_status"] = "failed"
    ev["errors"] = ["timeout"]
    result = classify_if_complete(ev, now=NOW)
    assert result["status"] == "gray"
    assert any("retrieval failed" in r.lower() for r in result["reasons"])


def test_red_reasons_and_next_action():
    result = classify_if_complete(_load("red_assigned.json"), now=NOW)
    assert result["reasons"]
    assert "assigned" in result["next_action"].lower()


def test_yellow_reasons_and_next_action():
    result = classify_if_complete(_load("yellow_maintainer_hold.json"), now=NOW)
    assert result["reasons"]
    assert (
        "wait" in result["next_action"].lower()
        or "discussion" in result["next_action"].lower()
    )


def test_gray_reasons_and_next_action():
    result = classify_if_complete(_load("gray_retrieval_failed.json"), now=NOW)
    assert result["reasons"]
    assert result["next_action"]


def test_evidence_urls_include_issue_url_and_are_unique():
    result = classify_if_complete(_load("red_open_pr.json"), now=NOW)
    urls = result["evidence_urls"]
    assert urls
    assert len(urls) == len(set(urls))
    assert any("/issues/104" in u for u in urls)
    assert any("/pull/204" in u for u in urls)


def test_signals_have_required_fields():
    result = classify_if_complete(_load("red_maintainer_working.json"), now=NOW)
    assert result["signals"]
    for sig in result["signals"]:
        assert {"kind", "source", "author", "text", "url", "created_at"} <= set(sig)


def test_classify_if_complete_never_raises():
    result = classify_if_complete({"bad": "payload"})
    assert result["status"] == "gray"
    assert set(result) == {
        "status",
        "reasons",
        "next_action",
        "evidence_urls",
        "signals",
    }


def test_partial_retrieval_no_signals_is_gray():
    ev = _load("green_available.json")
    ev["retrieval_status"] = "partial"
    assert classify_if_complete(ev, now=NOW)["status"] == "gray"


def test_partial_retrieval_with_red_raw_classifier_is_red():
    ev = _load("red_assigned.json")
    ev["retrieval_status"] = "partial"
    assert classify_issue(ev, now=NOW)["status"] == "red"


def test_partial_retrieval_with_red_forces_gray_in_classify_if_complete():
    ev = _load("red_assigned.json")
    ev["retrieval_status"] = "partial"
    result = classify_if_complete(ev, now=NOW)
    assert result["status"] == "gray"
    assert any("partial" in r.lower() for r in result["reasons"])


def test_fixture_expected_names():
    assert expected_status_from_fixture_name("green_available.json") == "green"
    assert expected_status_from_fixture_name("red_open_pr.json") == "red"


def test_compute_metrics_accuracy_and_false_available():
    metrics = compute_metrics(
        expected=["green", "red", "yellow", "gray"],
        predicted=["green", "green", "yellow", "gray"],
    )
    assert metrics["total"] == 4
    assert metrics["correct"] == 3
    assert metrics["accuracy"] == 0.75
    assert metrics["expected_not_green"] == 3
    assert metrics["false_available_count"] == 1
    assert metrics["false_available_rate"] == round(1 / 3, 4)


def test_compute_metrics_empty():
    metrics = compute_metrics([], [])
    assert metrics["accuracy"] == 0.0
    assert metrics["false_available_rate"] == 0.0
