"""Exercise the public module entry point in an isolated, offline interpreter."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_retriever import comment, issue

SLUG = "quartz/docs"
NUMBER = 581
URL = f"https://github.com/{SLUG}/issues/{NUMBER}"

# Install the HTTP fixture before `python -m cli` imports the production modules.
# No repository or interpreter files are changed by this child-only hook.
BOOTSTRAP = """
import os
import json
from pathlib import Path

try:
    import dotenv
    import httpx
    dotenv.load_dotenv = lambda *args, **kwargs: False
    responses = json.loads(Path(__file__).with_name("responses.json").read_text())

    def respond(self, request):
        assert request.url.host == "api.github.com"
        key = request.url.path + ":" + request.url.params.get("page", "1")
        if responses[key] is None:
            raise RuntimeError("private-details")
        return httpx.Response(**responses[key])

    httpx.HTTPTransport.handle_request = respond
except Exception:
    # Fail closed if the HTTP fixture could not be installed.
    os._exit(91)
"""


@pytest.fixture
def investigate(tmp_path):
    (tmp_path / "sitecustomize.py").write_text(BOOTSTRAP, encoding="utf-8")
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP") if k in os.environ}
    env.update(PYTHONPATH=str(tmp_path), PYTHONUTF8="1", GITHUB_TOKEN="offline-only")

    def run(url=URL, *, fail_page=False, missing=False, as_json=True, crash=False):
        root = f"/repos/{SLUG}/issues/{NUMBER}"
        page = f'<https://api.github.com{root}/comments?page=2>; rel="next"'
        issue_data = dict(issue(SLUG, NUMBER), comments=2)
        claim = comment(SLUG, NUMBER, 2, "I am working on this.\n::warning::test\x1b[31m")
        failure = {"status_code": 404, "json": {"message": "private-details"}}
        responses = {
            f"/repos/{SLUG}:1": {"json": {"full_name": SLUG, "private": False}},
            f"{root}:1": failure if missing else {"json": issue_data},
            f"{root}/timeline:1": {"json": []},
            f"{root}/comments:1": {
                "headers": {"Link": page}, "json": [comment(SLUG, NUMBER, 1)]
            },
            f"{root}/comments:2": failure if fail_page else {"json": [claim]},
            "/graphql:1": {"json": {"data": {"repository": {
                "visibility": "PUBLIC", "issue": {"url": URL, "closedByPullRequestsReferences": {
                    "nodes": [], "pageInfo": {"hasNextPage": False}, "totalCount": 0
                }}
            }}}},
        }
        for response in responses.values():
            response.setdefault("status_code", 200)
        if crash:
            responses[f"{root}:1"] = None
        (tmp_path / "responses.json").write_text(json.dumps(responses), encoding="utf-8")
        cmd = [sys.executable, "-m", "cli", "investigate", url]
        if as_json:
            cmd.append("--json")
        result = subprocess.run(
            cmd, cwd=Path(__file__).resolve().parents[1], env=env, timeout=20,
            capture_output=True, encoding="utf-8",
        )
        output = result.stdout + result.stderr
        assert "private-details" not in output
        assert "offline-only" not in output
        assert "Traceback" not in output
        return result

    return run


def test_page_two_maintainer_claim_changes_classification(investigate):
    proc = investigate()
    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout)
    assert result["status"] == "red"
    assert any(s["kind"] == "maintainer_working" for s in result["signals"])
    assert f"{URL}#issuecomment-2" in result["evidence_urls"]


def test_failed_second_page_reports_source_separately_from_json(investigate):
    proc = investigate(fail_page=True)
    assert proc.returncode == 2
    result = json.loads(proc.stdout)
    assert result["status"] == "gray"
    assert any("partial" in reason.lower() for reason in result["reasons"])
    assert "comments" in proc.stderr.lower() and "404" in proc.stderr


def test_missing_issue_human_report(investigate):
    proc = investigate(missing=True, as_json=False)
    assert proc.returncode == 2
    assert "UNKNOWN (gray)" in proc.stdout
    assert "404" in proc.stdout + proc.stderr


def test_human_report_keeps_untrusted_text_on_one_line(investigate):
    proc = investigate(as_json=False)
    assert proc.returncode == 0
    assert "I am working on this." in proc.stdout
    assert "\n::warning::" not in proc.stdout
    assert "\x1b" not in proc.stdout


def test_rejected_url_does_not_echo_sensitive_input(investigate):
    proc = investigate("https://user:private-details@github.com/quartz/docs/issues/581")
    assert proc.returncode == 1
    assert not proc.stdout and "invalid" in proc.stderr.lower()


def test_unexpected_retrieval_error_does_not_echo_exception(investigate):
    proc = investigate(crash=True)
    assert proc.returncode == 1
    assert not proc.stdout and "error" in proc.stderr.lower()
