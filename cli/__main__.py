"""Entry point for `python -m cli`."""

from __future__ import annotations

import sys

from .investigate import main


def _run(argv: list[str]) -> int:
    if len(argv) >= 1 and argv[0] == "investigate":
        return main(argv[1:])
    print("usage: python -m cli investigate <github-issue-url>", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(_run(sys.argv[1:]))
