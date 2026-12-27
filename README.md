# ContribLens
Deterministic, dependency-free classifier that turns **mock or real GitHub
evidence** into a 4-state availability verdict:

| Status | Meaning |
|---|---|
| 🟢 `green` | Available |
| 🟡 `yellow` | Caution |
| 🔴 `red` | Taken |
| ⚪ `gray` | Unknown |

## Install

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
