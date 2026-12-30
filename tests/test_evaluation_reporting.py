"""Offline regression tests for frozen-label accounting, output and replay."""

import json
from datetime import datetime
from hashlib import sha256
from pathlib import Path

import pytest

from benchmarks import evaluate
from benchmarks.dataset import REAL_DATASET, load_dataset


def case(n, label="green", **extra):
    return dict(url=f"https://github.com/example/pkg/issues/{n}", expected_status=label,
                scenario="test", notes="Pre-run observation", **extra)


def evidence(n):
    data = json.loads((evaluate.CASES_DIR / "green_available.json").read_bytes())
    data["issue"].update(number=n, html_url=case(n)["url"], author_association="NONE", labels=[],
                         updated_at="2026-12-20T00:00:00Z")
    data["fetched_at"] = "2026-12-20T00:00:00Z"
    data.update(reviews=[], pr_discovery_scope=["verified_links", "issue_body", "comments",
                                               "timeline_cross_references"])
    return data


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return evaluate.FIXTURE_NOW

    monkeypatch.setattr(evaluate, "datetime", FixedClock)
    monkeypatch.setenv("GITHUB_TOKEN", "offline-value-only")
    monkeypatch.setattr(evaluate.time, "sleep", lambda _: pytest.fail("real sleep"))
    monkeypatch.setattr(evaluate, "_git", lambda *args: "")

    def execute(rows, retrieve, *args, name="out", code=0):
        dataset = tmp_path / "dataset.json"
        dataset.write_text(rows if isinstance(rows, str) else json.dumps(rows), encoding="utf-8")
        monkeypatch.setattr(evaluate, "_retrieve", retrieve)
        output = tmp_path / name
        actual = evaluate.main(["--json", "--delay", "0", "--dataset", str(dataset),
                                "--output-dir", str(output), *args])
        assert actual == code
        stdout = capsys.readouterr().out
        report = json.loads(stdout)
        assert json.loads((output / "evaluation_report.json").read_bytes()) == report
        assert report["status"] in ("completed", "incomplete", "interrupted")
        assert "ClaimTrace evaluation" in (output / "evaluation_report.md").read_text("utf-8")
        for path in output.rglob("*"):
            if path.is_file():
                assert "offline-value-only" not in path.read_text("utf-8")
        return report

    return execute


def test_provided_split_exact_and_repository_disjoint():
    full, info = load_dataset(REAL_DATASET)
    dev, _ = load_dataset(REAL_DATASET.with_name("real_dataset_dev.json"))
    holdout, _ = load_dataset(REAL_DATASET.with_name("real_dataset_holdout.json"))
    assert (len(full), len(dev), len(holdout)) == (100, 75, 25)
    assert {r["repo"].lower() for r in dev}.isdisjoint(r["repo"].lower() for r in holdout)
    assert info["split_verified"] and info["repositories"] == 40
    assert info["sha256_lf"] == "3df9332c8480b77d3ec8c28fa9bbe207f50c39838f65ab332e461ebaea046571"


@pytest.mark.parametrize("flags", [(), ("--fixtures",), ("--real",), ("--fixtures", "--real")])
def test_modes(run, flags):
    calls = []

    def fetch(slug, number):
        calls.append(number)
        return evidence(number)

    report = run([case(9)], fetch, *flags)
    assert calls == ([9] if "--real" in flags else [])
    assert ("real" in report) == ("--real" in flags)
    assert ("fixtures" in report) == ("--fixtures" in flags or not flags)
    if "fixtures" in report:
        m = report["fixtures"]["metrics"]
        assert m["total"] == m["correct"] == 13
        assert m["diagnostics"]["fixture_control"] == 2
        assert m["adjudicated"]["total"] == 11


def test_distinct_denominators_and_controls(run):
    cases = [case(1, label_status="verified"), case(2, "yellow", label_status="adjudicated"),
             case(3, "gray"), case(4, "gray"), case(5, "red"), case(6, "red", label_status="drift")]
    cases[2]["scenario"] = "nonexistent_issue_404"
    cases[3]["scenario"] = "stale_open_unassigned_no_blocker"

    def retrieve(slug, number):
        ev = evidence(number)
        if number in (3, 4):
            ev.update(issue=None, retrieval_status="failed", errors=[{"source": "issue", "status": 404}])
        if number in (5, 6):
            ev["issue"]["assignees"] = ["alice"]
        return ev

    data = run(cases, retrieve, "--real", code=1)["real"]
    rows, m = data["rows"], data["metrics"]
    assert [r["diagnostic"] for r in rows] == [
        "correct", "classification_disagreement", "expected_404", "operational_failure",
        "unverified_match", "changed_label"]
    assert not rows[3]["correct"] and rows[3]["predicted"] == "gray"
    assert m["correct"] == 4 and m["total"] == 6
    assert m["complete_retrieval"]["accuracy"] == .75 and m["coverage"] == .6667
    assert m["adjudicated"]["total"] == 2 and m["adjudicated"]["accuracy"] == .5
    assert m["green_precision"] == .5 and m["false_available_rate"] == .2
    assert m["false_available_count"] == 1 and m["expected_not_green"] == 5
    assert m["confusion_matrix"]["gray"]["gray"] == 2 and m["per_class_recall"]["gray"] == .5
    assert m["false_available_cases"] == [rows[1]["case_id"]]


@pytest.mark.parametrize("data", ["{", "[]", "null", "[1]", [{}], [case(2, "blue")],
                                   [case(1, case_id="../escape")]])
def test_bad_inputs_still_write_artifacts(run, data):
    result = run(data, lambda *_: pytest.fail("network"), "--real", code=1)
    assert result["errors"] and result["status"] == "incomplete"
    assert result["real"]["metrics"]["correct"] == 0


@pytest.mark.parametrize("failure", ["partial", "failed", "invalid", "timeout", "malformed", "private"])
def test_unexpected_gray_not_credited(run, failure):
    def fetch(*_):
        if failure == "timeout":
            raise TimeoutError("offline-value-only")
        if failure == "malformed":
            return None
        ev = evidence(1)
        if failure == "invalid":
            ev["issue"]["state"] = "broken"
        elif failure == "private":
            ev["repository"] = {"private": True}
            ev["issue"]["title"] = "private-data"
        else:
            ev.update(retrieval_status=failure, errors=["sensitive-value"])
        return ev
    result = run([case(1, "gray")], fetch, "--real", code=1)
    assert "private-data" not in str(result) and "sensitive-value" not in str(result)
    row = result["real"]["rows"][0]
    assert row["predicted"] == "gray" and not row["correct"]
    assert result["real"]["metrics"]["coverage"] == 0


def test_rate_limit_stops_and_preserves_scheduled_denominator(run):
    def retrieve(slug, n):
        assert n == 1
        return dict(evidence(n), retrieval_status="partial",
                    errors=[{"status": 429, "error": "GitHubRateLimitError", "source": "comments"}])
    data = run([case(1), case(2)], retrieve, "--real", code=1)["real"]
    assert data["metrics"]["attempted"] == 1 and data["metrics"]["total"] == 2
    assert data["rows"][1]["predicted"] is None


def test_snapshot_replay_checksums_and_original_clock(run, tmp_path):
    def retrieve(slug, n):
        ev = evidence(n)
        ev["issue"]["body"] = "offline-value-only Bearer unsafe123 ghp_badtest"
        ev["headers"] = {"Authorization": "never-keep"}
        return ev
    cases = [case(1, case_id="EXAMPLE")]
    initial = run(cases, retrieve, "--real")["real"]
    output = tmp_path / "out"
    snapshot = output / "snapshots" / "EXAMPLE.json"
    assert all(s not in snapshot.read_text("utf-8") for s in ("unsafe123", "ghp_badtest", "never-keep"))
    assert sha256(snapshot.read_bytes()).hexdigest() == initial["rows"][0]["snapshot_sha256"]
    args = ["--real", "--replay", str(output)]
    replay = run(cases, lambda *_: pytest.fail("network"), *args, name="replay")["real"]
    assert replay["metrics"] == initial["metrics"]
    assert replay["rows"][0]["classification_clock"] == initial["rows"][0]["classification_clock"]
    snapshot.write_text("{}", encoding="utf-8")
    bad = run(cases, None, *args, name="bad", code=1)["real"]
    assert bad["rows"][0]["diagnostic"] == "snapshot_error"


def test_interrupt_and_resume(run, tmp_path):
    def interrupt(slug, n):
        if n == 2:
            raise KeyboardInterrupt
        return evidence(n)
    cases = [case(1), case(2)]
    result = run(cases, interrupt, "--real", code=130)
    assert result["status"] == "interrupted"
    assert result["real"]["metrics"]["correct"] == 1
    calls = []

    def resume(slug, n):
        calls.append(n)
        return evidence(n)
    resumed = run(cases, resume, "--real", "--resume", str(tmp_path / "out"), name="retry")
    assert calls == [2] and resumed["real"]["metrics"]["correct"] == 2


def test_missing_scope_and_errors_are_not_complete(run):
    def fetch(slug, n):
        ev = evidence(n)
        if n == 1:
            ev["pr_discovery_scope"].remove("verified_links")
        else:
            ev["errors"] = [{"source": "comments", "error": "ReadTimeout"}]
        return ev
    report = run([case(1), case(2)], fetch, "--real", code=1)
    for row in report["real"]["rows"]:
        assert row["diagnostic"] == "invalid_evidence"
        assert row["predicted"] == "gray" and not row["eligible"]


def test_control_needs_exact_observed_failure(run):
    failure = {"retrieval_status": "failed", "issue": None,
               "errors": [{"source": "issue", "status": 403}]}
    item = dict(case(1, "gray"), scenario="nonexistent_issue_404")
    data = run([item], lambda *_: failure, "--real", code=1)["real"]
    assert data["metrics"]["correct"] == 0
    assert data["rows"][0]["diagnostic"] == "operational_failure"


def test_classifier_exception_is_not_a_prediction(run, monkeypatch):
    def crash(*args, **kwargs):
        raise RuntimeError("offline-value-only")
    monkeypatch.setattr(evaluate, "classify_if_complete", crash)
    data = run([case(1, "gray")], lambda *_: evidence(1), "--real", code=1)["real"]
    assert data["rows"][0]["predicted"] is None
    assert data["metrics"]["unscored_predictions"] == 1


def test_freeze_rejects_changed_labels_on_resume(run, tmp_path):
    run([case(1)], lambda *_: evidence(1), "--real")
    data = run([case(1, "red")], lambda *_: pytest.fail("network"),
               "--real", "--resume", str(tmp_path / "out"), name="changed", code=1)
    assert data["errors"] and data["real"]["metrics"]["attempted"] == 0


def test_synthetic_quota_budget(monkeypatch):
    import httpx
    import time
    from unittest.mock import Mock

    clock = Mock()
    clock.time.return_value = 100
    monkeypatch.setattr(evaluate, "time", clock)
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: httpx.Response(
        200, request=httpx.Request("GET", "https://api.github.com/rate_limit"),
        json={"resources": {"core": {"remaining": 1, "reset": 120}}}))
    budget = evaluate.TimelineBudget(25)
    budget.before_case()
    clock.sleep.assert_called_once_with(22)
    with pytest.raises(RuntimeError):
        budget.before_case()
    assert clock.sleep.call_count == 1


def test_unsafe_metadata_and_private_response_never_persist(run, tmp_path):
    def fetch(*_):
        return {"repository": {"visibility": "private"}, "issue": {"body": "private data"},
                "secret": "never-save", "headers": {"Authorization": "never-save"}}
    run([dict(case(1), notes="token=abc12345")], fetch, "--real", code=1)
    for f in (tmp_path / "out").rglob("*"):
        if f.is_file():
            text = f.read_text("utf8")
            assert not any(s in text for s in ("abc12345", "never-save", "private data"))


def test_corrupt_fixture_and_malformed_dataset_are_isolated(run, tmp_path, monkeypatch):
    cases = tmp_path / "cases"
    cases.mkdir()
    (cases / "green_corrupt.json").write_text("{")
    monkeypatch.setattr(evaluate, "CASES_DIR", cases)
    result = run("{", None, "--fixtures", "--real", code=1)
    assert result["fixtures"]["rows"][0]["diagnostic"] == "evaluation_error"
    assert result["real"]["metrics"]["total"] == 0
    assert len(result["errors"]) == 2
