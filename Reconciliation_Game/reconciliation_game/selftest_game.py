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


import reconciliation_game.game as game                # noqa: E402
from pipeline import stitch                            # noqa: E402


# --------------------------------------------------------------------------
# 2. THE PIN.
#
# The game reimplements reconciliation because pipeline.stitch() is reference
# code learners read in Step 1 of the lab, and bolting six knobs onto it would
# destroy the thing that makes it readable. Two implementations of the same
# rules drift. This is what stops them.
#
# The game's "lab" preset must reproduce stitch(..., "reconcile") exactly, on
# every package, for the unified record AND the provenance.
# --------------------------------------------------------------------------
def test_pinned_to_the_lab() -> None:
    policy = game.PRESETS["lab"]()
    for pid in corpus.all_ids():
        pkg = corpus.get(pid)
        res = game.apply_policy(pkg, policy)
        want = stitch(pkg["docs"], "reconcile")

        check(res["unified"] == want["unified"], f"pin unified {pid}",
              f"game {res['unified']} != lab {want['unified']}")

        for f in corpus.FIELDS:
            g = res["provenance"].get(f, {})
            w = want["provenance"].get(f, {})
            check(g.get("source") == w.get("source"),
                  f"pin provenance.source {pid}.{f}",
                  f"game {g.get('source')} != lab {w.get('source')}")
            check(g.get("agreement") == w.get("agreement"),
                  f"pin provenance.agreement {pid}.{f}",
                  f"game {g.get('agreement')} != lab {w.get('agreement')}")


def test_identity_evidence_stays_out_by_default() -> None:
    """The lab's own invariant. It must not weaken because a game wraps it."""
    banned = ("document_number", "expiry_date", "issuing_country")
    for name, make in game.PRESETS.items():
        policy = make()
        if policy.keep_identity_evidence:
            continue
        for pid in corpus.all_ids():
            res = game.apply_policy(corpus.get(pid), policy)
            leaked = [k for k in res["unified"] if k in banned]
            check(not leaked, f"no leak {name}/{pid}", f"leaked {leaked}")


ALL = [test_truth_covers_every_field, test_every_package_has_a_hint,
       test_pinned_to_the_lab, test_identity_evidence_stays_out_by_default]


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
