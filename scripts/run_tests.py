"""Run the test suite and keep the raw output under docs/checks/pytest.log.

    python scripts/run_tests.py

The exit code is pytest's own, so this doubles as a CI gate.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "docs" / "checks" / "pytest.log"


def main() -> int:
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-v", "--tb=short"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    body = result.stdout + result.stderr
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text(body, encoding="utf-8")
    tail = [line for line in body.splitlines() if line.strip()][-3:]
    print("\n".join(tail))
    print(f"full output: docs/checks/pytest.log ({len(body.splitlines())} lines)")
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
