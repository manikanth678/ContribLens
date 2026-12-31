"""Regression cases for incomplete or inconsistent GitHub evidence."""

from contextlib import closing

import pytest

from backend import retriever
from backend.contract import to_classifier_evidence
from backend.evidence import collect_evidence
from backend.retriever import retrieve_evidence
from engine.classifier import classify_if_complete
from tests.test_retriever import NOW, STAMP, comment, github, issue, next_page


SLUG = "acme/widget"
NUMBER = 23


def check_partial(data, source):
    assert data["retrieval_status"] == "partial"
    assert any(error["source"].startswith(source) for error in data["errors"])
    assert classify_if_complete(data, now=NOW)["status"] == "gray"


def add_pr(routes, slug, *, merged=False, body=None):
    routes[f"/repos/{slug}"] = {"full_name": slug, "private": False}
    path = f"/repos/{slug}/pulls/5"
    routes[path] = dict(
        issue(slug, 5), body=body, base={"repo": {"full_name": slug, "private": False}},
        html_url=f"https://github.com/{slug}/pull/5", draft=False, merged=merged,
        state="closed" if merged else "open", merged_at=STAMP if merged else None,
        closed_at=STAMP if merged else None,
    )
    routes[path + "/reviews"] = []
    return path


def test_cross_repo_bare_number_in_merged_pr_is_not_proof_of_fix(github):
    routes, path, _, _ = github()
    pr = add_pr(routes, "other/package", merged=True, body="Fixes #23")
    routes[path]["body"] = routes[pr]["html_url"]
    data = retrieve_evidence(SLUG, NUMBER)
    assert data["retrieval_status"] == "complete"
    assert data["pull_requests"][0]["linked_issue"] is None
    result = classify_if_complete(data, now=NOW)
    assert not any(s["kind"] == "merged_linked_pr" for s in result["signals"])


def test_malformed_comment_keeps_prior_page_and_later_valid_row(github):
    routes, path, _, _ = github()
    routes[path]["comments"] = 3
    comments = path + "/comments"
    routes[comments] = next_page(comments, [comment(SLUG, NUMBER, 81)])
    routes[comments + "?page=2"] = [
        {"id": 82}, comment(SLUG, NUMBER, 83, "I will take this.")
    ]
    data = retrieve_evidence(SLUG, NUMBER)
    check_partial(data, "comments")
    assert [entry["id"] for entry in data["comments"]] == [81, 83]


def test_broken_review_preserves_valid_review(github):
    routes, path, _, _ = github()
    pr = add_pr(routes, SLUG)
    routes[path]["body"] = routes[pr]["html_url"]
    routes[pr + "/reviews"] = [
        {"state": "COMMENTED"},
        dict(id=2, user={"login": "peer"}, body="OK", submitted_at=STAMP,
             author_association="MEMBER", state="APPROVED",
             html_url=f"https://github.com/{SLUG}/pull/5#pullrequestreview-2"),
    ]
    data = retrieve_evidence(SLUG, NUMBER)
    check_partial(data, "reviews")
    assert [r["author"] for r in data["reviews"]] == ["peer"]


def test_graphql_error_and_null_node_preserve_next_verified_link(github):
    routes, _, connection, _ = github()
    add_pr(routes, "other/package")
    routes["/graphql"]["errors"] = [{"message": "redacted"}]
    connection["nodes"] = [None, {
        "number": 5, "repository": {"nameWithOwner": "other/package", "visibility": "PUBLIC"}
    }]
    data = retrieve_evidence(SLUG, NUMBER)
    check_partial(data, "verified_links")
    assert [pr["linked_issue"] for pr in data["pull_requests"]] == [NUMBER]
    assert "redacted" not in str(data["errors"])


@pytest.mark.parametrize("event", [{"event": None}, {"event": ""}])
def test_malformed_timeline_does_not_report_green(github, event):
    routes, path, _, _ = github()
    routes[path + "/timeline"] = [event]
    check_partial(retrieve_evidence(SLUG, NUMBER), "timeline")


@pytest.mark.parametrize("url", [
    "https://github.com/other/widget/issues/23",
    "https://github.com/acme/widget/pull/23",
    "https://example.org/acme/widget/issues/23",
])
def test_reject_mismatched_issue_identity(github, url):
    routes, path, _, _ = github()
    routes[path]["html_url"] = url
    data = retrieve_evidence(SLUG, NUMBER)
    assert data["retrieval_status"] == "failed"
    assert data["issue"] is None and data["errors"]
    assert classify_if_complete(data, now=NOW)["status"] == "gray"


@pytest.mark.parametrize("count", [-1, "3", False])
def test_malformed_comment_count_cannot_confirm_completeness(github, count):
    routes, path, _, _ = github()
    routes[path]["comments"] = count
    data = retrieve_evidence(SLUG, NUMBER)
    assert data["retrieval_status"] != "complete" and data["errors"]
    assert classify_if_complete(data, now=NOW)["status"] == "gray"


@pytest.mark.parametrize("missing", ["timeline", "timeline_cross_references", "issue_body", "comments"])
def test_projection_requires_all_discovery_sources(github, missing):
    github()
    with closing(retriever.GitHubClient()) as client:
        raw = collect_evidence(client, *SLUG.split("/"), NUMBER)
    if missing == "timeline":
        del raw[missing]
    else:
        raw["pr_discovery_scope"].remove(missing)
    data = to_classifier_evidence(raw)
    assert data["retrieval_status"] == "partial" and data["errors"]
    assert classify_if_complete(data, now=NOW)["status"] == "gray"


@pytest.mark.parametrize("pr_slug,merged,body,expected", [
    (SLUG, True, "Mentions #23", False),
    ("other/package", False, "Fixes #23", False),
    ("other/package", False, "Fixes acme/widget#23", True),
])
def test_text_reference_does_not_verify_a_fix(github, pr_slug, merged, body, expected):
    routes, path, _, _ = github()
    pr = add_pr(routes, pr_slug, merged=merged, body=body)
    routes[path]["body"] = routes[pr]["html_url"]
    data = retrieve_evidence(SLUG, NUMBER)
    assert data["pull_requests"][0]["linked_issue"] is None
    result = classify_if_complete(data, now=NOW)
    assert ("open_linked_pr" in [s["kind"] for s in result["signals"]]) is expected
    assert not any(s["kind"] == "merged_linked_pr" for s in result["signals"])


def test_pr_as_root_cannot_be_classified_as_issue(github):
    routes, path, _, calls = github()
    routes[path]["pull_request"] = {"url": "https://api.github.com/repos/acme/widget/pulls/23"}
    data = retrieve_evidence(SLUG, NUMBER)
    assert data["retrieval_status"] == "failed" and data["issue"] is None
    assert calls == ["/repos/acme/widget", path]
    assert classify_if_complete(data, now=NOW)["status"] == "gray"


def test_restricted_cross_repo_candidate_stops_at_metadata(github):
    routes, path, _, calls = github()
    routes[path]["body"] = "https://github.com/other/package/pull/5"
    routes["/repos/other/package"] = {"private": True, "description": "restricted-data"}
    data = retrieve_evidence(SLUG, NUMBER)
    check_partial(data, "pull_request")
    assert "restricted-data" not in str(data)
    assert "/repos/other/package/pulls/5" not in calls


def test_failed_review_page_keeps_earlier_attributed_review(github):
    routes, path, _, _ = github(max_pages=1)
    pr = add_pr(routes, "other/package")
    routes[path]["body"] = routes[pr]["html_url"]
    reviews = pr + "/reviews"
    routes[reviews] = next_page(reviews, [{
        "id": 1, "user": {"login": "peer"}, "body": "OK", "state": "APPROVED",
        "author_association": "MEMBER", "submitted_at": STAMP,
        "html_url": "https://github.com/other/package/pull/5#pullrequestreview-1",
    }])
    data = retrieve_evidence(SLUG, NUMBER)
    check_partial(data, "reviews:other/package#5")
    review, = data["reviews"]
    assert (review["repository"], review["pull_request"]) == ("other/package", 5)
    assert review["author_association"] == "MEMBER"


@pytest.mark.parametrize("contradiction", [
    {"number": 6}, {"repository": {"full_name": "other/widget"}},
    {"html_url": "https://github.com/acme/widget/pull/6"},
    {"repository_url": "https://api.github.com/repos/other/widget"},
])
def test_conflicting_timeline_identity_is_incomplete(github, contradiction):
    routes, path, _, calls = github()
    routes[path + "/timeline"] = [{"event": "cross-referenced", "source": {"issue": {
        "pull_request": {"url": "https://api.github.com/repos/acme/widget/pulls/5"},
        **contradiction,
    }}}]
    check_partial(retrieve_evidence(SLUG, NUMBER), "timeline_reference")
    assert "/repos/acme/widget/pulls/5" not in calls


def test_number_requires_valid_identity_before_discarding_as_non_pr(github):
    routes, path, _, _ = github()
    routes[path]["body"] = "see #5"
    routes["/repos/acme/widget/issues/5"] = {
        "number": 5, "html_url": "https://github.com/acme/widget/pull/5",
    }
    check_partial(retrieve_evidence(SLUG, NUMBER), "pull_request")


def test_duplicate_verified_nodes_or_reviews_mark_gaps(github):
    routes, _, links, calls = github()
    pr = add_pr(routes, SLUG)
    links.update(totalCount=2, nodes=[
        {"number": 5, "repository": {"nameWithOwner": name, "visibility": "PUBLIC"}}
        for name in (SLUG, SLUG.upper())
    ])
    routes[pr + "/reviews"] = [dict(
        id=1, state="COMMENTED", user={"login": "reviewer"}, submitted_at=STAMP, body="OK",
        html_url=f"https://github.com/{SLUG}/pull/5#pullrequestreview-1",
    )] * 2
    data = retrieve_evidence(SLUG, NUMBER)
    check_partial(data, "verified_links")
    check_partial(data, "reviews")
    assert len(data["reviews"]) == 1 and calls.count(pr) == 1


@pytest.mark.parametrize("rate_limited", [False, True])
def test_graphql_restricted_root_discards_rest_content(github, rate_limited):
    routes, path, _, _ = github()
    routes[path]["body"] = "sensitive"
    routes[path]["comments"] = 1
    routes[path + "/comments"] = [comment(SLUG, NUMBER, 1, "sensitive")]
    routes["/graphql"]["data"]["repository"]["visibility"] = "PRIVATE"
    if rate_limited:
        routes["/graphql"]["errors"] = [{"type": "RATE_LIMITED"}]
    data = retrieve_evidence(SLUG, NUMBER)
    assert data["retrieval_status"] == "failed" and data["issue"] is None
    assert "sensitive" not in str(data) and not data["comments"]


def test_visibility_cache_is_scoped_to_one_investigation(github):
    routes, path, _, calls = github()
    with closing(retriever.GitHubClient()) as client:
        assert collect_evidence(client, "acme", "widget", NUMBER)["retrieval_status"] == "complete"
        routes["/repos/acme/widget"] = {"private": True, "full_name": SLUG}
        data = collect_evidence(client, "acme", "widget", NUMBER)
    assert data["retrieval_status"] == "failed" and data["issue"] is None
    assert calls.count(path) == 1


def test_comment_with_missing_role_retains_body_and_cannot_clear_issue(github):
    routes, path, _, _ = github()
    routes[path]["comments"] = 1
    entry = comment(SLUG, NUMBER, 1, "I can help with this")
    entry.pop("author_association")
    routes[path + "/comments"] = [entry]
    data = retrieve_evidence(SLUG, NUMBER)
    check_partial(data, "comments")
    assert data["comments"][0]["body"] == entry["body"]


def test_missing_reporter_role_is_incomplete(github):
    routes, path, _, _ = github()
    del routes[path]["author_association"]
    check_partial(retrieve_evidence(SLUG, NUMBER), "issue")


@pytest.mark.parametrize("url", [None, "https://github.com/acme/widget/pull/7",
                                 "https://github.com/acme/widget/issues/8"])
def test_timeline_cannot_discard_a_malformed_possible_pr(github, url):
    routes, path, _, _ = github()
    routes[path + "/timeline"] = [{"event": "cross-referenced", "source": {
        "issue": {"number": 7, "html_url": url}
    }}]
    check_partial(retrieve_evidence(SLUG, NUMBER), "timeline_reference")


@pytest.mark.parametrize("source,expected", [("open_pr", "yellow"), ("later_edit", "red")])
def test_legacy_export_and_rich_retrieval_preserve_possible_blockers(github, source, expected):
    routes, path, _, _ = github()
    if source == "open_pr":
        pr = add_pr(routes, SLUG)
        routes[pr]["title"] = "Fixes `#23`"
        routes[path]["body"] = routes[pr]["html_url"]
    else:
        routes[path]["comments"] = 2
        later = "2026-03-01T06:00:00Z"
        routes[path + "/comments"] = [
            dict(comment(SLUG, NUMBER, 1, "I'm working on this."), updated_at="2026-03-01T08:00:00Z"),
            dict(comment(SLUG, NUMBER, 2, "I withdraw my claim."), created_at=later, updated_at=later),
        ]
    with closing(retriever.GitHubClient()) as client:
        exported = to_classifier_evidence(collect_evidence(client, *SLUG.split("/"), NUMBER))
    for data in (exported, retrieve_evidence(SLUG, NUMBER)):
        assert data["retrieval_status"] == "complete" and not data["errors"]
        assert classify_if_complete(data, now=NOW)["status"] == expected


def test_missing_comment_edit_time_is_not_a_complete_live_capture(github):
    routes, path, _, _ = github()
    routes[path]["comments"] = 1
    row = comment(SLUG, NUMBER, 7, "I'm working on this.")
    del row["updated_at"]
    routes[path + "/comments"] = [row]
    check_partial(retrieve_evidence(SLUG, NUMBER), "comments")


@pytest.mark.parametrize("change", [
    {"repository": {"private": True}},
    {"repository": {"visibility": "internal"}},
    {"repository": {"full_name": "another/project"}},
    {"repository_url": "https://api.github.com/repos/another/project"},
])
def test_contradictory_root_repository_never_reaches_exports(github, change):
    routes, path, _, _ = github()
    routes[path].update(change, body="restricted-content")
    data = retrieve_evidence(SLUG, NUMBER)
    assert data["retrieval_status"] == "failed" and data["issue"] is None
    assert "restricted-content" not in str(data)


def test_private_page_records_are_excluded_before_projection(github):
    routes, path, _, _ = github()
    pr = add_pr(routes, SLUG)
    routes[path].update(body=routes[pr]["html_url"], comments=2)
    routes[path + "/comments"] = [
        dict(comment(SLUG, NUMBER, 1, "restricted-content"), repository={"private": True}),
        comment(SLUG, NUMBER, 2),
    ]
    routes[pr + "/reviews"] = [dict(
        id=1, user={"login": "restricted-reviewer"}, state="APPROVED", body="restricted-content",
        visibility="internal", submitted_at=STAMP,
        html_url=routes[pr]["html_url"] + "#pullrequestreview-1",
    )]
    with closing(retriever.GitHubClient()) as client:
        raw = collect_evidence(client, *SLUG.split("/"), NUMBER)
    for data in (raw, to_classifier_evidence(raw), retrieve_evidence(SLUG, NUMBER)):
        assert data["retrieval_status"] == "partial" and "restricted-" not in str(data)
        assert [c["id"] for c in data["comments"]] == [2] and not data["reviews"]


def test_duplicate_timeline_events_cannot_confirm_coverage(github):
    routes, path, _, _ = github()
    timeline = path + "/timeline"
    event = {"event": "labeled", "id": 51}
    routes[timeline] = next_page(timeline, [event])
    routes[timeline + "?page=2"] = [event]
    data = retrieve_evidence(SLUG, NUMBER)
    check_partial(data, "timeline")
    assert "timeline_cross_references" not in data["pr_discovery_scope"]
