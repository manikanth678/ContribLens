"""Minimize, redact and hash public evidence before saving or classifying it."""

import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path

from backend.contract import write_evidence
from benchmarks.dataset import sha

# Underscores are word characters. A word boundary would miss prefixed
# environment names such as DATABASE_PASSWORD and AWS_SESSION_TOKEN.
SECRET = re.compile(
    r"(?i)(?<![a-z0-9])(?:gh[pousr]_[\w-]+|github_pat_[\w-]+|sk-[\w-]{12,})"
    r"""|(?<![a-z0-9])(?:authorization|(?:access_|github_|gh_)?token|api[_-]?key|password)["']?"""
    r"""\s*[:=]\s*(?:"[^"]*"|'[^']*')"""
    r"""|(?<![a-z0-9])(?:authorization|bearer|(?:access_|github_|gh_)?token|api[_-]?key|password)["']?"""
    r"""\s*[:= ]\s*["']?(?:(?:basic|bearer|token)\s+)?[^\s,;"']+"""
    r"|https?://[^/\s]+@[^\s]+"
    r"|-----BEGIN [^-]*PRIVATE KEY-----.*?-----END [^-]*PRIVATE KEY-----", re.S
)
LINK = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/(?:issues|pull)/[1-9]\d*(?:#[\w-]+)?", re.ASCII)
DISCUSSION = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/discussions/[1-9]\d*", re.ASCII)
FIELDS = {
    "issue": "number title body state author author_association labels assignees created_at updated_at closed_at html_url",
    "comments": "id author author_association body created_at updated_at html_url",
    "pull_requests": "number title body state merged merged_at author author_association linked_issue created_at updated_at closed_at html_url repository draft relationship sources",
    "reviews": "id pull_request author author_association state submitted_at html_url repository",
}


def utc():
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def redact(value):
    if isinstance(value, str):
        for key in ("GITHUB_TOKEN", "GH_TOKEN"):
            token = os.getenv(key, "").strip()
            if token:
                value = value.replace(token, "[REDACTED]")
        return SECRET.sub("[REDACTED]", value)
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, dict):
        return {k: redact(v) for k, v in value.items()}
    return value


def safe_errors(errors):
    if not isinstance(errors, list):
        return [{"source": "evidence", "error": "InvalidErrors"}]
    output = []
    for err in errors:
        if not isinstance(err, dict):
            output.append({"source": "retrieval", "error": "RetrievalError"})
            continue
        source, separator, _ = str(err.get("source", "")).partition(":")
        if source == "issue" and separator:
            source = "reference"
        code = str(err.get("error", ""))
        item = {
            "source": source if re.fullmatch(r"[a-z_]+(?:\[\d+\])?", source) else "retrieval",
            "error": code if re.fullmatch("[A-Za-z0-9_]{1,64}", code) else "RetrievalError",
        }
        if type(err.get("status")) is int:
            item["status"] = err["status"]
        output.append(item)
    return redact(output)


def normalize(data):
    if not isinstance(data, dict):
        return {}

    def restricted(row):
        return isinstance(row, dict) and (row.get("private") or row.get("visibility", "public") != "public")

    def restricted_record(row):
        return restricted(row) or (isinstance(row, dict) and restricted(row.get("repository")))

    if (restricted_record(data) or restricted_record(data.get("issue"))
            or any(restricted_record(row) for key in ("comments", "pull_requests", "reviews")
                   if isinstance(data.get(key), list) for row in data[key])):
        return {"retrieval_status": "failed", "errors": [
            {"source": "repository", "error": "PublicRepositoryError"}]}
    result = {k: data[k] for k in ("retrieval_status", "fetched_at") if isinstance(data.get(k), str)}
    if isinstance(data.get("pr_discovery_scope"), list):
        result["pr_discovery_scope"] = [v for v in data["pr_discovery_scope"] if isinstance(v, str)]
    if isinstance(data.get("verified_discussions"), list):
        result["verified_discussions"] = [
            url for url in data["verified_discussions"] if isinstance(url, str) and DISCUSSION.fullmatch(url)
        ]
    if "errors" in data:
        result["errors"] = safe_errors(data["errors"])

    def project(row, fields):
        if not isinstance(row, dict):
            return None
        record = {}
        for key in fields.split():
            if key not in row:
                continue
            value = row[key]
            if key in ("labels", "sources", "assignees"):
                if isinstance(value, list) and all(isinstance(v, str) for v in value):
                    record[key] = value
            elif value is None or type(value) in (str, bool, int):
                record[key] = value
        url = record.get("html_url")
        if not isinstance(url, str) or not LINK.fullmatch(url):
            record.pop("html_url", None)
        return record

    for key, fields in FIELDS.items():
        if key == "issue":
            result[key] = project(data.get(key), fields)
        elif isinstance(data.get(key), list):
            result[key] = [project(row, fields) for row in data[key]]
    return redact(result)


def save_snapshot(directory: Path, case_id, data):
    destination = directory / "snapshots" / f"{case_id}.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    write_evidence(data, destination)
    return sha(destination.read_bytes())


def read_snapshot(directory, case_id, digest):
    content = (directory / "snapshots" / f"{case_id}.json").read_bytes()
    if sha(content) != digest:
        raise ValueError("Snapshot mismatch")
    return json.loads(content)
