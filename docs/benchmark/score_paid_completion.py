"""Summarize the repaired-case comparison and the single-repeat Skill/memory pilot."""

import argparse
from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from score_frozen import lines, metrics


def checked_cost(calls):
    assert len(calls) == len({call["provider_id"] for call in calls if call["provider_id"]})
    assert all(call["provider_completed"] and call["estimated_cny"] is not None for call in calls)
    return sum((Decimal(call["estimated_cny"]) for call in calls), Decimal(0))


def result(root, baseline, prior_summary, review):
    state = json.loads((root / "status.json").read_bytes())
    plan = json.loads((root / "plan.json").read_bytes())
    raw = root / "turns.jsonl"
    assert review["capture_sha256"] == sha256(raw.read_bytes()).hexdigest()
    assert prior_summary["availability"]["combined_accounted_or_reserved_cny"] == plan["prior_accounted_cny"]
    calls = lines(root / "natural-calls.jsonl")
    assert state["paid_calls"] == len(calls)
    new_cost = checked_cost(calls)
    assert Decimal(plan["prior_accounted_cny"]) + new_cost == Decimal(state["combined_accounted_or_reserved_cny"])
    rows = defaultdict(list)
    for turn in lines(raw):
        rows[turn["phase"], turn["case_id"], turn["repeat"]].append(turn)
    batches = {}
    for phase in plan["phases"]:
        phase_id = phase["name"]
        phase_calls = [call for call in calls if call["attempt"].startswith(f"completion-{phase_id}-")]
        specs = [(phase_id, name, rep) for rep in range(1, phase["repeats"] + 1) for name in phase["cases"]]
        phase_result = {}
        for key in specs:
            _, case, repeat = key
            observed = rows[key]
            assert observed and all(answer["status"] == "OK" for answer in observed)
            assert len({answer["conversation_id"] for answer in observed}) == 1 and all(
                answer["conversation_observed"] for answer in observed)
            if phase_id == "postfix":
                first = repeat in review["postfix_pass"][case]
                final = first
            else:
                first = case in review["first_turn_correct"][phase_id]
                final = case in review["second_turn_verified"][phase_id]
                assert len(observed) == 2
            all_tools = [tool for turn in observed for tool in turn["tools"]]
            attempt_prefix = f"completion-{phase_id}-{case}-r{repeat}-"
            attempt_calls = [call for call in phase_calls if call["attempt"].startswith(attempt_prefix)]
            assert attempt_calls
            phase_result[case + f"-r{repeat}"] = {
                "business_pass": first and final, "first_turn_correct": first, "final_turn_verified": final,
                "turns": len(observed), "latency_ms": [row["total_ms"] for row in observed],
                "successful_skill_load": any(tool["name"] == "load_skill" and tool.get("ok") for tool in all_tools),
                "skill_body_seen_by_model": any(c["context_observation"]["loaded_skill_handbook_present"] for c in attempt_calls),
                "seed_memory_seen_by_model": any(c["context_observation"]["seeded_memory_present"] for c in attempt_calls),
                "early_pair_tool_count": sum(tool["name"] == "store_compatibility" for tool in observed[0]["tools"])
                                         if phase_id != "postfix" else None,
            }
        counts = {key: sum(bool(case[key]) for case in phase_result.values()) for key in (
            "business_pass", "first_turn_correct", "final_turn_verified", "successful_skill_load",
            "skill_body_seen_by_model", "seed_memory_seen_by_model")}
        total = checked_cost(phase_calls)
        memory_probe = [call for call in phase_calls if "-memory-probe-" in call["attempt"]]
        batch = {"attempts": len(specs), "business_results": counts, "cases": phase_result,
                 "context_probe_injected": any(call["context_observation"]["seeded_memory_present"] for call in memory_probe)
                                           if memory_probe else None,
                 "receipts_including_probe": len(phase_calls), "cny_including_probe": str(total),
                 "successful_consultation_cny_excluding_probe": str(((total - checked_cost(memory_probe)) /
                          counts["business_pass"]).quantize(Decimal("0.00000001"))) if counts["business_pass"] else None,
                 "complete_latency_ms": metrics([duration for case in phase_result.values() for duration in case["latency_ms"]])}
        batches[phase_id] = batch
    ids = next(phase["cases"] for phase in plan["phases"] if phase["name"] == "postfix")
    former_turns = [row for row in lines(baseline / "frozen-turns.jsonl") if row["case_id"] in ids]
    former_calls = [row for row in lines(baseline / "natural-calls.jsonl")
                    if any(row["attempt"].startswith(f"frozen-{name}-") for name in ids)]
    batches["before_matched"] = {"business_pass": sum(run["business"]["status"] == "pass"
                                                      for name in ids for run in prior_summary["cases"][name]),
                                 "attempts": sum(len(prior_summary["cases"][name]) for name in ids),
                                 "complete_latency_ms": metrics([row["total_ms"] for row in former_turns]),
                                 "receipts": len(former_calls), "cny": str(checked_cost(former_calls))}
    return {"state": state, "new_cost_cny": str(new_cost), "judge_cny": "0", "phases": batches}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("prior_summary", type=Path)
    parser.add_argument("review", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = result(args.root, args.baseline, json.loads(args.prior_summary.read_bytes()), json.loads(args.review.read_bytes()))
    with args.out.open("x", encoding="utf-8") as target:
        json.dump(report, target, ensure_ascii=False, indent=2)
