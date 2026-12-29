from __future__ import annotations

import pytest

from cli.investigate import parse_issue_url


def test_parse_valid_url():
    slug, num = parse_issue_url("https://github.com/acme/widget/issues/101")
    assert slug == "acme/widget" and num == 101


def test_parse_trailing_slash():
    _, num = parse_issue_url("https://github.com/acme/widget/issues/101/")
    assert num == 101


def test_parse_pr_url_rejected():
    with pytest.raises(ValueError):
        parse_issue_url("https://github.com/acme/widget/pull/200")


def test_parse_non_github_rejected():
    with pytest.raises(ValueError):
        parse_issue_url("https://example.com/acme/widget/issues/1")


def test_parse_non_integer_number_rejected():
    with pytest.raises(ValueError):
        parse_issue_url("https://github.com/acme/widget/issues/abc")
