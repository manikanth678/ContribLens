"""Load frozen benchmark inputs and verify the supplied versioned split."""

import hashlib
import json
from collections import Counter
from pathlib import Path

from backend.inputs import parse_issue

ROOT = Path(__file__).resolve().parent
REAL_DATASET = ROOT / "real_dataset.json"
STATUSES = ("green", "yellow", "red", "gray")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def lf_sha(data: bytes) -> str:
    """Compare tracked inputs across LF/CRLF checkouts; snapshots stay byte-exact."""
    return sha(data.replace(b"\r\n", b"\n"))


def canonical_url(value):
    owner, repo, number = parse_issue(value)
    return f"https://github.com/{owner}/{repo}/issues/{number}"


def load_dataset(path):
    data = path.read_bytes()
    rows = json.loads(data)
    if not isinstance(rows, list) or not rows:
        raise ValueError("Expected a nonempty dataset array")
    info = {"sha256": sha(data), "sha256_lf": lf_sha(data),
            "cases": len(rows), "split_verified": False}
    if path.resolve() not in [ROOT / name for name in (
        "real_dataset.json", "real_dataset_dev.json", "real_dataset_holdout.json"
    )]:
        return rows, info

    files = {}
    info["asset_sha256"] = {}
    info["asset_sha256_lf"] = {}
    for name in ("benchmark_manifest", "label_catalog", "real_dataset",
                 "real_dataset_dev", "real_dataset_holdout"):
        content = (ROOT / f"{name}.json").read_bytes()
        info["asset_sha256"][name] = sha(content)
        info["asset_sha256_lf"][name] = lf_sha(content)
        files[name] = json.loads(content)
    manifest = files["benchmark_manifest"]
    catalog = files["label_catalog"]
    by_url = {row["url"]: row for row in catalog}
    full = files["real_dataset"]
    if (len({row["case_id"] for row in catalog}) != 100 or len(catalog) != 100
            or len(by_url) != 100 or manifest["primary_cases"] != len(full)
            or Counter(r["expected_status"] for r in full) != manifest["counts"]
            or len({canonical_url(r["url"]).lower() for r in full}) != 100):
        raise ValueError("Inconsistent benchmark inventory")
    repos = {}
    for split, name, count in (("development", "real_dataset_dev", 75),
                               ("holdout", "real_dataset_holdout", 25)):
        group = files[name]
        expected = [r for r in full if by_url[r["url"]]["split"] == split]
        if (len(group) != count or sorted(group, key=lambda r: r["url"]) !=
                sorted(expected, key=lambda r: r["url"]) or
                Counter(r["expected_status"] for r in group) != manifest["split_counts"][split]):
            raise ValueError("Inconsistent split")
        repos[split] = {"/".join(parse_issue(r["url"])[:2]).lower() for r in group}
    if (repos["development"] & repos["holdout"]
            or repos["holdout"] != {s.lower() for s in manifest["holdout_repositories"]}
            or len(repos["development"] | repos["holdout"]) != manifest["distinct_repositories"]):
        raise ValueError("Invalid repository split")
    for row in full:
        original = by_url[row["url"]]
        if any(original[k] != v for k, v in row.items()):
            raise ValueError("Labels differ from catalog")
    info.update(split_verified=True, version=manifest["version"],
                repositories=manifest["distinct_repositories"], split_counts=manifest["split_counts"])
    return [by_url[r["url"]] for r in rows], info
