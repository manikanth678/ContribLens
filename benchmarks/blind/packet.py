"""Prediction-free, read-only evidence packets shared by both reviewers."""

import json
import re
from dataclasses import dataclass
from functools import cached_property

from benchmarks.blind.protocol import (
    HERE,
    HISTORY,
    HISTORY_SHA,
    VERSION,
    case_id,
    check_urls,
    csv_bytes,
    encoded,
    external,
    protocol_hash,
    read_json,
    require,
    timestamp,
    write_new,
)
from benchmarks.dataset import sha
from benchmarks.snapshots import normalize, utc
from engine.schema import validate_evidence

REVIEW_FIELDS = (HERE / "review_template.csv").read_text("utf-8").strip().split(",")


@dataclass
class Packet:
    manifest: dict
    digest: str
    evidence: dict

    @cached_property
    def cases(self):
        return {row["case_id"]: row for row in self.manifest["cases"]}

    def sources(self, cid):
        data = self.evidence[cid]
        links = {self.cases[cid]["url"], *data.get("verified_discussions", [])}
        for collection in ("comments", "pull_requests", "reviews"):
            links.update(r["html_url"] for r in data[collection] if r and r.get("html_url"))
        return links


def review_identity(row, digest):
    return {
        "case_id": row["case_id"], "packet_sha256": digest, "snapshot_sha256": row["snapshot_sha256"],
        "captured_at": row["captured_at"], "issue_url": row["url"],
    }


def _template(rows, digest):
    return csv_bytes(REVIEW_FIELDS, [review_identity(row, digest) for row in rows])


def check_evidence(data, url, version):
    require(isinstance(data, dict) and encoded(normalize(data)) == encoded(data),
            "Unsanitized evidence or unexpected fields.")
    clock = timestamp(data["fetched_at"])
    status = data["retrieval_status"]
    require(status in ("complete", "partial", "failed") and
            bool(data["errors"]) == (status != "complete"), "Inconsistent retrieval status.")
    require(all(isinstance(data[k], list) for k in ("comments", "pull_requests", "reviews", "pr_discovery_scope")),
            "Missing evidence collection.")
    require(not any(e["error"] == "PublicRepositoryError" and e["source"] in ("issue", "repository")
                    for e in data["errors"]), "Restricted root. Quarantine the study.")
    if status == "failed":
        collections = ("comments", "pull_requests", "reviews", "verified_discussions", "pr_discovery_scope")
        require(data["issue"] is None and not any(data.get(k) for k in collections),
                "Unexpected records in failed lookup.")
        return
    issue = data["issue"]
    require(issue["html_url"].lower() == url.lower() and type(issue["number"]) is int
            and str(issue["number"]) == url.rsplit("/", 1)[-1], "Mismatched issue identity.")
    if status == "complete":
        # No compact exports: the rich schema checks all four discovery sources,
        # original clocks, comment edits, PR relationships and review attribution.
        validate_evidence(data, now=clock)
        require(version == HISTORY or b"[REDACTED]" not in encoded(data),
                "Redacted blind evidence cannot establish completeness.")


def make_packet(destination, version, source_digest, snapshots):
    """Use only canonical URLs and sanitized snapshot bytes; never copy report rows."""
    destination = external(destination)
    check_urls(list(snapshots), version)
    rows = []
    for url in sorted(snapshots, key=case_id):
        content = snapshots[url]
        data = json.loads(content)
        check_evidence(data, url, version)
        rows.append({
            "case_id": case_id(url), "url": url, "captured_at": data["fetched_at"],
            "retrieval_status": data["retrieval_status"], "snapshot_sha256": sha(content),
        })
    manifest = {
        "version": version, "source_sha256": source_digest, "protocol_sha256_lf": protocol_hash(),
        "frozen_at": utc(), "cases": rows,
    }
    destination.mkdir()
    (destination / "snapshots").mkdir()
    for row in rows:
        write_new(destination / "snapshots" / f"{row['case_id']}.json", snapshots[row["url"]])
    digest = write_new(destination / "manifest.json", encoded(manifest))
    write_new(destination / "review.csv", _template(rows, digest))
    write_new(destination / "RUBRIC.md", (HERE / "RUBRIC.md").read_bytes())
    return open_packet(destination, digest)


def open_packet(folder, digest):
    folder = external(folder)
    manifest = read_json(folder / "manifest.json", digest)
    require(manifest.keys() == {"version", "source_sha256", "protocol_sha256_lf", "frozen_at", "cases"}
            and manifest["protocol_sha256_lf"] == protocol_hash(), "Packet format or protocol mismatch.")
    version = manifest["version"]
    source = manifest["source_sha256"]
    require((version == HISTORY and source == HISTORY_SHA)
            or (version == VERSION and re.fullmatch("[a-f0-9]{64}", source) and source != HISTORY_SHA),
            "Unrecognized packet provenance.")
    frozen = timestamp(manifest["frozen_at"])
    rows = manifest["cases"]
    check_urls([r["url"] for r in rows], version)
    require([r["case_id"] for r in rows] == sorted(case_id(r["url"]) for r in rows),
            "Unexpected case inventory or ordering.")
    require({p.name for p in folder.iterdir()} == {"manifest.json", "snapshots", "review.csv", "RUBRIC.md"}
            and external(folder / "review.csv").read_bytes() == _template(rows, digest)
            and external(folder / "RUBRIC.md").read_bytes().replace(b"\r\n", b"\n")
            == (HERE / "RUBRIC.md").read_bytes().replace(b"\r\n", b"\n"),
            "Use an unchanged packet. Keep completed sheets separately.")
    directory = external(folder / "snapshots")
    require({p.name for p in directory.iterdir()} == {f"{r['case_id']}.json" for r in rows},
            "Snapshot inventory mismatch.")
    evidence = {}
    for row in rows:
        cid = row["case_id"]
        require(row.keys() == {"case_id", "url", "snapshot_sha256", "captured_at", "retrieval_status"}
                and cid == case_id(row["url"]), "Invalid packet row.")
        content = external(directory / f"{cid}.json").read_bytes()
        require(sha(content) == row["snapshot_sha256"], f"{cid}: snapshot digest mismatch.")
        data = json.loads(content)
        check_evidence(data, row["url"], version)
        require(row["retrieval_status"] == data["retrieval_status"]
                and row["captured_at"] == data["fetched_at"] and timestamp(row["captured_at"]) <= frozen,
                f"{cid}: retrieval metadata mismatch.")
        evidence[cid] = data
    return Packet(manifest, digest, evidence)
