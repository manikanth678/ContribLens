"""External human review records. No classifier or prediction inputs are used here."""

import re

from benchmarks.blind.packet import REVIEW_FIELDS, review_identity
from benchmarks.blind.protocol import (
    PLAN,
    VERSION,
    csv_bytes,
    encoded,
    external,
    read_csv,
    read_json,
    require,
    timestamp,
    write_new,
)
from benchmarks.dataset import STATUSES, sha
from benchmarks.reporting import ratio
from benchmarks.snapshots import redact, utc

DECISION_FIELDS = [
    "case_id", "reviewer_a", "status_a", "reviewer_b", "status_b",
    "adjudicated_at", "status", "resolution", "evidence_urls", "rationale", "attestation",
]


def _reason(value):
    return (10 <= len(value.strip()) <= 1000 and value.isprintable()
            and not value.lstrip().startswith(("=", "+", "-", "@"))
            and redact(value) == value and "://" not in value)


def _judgment(packet, row):
    cid = row["case_id"]
    require(row["status"] in STATUSES, f"{cid}: missing or invalid status.")
    require(packet.evidence[cid]["retrieval_status"] == "complete" or row["status"] == "gray",
            f"{cid}: unresolved retrieval requires Gray.")
    links = row["evidence_urls"].split()
    require(links and len(set(links)) == len(links) and set(links) <= packet.sources(cid),
            f"{cid}: cite distinct links from this snapshot.")
    require(_reason(row["rationale"]), f"{cid}: supply a concise, safe rationale.")


def _index(rows, expected):
    by_id = {r["case_id"]: r for r in rows}
    require(len(rows) == len(by_id) and by_id.keys() == set(expected),
            "Missing, duplicate or unexpected review case.")
    return by_id


def validate_sheet(packet, path, *, before=None):
    rows, digest = read_csv(path, REVIEW_FIELDS)
    cases = packet.cases
    reviews = _index(rows, cases)
    reviewer = rows[0]["reviewer_id"]
    require(re.fullmatch(r"r-[a-z0-9]{4,16}", reviewer), "Use the assigned reviewer pseudonym.")
    frozen = timestamp(packet.manifest["frozen_at"])
    for cid, row in reviews.items():
        identity = review_identity(cases[cid], packet.digest)
        require(all(row[k] == v for k, v in identity.items()), f"{cid}: edited evidence identity.")
        require(row["reviewer_id"] == reviewer and row["attestation"] == "independent_human_blind",
                f"{cid}: one independent human attestation required per review.")
        reviewed = timestamp(row["reviewed_at"])
        require(reviewed >= frozen and (before is None or reviewed <= before),
                f"{cid}: review outside annotation period.")
        require((row["confidence"] == "certain" and not row["uncertainty"])
                or (row["confidence"] == "uncertain" and _reason(row["uncertainty"])),
                f"{cid}: invalid confidence or missing uncertainty explanation.")
        _judgment(packet, row)
    return reviews, digest


def _pair(packet, private, lock):
    require(lock["packet_sha256"] == packet.digest, "Wrong evidence packet.")
    before = timestamp(lock["locked_at"])
    a, digest_a = validate_sheet(packet, private / "a.csv", before=before)
    b, digest_b = validate_sheet(packet, private / "b.csv", before=before)
    require((digest_a, digest_b) == (lock["a_sha256"], lock["b_sha256"]),
            "Independent sheet digest mismatch.")
    decisions = {}
    disagreements = uncertain = 0
    for cid in sorted(a):
        left, right = a[cid], b[cid]
        require(left["reviewer_id"] != right["reviewer_id"], "Two distinct reviewers required.")
        different = left["status"] != right["status"]
        flagged = "uncertain" in (left["confidence"], right["confidence"])
        disagreements += different
        uncertain += flagged
        if different or flagged:
            decisions[cid] = {
                "case_id": cid, "reviewer_a": left["reviewer_id"], "status_a": left["status"],
                "reviewer_b": right["reviewer_id"], "status_b": right["status"],
            }
    stats = {
        "cases": len(a), "disagreements": disagreements, "uncertain_cases": uncertain,
        "initial_agreement": ratio(len(a) - disagreements, len(a)), "joint_decisions": len(decisions),
    }
    return {cid: row["status"] for cid, row in a.items()}, decisions, stats


def reconcile(packet, private, digest_a, digest_b):
    """Lock the two originals before revealing disagreements to the reviewers."""
    private = external(private)
    lock = {"packet_sha256": packet.digest, "locked_at": utc(), "a_sha256": digest_a, "b_sha256": digest_b}
    _, decisions, _ = _pair(packet, private, lock)
    require(not (private / "consensus.csv").exists(), "Existing consensus file.")
    digest = write_new(private / "review_lock.json", encoded(lock))
    write_new(private / "consensus.csv", csv_bytes(DECISION_FIELDS, decisions.values()))
    return digest


def _derive_labels(packet, private, lock_sha256, sealed_at):
    lock = read_json(private / "review_lock.json", lock_sha256)
    locked, sealed = timestamp(lock["locked_at"]), timestamp(sealed_at)
    require(locked <= sealed, "Review lock postdates label freeze.")
    labels, required, stats = _pair(packet, private, lock)
    rows, digest = read_csv(private / "consensus.csv", DECISION_FIELDS)
    decisions = _index(rows, required)
    for cid, row in decisions.items():
        require(all(row[k] == v for k, v in required[cid].items()),
                f"{cid}: joint decision does not match independent reviews.")
        require(locked <= timestamp(row["adjudicated_at"]) <= sealed,
                f"{cid}: decision outside reconciliation period.")
        require(row["attestation"] == "joint_human_blind" and (
            row["resolution"] == "consensus"
            or (row["resolution"] == "insufficient_evidence" and row["status"] == "gray")
        ), f"{cid}: unresolved disagreement or missing joint attestation.")
        _judgment(packet, row)
        labels[cid] = row["status"]
    stats["insufficient_evidence"] = sum(r["resolution"] == "insufficient_evidence" for r in rows)
    if packet.manifest["version"] == VERSION:
        complete = {labels[cid] for cid, data in packet.evidence.items() if data["retrieval_status"] == "complete"}
        require(complete == set(PLAN["required_final_classes"]),
                "Class coverage incomplete. Stop; do not relabel or substitute cases.")
    return {
        "version": packet.manifest["version"], "packet_sha256": packet.digest,
        "review_lock_sha256": lock_sha256, "consensus_sha256": digest, "sealed_at": sealed_at,
        "provenance": "two_independent_humans_attested", "annotation": stats, "labels": labels,
    }


def seal(packet, private, lock_sha256, consensus_sha256, confirmed):
    require(confirmed is True, "Human custody verification is required.")
    private = external(private)
    labels = _derive_labels(packet, private, lock_sha256, utc())
    require(labels["consensus_sha256"] == consensus_sha256, "Jointly approved consensus digest mismatch.")
    require(not (private / "commitment.json").exists(), "Existing commitment.")
    digest = write_new(private / "labels.json", encoded(labels))
    commitment = {
        "version": labels["version"], "packet_sha256": packet.digest,
        "labels_sha256": digest, "sealed_at": labels["sealed_at"],
    }
    return write_new(private / "commitment.json", encoded(commitment))


def verified_labels(packet, private, commitment):
    """Revalidate the two originals and each joint decision at unblinding."""
    private = external(private)
    saved = read_json(private / "labels.json", commitment["labels_sha256"])
    derived = _derive_labels(packet, private, saved["review_lock_sha256"], commitment["sealed_at"])
    require(sha(encoded(derived)) == commitment["labels_sha256"], "Label freeze mismatch.")
    return derived
