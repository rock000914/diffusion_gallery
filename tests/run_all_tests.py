"""Regression runner for the whole test suite (FIX_PROMPT_V35 絶対条件2).

Usage (from the repository root):

    python tests/run_all_tests.py

The runner discovers every ``tests/test_*.py`` module in-process and
prints the unittest result plus a one-line ``TOTAL`` summary. It exits
with code 0 only when every test passed (skips are counted and listed
with their reasons by unittest itself).

Why ``os._exit``: on Windows the Qt offscreen platform can crash during
interpreter teardown *after* unittest has already finished and printed
its result (exit status 0xC0000409). That artifact would hide a clean
test result behind a non-zero process status, so the runner flushes its
output and terminates with the unittest status instead. The test result
itself is never masked: a failure makes unittest return non-zero and the
runner exits with that code.
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    sys.path.insert(0, str(ROOT))
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"), pattern="test_*.py")
    runner = unittest.TextTestRunner(verbosity=1)
    result = runner.run(suite)
    print(
        f"TOTAL run={result.testsRun} fail={len(result.failures)} "
        f"err={len(result.errors)} skip={len(result.skipped)} "
        f"expected_fail={len(result.expectedFailures)} "
        f"unexpected_success={len(result.unexpectedSuccesses)}",
        flush=True,
    )
    for test, reason in result.skipped:
        print(f"SKIP {test}: {reason}", flush=True)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    status = main()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(status)
