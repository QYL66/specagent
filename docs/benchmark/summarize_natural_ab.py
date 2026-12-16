"""Reconcile the natural SpecAgent A/B pilot from actual application and provider logs."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
import json
from math import ceil
from pathlib import Path

from consultation_cost import USAGE
from run_paid_ab import BEIJING, MODEL, PRICE, time_band


def jsonlines(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def summarize(run, review):
    replies = jsonlines(run / "natural-consultations.jsonl")
    receipts = jsonlines(run / "natural-calls.jsonl")
    state = json.loads((run / "natural-state.json").read_bytes())
    reviewed = json.loads(review.read_bytes())["checks"]
    by_attempt = {reply["attempt"]: reply for reply in replies}
    if len(by_attempt) != len(replies) or set(by_attempt) != set(reviewed):
        raise ValueError("each consultation requires one review")
    if any(result[0] not in {"pass", "fail"} for result in reviewed.values()):
        raise ValueError("unrecognized business review outcome")
    ids = set()
    costs = {}
    evidence_by_attempt = defaultdict(list)
    for receipt in receipts:
        provider_id = receipt["provider_id"]
        usage = receipt.get("usage") or {}
        if (not provider_id or provider_id in ids or receipt["attempt"] not in by_attempt
                or receipt["error"] or not receipt["provider_completed"] or receipt["model"] != MODEL
                or any(type(usage.get(key)) is not int or usage[key] < 0 for key in USAGE)):
            raise ValueError(f"incomplete or duplicate provider receipt at ordinal {receipt['ordinal']}")
        ids.add(provider_id)
        started = datetime.fromisoformat(receipt["started"]).astimezone(BEIJING)
        band = receipt["price_band"]
        if band != time_band(started):
            raise ValueError(f"verify price boundary at ordinal {receipt['ordinal']}")
        amount = sum(Decimal(price) * usage[key] for key, price in zip(USAGE, PRICE[band], strict=True)) / 1_000_000
        if amount != Decimal(receipt["estimated_cny"]):
            raise ValueError(f"cost mismatch at ordinal {receipt['ordinal']}")
        costs[provider_id] = amount
        evidence_by_attempt[receipt["attempt"]].extend(
            {"ordinal": receipt["ordinal"], **observation}
            for observation in receipt.get("observed_quick_repair_evidence", []))
    if {row["attempt"] for row in receipts} != set(by_attempt):
        raise ValueError("consultation missing a provider receipt")
    successful = sum(reply["status"] == "OK" and reply["done_observed"] for reply in replies)
    if successful != state["completed"] or len(receipts) != state["paid_calls"]:
        raise ValueError("record totals differ from run state")
    for reply in replies:
        recorded = reply.get("observed_quick_repair_evidence", [])
        if recorded != evidence_by_attempt[reply["attempt"]]:
            raise ValueError(f"evidence mismatch for {reply['attempt']}")
        if recorded and not any(tool["name"] == "search_knowledge" and tool.get("ok")
                                for tool in reply["tools"]):
            raise ValueError(f"evidence has no successful knowledge tool in {reply['attempt']}")
    case_sets = [{reply["case_id"] for reply in replies if reply["arm"] == arm} for arm in ("A", "B")]
    if not case_sets[0] or case_sets[0] != case_sets[1]:
        raise ValueError("both arms must contain the same paired cases")
    results = {}
    for arm in ("A", "B"):
        group = [reply for reply in replies if reply["arm"] == arm]
        selected = {reply["attempt"] for reply in group}
        if not group or len({reply["case_id"] for reply in group}) != len(group):
            raise ValueError("expected one consultation per case and arm")
        chosen = [row for row in receipts if row["attempt"] in selected]
        total = sum(costs[row["provider_id"]] for row in chosen)
        passed = sum(reviewed[reply["attempt"]][0] == "pass" for reply in group)
        tools = Counter(tool["name"] for reply in group for tool in reply["tools"])
        latencies = {}
        for field in ("sse_first_event_ms", "sse_first_progress_ms", "sse_first_text_ms", "total_ms"):
            values = sorted(reply[field] for reply in group)
            latencies[field] = {f"p{p}": values[ceil(len(values) * p / 100) - 1] for p in (50, 95)}
        results[arm] = {
            "consultations": len(group), "sse_completed": sum(reply["status"] == "OK" for reply in group),
            "business_passed": passed, "paid_calls": len(chosen), "cost_cny": str(total),
            "cost_per_business_pass_cny": str(total / passed) if passed else None, "tools": dict(tools),
            "search_knowledge_consultations": [reply["case_id"] for reply in group
                                               if any(tool["name"] == "search_knowledge" for tool in reply["tools"])],
            "quick_repair_input_evidence": {reply["case_id"]: evidence_by_attempt[reply["attempt"]]
                                             for reply in group if reply.get("observed_quick_repair_evidence")},
            "latency_nearest_rank_ms": latencies,
            "cases": {reply["case_id"]: {"business_review": reviewed[reply["attempt"]][0],
                                        "tool_source_urls": [item["url"] for item in reply["sources"]],
                                        "sse_first_text_ms": reply["sse_first_text_ms"], "total_ms": reply["total_ms"],
                                        "cost_cny": str(sum(costs[row["provider_id"]] for row in chosen
                                                            if row["attempt"] == reply["attempt"]))}
                      for reply in group},
        }
    total = sum(costs.values())
    combined = Decimal(state["combined_accounted_or_reserved_cny"])
    indexed_hits = state.get("natural_stage_hits")
    if indexed_hits is not None:
        expected = {"A": "knowledge_synthesis_input", "B": "agent_tool_evidence"}
        recovered = {arm: any(item["stage"] == stage for item in evidence_by_attempt[f"AS-04-{arm}"])
                     for arm, stage in expected.items()}
        if indexed_hits != recovered:
            raise ValueError("quick-repair stage result differs from provider input evidence")
    summary = {"model": MODEL, "price_bands": sorted({row["price_band"] for row in receipts}),
               "provider_calls": len(ids), "completed_consultations": successful, "cost_cny": str(total),
               "combined_with_prior_runs_cny": str(combined), "natural_stage_hits": indexed_hits, "arms": results}
    if indexed_hits is None:
        summary["combined_with_fixed_replay_cny"] = str(combined)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("review", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = summarize(args.run, args.review)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
