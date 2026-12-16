"""Verify a repeated frozen application run against explicit per-attempt business review."""

import argparse
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json
from math import ceil
from pathlib import Path

from score_e2e import DATA, score_attempt
from business_score import repetition_summary


def lines(path):
    return [json.loads(line) for line in path.read_bytes().splitlines() if line.strip()]


def metrics(values):
    values = sorted(value for value in values if value is not None)
    return {"samples": len(values), "p50": values[ceil(len(values) * .50) - 1] if values else None,
            "p95": values[ceil(len(values) * .95) - 1] if values else None}


def score(root, review_path, dataset):
    state = json.loads((root / "natural-state.json").read_bytes())
    plan = json.loads((root / "frozen-plan.json").read_bytes())
    if plan["dataset_sha256"] != sha256(dataset.read_bytes()).hexdigest():
        raise ValueError("Frozen dataset mismatch")
    if plan["original_sha256"] != sha256(DATA.read_bytes()).hexdigest():
        raise ValueError("Original reference dataset mismatch")
    cases = {case["case_id"]: case for case in json.loads(dataset.read_bytes())}
    cases.update({case["case_id"]: case for case in json.loads(DATA.read_bytes())
                  if case["case_id"] in plan["included_original_cases"]})
    review = json.loads(review_path.read_bytes())
    if review["capture_sha256"] != sha256((root / "frozen-turns.jsonl").read_bytes()).hexdigest():
        raise ValueError("Manual review does not belong to this capture")
    observations = lines(root / "frozen-turns.jsonl")
    cases_by_repeat = {}
    task_ids = set()
    for row in observations:
        key = (row["case_id"], row["turn"])
        rows = cases_by_repeat.setdefault(row["repeat"], {})
        if key in rows or row["task_id"] in task_ids:
            raise ValueError(f"Duplicate observation {key}")
        rows[key] = row
        if row["task_id"]:
            task_ids.add(row["task_id"])
    receipts = lines(root / "natural-calls.jsonl")
    receipt_ids = {row["provider_id"] for row in receipts}
    all_costs_present = (len(receipts) == state["paid_calls"] == len(receipt_ids) and None not in receipt_ids
                         and all(row["estimated_cny"] is not None and row["provider_completed"] for row in receipts))
    cost = sum((Decimal(row["estimated_cny"]) for row in receipts), Decimal(0)) if all_costs_present else None
    if cost is not None and cost + Decimal(plan["prior_accounted_cny"]) != Decimal(state["combined_accounted_or_reserved_cny"]):
        raise ValueError("Budget ledger does not reconcile")

    totals = {}
    for case_id, case in cases.items():
        repeats = []
        for index in range(1, plan["repetitions"] + 1):
            by_turn = cases_by_repeat.get(index, {})
            program = score_attempt(by_turn, case)
            rows = [by_turn[(case_id, turn["turn_index"])] for turn in case["turns"]
                    if (case_id, turn["turn_index"]) in by_turn]
            review_result = review.get("cases", {}).get(case_id, {}).get(str(index))
            if any(row["status"] != "OK" for row in rows):
                status, reason = "fail", "Application did not complete a turn"
            elif len(rows) != len(case["turns"]):
                status, reason = "missing", "Capture is missing a turn"
            elif len(rows) > 1 and (any(not row["conversation_observed"] for row in rows)
                                    or len({row["conversation_id"] for row in rows}) != 1):
                status, reason = "invalid", "Conversation continuation is not established"
            elif not review_result:
                status, reason = "review", "No business review"
            else:
                status, reason = review_result
                if status not in ("pass", "fail", "review"):
                    raise ValueError(f"Unexpected manual review decision for {case_id} repeat {index}")
            repeats.append({"repeat": index, "business": {"status": status, "reason": reason},
                            "program": program["status"], "automatic_business": program["business"]["status"],
                            "turn_latency_ms": [row["total_ms"] for row in rows]})
        totals[case_id] = repeats
    states = Counter(run["business"]["status"] for attempts in totals.values() for run in attempts)
    def rate_cases(group):
        return repetition_summary({name: attempts for name, attempts in totals.items() if name in group})

    return {"availability": state, "score": rate_cases(cases), "holdout_only": rate_cases(
                set(cases) - set(plan["included_original_cases"])),
            "business_status_counts": {state: states[state] for state in ("pass", "fail", "missing", "invalid", "review")},
            "program_status_counts": dict(Counter(run["program"] for group in totals.values() for run in group)),
            "latency_ms": {field: metrics([row[field] for row in observations]) for field in
                           ("sse_first_event_ms", "sse_first_progress_ms", "sse_first_text_ms", "total_ms")},
            "model_receipts": len(receipts), "models": sorted({row["model"] for row in receipts if row["model"]}),
            "batch_cny": str(cost) if cost is not None else None, "judge_cny": "0",
            "cost_per_pass_cny": str((cost / states["pass"]).quantize(Decimal("0.00000001")))
                                if cost is not None and states["pass"] and states.total() == states["pass"] + states["fail"] else None,
            "cases": totals}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("review", type=Path)
    parser.add_argument("--dataset", type=Path, default=Path(__file__).with_name("holdout_v1.json"))
    parser.add_argument("--out", type=Path, required=True)
    options = parser.parse_args()
    with options.out.open("x", encoding="utf-8") as target:
        json.dump(score(options.input, options.review, options.dataset), target, ensure_ascii=False, indent=2)
