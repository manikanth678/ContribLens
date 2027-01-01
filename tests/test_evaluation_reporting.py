"""Offline regression tests for frozen-label accounting, output and replay."""

import json
from datetime import datetime
from hashlib import sha256
from pathlib import Path

import pytest

from benchmarks import evaluate
from benchmarks.dataset import REAL_DATASET, load_dataset
from benchmarks.reporting import EXTENDED_METRICS, markdown, metrics, wilson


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
    inventory = json.dumps(info["asset_sha256_lf"], sort_keys=True).encode()
    assert sha256(inventory).hexdigest() == "e18562eefba43940a4f79fd7dc8a71001921003cbcad705d48c9e1c8097a09b5"
    _, fixtures = evaluate._cases("fixtures", None)
    assert fixtures["sha256_lf"] == "372d3f4500144ed4ffc1a329bc7e7d9b1e03e5679ee478960659306f8a282066"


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
        assert m["complete_retrieval"]["total"] == m["complete_retrieval"]["correct"] == 11
        assert m["adjudicated"]["total"] == 0 and m["adjudicated"]["accuracy"] is None


def test_distinct_denominators_and_controls(run):
    review = dict(verification_status="independent_human", reviewed_at="2026-12-19T09:00:00Z")
    cases = [case(1, label_status="verified", review_id="mock1", **review),
             case(2, "yellow", label_status="adjudicated", review_id="mock2", **review),
             case(3, "gray"), case(4, "gray"), case(5, "red"), case(6, "red", label_status="drift")]
    cases[2]["scenario"] = "nonexistent_issue_404"
    cases[3]["scenario"] = "stale_open_unassigned_no_blocker"

    def retrieve(slug, number):
        ev = evidence(number)
        if number in (3, 4):
            ev.update(issue=None, retrieval_status="failed", pr_discovery_scope=[],
                      errors=[{"source": "issue", "error": "HTTPStatusError", "status": 404}])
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
    assert m["per_class_precision"]["gray"] == .5
    assert m["per_class_f1"]["gray"] == .5
    assert m["per_class_precision"]["green"] == m["green_precision"]
    assert m["per_class_precision"]["yellow"] is None
    assert m["per_class_f1"]["yellow"] == 0
    assert m["macro_f1"] == .5417
    assert m["complete_retrieval"]["macro_f1"] is None
    assert m["coverage_wilson_95"] == wilson(4, 6)
    assert m["wilson_95"]["false_available_rate"] == wilson(1, 5)


def test_uncertainty_distinguishes_zero_events_from_no_observations():
    assert wilson(0, 75) == [0, .0487]
    assert wilson(75, 75) == [.9513, 1]
    assert wilson(0, 0) is None
    empty = metrics([])
    assert empty["macro_f1"] is None
    assert all(v is None for v in empty["wilson_95"].values())
    assert all(v is None for v in empty["per_class_precision"].values())
    assert all(v is None for v in empty["per_class_f1"].values())
    rows = [{"expected": s, "predicted": None, "correct": False} for s in evaluate.STATUSES]
    missing = metrics(rows)
    assert missing["macro_f1"] == 0 and missing["unscored_predictions"] == 4
    assert missing["wilson_95"]["green_precision"] is None
    assert missing["per_class_f1"] == dict.fromkeys(evaluate.STATUSES, 0)


def test_label_and_evidence_provenance_are_separate(run, tmp_path):
    live = run([case(1)], lambda *_: evidence(1), "--real", "--fixtures")
    replay = run([case(1)], None, "--real", "--replay", str(tmp_path / "out"), name="replayed")
    assert live["fixtures"]["label_source"] == "synthetic expectations"
    assert live["real"]["evidence_source"] == "live retrieval"
    assert replay["real"]["evidence_source"] == "historical snapshots (offline)"
    assert live["real"]["label_source"] == replay["real"]["label_source"] == "custom labels (see row provenance)"
    assert replay["real"]["metrics"] == live["real"]["metrics"]


def test_v1_reports_remain_readable_but_mixed_metric_versions_are_invalid(run):
    report = run([case(1)], lambda *_: evidence(1), "--real")
    section = report["real"]
    section.pop("evidence_source")
    section.pop("label_source")
    result = section["metrics"]
    for group in [result, result["complete_retrieval"], result["adjudicated"]]:
        for key in EXTENDED_METRICS:
            group.pop(key)
    with pytest.raises(ValueError):
        evaluate.validate_result(result)
    result.pop("coverage_wilson_95")
    assert evaluate.validate_result(result)
    assert "ClaimTrace evaluation" in markdown(report)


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
    from unittest.mock import Mock

    import httpx

    clock = Mock()
    clock.time.return_value = 100
    monkeypatch.setattr(evaluate, "time", clock)
    remaining = iter([1, 2, 1])
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: httpx.Response(
        200, request=httpx.Request("GET", "https://api.github.com/rate_limit"),
        json={"resources": {"core": {"remaining": next(remaining), "reset": 120}}}))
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


@pytest.mark.parametrize("source", [None, {}, {"real": None}, {"real": {"rows": []}}])
def test_replay_is_strictly_offline_even_with_broken_source(run, tmp_path, monkeypatch, source):
    prior = tmp_path / "prior"
    prior.mkdir()
    (prior / "evaluation_report.json").write_text(json.dumps(source))
    monkeypatch.setattr(evaluate.TimelineBudget, "before_case", lambda *_: pytest.fail("quota request"))
    report = run([case(1)], lambda *_: pytest.fail("live retrieval"), "--real", "--max-wait", "10",
                 "--replay", str(prior), code=1)
    assert report["errors"] and report["real"]["metrics"]["attempted"] == 0


def test_missing_fixture_section_does_not_run_fresh_cases(run, tmp_path):
    run([case(1)], lambda *_: evidence(1), "--real")
    report = run([case(1)], None, "--replay", str(tmp_path / "out"), name="again", code=1)
    assert report["fixtures"]["metrics"]["attempted"] == 0


@pytest.mark.parametrize("mutation", [
    "duplicate", "clock", "retrieved", "split", "label_status", "notes", "attempted", "late_clock",
])
def test_changed_source_inventory_or_clock_fails_closed(run, tmp_path, mutation):
    cases = [case(1)]
    first = run(cases, lambda *_: evidence(1), "--real")
    rows = first["real"]["rows"]
    if mutation == "duplicate":
        rows.append(rows[0])
    elif mutation == "clock":
        rows[0]["classification_clock"] = "2030-02-02"
    elif mutation == "retrieved":
        rows[0]["retrieved_at"] = "not-a-date"
    elif mutation == "attempted":
        rows[0]["attempted"] = False
    elif mutation == "late_clock":
        rows[0]["classification_clock"] = "2030-12-20T00:00:00Z"
    else:
        rows[0][mutation] = "changed"
    (tmp_path / "out/evaluation_report.json").write_text(json.dumps(first))
    replay = run(cases, lambda *_: pytest.fail("live"), "--real", "--replay", str(tmp_path / "out"),
                 name="replay", code=1)
    assert replay["errors"] and not replay["real"]["metrics"]["correct"]


def test_fixture_replay_is_portable_across_git_line_endings(run, tmp_path, monkeypatch):
    cases = tmp_path / "cases"
    cases.mkdir()
    path = cases / "green_test.json"
    original = (evaluate.CASES_DIR / "green_available.json").read_bytes().replace(b"\r\n", b"\n")
    monkeypatch.setattr(evaluate, "CASES_DIR", cases)
    path.write_bytes(original)
    report = run([], None, "--fixtures")
    # A pre-portability Linux report only has the original fixture hash.
    del report["fixtures"]["dataset"]["sha256_lf"]
    (tmp_path / "out/evaluation_report.json").write_text(json.dumps(report))
    path.write_bytes(original.replace(b"\n", b"\r\n"))
    replay = run([], None, "--fixtures", "--replay", str(tmp_path / "out"), name="win")
    assert replay["fixtures"]["metrics"] == report["fixtures"]["metrics"]
    assert replay["fixtures"]["rows"][0]["snapshot_sha256"] == report["fixtures"]["rows"][0]["snapshot_sha256"]
    path.write_bytes(original.replace(b'"open"', b'"closed"'))
    changed = run([], None, "--fixtures", "--replay", str(tmp_path / "out"), name="tamper", code=1)
    assert changed["errors"]


def test_catalog_changes_cannot_modify_replay_cohort():
    _, info = load_dataset(REAL_DATASET)
    old = dict(info)
    old["asset_sha256_lf"] = {**info["asset_sha256_lf"], "label_catalog": "changed"}
    with pytest.raises(ValueError, match="catalog"):
        evaluate._cached_rows({"dataset": old, "rows": []}, info, [], False)


def test_replay_keeps_unattempted_denominator(run, tmp_path):
    cases = [case(1), case(2)]
    limited = dict(evidence(1), retrieval_status="partial",
                   errors=[{"source": "timeline", "error": "GitHubRateLimitError", "status": 429}])
    first = run(cases, lambda *_: limited, "--real", code=1)
    replay = run(cases, lambda *_: pytest.fail("network"), "--real", "--replay", str(tmp_path / "out"),
                 name="replay", code=1)
    assert replay["real"]["metrics"] == first["real"]["metrics"]
    assert replay["real"]["rows"][1]["diagnostic"] == "not_run"
    assert replay["real"]["metrics"]["attempted"] == 1
    assert replay["real"]["metrics"]["per_class_errors"]["green"] == 2


@pytest.mark.parametrize("status", [401, 403, 404, 429, 500])
def test_control_cannot_mask_mixed_failures(run, status):
    item = dict(case(1, "gray"), scenario="nonexistent_issue_404")
    failure = {"retrieval_status": "failed", "issue": None, "errors": [
        {"source": "issue", "status": 404}, {"source": "comments", "status": status},
    ]}
    data = run([item], lambda *_: failure, "--real", code=1)["real"]
    assert data["metrics"]["correct"] == 0
    assert data["rows"][0]["diagnostic"] == "operational_failure"


def test_complete_classifier_crash_still_counts_and_can_replay(run, monkeypatch, tmp_path):
    cases = [case(1)]
    with monkeypatch.context() as patch:
        patch.setattr(evaluate, "classify_if_complete", lambda *a, **kw: 1 / 0)
        failed = run(cases, lambda *_: evidence(1), "--real", code=1)["real"]
    assert failed["metrics"]["complete_retrieval"]["unscored_predictions"] == 1
    assert failed["metrics"]["coverage"] == 1 and failed["metrics"]["correct"] == 0
    replay = run(cases, lambda *_: pytest.fail("live"), "--real", "--replay", str(tmp_path / "out"),
                 name="recovered")["real"]
    assert replay["rows"][0]["classification_clock"] == failed["rows"][0]["classification_clock"]
    assert replay["metrics"]["correct"] == 1


def test_bare_status_never_implies_human_adjudication(run):
    cases = [case(1, label_status="verified"), case(2, label_status="adjudicated"),
             case(3, label_status="verified", verification_status="independent_human", review_id="test")]
    data = run(cases, lambda _, n: evidence(n), "--real")["real"]
    assert data["metrics"]["correct"] == 3
    assert data["metrics"]["adjudicated"]["total"] == 0
    assert data["metrics"]["adjudicated"]["accuracy"] is None


def test_invalid_input_ids_cannot_collide_or_become_windows_devices(run):
    rows = [case(1, case_id="invalid_2"), {}, case(3, case_id="CON")]
    data = run(rows, lambda *_: pytest.fail("live"), "--real", code=1)["real"]
    assert len({r["case_id"] for r in data["rows"]}) == 3
    assert data["metrics"]["attempted"] == 0


def test_private_nested_repository_drops_siblings_and_redacts_credentials(run, tmp_path):
    def fetch(_, n):
        data = evidence(n)
        if n == 1:
            data["issue"]["repository"] = {"visibility": "private"}
            data["comments"] = [{"body": "sensitive-sibling"}]
        else:
            data["issue"]["body"] = (
                'Authorization: Basic dGVzdC1vbmx5\n{"token": "synthetic-quoted"}\n'
                "password = 'mock confidential phrase'"
            )
        return data

    report = run([case(1), case(2)], fetch, "--real", code=1)
    assert report["real"]["rows"][0]["retrieval_status"] == "failed"
    for path in (tmp_path / "out").rglob("*"):
        if path.is_file():
            assert not any(s in path.read_text("utf-8") for s in (
                "sensitive-sibling", "dGVzdC1vbmx5", "synthetic-quoted", "confidential phrase",
            ))


def test_unexpected_fixture_disagreement_fails_run(run, tmp_path, monkeypatch):
    cases = tmp_path / "cases"
    cases.mkdir()
    (cases / "red_mismatch.json").write_text(json.dumps(evidence(1)))
    monkeypatch.setattr(evaluate, "CASES_DIR", cases)
    report = run([], None, "--fixtures", code=1)
    assert report["fixtures"]["metrics"]["false_available_count"] == 1
    assert "red_mismatch" in report["errors"][0]


def test_detector_exception_must_not_turn_into_a_credited_gray(run, monkeypatch):
    monkeypatch.setattr("engine.classifier.analyze_comments", lambda _: 1 / 0)
    data = run([case(1, "gray")], lambda *_: evidence(1), "--real", code=1)["real"]
    row, = data["rows"]
    assert row["diagnostic"] == "evaluation_error" and row["predicted"] is None
    assert row["eligible"] and not row["correct"]
    assert data["metrics"]["complete_retrieval"]["unscored_predictions"] == 1


@pytest.mark.parametrize("bad", ["scope", "repository", "label", "timestamp", "discussion"])
def test_normalization_never_repairs_invalid_evidence_into_green(run, bad):
    def fetch(*_):
        data = evidence(1)
        if bad == "scope":
            data["pr_discovery_scope"].append(None)
        elif bad == "repository":
            data["repository"] = {"full_name": "wrong/repository"}
        elif bad == "label":
            data["issue"]["labels"] = ["needs triage", {}]
        elif bad == "timestamp":
            data["fetched_at"] = {}
        else:
            data["verified_discussions"] = ["https://example.org/untrusted"]
        return data

    row, = run([case(1)], fetch, "--real", code=1)["real"]["rows"]
    assert row["predicted"] == "gray" and not row["eligible"]
    assert row["diagnostic"] == "invalid_evidence"


def test_secret_shaped_logins_cannot_cancel_each_others_claims(run, tmp_path):
    def fetch(*_):
        data = evidence(1)
        for n, (author, role, text) in enumerate([
            ("sk-synthetic-alpha", "MEMBER", "I am working on this."),
            ("sk-synthetic-bravo", "NONE", "I withdraw my claim."),
        ], 1):
            stamp = f"2026-12-1{n}T00:00:00Z"
            data["comments"].append(dict(
                id=n, author=author, author_association=role, body=text, created_at=stamp, updated_at=stamp,
                html_url=data["issue"]["html_url"] + f"#issuecomment-{n}",
            ))
        return data

    row, = run([case(1, "red")], fetch, "--real")["real"]["rows"]
    assert row["predicted"] == "red" and row["signal_kinds"] == ["maintainer_working"]
    for f in (tmp_path / "out").rglob("*"):
        if f.is_file():
            assert "sk-synthetic-" not in f.read_text("utf-8")


def test_prefixed_credential_names_are_masked_in_every_artifact(run, tmp_path):
    def fetch(*_):
        data = evidence(1)
        data["issue"]["body"] = (
            "DATABASE_PASSWORD=synthetic-alpha\nMY_API_KEY='synthetic-bravo charlie'\n"
            'AWS_SESSION_TOKEN="synthetic-delta"\nEXAMPLE_GITHUB_TOKEN=synthetic-echo'
        )
        return data

    run([case(1)], fetch, "--real")
    for f in (tmp_path / "out").rglob("*"):
        if f.is_file():
            assert "synthetic-" not in f.read_text("utf-8")


@pytest.mark.parametrize("source,code", [
    ("issue:secondary", "HTTPStatusError"), ("issue:", "HTTPStatusError"),
    ("issue", "ReadTimeout"), ("repository", "HTTPStatusError"),
])
def test_control_rejects_unrelated_error_codes_and_sources(run, source, code):
    failure = dict(issue=None, retrieval_status="failed", errors=[dict(source=source, error=code, status=404)])
    item = dict(case(1, "gray"), scenario="nonexistent_issue_404")
    row, = run([item], lambda *_: failure, "--real", code=1)["real"]["rows"]
    assert row["diagnostic"] == "operational_failure" and not row["correct"]


@pytest.mark.parametrize("bad", [{}, {"issue": "invalid"}, {"issue": None, "reviews": {}}])
def test_control_requires_explicitly_absent_issue_and_no_hidden_records(run, bad):
    failure = dict(retrieval_status="failed", errors=[dict(source="issue", status=404)], **bad)
    item = dict(case(1, "gray"), scenario="nonexistent_issue_404")
    row, = run([item], lambda *_: failure, "--real", code=1)["real"]["rows"]
    assert row["diagnostic"] == "operational_failure" and not row["correct"]


@pytest.mark.parametrize("change", [
    {"errors": [{"source": "issue", "status": 404, "error": "not an HTTP error"}]},
    {"errors": [{"source": "issue", "status": 404}]},
    {"errors": [{"source": "issue", "status": 404, "error": "RetrievalError"}]},
    {"verified_discussions": ["https://github.com/example/pkg/discussions/22"]},
    {"pr_discovery_scope": ["comments"]},
    {"repository": {"full_name": "other/project"}},
    {"fetched_at": "not-a-time"},
])
def test_404_requires_a_consistent_root_failure_before_sanitization(run, change):
    data = dict(evidence(1), issue=None, retrieval_status="failed", pr_discovery_scope=[],
                errors=[{"source": "issue", "error": "HTTPStatusError", "status": 404}])
    data.update(change)
    item = dict(case(1, "gray"), scenario="nonexistent_issue_404")
    row, = run([item], lambda *_: data, "--real", code=1)["real"]["rows"]
    assert row["diagnostic"] == "operational_failure" and not row["correct"]


def test_a_redacted_offer_cannot_become_available_in_the_report_or_replay(run, tmp_path):
    data = evidence(1)
    data["issue"]["body"] = "The server reports an invalid token: I can take this. password=synthetic-secret"
    rows = [case(1)]
    first = run(rows, lambda *_: data, "--real", code=1)
    replay = run(rows, lambda *_: pytest.fail("live"), "--real", "--replay", str(tmp_path / "out"),
                 name="replay", code=1)
    for report in (first, replay):
        row, = report["real"]["rows"]
        assert row["predicted"] == "gray" and not row["eligible"] and not row["correct"]
        assert row["errors"] == [{"source": "evidence", "error": "RedactionChangedAvailability"}]
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert "synthetic-secret" not in path.read_text("utf-8")


def test_fixture_snapshot_must_match_the_selected_frozen_case(run, tmp_path):
    report = run([], None, "--fixtures")
    source = tmp_path / "out"
    row = next(r for r in report["fixtures"]["rows"] if r["case_id"] == "green_available")
    path = source / "snapshots" / "green_available.json"
    path.write_bytes((source / "snapshots" / "green_with_benign_comments.json").read_bytes())
    row["snapshot_sha256"] = sha256(path.read_bytes()).hexdigest()
    (source / "evaluation_report.json").write_text(json.dumps(report))
    replay = run([], None, "--fixtures", "--replay", str(source), name="again", code=1)
    changed = next(r for r in replay["fixtures"]["rows"] if r["case_id"] == row["case_id"])
    assert changed["diagnostic"] == "snapshot_error" and not changed["correct"]


def test_both_replay_sections_share_one_source_report(run, tmp_path, monkeypatch):
    cases = [case(1)]
    prior = run(cases, lambda *_: evidence(1), "--fixtures", "--real")
    source = tmp_path / "out"
    read = Path.read_bytes
    reads = []

    def read_once(path):
        if path == source / "evaluation_report.json":
            reads.append(path)
        return read(path)

    monkeypatch.setattr(Path, "read_bytes", read_once)
    replay = run(cases, lambda *_: pytest.fail("live"), "--fixtures", "--real",
                 "--replay", str(source), name="again")
    assert len(reads) == 1
    for mode in ("fixtures", "real"):
        assert replay[mode]["metrics"] == prior[mode]["metrics"]


@pytest.mark.parametrize("target", [
    "per_class_recall", "per_class_precision", "per_class_f1", "macro_f1", "wilson_95",
    "coverage_wilson_95", "attempted", "retrieval_counts", "diagnostics",
])
def test_metric_validation_rejects_impossible_counts_and_recall(run, target):
    report = run([case(1)], lambda *_: evidence(1), "--real")
    metrics = report["real"]["metrics"]
    if target.startswith("per_class"):
        metrics[target]["green"] = 0.0
    elif target == "macro_f1":
        metrics[target] = 1.0
    elif target == "attempted":
        metrics[target] = True
    else:
        metrics[target] = {"a": -1, "b": 2}
    with pytest.raises(ValueError):
        evaluate.validate_result(metrics)


@pytest.mark.parametrize("name", ["evaluation_report.md", "evaluation_report.md.tmp"])
def test_existing_markdown_is_never_overwritten(tmp_path, name):
    path = tmp_path / name
    path.write_text("previous evidence")
    with pytest.raises(SystemExit) as exc:
        evaluate.main(["--fixtures", "--output-dir", str(tmp_path)])
    assert exc.value.code == 2 and path.read_text() == "previous evidence"
