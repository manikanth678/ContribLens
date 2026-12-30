"""Audit metrics. A status match by itself is insufficient when retrieval failed."""

import json
from collections import Counter

from benchmarks.dataset import STATUSES

CLASSES = ("green", "yellow", "red", "gray")


def validate_result(result):
    required = (
        "total", "correct", "accuracy", "support",
        "confusion_matrix", "coverage", "attempted",
        "retrieval_counts", "adjudicated",
        "diagnostics", "splits",
        "false_available_cases",
        "unscored_predictions",
    )

    missing = [key for key in required if key not in result]

    if missing:
        raise ValueError(f"Missing result keys: {missing}")

    matrix = result["confusion_matrix"]

    for row in CLASSES:
        if row not in matrix:
            raise ValueError(f"Missing matrix row: {row}")

        for col in CLASSES:
            value = matrix[row].get(col)

            if type(value) is not int:
                raise ValueError(
                    f"Invalid matrix cell [{row}][{col}]: {value!r}"
                )

    matrix_total = sum(
        matrix[row][col]
        for row in CLASSES
        for col in CLASSES
    )

    if matrix_total != result["total"]:
        raise ValueError(
            f"Matrix total {matrix_total} != {result['total']}"
        )

    if sum(result["support"].values()) != result["total"]:
        raise ValueError("Support total does not match total")

    return True



def ratio(n, d):
    return round(n / d, 4) if d else None


def metrics(rows):
    matrix = {e: dict.fromkeys(STATUSES, 0) for e in STATUSES}
    totals = Counter()
    hits = Counter()
    for row in rows:
        e, p = row["expected"], row["predicted"]
        if e in STATUSES:
            totals[e] += 1
            if p in STATUSES:
                matrix[e][p] += 1
            if row["correct"]:
                hits[e] += 1
    total = len(rows)
    correct = sum(hits.values())
    negatives = sum(totals.values()) - totals["green"]
    greens = sum(m["green"] for m in matrix.values())
    false_available = greens - matrix["green"]["green"]
    return {
        "total": total, "correct": correct, "accuracy": ratio(correct, total),
        "expected_not_green": negatives,
        "false_available_count": false_available,
        "false_available_rate": ratio(false_available, negatives),
        "predicted_green": greens, "green_precision": ratio(hits["green"], greens),
        "per_class_recall": {s: ratio(hits[s], totals[s]) for s in STATUSES},
        "support": {s: totals[s] for s in STATUSES},
        "confusion_matrix": matrix, "unscored_predictions": total - sum(sum(m.values()) for m in matrix.values()),
    }


def summarize(rows):
    complete = [r for r in rows if r["eligible"]]
    adjudicated = [r for r in complete if r["adjudicated"]]
    return {
        **metrics(rows), "complete_retrieval": metrics(complete),
        "adjudicated": metrics(adjudicated), "coverage": ratio(len(complete), len(rows)),
        "attempted": sum(r["diagnostic"] != "not_run" for r in rows),
        "diagnostics": dict(Counter(r["diagnostic"] for r in rows)),
        "retrieval_counts": dict(Counter(r["retrieval_status"] for r in rows)),
        "false_available_cases": [r["case_id"] for r in rows
                                  if r["predicted"] == "green" and r["expected"] in STATUSES[1:]],
        "splits": {s: metrics([r for r in rows if r["split"] == s])
                   for s in ("development", "holdout") if any(r["split"] == s for r in rows)},
    }


def markdown(report):
    lines = [
        "# ClaimTrace evaluation", "",
        f"**Run status** {report['status']}  ",
        f"**UTC** {report['timestamp']}  ",
        f"**HEAD** {report['commit_sha']}  ",
        f"**Python** {report['python_version']}  ",
        f"**Pending merge parents** {', '.join(report['merge_heads']) or 'none'}", "",
        f"**Run configuration** `{json.dumps(report['config'], sort_keys=True)}`", "",
        "End-to-end accuracy uses all scheduled cases. Failed or missing evidence earns no "
        "credit except for explicit controls. Complete accuracy compares usable cases with "
        "frozen labels. Adjudicated accuracy requires prior label verification. "
        "A dash means no denominator. Matrices show observed predictions, even uncredited Gray matches.",
        "", "False-available rate uses all labeled non-Green cases in each cohort. "
        "Green precision uses predicted Green. Recall uses expected class counts.", "",
    ]
    for error in report["errors"]:
        lines.append(f"- {error}")
    for name in ("fixtures", "real"):
        if name not in report:
            continue
        section = report[name]
        m = section["metrics"]
        lines.extend(["", f"## {name.title()}", "", f"Dataset SHA256 `{section['dataset'].get('sha256', '-')}`",
                      "", f"Coverage {m['complete_retrieval']['total']}/{m['total']} eligible. "
                      f"Attempted {m['attempted']}. Missing predictions or invalid labels {m['unscored_predictions']}.",
                      "", f"Retrieval counts `{json.dumps(m['retrieval_counts'], sort_keys=True)}`",
                      "", f"Diagnostics `{json.dumps(m['diagnostics'], sort_keys=True)}`",
                      "", "| Cohort | Correct / total | Accuracy | False available / non-Green | Rate | Green precision |",
                      "|---|---:|---:|---:|---:|---:|"])
        for label, part in [("End-to-end", m), ("Complete", m["complete_retrieval"]),
                            ("Adjudicated", m["adjudicated"]), *m["splits"].items()]:
            lines.append(f"| {label} | {part['correct']}/{part['total']} | {pct(part['accuracy'])} | "
                         f"{part['false_available_count']}/{part['expected_not_green']} | "
                         f"{pct(part['false_available_rate'])} | {pct(part['green_precision'])} |")
        lines.extend(["", "| Expected / predicted | Green | Yellow | Red | Gray | Recall |",
                      "|---|---:|---:|---:|---:|---:|"])
        for label, cells in m["confusion_matrix"].items():
            lines.append(f"| {label} | " + " | ".join(map(str, cells.values())) +
                         f" | {pct(m['per_class_recall'][label])} |")
        lines.extend(["", "**False-available candidates** " + (", ".join(m["false_available_cases"]) or "None observed"),
                      "", "| Case | Expected | Predicted | Retrieval | Diagnostic | Comments / PRs |",
                      "|---|---|---|---|---|---:|"])
        for row in section["rows"]:
            case = row["case_id"]
            if row["url"]:
                case = f"[{case}]({row['url']})"
            lines.append(f"| {case} | {row['expected'] or '-'} | {row['predicted'] or '-'} | "
                         f"{row['retrieval_status']} | {row['diagnostic']} | "
                         f"{row['comment_count']} / {row['pr_count']} |")
        lines.extend(["", "### Case evidence", ""])
        for row in section["rows"]:
            # Quoted JSON keeps comments, labels and URLs from injecting Markdown.
            detail = json.dumps(row, indent=2, ensure_ascii=False).replace("`", "\\u0060")
            lines.extend([f"<details><summary>{row['case_id']} · {row['diagnostic']}</summary>",
                          "", "```json", detail, "```", "", "</details>", ""])
    return "\n".join(lines) + "\n"


def pct(value):
    return "-" if value is None else f"{value:.2%}"
