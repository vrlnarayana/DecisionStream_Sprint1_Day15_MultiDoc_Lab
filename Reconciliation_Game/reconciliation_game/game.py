"""
game.py — The Reconciliation Game.

THE POINT OF THE GAME
---------------------
You are given eight case packages, up to five documents each, as Query Fields
returned them. One job: decide what goes into the unified record, and what
goes to a human.

Day 14 gave you a confidence slider. There is no slider here, because there is
no threshold anywhere in this pipeline — confidence is reported and never
gated on. What you have instead is a RECONCILIATION POLICY:

    TOLERANCE     how close two numbers have to be to count as the same number
    IDENTIFIERS   which fields are compared exactly, ignoring tolerance
    STRATEGY      per field: when four documents disagree, who wins
    CHECKS        cross-document validators that can refuse a value outright

and one more, which looks like diligence and is the most expensive setting on
the board:

    KEEP_IDENTITY_EVIDENCE   attach the licence number and expiry to the
                             record "so a reviewer can re-check it later"

WHAT YOU WILL DISCOVER
----------------------
The knobs have a ceiling and it is well below what the checks are worth. That
is the same finding as Day 14, reached through a different mechanism, and the
leaderboard is what proves it rather than a slide asserting it.

    Tuning moves WHO LOOKS AT a value.
    Validation changes WHETHER THE VALUE IS RIGHT.

And one finding Day 14 could not teach, because it only had one document per
case: at a non-zero failure rate a check can disappear. Not fail — disappear,
because the document it needed never arrived. One value cannot disagree with
anything.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field as dc_field
from datetime import date

import reconciliation_game.corpus as corpus
from reconciliation_game.corpus import FIELDS, PRECEDENCE, INCIDENT_DATE, base_type

import mock_multidoc                                              # noqa: E402
from pipeline import AsyncAnalyzer, verify_identity               # noqa: E402


# ==========================================================================
# SCORING
#
# The asymmetry is the whole design and it is inherited from Day 14. One wrong
# acceptance costs more than seventy flags, because a flag costs a handler
# half a minute and somebody knows it happened, whereas a wrongly accepted
# account number sends the payment to a stranger and nobody finds out until
# they complain.
# ==========================================================================
POINTS = {
    "correct_accept": 10,
    "wrong_accept": -150,
    "flag": -2,
    "missing_unflagged": -20,
    # The value is RIGHT and it is unevidenced. Charging a wrong-accept
    # penalty for a right answer would be dishonest scoring; charging nothing
    # would make `evidence_required` a check nobody rationally switches on.
    "unevidenced_accept": -60,
    # NOT "the verdict was computed wrongly". verify_identity() gets the
    # verdict right on all eight packages with no checks on at all. What the
    # lab does not do is ACT on it, and this is the cost of not acting.
    "verdict_ignored": -200,
    "verdict_impossible_unflagged": -40,
    "evidence_retained": -300,
}

STRATEGIES = ("trust_form", "trust_evidence", "reconcile")

CHECKS = {
    "identity_match":    "The name and date of birth on the identity document "
                         "must match the form",
    "identity_validity": "The identity document must not have expired before "
                         "the incident",
    "cross_doc_name":    "The same person must appear on every document that "
                         "carries a name",
    "evidence_required": "Income and account number may not come from the "
                         "applicant's own form alone",
    "period_coherence":  "Two payslips covering different periods cannot both "
                         "feed one income figure",
    "completeness_gate": "Every expected document must have arrived — a "
                         "missing document is a missing check",
    "tolerance_guard":   "Numeric tolerance must never be applied to an "
                         "identifier",
}

# Fields that are names made of digits rather than quantities. `tolerance_guard`
# forces these into the identifier set; without it a player can slide tolerance
# up and start accepting an account number that is off by one.
IDENTIFIER_SHAPED = {"account_number", "claim_reference"}

IDENTITY_EVIDENCE = ("document_number", "expiry_date", "issuing_country")


@dataclass
class Policy:
    strategy: dict = dc_field(default_factory=lambda: {f: "trust_form" for f in FIELDS})
    tolerance: float = 0.02
    identifiers: set = dc_field(default_factory=lambda: {"account_number"})
    checks: dict = dc_field(default_factory=lambda: {c: False for c in CHECKS})
    keep_identity_evidence: bool = True

    def copy(self) -> "Policy":
        return Policy(strategy=dict(self.strategy), tolerance=self.tolerance,
                      identifiers=set(self.identifiers), checks=dict(self.checks),
                      keep_identity_evidence=self.keep_identity_evidence)

    def to_dict(self) -> dict:
        return {"tolerance": self.tolerance,
                "identifiers": sorted(self.identifiers),
                "strategy": dict(self.strategy),
                "checks": dict(self.checks),
                "keep_identity_evidence": self.keep_identity_evidence}

    @staticmethod
    def from_dict(d: dict) -> "Policy":
        p = Policy()
        p.tolerance = float(d.get("tolerance", p.tolerance))
        p.identifiers = set(d.get("identifiers", p.identifiers))
        p.strategy = {f: d.get("strategy", {}).get(f, "trust_form") for f in FIELDS}
        p.checks = {c: bool(d.get("checks", {}).get(c, False)) for c in CHECKS}
        p.keep_identity_evidence = bool(d.get("keep_identity_evidence", True))
        return p


# Which document supplies which field, under which of its own names. This is
# the lab's FIELD_SOURCES, restated here rather than imported, because the
# game's copy is the one the pin test holds to account.
FIELD_SOURCES = {
    "applicant_name":  {"case_form": "applicant_name", "identity": "holder_name",
                        "bank_statement": "account_holder_name", "payslip": "employee_name"},
    "date_of_birth":   {"case_form": "date_of_birth", "identity": "date_of_birth"},
    "annual_income":   {"case_form": "annual_income", "payslip": "gross_monthly_pay"},
    "employer_name":   {"case_form": "employer_name", "payslip": "employer_name"},
    "account_number":  {"case_form": "account_number", "bank_statement": "account_number"},
    "claim_reference": {"case_form": "claim_reference"},
}


def _num(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _norm_name(s) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def _collect(doc_fields: dict, target: str) -> list:
    """Every (doc_type, value, confidence) this package offers for one field.

    A payslip's monthly figure is multiplied to an annual one HERE rather than
    at comparison time, so that what gets compared is two annual incomes
    rather than an annual and a monthly one.
    """
    found = []
    sources = FIELD_SOURCES[target]
    for dt, flds in doc_fields.items():
        base = base_type(dt)
        key = sources.get(base if base in sources else dt)
        if not key:
            continue
        for f in flds:
            if f["field"] != key:
                continue
            val = f["value"]
            if target == "annual_income" and base == "payslip":
                m = _num(val)
                val = round(m * 12, 2) if m is not None else val
            found.append((dt, val, f["confidence"]))
    return found


def _agree(target: str, found: list, policy: Policy) -> bool:
    """
    Do these documents agree?

    CRITICAL: tolerance applies to QUANTITIES, never to IDENTIFIERS. An
    account number that differs by 5 is not "within 2%" — it is a different
    account, and the payment goes somewhere else. This is the line PKG-005
    walks through when a player slides the tolerance up.
    """
    vals = [v for _, v, _ in found]
    idents = set(policy.identifiers)
    if policy.checks.get("tolerance_guard"):
        idents |= IDENTIFIER_SHAPED
    if target in idents:
        return len({str(v).strip() for v in vals}) == 1
    nums = [_num(v) for v in vals]
    if all(n is not None for n in nums):
        hi, lo = max(nums), min(nums)
        return (hi - lo) <= policy.tolerance * max(1.0, abs(hi))
    return len({_norm_name(v) for v in vals}) == 1


def _resolve(target: str, found: list, policy: Policy) -> tuple:
    """A conflict, and what the policy does about it. Returns (value, source, agreement)."""
    strat = policy.strategy.get(target, "trust_form")
    order = PRECEDENCE.get(target, [])

    if strat == "trust_form":
        pick = next((f for f in found if f[0] == "case_form"), found[0])
        return pick[1], pick[0], "CONFLICT_resolved_to_form"
    if strat == "trust_evidence":
        def rank(item):
            b = base_type(item[0])
            return order.index(b) if b in order else 99
        pick = sorted(found, key=rank)[0]
        return pick[1], pick[0], "CONFLICT_resolved_by_precedence"
    return None, None, "CONFLICT_unresolved"


def apply_policy(pkg: dict, policy: Policy, failure_rate: float = 0.0) -> dict:
    az = AsyncAnalyzer(mock_multidoc, failure_rate=failure_rate)
    jobs = [az.submit(pkg["id"], dt) for dt in pkg["docs"]]
    summary = az.await_all(jobs)

    doc_fields = {j.doc_type: j.result for j in summary["succeeded"]}
    expected = set(corpus.QUERY_FIELDS)
    present = {base_type(d) for d in doc_fields}
    documents_missing = sorted(expected - present)

    # Identity: verify, keep the verdict, discard the evidence.
    verdict = None
    claimed = {f["field"]: f["value"] for f in doc_fields.get("case_form", [])}
    if "identity" in doc_fields:
        verdict = verify_identity(doc_fields["identity"],
                                  claimed.get("applicant_name"),
                                  claimed.get("date_of_birth"),
                                  INCIDENT_DATE)

    unified, provenance, conflicts, sources = {}, {}, [], {}
    for target in FIELDS:
        found = _collect(doc_fields, target)
        if not found:
            continue
        sources[target] = [dt for dt, _, _ in found]
        if _agree(target, found, policy):
            dt, val, conf = max(found, key=lambda x: x[2])
            unified[target] = val
            provenance[target] = {"source": dt, "confidence": conf,
                                  "agreement": "all_agree"}
            continue
        conflicts.append({"field": target,
                          "values": [{"source": dt, "value": v, "confidence": c}
                                     for dt, v, c in found]})
        val, src, agreement = _resolve(target, found, policy)
        unified[target] = val
        provenance[target] = {"source": src,
                              "confidence": next((c for d, v, c in found if d == src), None),
                              "agreement": agreement}

    res = {
        "package_id": pkg["id"],
        "unified": unified,
        "provenance": provenance,
        "conflicts": conflicts,
        "sources": sources,
        "identity_verdict": (dict(verdict.__dict__, passed=verdict.passed)
                             if verdict else None),
        "retained_evidence": {},
        "documents_missing": documents_missing,
        "flags": [],
        "package_flagged": False,
    }

    # The knob that looks like diligence. Note where it happens: AFTER
    # verify_identity has returned and gone out of scope, by deliberately
    # reaching back into the document for data the verdict did not need.
    # That is exactly how this goes wrong in a real codebase.
    if policy.keep_identity_evidence and "identity" in doc_fields:
        raw = {f["field"]: f["value"] for f in doc_fields["identity"]}
        res["retained_evidence"] = {k: raw[k] for k in IDENTITY_EVIDENCE if k in raw}

    run_checks(res, doc_fields, policy)
    return res


def run_checks(res: dict, doc_fields: dict, policy: Policy) -> None:
    """Filled in by Task 3. Every check is a no-op until then."""
    return


def _preset_lab() -> Policy:
    return Policy(strategy={f: "reconcile" for f in FIELDS},
                  tolerance=0.02,
                  identifiers={"account_number", "claim_reference"},
                  checks={c: False for c in CHECKS},
                  keep_identity_evidence=False)


PRESETS = {"lab": _preset_lab}
