"""Audit metrics. A status match by itself is insufficient when retrieval failed."""

import json
from collections import Counter
from math import sqrt

from benchmarks.dataset import STATUSES

CLASSES = STATUSES
EXTENDED_METRICS = ("per_class_precision", "per_class_f1", "macro_f1", "wilson_95")


def _validate_metrics(data, name="metrics", *, extended=True):
    required = (
        "total",
        "correct",
        "accuracy",
        "per_class_errors",
        "per_class_recall",
        "expected_not_green",
        "predicted_green",
        "false_available_count",
        "false_available_rate",
        "green_precision",
        "support",
        "confusion_matrix",
        "unscored_predictions",
    )
    if extended:
        required += EXTENDED_METRICS

    missing = [key for key in required if key not in data]
    if missing:
        raise ValueError(f"{name}: missing keys: {missing}")

    if type(data["total"]) is not int or data["total"] < 0:
        raise ValueError(f"{name}: invalid total")

    if type(data["correct"]) is not int or not 0 <= data["correct"] <= data["total"]:
        raise ValueError(f"{name}: invalid correct count")

    if (
        type(data["unscored_predictions"]) is not int
        or not 0 <= data["unscored_predictions"] <= data["total"]
    ):
        raise ValueError(f"{name}: invalid unscored_predictions")

    matrix = data["confusion_matrix"]

    if not isinstance(matrix, dict):
        raise ValueError(f"{name}: confusion_matrix must be a dictionary")

    if set(matrix) != set(CLASSES):
        raise ValueError(f"{name}: confusion matrix must contain exactly four classes")

    for row in CLASSES:
        if not isinstance(matrix[row], dict):
            raise ValueError(f"{name}: invalid matrix row: {row}")

        if set(matrix[row]) != set(CLASSES):
            raise ValueError(f"{name}: invalid columns in matrix row: {row}")

        for col in CLASSES:
            value = matrix[row][col]
            if type(value) is not int or value < 0:
                raise ValueError(
                    f"{name}: invalid matrix cell [{row}][{col}]: {value!r}"
                )

    matrix_total = sum(
        matrix[row][col]
        for row in CLASSES
        for col in CLASSES
    )

    if matrix_total + data["unscored_predictions"] != data["total"]:
        raise ValueError(f"{name}: matrix and unscored totals do not match")

    support = data["support"]
    for key in ("support", "per_class_errors", "per_class_recall"):
        if not isinstance(data[key], dict) or set(data[key]) != set(CLASSES):
            raise ValueError(f"{name}: invalid {key} classes")

    for label in CLASSES:
        value = support[label]
        if type(value) is not int or value < sum(matrix[label].values()):
            raise ValueError(f"{name}: invalid support for {label}")
        errors = data["per_class_errors"][label]
        if type(errors) is not int or not 0 <= value - errors <= matrix[label][label]:
            raise ValueError(f"{name}: invalid errors for {label}")
        if data["per_class_recall"][label] != ratio(value - errors, value):
            raise ValueError(f"{name}: invalid recall for {label}")

    if sum(support.values()) > data["total"]:
        raise ValueError(f"{name}: support exceeds total")
    if (sum(support.values()) - sum(data["per_class_errors"].values()) != data["correct"]
            or data["accuracy"] != ratio(data["correct"], data["total"])):
        raise ValueError(f"{name}: inconsistent credited matches")
    negatives = sum(support.values()) - support["green"]
    greens = sum(row["green"] for row in matrix.values())
    false_green = greens - matrix["green"]["green"]
    green_hits = support["green"] - data["per_class_errors"]["green"]
    if (any(type(data[key]) is not int for key in ("expected_not_green", "predicted_green", "false_available_count"))
            or data["expected_not_green"] != negatives or data["predicted_green"] != greens
            or data["false_available_count"] != false_green
            or data["false_available_rate"] != ratio(false_green, negatives)
            or data["green_precision"] != ratio(green_hits, greens)):
        raise ValueError(f"{name}: inconsistent Green metrics")
    if extended:
        hits = {s: support[s] - data["per_class_errors"][s] for s in CLASSES}
        for key, value in _class_metrics(matrix, support, hits).items():
            if data[key] != value:
                raise ValueError(f"{name}: inconsistent {key}")
        if data["wilson_95"] != _intervals(data):
            raise ValueError(f"{name}: inconsistent intervals")


def validate_result(result):
    required = (
        "coverage",
        "attempted",
        "diagnostics",
        "retrieval_counts",
        "complete_retrieval",
        "adjudicated",
        "false_available_cases",
        "splits",
    )

    missing = [key for key in required if key not in result]
    if missing:
        raise ValueError(f"Missing result keys: {missing}")

    cohorts = [
        ("end-to-end", result),
        ("complete retrieval", result["complete_retrieval"]),
        ("adjudicated", result["adjudicated"]),
        *result["splits"].items(),
    ]
    # The original v1 reports predate the additions. Require a complete set
    # across all cohorts as soon as any extended field is present.
    extended = "coverage_wilson_95" in result or any(
        key in group for _, group in cohorts for key in EXTENDED_METRICS
    )
    for name, group in cohorts:
        _validate_metrics(group, name, extended=extended)

    complete = result["complete_retrieval"]["total"]
    for key in ("retrieval_counts", "diagnostics"):
        counts = result[key]
        if (not isinstance(counts, dict) or any(type(v) is not int or v < 0 for v in counts.values())
                or sum(counts.values()) != result["total"]):
            raise ValueError(f"Inconsistent {key} counts")
    if (type(result["attempted"]) is not int
            or not 0 <= result["adjudicated"]["total"] <= complete <= result["attempted"] <= result["total"]
            or complete > result["retrieval_counts"].get("complete", 0)
            or result["coverage"] != ratio(complete, result["total"])
            or (extended and ("coverage_wilson_95" not in result
                              or result["coverage_wilson_95"] != wilson(complete, result["total"])))
            or len(result["false_available_cases"]) != result["false_available_count"]):
        raise ValueError("Inconsistent coverage or diagnostic counts")

    return True


def ratio(n, d):
    return round(n / d, 4) if d else None


def wilson(n, d):
    """Descriptive 95% binomial interval; a zero numerator still has uncertainty."""
    if not d:
        return None
    z = 1.959963984540054
    center = n + z**2 / 2
    margin = z * sqrt(n * (1 - n / d) + z**2 / 4)
    return [round(max(0, (center - margin) / (d + z**2)), 4),
            round(min(1, (center + margin) / (d + z**2)), 4)]


def _intervals(data):
    return {
        "accuracy": wilson(data["correct"], data["total"]),
        "false_available_rate": wilson(data["false_available_count"], data["expected_not_green"]),
        "green_precision": wilson(data["support"]["green"] - data["per_class_errors"]["green"],
                                  data["predicted_green"]),
    }


def _class_metrics(matrix, support, hits):
    # A raw diagonal Gray can be an uncredited retrieval failure. Use credited
    # hits throughout, retaining failures in both relevant denominators.
    predicted = {s: sum(row[s] for row in matrix.values()) for s in STATUSES}
    denominators = {s: support[s] + predicted[s] for s in STATUSES}
    macro = None
    if all(support[s] for s in STATUSES):
        macro = round(sum(2 * hits[s] / denominators[s] for s in STATUSES) / len(STATUSES), 4)
    return {
        "per_class_precision": {s: ratio(hits[s], predicted[s]) for s in STATUSES},
        "per_class_f1": {s: ratio(2 * hits[s], denominators[s]) for s in STATUSES},
        "macro_f1": macro,
    }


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

    result = {
        "total": total,
        "correct": correct,
        "accuracy": ratio(correct, total),
        "expected_not_green": negatives,
        "false_available_count": false_available,
        "false_available_rate": ratio(false_available, negatives),
        "predicted_green": greens,
        "green_precision": ratio(hits["green"], greens),
        **_class_metrics(matrix, totals, hits),
        "per_class_recall": {
            s: ratio(hits[s], totals[s]) for s in STATUSES
        },
        "per_class_errors": {s: totals[s] - hits[s] for s in STATUSES},
        "support": {
            s: totals[s] for s in STATUSES
        },
        "confusion_matrix": matrix,
        "unscored_predictions": total - sum(
            sum(m.values()) for m in matrix.values()
        ),
    }
    result["wilson_95"] = _intervals(result)
    return result


def summarize(rows):
    complete = [r for r in rows if r["eligible"]]
    adjudicated = [r for r in complete if r["adjudicated"]]

    return {
        **metrics(rows),
        "complete_retrieval": metrics(complete),
        "adjudicated": metrics(adjudicated),
        "coverage": ratio(len(complete), len(rows)),
        "coverage_wilson_95": wilson(len(complete), len(rows)),
        "attempted": sum(r["attempted"] for r in rows),
        "diagnostics": dict(
            Counter(r["diagnostic"] for r in rows)
        ),
        "retrieval_counts": dict(
            Counter(r["retrieval_status"] for r in rows)
        ),
        "false_available_cases": [
            r["case_id"]
            for r in rows
            if r["predicted"] == "green"
            and r["expected"] in STATUSES[1:]
        ],
        "splits": {
            s: metrics([r for r in rows if r["split"] == s])
            for s in ("development", "holdout")
            if any(r["split"] == s for r in rows)
        },
    }


def markdown(report):
    lines = [
        "# ClaimTrace evaluation",
        "",
        f"**Run status** {report['status']}  ",
        f"**UTC** {report['timestamp']}  ",
        f"**HEAD** {report['commit_sha']}  ",
        f"**Python** {report['python_version']}  ",
        f"**Pending merge parents** {', '.join(report['merge_heads']) or 'none'}",
        "",
        f"**Run configuration** `{json.dumps(report['config'], sort_keys=True)}`",
        "",
        ("Real-world v1 scores measure agreement with frozen candidate labels. End-to-end "
        "agreement uses all scheduled cases. Failed or missing evidence earns no "
        "credit except for explicit controls. Complete agreement uses valid complete inputs. "
        "Adjudicated accuracy requires a documented independent human review. "
        "A dash means unavailable. Matrices show observed predictions, even uncredited Gray matches."),
        "",
        ("False-available rate uses all labeled non-Green cases in each cohort. "
        "Precision uses predictions; recall uses expected class counts. "
        "Macro-F1 requires reference support for all four classes. "
        "JSON Wilson 95% intervals describe case-level uncertainty and ignore repository clustering."),
        "The v1 holdout is exposed. Use a new repository-disjoint blind set for generalization.",
        "",
    ]

    for error in report["errors"]:
        lines.append(f"- {error}")

    for name in ("fixtures", "real"):
        if name not in report:
            continue

        section = report[name]
        m = section["metrics"]

        lines.extend([
            "",
            f"## {name.title()}",
            "",
            (f"Evidence source: {section.get('evidence_source', 'see run configuration')}. "
             f"Label source: {section.get('label_source', 'see row provenance')}."),
            "",
            f"Dataset SHA256 `{section['dataset'].get('sha256', '-')}`",
            "",
            (f"Coverage {m['complete_retrieval']['total']}/{m['total']} eligible. "
             f"Attempted {m['attempted']}. Missing predictions or invalid labels "
             f"{m['unscored_predictions']}."),
            "",
            f"Retrieval counts `{json.dumps(m['retrieval_counts'], sort_keys=True)}`",
            "",
            f"Diagnostics `{json.dumps(m['diagnostics'], sort_keys=True)}`",
            "",
            "| Cohort | Credited / total | Agreement | False available / non-Green | Rate | Green precision | Macro-F1 |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ])

        cohorts = [
            ("End-to-end", m),
            ("Complete", m["complete_retrieval"]),
            *m["splits"].items(),
        ]
        if m["adjudicated"]["total"]:
            cohorts.append(("Legacy independent review (attested)", m["adjudicated"]))

        for label, part in cohorts:
            lines.append(
                f"| {label} | {part['correct']}/{part['total']} | "
                f"{pct(part['accuracy'])} | "
                f"{part['false_available_count']}/{part['expected_not_green']} | "
                f"{pct(part['false_available_rate'])} | "
                f"{pct(part['green_precision'])} | {pct(part.get('macro_f1'))} |"
            )

        if name == "real" and not m["adjudicated"]["total"]:
            lines.extend(["", "Adjudicated accuracy unavailable: no eligible independent human reviews."])

        lines.extend([
            "",
            "| Expected / predicted | Green | Yellow | Red | Gray | Precision | Recall | F1 | Uncredited |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ])

        for label, cells in m["confusion_matrix"].items():
            lines.append(
                f"| {label} | "
                + " | ".join(map(str, cells.values()))
                + f" | {pct(m.get('per_class_precision', {}).get(label))} | {pct(m['per_class_recall'][label])}"
                + f" | {pct(m.get('per_class_f1', {}).get(label))} | {m['per_class_errors'][label]} |"
            )

        lines.extend([
            "",
            "**False-available candidates** "
            + (", ".join(m["false_available_cases"]) or "None observed"),
            "",
            "| Case | Expected | Predicted | Retrieval | Diagnostic | Comments / PRs |",
            "|---|---|---|---|---|---:|",
        ])

        for row in section["rows"]:
            case = row["case_id"]

            if row["url"]:
                case = f"[{case}]({row['url']})"

            lines.append(
                f"| {case} | {row['expected'] or '-'} | "
                f"{row['predicted'] or '-'} | "
                f"{row['retrieval_status']} | {row['diagnostic']} | "
                f"{row['comment_count']} / {row['pr_count']} |"
            )

        lines.extend(["", "### Case evidence", ""])

        for row in section["rows"]:
            # Quoted JSON keeps comments, labels and URLs from injecting Markdown.
            detail = json.dumps(
                row, indent=2, ensure_ascii=False
            ).replace("`", "\\`")

            lines.extend([
                f"<details><summary>{row['case_id']} · {row['diagnostic']}</summary>",
                "",
                "```json",
                detail,
                "```",
                "",
                "</details>",
                "",
            ])

    return "\n".join(lines) + "\n"


def pct(value):
    return "-" if value is None else f"{value:.2%}"
