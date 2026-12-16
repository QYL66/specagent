"""Export a human-review sheet from a frozen roster and optional SSE capture."""

import argparse
import csv
import json
from pathlib import Path

from score_e2e import DATA, load_capture


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DATA)
    parser.add_argument("--capture", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    cases = json.loads(args.dataset.read_bytes())
    keys = {(case["case_id"], turn["turn_index"]) for case in cases for turn in case["turns"]}
    observations = load_capture(args.capture, keys)[0] if args.capture else {}
    rows = []
    for case in cases:
        truth = case["answer_ground_truth"]
        for turn in case["turns"]:
            key = (case["case_id"], turn["turn_index"])
            if args.capture and key not in observations:
                continue
            row = observations.get(key, {})
            rows.append({
                "case_id": key[0], "turn": key[1], "question": turn["user_query"],
                "expected_field": turn["expected_clarification_slot"],
                "expected_facts": " | ".join(truth["must_include_facts"]),
                "forbidden_claims": " | ".join(truth["forbidden_claims"]),
                "reference_urls": " | ".join(truth["required_citation_sources"]),
                "observed_urls": " | ".join(source["url"] for source in row.get("sources", []) if "url" in source),
                "received_answer": row.get("answer"),
                "task_id": row.get("task_id"),
                "fact_check": "", "clarification_field_check": "", "power_scope_check": "",
                "ui_clickable_check": "", "source_supports_claim_check": "", "quote_or_location": "",
                "review_status": "待复核",
            })
    if not rows:
        parser.error("no review rows")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
