"""Apply the recorded human review and reprice the paid A/B run from usage receipts."""

import argparse
from collections import Counter
from decimal import Decimal
import json
from math import ceil
from pathlib import Path

from consultation_cost import measure


def jsonlines(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def summarize(path):
    calls = jsonlines(path / "calls.jsonl")
    replies = jsonlines(path / "consultations.jsonl")
    rates = json.loads((path / "rates.json").read_bytes())
    statuses = json.loads((path / "attempts.json").read_bytes())
    review = json.loads((path / "manual-review.json").read_bytes())["checks"]
    if set(review) != {reply["attempt"] for reply in replies}:
        raise ValueError("every complete consultation requires exactly one review")
    if any(fields[0] not in ("pass", "fail") for fields in review.values()):
        raise ValueError("invalid review outcome")
    statuses.update({attempt: fields[0] for attempt, fields in review.items()})
    result = {"overall_cost": measure(calls, statuses, rates), "arms": {}}
    by_case = {reply["case"] for reply in replies}
    for arm in ("A", "B"):
        arm_statuses = {key: value for key, value in statuses.items() if key.endswith("-" + arm)}
        arm_replies = [reply for reply in replies if reply["arm"] == arm]
        arm_calls = [call for call in calls if call["attempt_id"] in arm_statuses]
        usable = {call["call_id"]: call for call in arm_calls if call["usage"]}
        frequencies = Counter(call["operation"] for call in usable.values())
        paired = {case: [arm_statuses[f"{case}-r{repeat}-{arm}"] for repeat in (1, 2, 3)]
                  for case in sorted(by_case)}
        latency = {}
        for field in ("consultation_ms", "first_visible_ms"):
            ordered = sorted(reply[field] for reply in arm_replies)
            latency[field] = {f"p{pct}": ordered[ceil(len(ordered) * pct / 100) - 1] for pct in (50, 95)}
        result["arms"][arm] = {
            "planned": len(arm_statuses), "completed": len(arm_replies), "pass_by_case": paired,
            "at_least_once": sum("pass" in outcomes for outcomes in paired.values()),
            "every_repeat": sum(all(outcome == "pass" for outcome in outcomes) for outcomes in paired.values()),
            "calls_by_operation": dict(frequencies),
            "operations_cost_cny": {operation: str(sum(Decimal(call["estimated_cny"])
                                                       for call in usable.values()
                                                       if call["operation"] == operation))
                                    for operation in frequencies},
            "peak_input_tokens_in_single_call": max(call["receipt"]["prompt_tokens"] for call in usable.values()),
            "peak_input_tokens_per_attempt": max(
                sum(call["receipt"]["prompt_tokens"] for call in usable.values() if call["attempt_id"] == attempt)
                for attempt in arm_statuses),
            "latency_nearest_rank_ms": latency,
            "median_ms": json.loads((path / "run-summary.json").read_bytes())["median_ms_by_arm"][arm],
            "cost": measure(arm_calls, arm_statuses, rates),
        }
    a, b = (result["arms"][arm]["pass_by_case"] for arm in ("A", "B"))
    result["paired_by_case"] = {
        case: {"A": outcomes.count("pass"), "B": b[case].count("pass")} for case, outcomes in a.items()
    }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    result = summarize(args.run)
    (args.run / "reviewed-summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                                                    encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
