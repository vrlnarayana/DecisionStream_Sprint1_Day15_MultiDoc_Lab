"""
selftest_game.py — every test for The Reconciliation Game.

Standard library only, no network, no cost. Mirrors the harness in
multidoc_lab/selftest.py so that a learner who has read one can read the other.

    python3 reconciliation_game/selftest_game.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import reconciliation_game.corpus as corpus            # noqa: E402

PASS = FAIL = 0


def check(cond: bool, name: str, detail: str = "") -> bool:
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print(f"  FAIL  {name}" + (f"  — {detail}" if detail else ""))
    return bool(cond)


# --------------------------------------------------------------------------
# 1. The corpus is complete.
#
# The lab scored two fields per package. The game scores six, so every package
# needs a truth value for every field. A missing key here is not a crash later
# — it is a field silently dropped from scoring, which is worse.
# --------------------------------------------------------------------------
def test_truth_covers_every_field() -> None:
    for pid in corpus.all_ids():
        t = corpus.truth(pid)
        for f in corpus.FIELDS:
            check(f in t, f"truth {pid}.{f}", "no truth value for this field")


def test_every_package_has_a_hint() -> None:
    for pid in corpus.all_ids():
        check(pid in corpus.HINTS and bool(corpus.HINTS[pid]),
              f"hint {pid}", "no hint text")


ALL = [test_truth_covers_every_field, test_every_package_has_a_hint]


def main() -> int:
    print("\nThe Reconciliation Game — self-test")
    print("=" * 74 + "\n")
    for t in ALL:
        t()
    print(f"\n  {PASS}/{PASS + FAIL} checks passed.")
    if FAIL:
        print(f"  {FAIL} FAILED.\n")
        return 1
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
