"""Run `python -m benchmarks.blind --help` for the custodian workflow."""

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

from benchmarks.blind import annotations, evaluation, prepare
from benchmarks.blind.packet import open_packet
from benchmarks.blind.protocol import PLAN, ProtocolError


def parser():
    cli = argparse.ArgumentParser(prog="python -m benchmarks.blind",
                                  description="Blind evaluation. Only capture can contact GitHub.")
    sub = cli.add_subparsers(dest="action", required=True)

    def command(name, description, paths, digests=()):
        cmd = sub.add_parser(name, help=description, description=description, allow_abbrev=False)
        for field in paths.split():
            cmd.add_argument(field, type=Path)
        for key in digests:
            cmd.add_argument(f"--{key}-sha256", required=True, help="Previously recorded trusted digest")
        return cmd

    command("historical", "Prepare the exposed v1 audit from run 52898280849.", "source packet")
    command("register", "Freeze a disjoint sample before collection.", "frame study")
    live = command("capture", "LIVE: one approved read-only batch.", "study", ["roster"])
    live.add_argument("--limit", required=True, type=int, choices=range(1, PLAN["maximum_live_batch"] + 1))
    live.add_argument("--approved-read-only", required=True, action="store_true")
    command("prepare", "Freeze all collected evidence and blank forms.", "study packet", ["roster"])
    command("validate", "Validate a single independent review.", "packet sheet", ["packet"])
    command("reconcile", "Lock both sheets and prepare disputed/uncertain cases.",
            "packet private", ["packet", "a", "b"])
    seal = command("seal", "Verify joint decisions and seal labels.", "packet private",
                   ["packet", "lock", "consensus"])
    seal.add_argument("--human-reviews-confirmed", required=True, action="store_true")
    command("predict", "Generate offline predictions without labels.",
            "packet commitment predictions", ["commitment"])
    command("replay", "Reproduce sealed predictions offline without labels.",
            "packet commitment predictions", ["commitment", "predictions"])
    command("score", "Verify replay and join sealed external labels once.",
            "packet private predictions", ["commitment", "predictions"])
    return cli


def run(args):
    action = args.action
    if action == "register":
        return {"roster_sha256": prepare.register(args.frame, args.study)}, False
    if action == "capture":
        receipts = prepare.capture(args.study, args.roster_sha256, args.limit, args.approved_read_only)
        return {"receipts": receipts}, any(r["status"] != "complete" for r in receipts)
    if action in ("prepare", "historical"):
        packet = (prepare.historical(args.source, args.packet) if action == "historical"
                  else prepare.prepare(args.study, args.roster_sha256, args.packet))
        return {
            "packet_sha256": packet.digest, "version": packet.manifest["version"],
            "retrieval": Counter(r["retrieval_status"] for r in packet.cases.values()),
        }, False
    if action in ("validate", "reconcile", "seal"):
        packet = open_packet(args.packet, args.packet_sha256)
        if action == "validate":
            _, digest = annotations.validate_sheet(packet, args.sheet)
            return {"sheet_sha256": digest}, False
        if action == "reconcile":
            digest = annotations.reconcile(packet, args.private, args.a_sha256, args.b_sha256)
            return {"lock_sha256": digest}, False
        digest = annotations.seal(packet, args.private, args.lock_sha256, args.consensus_sha256,
                                  args.human_reviews_confirmed)
        return {"commitment_sha256": digest}, False
    if action == "predict":
        digest, failed = evaluation.predict(args.packet, args.commitment, args.commitment_sha256,
                                            args.predictions)
        return {"predictions_sha256": digest, "missing_predictions": failed}, failed
    if action == "replay":
        evaluation.replay(args.packet, args.commitment, args.commitment_sha256, args.predictions,
                          args.predictions_sha256)
        return {"reproduced": True}, False
    digest, failed = evaluation.score(args.packet, args.private, args.commitment_sha256,
                                      args.predictions, args.predictions_sha256)
    return {"result_sha256": digest, "incomplete_or_safety_review_required": failed}, failed


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        result, failed = run(args)
    except ProtocolError as error:
        print(f"Rejected: {error}", file=sys.stderr)
        return 2
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError, csv.Error):
        # Raw validation messages can contain paths, evidence, private annotations or tokens.
        print("Rejected: check inputs, timestamps, permissions and unused destinations.", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    print(json.dumps(result, sort_keys=True))
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
