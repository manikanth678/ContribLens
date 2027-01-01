"""Shared integrity checks. All study material lives outside source control."""

import csv
import io
import json
import re
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from backend.inputs import parse_issue
from benchmarks.dataset import (
    REAL_DATASET,
    ROOT,
    canonical_url,
    lf_sha,
    load_dataset,
    sha,
)
from benchmarks.snapshots import redact

HERE = Path(__file__).resolve().parent
PLAN = json.loads((HERE / "plan.json").read_bytes())
VERSION = PLAN["version"]
HISTORY = "v1-historical-audit-52898280849"
HISTORY_SHA = "5d6eb5af88a244c027f52691eaab5ae89c52bbf2d1de97816ca74b80b0455ecf"


class ProtocolError(ValueError):
    """Only fixed diagnostics and validated opaque case IDs may reach the CLI."""


def require(condition, message):
    if not condition:
        raise ProtocolError(message)


def external(path):
    path = Path(path).resolve()
    require(not path.is_relative_to(ROOT.parent)
            and not any((p / ".git").exists() for p in (path, *path.parents)),
            "Keep study files outside all Git worktrees.")
    return path


def timestamp(value):
    require(isinstance(value, str) and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z", value
    ), "Expected a UTC timestamp ending in Z.")
    try:
        instant = datetime.fromisoformat(value)
    except ValueError:
        raise ProtocolError("Invalid UTC timestamp.") from None
    require(instant <= datetime.now(UTC), "Future timestamp.")
    return instant


def encoded(data):
    return (json.dumps(data, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def write_new(path, content):
    path = external(path)
    with path.open("xb") as stream:
        stream.write(content)
    return sha(content)


def read_json(path, digest):
    data = external(path).read_bytes()
    require(sha(data) == digest, "File digest mismatch.")
    return decode(data)


def decode(data):
    value = json.loads(data)
    # Generated JSON has one canonical encoding, including unique object keys.
    require(data == encoded(value), "Expected an unchanged study artifact.")
    return value


def csv_bytes(fields, rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode()


def read_csv(path, fields):
    data = external(path).read_bytes()
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
    require(reader.fieldnames == fields, "Unexpected CSV columns or column order.")
    rows = list(reader)
    require(all(None not in row and None not in row.values() for row in rows),
            "Missing or extra CSV cells.")
    return rows, sha(data)


def _inventory(files):
    return sha(json.dumps(files, sort_keys=True).encode())


def protocol_hash():
    """Pin the engine, collector, evaluation code, requirements, design and rubric."""
    project = ROOT.parent
    files = [project / "requirements.txt", HERE / "plan.json", HERE / "RUBRIC.md",
             HERE / "frame.csv", HERE / "review_template.csv"]
    for folder in ("engine", "backend", "benchmarks"):
        files.extend((project / folder).rglob("*.py"))
    hashes = {p.relative_to(project).as_posix(): lf_sha(p.read_bytes()) for p in files}
    engine = {k: v for k, v in hashes.items() if k.startswith("engine/")}
    require(_inventory(engine) == PLAN["engine_sha256_lf"], "Frozen engine mismatch.")
    return _inventory(hashes)


def catalog():
    rows, info = load_dataset(REAL_DATASET)
    require(info["version"] == PLAN["excluded_version"]
            and info["repositories"] == PLAN["excluded_repositories"]
            and _inventory(info["asset_sha256_lf"]) == PLAN["excluded_assets_sha256_lf"],
            "Frozen exclusion catalog mismatch.")
    return rows


def repository(url):
    require(canonical_url(url) == url and redact(url) == url, "Expected a canonical public issue URL.")
    name = "/".join(parse_issue(url)[:2]).lower()
    require(not name.endswith(".git") and name not in PLAN["excluded_fixture_repositories"],
            "Clone aliases and synthetic fixture repositories are excluded.")
    return name


def case_id(url):
    # Neither input order, class, repository name nor sampling stratum is encoded.
    return "c_" + sha(url.lower().encode())[:16]


def check_urls(urls, version):
    old = catalog()
    require(len({case_id(url) for url in urls}) == len(urls), "Duplicate case.")
    counts = Counter(repository(url) for url in urls)
    if version == HISTORY:
        expected = {r["url"] for r in old if r["mode"] == "live"}
        require(set(urls) == expected, "Historical issue inventory mismatch.")
        return
    require(version == VERSION and len(urls) == PLAN["primary_cases"], "Wrong version or case count.")
    require(not counts.keys() & {repository(row["url"]) for row in old},
            "A repository overlaps the v1 catalog.")
    require(len(counts) >= PLAN["minimum_repositories"]
            and max(counts.values()) <= PLAN["maximum_per_repository"], "Repository quotas violated.")
