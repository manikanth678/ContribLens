"""Regenerate the checked-in API contract offline: python -m scripts.export_openapi."""

import json
from pathlib import Path

from api.app import app

if __name__ == "__main__":
    target = Path(__file__).resolve().parents[1] / "docs" / "openapi.json"
    target.write_text(json.dumps(app.openapi(), ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8", newline="\n")
