"""Synthetic-only protocol tests. No real reviews, study labels or network calls."""

import json
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest

from backend import retriever
from benchmarks.blind import annotations, evaluation, packet, prepare, protocol
from benchmarks.blind.__main__ import main
from benchmarks.blind.protocol import PLAN, ProtocolError, csv_bytes, encoded
from benchmarks.dataset import ROOT, sha
from benchmarks.snapshots import utc
from tests.test_evaluation_reporting import evidence


def ago(days):
    return (datetime.now(UTC) - timedelta(days=days)).isoformat().replace("+00:00", "Z")


def frame_rows():
    names = [k for k, count in PLAN["strata"].items() for _ in range(count)]
    return [
        {"stratum": name, "url": f"https://github.com/synthetic/repo{i // 4}/issues/{i + 1}",
         "public_issue_verified_at": ago(1)}
        for i, name in enumerate(names)
    ]


def frame(tmp_path, rows):
    path = tmp_path / "frame.csv"
    path.write_bytes(csv_bytes(prepare.FRAME_FIELDS, rows))
    return path


def capture_data(slug, number):
    data = evidence(number)
    data["issue"].update(html_url=f"https://github.com/{slug}/issues/{number}",
                         created_at=ago(200), updated_at=ago(91 if number == 4 else 1))
    data["fetched_at"] = utc()
    if number in (2, 5):
        data["issue"]["assignees"] = ["example"]
    elif number == 3:
        data["issue"]["labels"] = ["needs-triage"]
    if number in (5, 6):
        source = "pull_request:issue_body" if number == 5 else "issue"
        data.update(retrieval_status="partial" if number == 5 else "failed",
                    errors=[{"source": source, "error": "HTTPStatusError", "status": 404,
                             "message": "must-not-escape"}])
        if number == 6:
            data.update(issue=None, pr_discovery_scope=[])
    return data


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("No live GitHub access")

    monkeypatch.setattr(retriever, "retrieve_evidence", forbidden)
    monkeypatch.setattr("benchmarks.evaluate._retrieve", forbidden)
    monkeypatch.setattr("benchmarks.evaluate.TimelineBudget.before_case", forbidden)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)


def test_actual_plan_and_stable_disjoint_sampling(tmp_path):
    rows = frame_rows()
    rows.append(dict(rows[-1], url="https://github.com/another/project/issues/17"))
    assert len(protocol.catalog()) == 100
    assert {"green", "red", "gray", "yellow"} == set(PLAN["required_final_classes"])
    assert PLAN["synthetic_controls"] == 0
    assert PLAN["reviewers_per_case"] == 2
    assert PLAN["maximum_live_batch"] == 5
    assert (protocol.HERE / "frame.csv").read_text().strip().split(",") == prepare.FRAME_FIELDS
    first = tmp_path / "first"
    second = tmp_path / "second"
    digest = prepare.register(frame(tmp_path, rows), first)
    other = prepare.register(frame(tmp_path, reversed(rows)), second)
    selected, _ = prepare._roster(first, digest)
    assert selected == prepare._roster(second, other)[0]
    assert len(selected) == len({r["case_id"] for r in selected}) == 100
    repos = Counter(protocol.repository(r["url"]) for r in selected)
    assert len(repos) >= 25 and max(repos.values()) <= 4
    assert Counter(r["stratum"] for r in selected) == PLAN["strata"]
    assert not repos.keys() & {r["repo"].lower() for r in protocol.catalog()}
    assert not any((first / "captures").iterdir())
    with pytest.raises(ProtocolError, match="digest"):
        prepare._roster(first, other)
    with pytest.raises(FileExistsError):
        prepare.register(frame(tmp_path, rows), first)


@pytest.mark.parametrize("bad", [
    "v1", "duplicate", "too_many_per_repo", "missing", "noncanonical", "credentials",
    "prediction", "date_only", "unknown_stratum", "future", "token", "fixture", "clone",
])
def test_invalid_frame_rejected_before_collection(tmp_path, bad):
    rows = frame_rows()
    if bad == "v1":
        rows[0]["url"] = "https://github.com/MICROSOFT/typescript/issues/1"
    if bad == "duplicate":
        rows[0]["url"] = rows[1]["url"].replace("repo0", "Repo0")
    if bad == "too_many_per_repo":
        rows[0]["url"] = "https://github.com/synthetic/Repo1/issues/99"
    if bad == "missing":
        rows.pop()
    if bad == "noncanonical":
        rows[0]["url"] += "#issuecomment-2"
    if bad == "credentials":
        rows[0]["url"] = "https://name:mock-pw@github.com/synthetic/repo0/issues/1"
    if bad == "token":
        rows[0]["url"] = "https://github.com/ghp_mock/project/issues/1"
    if bad == "fixture":
        rows[0]["url"] = "https://github.com/Acme/Widget/issues/101"
    if bad == "clone":
        rows[0]["url"] = "https://github.com/microsoft/typescript.git/issues/1"
    if bad == "date_only":
        rows[0]["public_issue_verified_at"] = "2025-03-04"
    if bad == "future":
        rows[0]["public_issue_verified_at"] = ago(-1)
    if bad == "unknown_stratum":
        rows[0]["stratum"] = "green"
    path = frame(tmp_path, rows)
    if bad == "prediction":
        path.write_bytes(path.read_bytes().replace(b"url,stratum", b"url,stratum,predicted"))
    with pytest.raises(ValueError):
        prepare.register(path, tmp_path / "study")
    assert not (tmp_path / "study").exists()


@pytest.fixture
def study(tmp_path, monkeypatch):
    # Small, isolated protocol simulation. The production plan always requires 100.
    monkeypatch.setitem(PLAN, "primary_cases", 8)
    monkeypatch.setitem(PLAN, "minimum_repositories", 2)
    monkeypatch.setitem(PLAN, "strata", {"quiet_open": 8})
    root = tmp_path / "study"
    return root, prepare.register(frame(tmp_path, frame_rows()), root)


def test_explicit_live_gate_and_no_partial_packets(study, tmp_path, monkeypatch):
    root, digest = study
    with pytest.raises(ProtocolError, match="Authenticated"):
        prepare.capture(root, digest, 1, True)
    monkeypatch.setenv("GITHUB_TOKEN", "test-only-secret")
    for approved, count in [(False, 1), (True, 6), (True, 0), (True, True)]:
        with pytest.raises(ProtocolError, match="approval"):
            prepare.capture(root, digest, count, approved)
    with pytest.raises(SystemExit):
        main(["capture", str(root), "--roster-sha256", digest, "--limit", "1"])
    with pytest.raises(ProtocolError, match="scheduled"):
        prepare.prepare(root, digest, tmp_path / "out")
    with pytest.raises(ProtocolError, match="digest"):
        prepare.capture(root, "0" * 64, 1, True)
    with pytest.raises(ProtocolError, match="worktrees"):
        protocol.external(ROOT / "blind" / "a.csv")
    (tmp_path / ".git").touch()
    with pytest.raises(ProtocolError, match="worktrees"):
        prepare.capture(root, digest, 1, True)


def test_rate_limit_ends_batch_and_keeps_failure(study, monkeypatch, capsys):
    root, digest = study
    calls = []

    def limited(slug, number):
        calls.append((slug, number))
        data = capture_data(slug, number)
        data.update(retrieval_status="partial", errors=[
            {"source": "comments", "status": 429, "error": "GitHubRateLimitError",
             "message": "private-diagnostic"}])
        return data

    monkeypatch.setenv("GITHUB_TOKEN", "test-only-secret")
    monkeypatch.setattr(retriever, "retrieve_evidence", limited)
    args = ["capture", str(root), "--roster-sha256", digest, "--limit", "5", "--approved-read-only"]
    assert main(args) == 1
    receipt, = json.loads(capsys.readouterr().out)["receipts"]
    assert receipt["status"] == "partial"
    saved = root / "captures" / (receipt["case_id"] + ".json")
    assert receipt["sha256"] == sha(saved.read_bytes())
    assert "private-diagnostic" not in saved.read_text()
    assert main(args) == 1
    assert len(calls) == 2 and calls[0] != calls[1]
    assert len(list((root / "captures").iterdir())) == 2


@pytest.mark.parametrize("problem", ["token", "private", "malformed_scope", "missing_scope", "exception"])
def test_no_classification_during_capture_or_repair_to_green(monkeypatch, problem):
    def fetch(slug, number):
        data = capture_data(slug, number)
        if problem == "token":
            data["issue"]["body"] = "token: I can do this. ghp_syntheticvalue"
        elif problem == "private":
            data["issue"].update(repository={"visibility": "private"}, body="restricted contents")
        elif problem == "malformed_scope":
            data["pr_discovery_scope"].append(None)
        elif problem == "missing_scope":
            del data["pr_discovery_scope"]
        else:
            raise RuntimeError("restricted contents")
        return data

    def forbidden(*args, **kwargs):
        pytest.fail("premature prediction")

    monkeypatch.setattr(evaluation, "classify_if_complete", forbidden)
    monkeypatch.setattr("benchmarks.evaluate.classify_if_complete", forbidden)
    monkeypatch.setattr(retriever, "retrieve_evidence", fetch)
    data = prepare._retrieve("https://github.com/synthetic/repo0/issues/1")
    assert data["retrieval_status"] == ("failed" if problem in ("exception", "private") else "partial")
    assert "restricted contents" not in str(data) and "ghp_syntheticvalue" not in str(data)
    url = "https://github.com/synthetic/repo0/issues/1"
    if problem == "private":
        with pytest.raises(ProtocolError, match="Restricted root"):
            packet.check_evidence(data, url, protocol.VERSION)
    else:
        packet.check_evidence(data, url, protocol.VERSION)


@pytest.mark.parametrize("defect", [
    "future", "missing_scope", "truncated", "unexpected", "mismatch", "partial_identity", "credential",
])
def test_projection_cannot_hide_evidence_defects(defect):
    data = capture_data("synthetic/repo0", 1)
    url = data["issue"]["html_url"]
    if defect == "future":
        data["issue"]["updated_at"] = ago(-1)
    if defect == "missing_scope":
        data["pr_discovery_scope"] = []
    if defect == "truncated":
        data["errors"] = [{"source": "comments", "error": "PaginationLimitError"}]
    if defect == "unexpected":
        data["expected_status"] = "green"
    if defect == "mismatch":
        data["issue"]["html_url"] = "https://github.com/static/repo0/issues/1"
    if defect == "partial_identity":
        data.update(retrieval_status="partial", errors=[{"source": "comments", "error": "ValueError"}])
        data["issue"]["number"] += 1
    if defect == "credential":
        data["issue"]["body"] = "Bearer synthetic-credential"
    with pytest.raises(ValueError):
        packet.check_evidence(data, url, protocol.VERSION)


@pytest.fixture
def collected(study, monkeypatch):
    root, digest = study
    with monkeypatch.context() as patch:
        patch.setenv("GITHUB_TOKEN", "synthetic-offline")
        patch.setattr(prepare.time, "sleep", lambda _: None)
        patch.setattr(retriever, "retrieve_evidence", capture_data)
        patch.setattr(evaluation, "classify_if_complete", lambda *_a, **_k: pytest.fail("premature prediction"))
        assert len(prepare.capture(root, digest, 5, True)) == 5
        assert len(prepare.capture(root, digest, 5, True)) == 3
        with pytest.raises(ProtocolError, match="already"):
            prepare.capture(root, digest, 1, True)
    return study


@pytest.mark.parametrize("bad", ["status", "case_id", "roster", "earlier", "extra"])
def test_preparation_rejects_capture_substitution(collected, bad, tmp_path):
    root, digest = collected
    path = next((root / "captures").glob("*.json"))
    data = json.loads(path.read_bytes())
    if bad == "status":
        data["evidence"]["retrieval_status"] = "forged"
    elif bad == "case_id":
        data["case_id"] = "GRN01"
    elif bad == "roster":
        data["roster_sha256"] = "0" * 64
    elif bad == "earlier":
        data["evidence"]["fetched_at"] = ago(1)
        data["snapshot_sha256"] = sha(encoded(data["evidence"]))
    else:
        path = path.with_name("extra.json")
    path.write_bytes(encoded(data))
    with pytest.raises(ProtocolError):
        prepare.prepare(root, digest, tmp_path / "packet")


@pytest.fixture
def ready(collected, tmp_path):
    root, digest = collected
    return prepare.prepare(root, digest, tmp_path / "packet")


def test_packet_has_no_targets_or_classifier_metadata(ready, tmp_path):
    path = tmp_path / "packet"
    contents = "".join(f.read_text("utf-8") for f in path.rglob("*") if f.is_file() and f.suffix != ".md")
    assert not any(key in contents for key in (
        "expected", "predicted", "scenario", "signal_kinds", "must-not-escape", "quiet_open",
        "eligible", "diagnostic", "verification_status", "review_lock", "candidate_label",
    ))
    assert len(ready.cases) == 8
    assert list(ready.cases) == sorted(ready.cases)
    rows, _ = protocol.read_csv(path / "review.csv", packet.REVIEW_FIELDS)
    for row in rows:
        assert not any(row[k] for k in packet.REVIEW_FIELDS[5:])
        assert row["packet_sha256"] == ready.digest
        snapshot = path / "snapshots" / (row["case_id"] + ".json")
        assert sha(snapshot.read_bytes()) == row["snapshot_sha256"]
        assert row["captured_at"] == json.loads(snapshot.read_bytes())["fetched_at"]
    with pytest.raises(ProtocolError, match="hosted"):
        prepare.historical(_fake_history(tmp_path), tmp_path / "v1")


def _fake_history(tmp_path):
    (tmp_path / "evaluation_report.json").write_text('{"real": {"rows": []}}')
    return tmp_path


def test_historical_handoff_preserves_evidence_but_excludes_control_and_report_fields(tmp_path, monkeypatch):
    archive = tmp_path / "old"
    (archive / "snapshots").mkdir(parents=True)
    catalog = []
    rows = []
    for cid, n, mode in [("YLW01", 1, "live"), ("GRY25", 6, "live_negative_control")]:
        data = capture_data("synthetic/history", n)
        raw = encoded(data)
        (archive / "snapshots" / f"{cid}.json").write_bytes(raw)
        url = f"https://github.com/synthetic/history/issues/{n}"
        catalog.append({"case_id": cid, "url": url, "mode": mode, "expected_status": "yellow"})
        rows.append({"case_id": cid, "url": url, "predicted": "red", "diagnostic": "never-expose",
                     "retrieved_at": data["fetched_at"], "snapshot_sha256": sha(raw)})
    report = encoded({"real": {"rows": rows}})
    (archive / "evaluation_report.json").write_bytes(report)
    for module in (prepare, protocol):
        monkeypatch.setattr(module, "catalog", lambda: catalog)
    for module in (prepare, packet):
        monkeypatch.setattr(module, "HISTORY_SHA", sha(report))
    folder = tmp_path / "history"
    result = prepare.historical(archive, folder)
    assert result.manifest["version"] == protocol.HISTORY
    cid, = result.cases
    assert (folder / "snapshots" / f"{cid}.json").read_bytes() == (archive / "snapshots/YLW01.json").read_bytes()
    contents = "".join(p.read_text("utf-8") for p in folder.rglob("*") if p.is_file())
    assert not any(k in contents for k in ("never-expose", "GRY25", "YLW01", "expected_status", "/issues/6"))
    (archive / "snapshots/GRY25.json").write_bytes(b"{}")
    with pytest.raises(ProtocolError, match="Historical snapshot"):
        prepare.historical(archive, tmp_path / "again")


@pytest.mark.parametrize("target", ["manifest", "snapshot", "template", "rubric", "extra", "code"])
def test_packet_is_bound_to_exact_inputs(ready, tmp_path, target, monkeypatch):
    folder = tmp_path / "packet"
    if target == "code":
        monkeypatch.setattr(packet, "protocol_hash", lambda: "0" * 64)
    else:
        path = {
            "manifest": folder / "manifest.json", "template": folder / "review.csv",
            "snapshot": next((folder / "snapshots").iterdir()), "rubric": folder / "RUBRIC.md",
            "extra": folder / "labels.json",
        }[target]
        with path.open("ab") as stream:
            stream.write(b" ")
    with pytest.raises(ProtocolError):
        packet.open_packet(folder, ready.digest)


def reviews(ready, reviewer):
    # Deliberately include a disagreement, an uncertain agreement, and a false
    # Green. These fictional decisions are confined to pytest's disposable files.
    labels = ["green", "red", "yellow", "gray", "gray", "gray", "yellow", "green"]
    rows = []
    for row in ready.cases.values():
        number = int(row["url"].rsplit("/", 1)[1])
        decisions = packet.review_identity(row, ready.digest)
        decisions.update(
            reviewer_id=reviewer, reviewed_at=utc(), status=labels[number - 1],
            confidence="certain", uncertainty="", rationale="Synthetic annotation validation test.",
            evidence_urls=row["url"], attestation="independent_human_blind",
        )
        if reviewer == "r-testb" and number == 1:
            decisions["status"] = "yellow"
        if reviewer == "r-testb" and number == 2:
            decisions.update(confidence="uncertain", uncertainty="Synthetic uncertainty explanation.")
        rows.append(decisions)
    return sorted(rows, key=lambda r: r["issue_url"])


def save_sheet(path, rows, fields=packet.REVIEW_FIELDS):
    data = csv_bytes(fields, rows)
    path.write_bytes(data)
    return sha(data)


def test_review_validation_and_sanitized_diagnostics(ready, tmp_path, capsys):
    path = tmp_path / "single.csv"
    rows = reviews(ready, "r-testa")
    args = ["validate", str(tmp_path / "packet"), str(path), "--packet-sha256", ready.digest]
    digest = save_sheet(path, rows)
    assert main(args) == 0 and json.loads(capsys.readouterr().out) == {"sheet_sha256": digest}
    rows[0]["rationale"] = "ghp_mustneverescape"
    save_sheet(path, rows)
    assert main(args) == 2
    output = capsys.readouterr()
    assert "ghp_mustneverescape" not in output.err and not output.out
    assert "rationale" in output.err
    with pytest.raises(ProtocolError):
        annotations.validate_sheet(ready, tmp_path / "packet" / "review.csv")
    for changed in (rows[:-1], rows + rows[:1]):
        save_sheet(path, changed)
        with pytest.raises(ProtocolError, match="Missing, duplicate"):
            annotations.validate_sheet(ready, path)
    save_sheet(path, rows, [*packet.REVIEW_FIELDS, "predicted"])
    with pytest.raises(ProtocolError, match="columns"):
        annotations.validate_sheet(ready, path)


@pytest.mark.parametrize(("field", "value"), [
    ("reviewer_id", "r-other"), ("status", ""), ("status", "unknown"), ("confidence", "uncertain"),
    ("confidence", ""), ("uncertainty", "A nonblank uncertainty."), ("rationale", "n/a"),
    ("rationale", "=UNTRUSTED(cell)"),
    ("attestation", "AI-assisted"), ("attestation", ""), ("reviewed_at", "2026-12-29"),
    ("reviewed_at", "2026-12-29T00:00:00"), ("reviewed_at", "2025-01-01T00:00:00Z"),
    ("reviewed_at", "2999-01-01T00:00:00Z"), ("snapshot_sha256", "0" * 64),
    ("packet_sha256", "0" * 64), ("captured_at", "2025-01-01T00:00:00Z"),
    ("issue_url", "https://example.com"), ("evidence_urls", "https://github.com/a/b/issues/1"),
    ("evidence_urls", ""), ("evidence_urls", "https://github.com/synthetic/repo0/issues/2"),
])
def test_rejects_untraceable_annotations(tmp_path, field, value):
    # This tiny in-memory packet isolates row validation from I/O and capture.
    rows = [{"case_id": protocol.case_id(c["url"]), "url": c["url"],
             "snapshot_sha256": "a" * 64, "captured_at": ago(3)} for c in frame_rows()[:2]]
    sample = packet.Packet({"cases": rows, "frozen_at": ago(2)}, "b" * 64,
                           {r["case_id"]: capture_data("synthetic/repo0", n)
                            for n, r in enumerate(rows, 1)})
    sheet = reviews(sample, "r-testa")
    sheet[0][field] = value
    path = tmp_path / "single.csv"
    save_sheet(path, sheet)
    with pytest.raises(ProtocolError):
        annotations.validate_sheet(sample, path)


def test_incomplete_retrieval_and_cross_case_citations(ready, tmp_path):
    rows = reviews(ready, "r-testa")
    path = tmp_path / "a.csv"
    for index in (4, 5):
        rows[index]["status"] = "green"
        save_sheet(path, rows)
        with pytest.raises(ProtocolError, match="requires Gray"):
            annotations.validate_sheet(ready, path)
        rows[index]["status"] = "gray"
    row = rows[0]
    comment = row["issue_url"] + "#issuecomment-44"
    ready.evidence[row["case_id"]]["comments"].append({"html_url": comment})
    row["evidence_urls"] += " " + comment
    save_sheet(path, rows)
    annotations.validate_sheet(ready, path)
    rows[1]["evidence_urls"] = comment
    save_sheet(path, rows)
    with pytest.raises(ProtocolError, match="cite"):
        annotations.validate_sheet(ready, path)


@pytest.fixture
def private(ready, tmp_path):
    folder = tmp_path / "custodian"
    folder.mkdir()
    for suffix in ("a", "b"):
        save_sheet(folder / f"{suffix}.csv", reviews(ready, f"r-test{suffix}"))
    return folder


def lock(ready, private):
    digests = [sha((private / f"{suffix}.csv").read_bytes()) for suffix in ("a", "b")]
    return annotations.reconcile(ready, private, *digests)


def test_independence_and_precommitment_required(ready, private):
    with pytest.raises(ProtocolError, match="digest"):
        annotations.reconcile(ready, private, "0" * 64, "1" * 64)
    (private / "b.csv").write_bytes((private / "a.csv").read_bytes())
    with pytest.raises(ProtocolError, match="distinct"):
        lock(ready, private)
    assert not (private / "review_lock.json").exists()
    assert not (private / "consensus.csv").exists()
    assert not (private / "labels.json").exists()


def decisions(ready, private):
    rows, _ = protocol.read_csv(private / "consensus.csv", annotations.DECISION_FIELDS)
    assert len(rows) == 2
    assert sum(r["status_a"] != r["status_b"] for r in rows) == 1
    for row in rows:
        assert not row["status"]
        row.update(status=row["status_a"], resolution="consensus", attestation="joint_human_blind",
                   evidence_urls=ready.cases[row["case_id"]]["url"], adjudicated_at=utc(),
                   rationale="Simulated resolution for a test only.")
    return rows


def seal(ready, private, digest, confirmed=True):
    consensus = sha((private / "consensus.csv").read_bytes())
    return annotations.seal(ready, private, digest, consensus, confirmed)


def test_all_flagged_decisions_need_joint_reasons_and_originals(ready, private):
    digest = lock(ready, private)
    with pytest.raises(ProtocolError):
        seal(ready, private, digest)
    with pytest.raises(ProtocolError, match="verification"):
        seal(ready, private, digest, confirmed=False)
    rows = decisions(ready, private)
    for field, value in [
        ("adjudicated_at", ago(1)), ("adjudicated_at", ago(-1)), ("status_a", "forged"),
        ("attestation", ""), ("rationale", ""), ("resolution", "insufficient_evidence"),
        ("resolution", "vote"), ("evidence_urls", "https://example.org"), ("reviewer_b", "r-third"),
    ]:
        changed = [dict(rows[0], **{field: value}), rows[1]]
        save_sheet(private / "consensus.csv", changed, annotations.DECISION_FIELDS)
        with pytest.raises(ProtocolError):
            seal(ready, private, digest)
    for changed in (rows[:-1], rows + rows[:1]):
        save_sheet(private / "consensus.csv", changed, annotations.DECISION_FIELDS)
        with pytest.raises(ProtocolError, match="Missing, duplicate"):
            seal(ready, private, digest)
    save_sheet(private / "consensus.csv", rows, annotations.DECISION_FIELDS)
    with pytest.raises(ProtocolError, match="consensus digest mismatch"):
        annotations.seal(ready, private, digest, "1" * 64, True)
    edited, _ = protocol.read_csv(private / "a.csv", packet.REVIEW_FIELDS)
    edited[0]["rationale"] = "A different synthetic rationale."
    save_sheet(private / "a.csv", edited)
    with pytest.raises(ProtocolError, match="digest mismatch"):
        seal(ready, private, digest)
    assert not (private / "labels.json").exists()


def test_missing_class_cannot_be_fixed_by_editing_an_agreement(ready, private):
    for suffix in ("a", "b"):
        rows = reviews(ready, "r-test" + suffix)
        for row in rows:
            row.update(status="gray", confidence="certain", uncertainty="")
        save_sheet(private / f"{suffix}.csv", rows)
    digest = lock(ready, private)
    with pytest.raises(ProtocolError, match="Class coverage"):
        seal(ready, private, digest)
    rows, _ = protocol.read_csv(private / "consensus.csv", annotations.DECISION_FIELDS)
    assert not rows and not (private / "commitment.json").exists()


def test_disagreement_can_end_with_jointly_documented_gray(ready, private):
    digest = lock(ready, private)
    rows = decisions(ready, private)
    disputed = next(r for r in rows if r["status_a"] != r["status_b"])
    disputed.update(resolution="insufficient_evidence", status="gray")
    save_sheet(private / "consensus.csv", rows, annotations.DECISION_FIELDS)
    seal(ready, private, digest)
    saved = json.loads((private / "labels.json").read_bytes())
    assert saved["labels"][disputed["case_id"]] == "gray"
    assert saved["annotation"]["insufficient_evidence"] == 1


@pytest.fixture
def sealed(ready, private):
    digest = lock(ready, private)
    save_sheet(private / "consensus.csv", decisions(ready, private), annotations.DECISION_FIELDS)
    return seal(ready, private, digest)


def test_frozen_prediction_worker_sees_no_reviews_or_label_fields(ready, private, sealed, tmp_path):
    packet_path = tmp_path / "packet"
    commitment = tmp_path / "commitment.json"
    commitment.write_bytes((private / "commitment.json").read_bytes())
    assert set(json.loads(commitment.read_bytes())) == {
        "version", "sealed_at", "packet_sha256", "labels_sha256",
    }
    hidden = private.rename(tmp_path / "escrow")
    output = tmp_path / "predictions.json"
    digest, failed = evaluation.predict(packet_path, commitment, sealed, output)
    assert not failed and digest == sha(output.read_bytes())
    _, _, saved = evaluation.replay(packet_path, commitment, sealed, output, digest)
    assert len(saved["rows"]) == 8
    for row in saved["rows"]:
        assert set(row) == {"case_id", "snapshot_sha256", "classification_clock", "predicted"}
        case = ready.cases[row["case_id"]]
        assert row["classification_clock"] == case["captured_at"]
        if case["retrieval_status"] != "complete":
            assert row["predicted"] == "gray"
    with pytest.raises(ProtocolError, match="new prediction file"):
        evaluation.predict(packet_path, commitment, sealed, output)
    hidden.rename(private)
    result_digest, blocked = evaluation.score(packet_path, private, sealed, output, digest)
    assert blocked
    result = (private / "result.json").read_bytes()
    assert sha(result) == result_digest
    report = json.loads(result)
    assert report["annotation"] == {
        "cases": 8, "disagreements": 1, "joint_decisions": 2, "uncertain_cases": 1,
        "initial_agreement": .875, "insufficient_evidence": 0,
    }
    assert report["retrieval_failure_cases_by_category"] == {"reference_or_pr_404": 1, "root_404": 1}
    assert report["status"] == "incomplete" and report["false_green_review_required"]
    metrics = report["metrics"]
    assert metrics["total"] == metrics["attempted"] == 8 and metrics["coverage"] == .75
    assert metrics["correct"] == 5 and metrics["complete_retrieval"]["total"] == 6
    assert metrics["confusion_matrix"]["gray"]["gray"] == 3
    assert metrics["per_class_precision"]["gray"] == metrics["per_class_recall"]["gray"] == .3333
    assert metrics["false_available_count"] == 1 and metrics["false_available_rate"] == .1667
    assert metrics["macro_f1"] == .7 and report["gray_prediction_rate"] == .375
    bootstrap = report["repository_bootstrap"]
    assert bootstrap["repositories"] == 2
    assert bootstrap["intervals"]["coverage"] == {"defined_resamples": 2000, "percentile_95": [.5, 1]}
    assert bootstrap["intervals"]["macro_f1"]["defined_resamples"] < 2000
    assert not any(key in result for key in (b"r-test", b"Simulated", b"Synthetic annotation", b"https://",
                                              b"must-not-escape", b"issue_url", b"evidence_urls"))
    with pytest.raises(ProtocolError, match="already been scored"):
        evaluation.score(packet_path, private, sealed, output, digest)


def test_classifier_crash_is_not_a_credited_abstention(private, sealed, tmp_path, monkeypatch):
    real = evaluation.classify_if_complete

    def classifier(data, **kwargs):
        if (data.get("issue") or {}).get("number") == 4:
            raise RuntimeError("sensitive-diagnostic")
        return real(data, **kwargs)

    monkeypatch.setattr(evaluation, "classify_if_complete", classifier)
    folder, path = tmp_path / "packet", tmp_path / "predictions.json"
    digest, failed = evaluation.predict(folder, private / "commitment.json", sealed, path)
    assert failed and b"sensitive-diagnostic" not in path.read_bytes()
    _, blocked = evaluation.score(folder, private, sealed, path, digest)
    report = json.loads((private / "result.json").read_bytes())
    metrics = report["metrics"]["complete_retrieval"]
    assert blocked and metrics["unscored_predictions"] == 1 and metrics["total"] == 6
    assert metrics["per_class_recall"]["gray"] == 0
    assert report["metrics"]["diagnostics"]["evaluation_error"] == 1


def test_guard_violation_never_writes_predictions(private, sealed, tmp_path, monkeypatch):
    monkeypatch.setattr(evaluation, "classify_if_complete", lambda *_a, **_k: {"status": "green"})
    path = tmp_path / "predictions.json"
    with pytest.raises(ProtocolError, match="Safety violation"):
        evaluation.predict(tmp_path / "packet", private / "commitment.json", sealed, path)
    assert not path.exists()


def test_rejects_historical_or_unsealed_prediction_requests(private, sealed, tmp_path, monkeypatch):
    folder, path = tmp_path / "packet", tmp_path / "predictions.json"
    commitment = private / "commitment.json"
    original = json.loads(commitment.read_bytes())
    monkeypatch.setattr(evaluation, "_predictions", lambda _: pytest.fail("premature prediction"))
    with pytest.raises(ProtocolError, match="digest"):
        evaluation.predict(folder, commitment, "0" * 64, path)
    for changes in ({"version": protocol.HISTORY}, {"labels_sha256": ""},
                    {"sealed_at": ago(1)}, {"sealed_at": ago(-1)}, {"expected": "red"}):
        commitment.write_bytes(encoded(dict(original, **changes)))
        with pytest.raises(ProtocolError):
            evaluation.predict(folder, commitment, sha(commitment.read_bytes()), path)
    assert not path.exists()


@pytest.mark.parametrize("target", [
    "a.csv", "b.csv", "consensus.csv", "review_lock.json", "labels.json", "commitment.json",
    "predictions.json", "rehash", "chronology", "missing",
])
def test_mutation_after_seal_never_yields_a_score(private, sealed, tmp_path, target):
    folder, path = tmp_path / "packet", tmp_path / "predictions.json"
    digest, _ = evaluation.predict(folder, private / "commitment.json", sealed, path)
    if target in ("rehash", "chronology", "missing"):
        saved = json.loads(path.read_bytes())
        if target == "chronology":
            saved["started_at"] = ago(1)
        elif target == "missing":
            saved["rows"].pop()
        else:
            saved["rows"][0]["predicted"] = "red" if saved["rows"][0]["predicted"] != "red" else "green"
        path.write_bytes(encoded(saved))
        digest = sha(path.read_bytes())
    else:
        artifact = path if target == "predictions.json" else private / target
        with artifact.open("ab") as stream:
            stream.write(b"\n")
    with pytest.raises(ProtocolError):
        evaluation.score(folder, private, sealed, path, digest)
    assert not (private / "result.json").exists()


def test_complete_synthetic_cli_flow_with_no_disputes(study, tmp_path, monkeypatch, capsys):
    """Exercise the command boundaries with eight artificial cases, no actual reviewers."""
    def cli(*args):
        assert main([str(arg) for arg in args]) == 0
        return json.loads(capsys.readouterr().out)

    def complete(slug, n):
        data = capture_data(slug, (n - 1) % 4 + 1)
        data["issue"].update(number=n, html_url=f"https://github.com/{slug}/issues/{n}")
        return data

    root = tmp_path / "cli-study"
    roster = cli("register", tmp_path / "frame.csv", root)["roster_sha256"]
    with monkeypatch.context() as patch:
        patch.setattr(retriever, "retrieve_evidence", complete)
        patch.setattr(prepare.time, "sleep", lambda _: None)
        patch.setenv("GITHUB_TOKEN", "test-only-secret")
        for _ in range(2):
            result = cli("capture", root, "--roster-sha256", roster, "--limit", 4, "--approved-read-only")
            assert len(result["receipts"]) == 4

    folder = tmp_path / "cli-packet"
    digest = cli("prepare", root, folder, "--roster-sha256", roster)["packet_sha256"]
    ready = packet.open_packet(folder, digest)
    private = tmp_path / "private"
    private.mkdir()
    hashes = []
    for suffix in ("a", "b"):
        rows = reviews(ready, f"r-mock{suffix}")
        for i, row in enumerate(rows):
            row["status"] = ("green", "red", "yellow", "gray")[i % 4]
        path = private / f"{suffix}.csv"
        save_sheet(path, rows)
        hashes.append(cli("validate", folder, path, "--packet-sha256", digest)["sheet_sha256"])
    locked = cli("reconcile", folder, private, "--packet-sha256", digest,
                 "--a-sha256", hashes[0], "--b-sha256", hashes[1])
    decisions, final_hash = protocol.read_csv(private / "consensus.csv", annotations.DECISION_FIELDS)
    assert not decisions
    commitment = cli("seal", folder, private, "--packet-sha256", digest, "--lock-sha256",
                     locked["lock_sha256"], "--consensus-sha256", final_hash, "--human-reviews-confirmed")
    sidecar = tmp_path / "commitment.json"
    sidecar.write_bytes((private / "commitment.json").read_bytes())
    predictions = tmp_path / "predictions.json"
    pins = ["--commitment-sha256", commitment["commitment_sha256"]]
    frozen = cli("predict", folder, sidecar, predictions, *pins)
    pins.extend(["--predictions-sha256", frozen["predictions_sha256"]])
    assert cli("replay", folder, sidecar, predictions, *pins)["reproduced"]
    receipt = cli("score", folder, private, predictions, *pins)
    raw = (private / "result.json").read_bytes()
    assert sha(raw) == receipt["result_sha256"]
    assert not receipt["incomplete_or_safety_review_required"]
    assert json.loads(raw)["metrics"]["coverage"] == 1
