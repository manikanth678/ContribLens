"""Synthetic policy probes. No real issue identifiers, labels or live requests."""

import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from cli.classify_file import main as classify_file
from engine.classifier import classify_if_complete


NOW = datetime(2026, 5, 20, tzinfo=UTC)
URL = "https://github.com/example/project/issues/42"


def stamp(days):
    return (NOW - timedelta(days=days)).isoformat()


def post(text, *, n=1, author="user", role="NONE", days=1):
    return dict(id=n, body=text, author=author, author_association=role,
                created_at=stamp(days), html_url=f"{URL}#issuecomment-{n}")


def pull(body="", *, repo="example/project", **changes):
    data = dict(number=9, state="open", title="Change", body=body, author="writer",
                repository=repo, html_url=f"https://github.com/{repo}/pull/9",
                linked_issue=None, merged=False, merged_at=None)
    return {**data, **changes}


def envelope(*comments, body="", prs=(), **issue_fields):
    issue = dict(number=42, title="Feature request", author="user", author_association="NONE",
                 body=body, created_at=stamp(30), updated_at=stamp(1), state="open",
                 html_url=URL, assignees=[])
    return dict(issue={**issue, **issue_fields}, comments=list(comments), pull_requests=list(prs),
                retrieval_status="complete", errors=[])


def check(data, expected):
    original = deepcopy(data)
    result = classify_if_complete(data, now=NOW)
    assert result["status"] == expected, result["reasons"]
    assert set(result) == {"status", "reasons", "signals", "next_action", "evidence_urls"}
    assert result["reasons"] and result["next_action"]
    assert len(result["evidence_urls"]) == len(set(result["evidence_urls"]))
    assert result == classify_if_complete(data, now=NOW)
    assert original == data
    return result


@pytest.mark.parametrize("offer", [
    "I have the change ready and can open a PR if the approach is welcome.",
    "I've prepared a patch and can send it for review.",
    "I have a fix ready.",
    "I’d like to work on this if maintainers agree.",
    "If approved, I can implement the change.",
    "I'd be happy to help with browser navigation tests.",
    "I’m still working on this.",
    "I can add regression tests if that helps.",
    "I would love to open a pull request.",
    "Happy to send a patch if that is useful!",
    "I already have a working fix.",
    "Can I take a stab at this?",
    "I have implemented this locally.",
    "I can contribute a PR.",
    "Please assign this issue to me.",
    "I could pick this up if it is still needed.",
    "I have a PR ready.",
    "I can\nopen a PR if you agree.",
    "I **would like** to work on this.",
    "Can I be assigned?",
    "/assign-me",
    "- [x] I am willing to work on this.",
])
def test_conditional_and_prepared_offers_in_either_source(offer):
    for data, source, url in ((envelope(body=offer), "issue", URL),
                              (envelope(post(offer)), "comment", f"{URL}#issuecomment-1")):
        result = check(data, "yellow")
        signal, = result["signals"]
        assert (signal["kind"], signal["source"], signal["url"]) == ("ownership_claim", source, url)
        assert url in result["evidence_urls"]


@pytest.mark.parametrize("text", [
    "What behavior would you expect?",
    "How do you think we should handle the layout?",
    "The fix requires us to design the new interface.",
    "Which approach should we take?",
    "Could you please clarify the expected result?",
    "Please provide a minimal reproduction.",
    "Let's wait until the design is agreed.",
    "Wait until I approve the design before starting.",
    "We are waiting on your feedback.",
    "Please don't start working on this yet.",
    "Could you share more info?",
])
def test_clarification_requires_an_authoritative_role(text):
    for role in ("OWNER", "MEMBER", "COLLABORATOR"):
        result = check(envelope(post(text, role=role)), "yellow")
        assert result["signals"][0]["kind"] == "maintainer_hold"
        assert result["signals"][0]["extra"]["author_association"] == role
    check(envelope(post(text, role="CONTRIBUTOR")), "green")


def test_unresolved_triage_does_not_depend_on_promoting_a_bot():
    data = envelope(post("Please wait for triage.", role="CONTRIBUTOR"),
                    labels=["status: needs-triage"])
    result = check(data, "yellow")
    assert [s["kind"] for s in result["signals"]] == ["triage_hold"]
    assert result["evidence_urls"] == [URL]


@pytest.mark.parametrize("text", [
    "I can take this.", "If approved, I'll take this.", "I'll open a PR if that's helpful.",
    "Please assign me.", "I would like to work on this.", "I have a patch ready.",
    "If approved,\nI'll work on this.",
])
def test_tentative_maintainer_offer_is_not_confirmed_work(text):
    check(envelope(post(text, role="MEMBER")), "yellow")


@pytest.mark.parametrize("text", ["I've taken this on.", "I've got this covered.", "I have taken this issue."])
def test_explicit_commitment_with_an_object(text):
    check(envelope(post(text, role="MEMBER")), "red")
    check(envelope(post(text)), "yellow")


@pytest.mark.parametrize("text", [
    "Thanks for waiting.", "Thanks for reporting this, I'm seeing it too.",
    "I have got this error on Windows.", "I've got this screenshot too.",
    "Let's not wait for approval.", "We don't need more details.", "Please don't assign me.",
    "I am not working on this.", "Are you still working on this?", "Does this happen on Linux?",
    "> I will take this.\nThanks for the report.", "Use `/assign-me` to volunteer.",
    'The example says "I can take this".', "<!-- I can open a PR -->",
    "```\nI have a fix ready.\n```", "- [ ] I would like to work on this issue.",
])
def test_templates_quotes_negation_and_benign_discussion_are_neutral(text):
    result = check(envelope(post(text, role="MEMBER")), "green")
    assert not result["signals"]
    assert "observed" in result["reasons"][0] and "coordinate" in result["next_action"]


def test_withdrawal_is_ordered_by_time_scoped_to_author_and_auditable():
    first = post("I'm working on this.", role="OWNER", n=1, days=4)
    other = post("I'd like to work on this.", author="peer", n=2, days=3)
    release = post("I can no longer work on this.", author="USER", role="OWNER", n=3, days=2)
    result = check(envelope(release, other, first), "yellow")
    assert result == check(envelope(first, other, release), "yellow")
    assert {s["kind"] for s in result["signals"]} == {"claim_withdrawn", "ownership_claim"}
    assert {first["html_url"], other["html_url"], release["html_url"]} <= set(result["evidence_urls"])
    check(envelope(release, first), "green")
    check(envelope(release, first, post("I'll take this.", n=4, role="MEMBER")), "red")


def test_withdrawal_cannot_cancel_other_authors_holds_or_structural_blockers():
    offer = "I can open a PR."
    release = post("I withdraw my offer.")
    check(envelope(release, body=offer), "green")
    check(envelope(post("/unassign"), body=offer), "green")
    check(envelope(post("Please unassign me.", author="another"), body=offer), "yellow")
    check(envelope(release, body=offer, assignees=["user"]), "red")
    check(envelope(release, body=offer, state="closed"), "red")
    check(envelope(release, body=offer, prs=[pull(linked_issue=42)]), "red")
    check(envelope(post("I can't work on this until Friday."), body=offer), "yellow")
    check(envelope(post("If I withdraw my offer, can someone else help?"), body=offer), "yellow")


def test_explicit_release_only_resolves_same_maintainers_hold():
    wait = post("Please wait for triage.", role="MEMBER", days=2)
    clear = post("Triage is complete. You can proceed.", role="MEMBER", n=2)
    check(envelope(wait, clear), "green")
    check(envelope(wait, {**clear, "author": "someone-else"}), "yellow")
    check(envelope(wait, {**clear, "author_association": "NONE"}), "yellow")
    check(envelope(wait, clear, labels=["needs-triage"]), "yellow")


@pytest.mark.parametrize("text", [
    "Should I withdraw my claim?", "/unassign @alice", "I never said I withdraw my claim.",
    "I withdraw my offer to review the documentation.", "Please unassign me from another issue.",
    "If approved, please unassign me.", "I'm stepping back for now.", "> I withdraw my claim.",
    "If needed:\n/unassign", "Example command:\n/unassign-me",
])
def test_ambiguous_or_quoted_release_cannot_clear_a_claim(text):
    claim = post("I am working on this.", days=5, role="MEMBER")
    check(envelope(claim, post(text, n=2, role="MEMBER")), "red")


@pytest.mark.parametrize("text", [
    "Is this ready for implementation?", "You can proceed once we have a decision.",
    "Please proceed with triage.", "I don't think it's ready for implementation.",
])
def test_ambiguous_clearance_keeps_maintainer_hold(text):
    wait = post("Please wait for triage.", role="OWNER", days=2)
    check(envelope(wait, post(text, role="OWNER", n=2)), "yellow")


def test_edited_or_anonymized_claims_are_never_cleared_by_mistake():
    first = post("I am working on this.", days=5, role="MEMBER")
    release = post("I withdraw my claim.", days=2, n=2)
    check(envelope(dict(first, updated_at=stamp(1)), release), "red")
    check(envelope(dict(first, updated_at=stamp(3)), release), "green")
    check(envelope(release, body="I can work on this.", updated_at=stamp(1)), "yellow")
    for author in ("[REDACTED]", "ghost"):
        check(envelope(dict(first, author=author), dict(release, author=author)), "red")


@pytest.mark.parametrize("body,repo,status", [
    ("Fixes #42", "example/project", "red"),
    ("Fixes #42", "fork/project", "green"),
    ("Closes example/project#42", "fork/project", "red"),
    (f"Fixes {URL}", "fork/project", "red"),
    (f"See {URL}", "fork/project", "yellow"),
    ("Tracked upstream in example/project#42", "fork/project", "yellow"),
    ("Does not fix issue #42", "example/project", "yellow"),
    ("Related to #42", "example/project", "yellow"),
    ("Part of #42", "example/project", "red"),
    ("Fixes other-example/project#42", "example/project", "green"),
    ("Fixes other/project#42", "example/project", "green"),
    ("Fixes #420", "example/project", "green"),
    ("> Fixes #42", "example/project", "green"),
])
def test_pr_target_scoping(body, repo, status):
    pr = pull(body, repo=repo)
    result = check(envelope(prs=[pr]), status)
    assert (pr["html_url"] in result["evidence_urls"]) == (status != "green")


def test_merged_needs_verified_link_and_two_repositories_do_not_collide():
    merged = pull("Fixes #42", merged=True, merged_at=stamp(1), state="closed")
    check(envelope(prs=[merged]), "yellow")
    result = check(envelope(prs=[dict(merged, linked_issue=42)]), "red")
    assert "already fixed" not in result["next_action"].lower()
    both = [pull(linked_issue=42, repo=slug) for slug in ("project/one", "project/two")]
    result = check(envelope(prs=both), "red")
    assert result["evidence_urls"] == [URL, *(pr["html_url"] for pr in both)]
    assert result["signals"][-1]["kind"] == "competing_prs"
    check(envelope(prs=[pull(linked_issue=42, state="closed")]), "yellow")
    check(envelope(prs=[pull(relationship="cross_reference")]), "yellow")


def test_unrelated_recent_merge_cannot_refresh_stale_evidence():
    unrelated = pull("Fixes #99", state="closed", merged=True, merged_at=stamp(1))
    check(envelope(prs=[unrelated], created_at=stamp(100), updated_at=stamp(91)), "gray")
    check(envelope(prs=[unrelated], created_at=stamp(100), updated_at=stamp(90)), "green")
    old_capture = envelope(assignees=["user"], created_at=stamp(110), updated_at=stamp(100))
    check(dict(old_capture, fetched_at=stamp(95)), "gray")


@pytest.mark.parametrize("change", [
    {"repository": "other/project"}, {"id": 12}, {"id": True}, {"pull_request": 42},
    {"author": ""}, {"state": "PENDING"}, {"submitted_at": stamp(-1)},
])
def test_review_provenance_must_match_one_specific_pr(change):
    pr = pull(linked_issue=42)
    review = dict(id=11, pull_request=9, author="member", state="COMMENTED",
                  submitted_at=stamp(1), repository="example/project",
                  html_url=pr["html_url"] + "#pullrequestreview-11")
    data = envelope(prs=[pr])
    check(dict(data, reviews=[review]), "red")
    check(dict(data, reviews=[review, review]), "gray")
    check(dict(data, reviews=[{**review, **change}]), "gray")


def test_public_discussion_urls_are_auditable_and_cannot_conflict_with_a_pr_or_issue():
    url = "https://github.com/example/project/discussions/7"
    result = check(dict(envelope(), verified_discussions=[url]), "green")
    assert result["evidence_urls"] == [URL, url]
    for bad in ([url, url], [url + "?token=unsafe"], [url[:-1] + "42"], [URL], False):
        result = check(dict(envelope(), verified_discussions=bad), "gray")
        assert "unsafe" not in str(result)
    check(dict(envelope(prs=[pull()]), verified_discussions=[url[:-1] + "9"]), "gray")


def test_scoped_retrieval_requires_complete_capture_metadata():
    scope = ["issue_body", "verified_links", "comments", "timeline_cross_references"]
    data = dict(envelope(labels=[]), pr_discovery_scope=scope, reviews=[], fetched_at=stamp(0))
    check(data, "green")
    for field in ("author_association", "labels", "fetched_at", "reviews"):
        copy = deepcopy(data)
        record = copy["issue"] if field in copy["issue"] else copy
        del record[field]
        check(copy, "gray")
    for malformed in (scope + ["comments"], scope + [None], scope[1:]):
        check(dict(data, pr_discovery_scope=malformed), "gray")


@pytest.mark.parametrize("field", ["labels", "author_association", "fetched_at", "reviews", "id"])
def test_incomplete_export_must_not_fall_back_to_the_minimal_fixture_format(field):
    data = dict(envelope(post("Thanks"), labels=[]), fetched_at=stamp(0), reviews=[],
                repository={"owner": "example", "name": "project", "full_name": "example/project"})
    check(data, "green")
    target = data["comments"][0] if field == "id" else data["issue"] if field in data["issue"] else data
    del target[field]
    check(data, "gray")


def test_capture_and_classification_clocks_have_independent_skew_limits():
    data = dict(envelope(), fetched_at=(NOW + timedelta(minutes=4)).isoformat())
    data["issue"]["updated_at"] = (NOW + timedelta(minutes=5)).isoformat()
    check(data, "green")
    data["issue"]["updated_at"] = (NOW + timedelta(minutes=6)).isoformat()
    check(data, "gray")


def test_scoped_capture_cannot_lose_discovery_or_comment_edit_metadata():
    data = dict(envelope(dict(post("Thanks"), updated_at=stamp(1)), labels=[]),
                pr_discovery_scope=["verified_links", "comments", "issue_body", "timeline_cross_references"],
                fetched_at=stamp(0), reviews=[])
    check(data, "green")
    for field in ("id", "updated_at"):
        copy = deepcopy(data)
        del copy["comments"][0][field]
        check(copy, "gray")
    del data["pr_discovery_scope"]
    check(data, "gray")
    data["repository"] = {"owner": "example", "name": "project", "full_name": "example/project"}
    check(data, "gray")
    data["comments"] = []
    data["issue"]["closed_at"] = None
    check(data, "gray")


def test_scoped_pr_requires_provenance_and_capture_times():
    pr = pull(relationship="pr_url", sources=["issue_body"], draft=False,
              created_at=stamp(2), updated_at=stamp(1))
    data = dict(envelope(prs=[pr], labels=[]), reviews=[], fetched_at=stamp(0),
                pr_discovery_scope=["verified_links", "comments", "issue_body", "timeline_cross_references"])
    check(data, "yellow")
    for field in ("repository", "relationship", "sources", "draft", "created_at", "updated_at"):
        copy = deepcopy(data)
        del copy["pull_requests"][0][field]
        check(copy, "gray")


@pytest.mark.parametrize("changes", [
    {"errors": [{"source": "timeline", "error": "Timeout"}]}, {"fetched_at": stamp(-1)},
    {"pr_discovery_scope": ["verified_links"], "reviews": []}, {"reviews": [None]},
    {"comments": [post("Thanks", days=-1)]}, {"comments": [post("Thanks", role=None)]},
    {"comments": [dict(post("Thanks"), html_url="https://example.com") ]},
    {"pull_requests": [pull(linked_issue=True)]}, {"pull_requests": [pull(merged="false")]},
    {"pull_requests": [pull(merged=True)]}, {"pull_requests": [pull(private=True)]},
    {"pull_requests": [pull(relationship="verified_link", linked_issue=None)]},
    {"pull_requests": [pull(relationship="unknown")]},
    {"pull_requests": [pull(sources=["verified_links"])]},
    {"pull_requests": [pull(closed_at=stamp(1))]},
    {"pull_requests": [pull(created_at=stamp(1), updated_at=stamp(2))]},
    {"comments": [post("Thanks", days=31)]},
    {"pull_requests": [dict(pull(), repository="elsewhere/pkg")]},
    {"repository": {"full_name": "elsewhere/pkg"}}, {"retrieval_status": "failed", "errors": 7},
])
def test_contradictory_or_invalid_evidence_always_abstains(changes):
    check({**envelope(), **changes}, "gray")


@pytest.mark.parametrize("change", [
    {"number": True}, {"title": ""}, {"assignees": [None]}, {"updated_at": stamp(-1)},
    {"updated_at": "2026-05-20"}, {"updated_at": stamp(31)}, {"body": {}},
    {"html_url": URL + "?token=unsafe"}, {"html_url": URL + "0"}, {"closed_at": stamp(1)},
])
def test_invalid_issue_abstains_without_repeating_input(change):
    assert "unsafe" not in str(check(envelope(**change), "gray"))


def test_file_cli_uses_guard_for_partial_evidence_even_with_assignment(tmp_path: Path, capsys):
    path = tmp_path / "partial.json"
    path.write_text(json.dumps(dict(envelope(assignees=["user"]), retrieval_status="partial")))
    assert classify_file([str(path), "--now", NOW.isoformat(), "--json"]) == 2
    data = json.loads(capsys.readouterr().out)
    assert data["status"] == "gray" and data["signals"][0]["kind"] == "assigned"
    assert any("partial" in reason for reason in data["reasons"])


def test_file_cli_exit_codes_and_safe_diagnostics(tmp_path: Path, capsys):
    path = tmp_path / "input.json"
    args = [str(path), "--now", NOW.isoformat(), "--json"]
    for data, code in (
        (envelope(state="invalid"), 2),
        (envelope(created_at=stamp(200), updated_at=stamp(95)), 0),
        (dict(envelope(), retrieval_status="failed",
              errors=[{"source": "private_message", "error": "sensitive-text", "status": 404}]), 2),
    ):
        path.write_text(json.dumps(data))
        assert classify_file(args) == code
        output = capsys.readouterr()
        assert json.loads(output.out)["status"] == "gray"
        assert "sensitive" not in output.err + output.out and "private_message" not in output.err
    path.write_bytes(b"\xff")
    assert classify_file(args) == 1
    assert "Traceback" not in capsys.readouterr().err
