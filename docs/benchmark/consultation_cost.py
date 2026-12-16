"""Compute consultation cost from deduplicated provider-call usage and versioned rates."""

import argparse
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path

USAGE = ("uncached_input", "cache_read", "cache_write", "output")
BUSINESS = {"agent", "knowledge_answer", "rewrite", "summary", "memory"}


def measure(calls, attempts, rates):
    verified = {}
    for row in calls:
        call_id = row["call_id"]
        if not call_id or row["operation"] not in BUSINESS | {"judge"}:
            raise ValueError("invalid call identity or operation")
        if call_id in verified and row != verified[call_id]:
            raise ValueError("conflicting records for call " + call_id)
        if row["operation"] != "judge" and row["attempt_id"] not in attempts:
            raise ValueError("business call has no attempt in the manifest")
        verified[call_id] = row

    def amount(rows):
        totals = {}
        unresolved = 0
        for row in rows:
            rate = rates.get(row["model"], {}).get(row["price_version"])
            usage = row["usage"]
            if not isinstance(usage, dict) or not rate or any(type(usage.get(field)) is not int or usage[field] < 0
                                                             for field in USAGE):
                unresolved += 1
                continue
            currency = rate.get("currency")
            prices = rate.get("per_million", {})
            try:
                vals = [Decimal(str(prices[field])) for field in USAGE]
            except (KeyError, InvalidOperation, TypeError):
                unresolved += 1
                continue
            if not currency or any(not val.is_finite() or val < 0 for val in vals):
                unresolved += 1
                continue
            cost = sum(usage[field] * charge for field, charge in zip(USAGE, vals, strict=True)) / 1_000_000
            totals[currency] = totals.get(currency, Decimal(0)) + cost
        return totals, unresolved

    business = [row for row in verified.values() if row["operation"] in BUSINESS]
    judge = [row for row in verified.values() if row["operation"] == "judge"]
    totals, unknown = amount(business)
    judge_totals, judge_unknown = amount(judge)
    passed = sum(value == "pass" for value in attempts.values())
    calls_by_attempt = {row["attempt_id"] for row in business}
    missing = [key for key, result in attempts.items()
               if result not in {"not_run", "invalid_input"} and key not in calls_by_attempt]
    fair = next(iter(totals.items())) if len(totals) == 1 and not unknown and not missing and passed else None
    return {
        "unique_business_calls": len(business), "unknown_business_calls": unknown,
        "unique_judge_calls": len(judge), "unknown_judge_calls": judge_unknown,
        "attempts_with_missing_call_records": sorted(missing), "business_passes": passed,
        "accounted_business_cost": {currency: str(cost) for currency, cost in totals.items()},
        "accounted_judge_cost": {currency: str(cost) for currency, cost in judge_totals.items()},
        "cost_per_success": {fair[0]: str(fair[1] / passed)} if fair else None,
    }


def self_check():
    def row(key, attempt, operation, count):
        return {"call_id": key, "attempt_id": attempt, "operation": operation, "model": "mock",
                "price_version": "synthetic", "usage": dict(zip(USAGE, [count, 0, 0, 0], strict=True))}

    rates = {"mock": {"synthetic": {"currency": "CNY", "per_million": dict.fromkeys(USAGE, "10")}}}
    first = row("first", "A", "agent", 1000)
    fixture = [first, dict(first), row("retry", "A", "agent", 1000),
               row("failed", "B", "rewrite", 1000), row("review", "A", "judge", 1000)]
    manifest = {"A": "pass", "B": "fail"}
    calculated = measure(fixture, manifest, rates)
    assert calculated["unique_business_calls"] == 3
    assert Decimal(calculated["cost_per_success"]["CNY"]) == Decimal("0.03")
    assert Decimal(calculated["accounted_judge_cost"]["CNY"]) == Decimal("0.01")
    assert measure(fixture + [row("no_rate", "B", "memory", 1000) | {"price_version": "unknown"}],
                   manifest, rates)["cost_per_success"] is None
    assert measure(fixture, manifest | {"C": "fail"}, rates)["cost_per_success"] is None
    assert measure(fixture, dict.fromkeys(manifest, "fail"), rates)["cost_per_success"] is None
    return {"source": "synthetic_rates_and_token_counts", **calculated}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("calls", "attempts", "rates"):
        parser.add_argument(f"--{key}", type=Path)
    parser.add_argument("--self-check", action="store_true")
    args = parser.parse_args()
    if args.self_check:
        report = self_check()
    else:
        if not all((args.calls, args.attempts, args.rates)):
            parser.error("provide --calls, --attempts and --rates")
        calls = [json.loads(line) for line in args.calls.read_bytes().splitlines() if line.strip()]
        report = measure(calls, json.loads(args.attempts.read_bytes()), json.loads(args.rates.read_bytes()))
    print(json.dumps(report, ensure_ascii=False, indent=2))
