"""Replay SpecAgent SSE captures against the catalogue benchmark's programmatic checks."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re

from business_score import VERSION as BUSINESS_VERSION, repetition_summary, score_business

DATA = Path(__file__).with_name("eval_dataset_50.json")
BUSINESS_RULES_PATH = Path(__file__).with_name("business_rules_v1.json")
BUSINESS_RULES = json.loads(BUSINESS_RULES_PATH.read_bytes())
SCORE_VERSION = "store-program-v2"
URL = re.compile(r"""https?://[^\s<>\[\]()"'`，。；！？、（）【】]+""")


def load_capture(path, known_turns):
    contents = path.read_bytes()
    rows = {}
    task_ids = set()
    for number, line in enumerate(contents.decode("utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            if row["case_id"] == "WARMUP":
                continue
            key = (row["case_id"], row["turn"])
            if key not in known_turns or key in rows:
                raise ValueError(f"unknown or duplicate turn {key}")
            if row["status"] not in {"OK", "FAILED"} or not isinstance(row["answer"], str):
                raise ValueError("invalid status or answer")
            if not isinstance(row["tools"], list) or any(not isinstance(tool, dict) for tool in row["tools"]):
                raise ValueError("invalid tool trace")
            sources = row.get("sources", [])
            if not isinstance(sources, list) or any(not isinstance(source, dict) for source in sources):
                raise ValueError("invalid source trace")
            task_id = row.get("task_id")
            if task_id:
                if task_id in task_ids:
                    raise ValueError(f"duplicate task ID {task_id}")
                task_ids.add(task_id)
            rows[key] = row
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"{path}:{number}: {error}") from error
    if not rows:
        raise ValueError(f"{path}: no benchmark turns")
    return rows, sha256(contents).hexdigest(), task_ids


def score_turn(row, turn, ground_truth):
    if row is None:
        return {"status": "missing"}
    finished = row["status"] == "OK" and bool(row["answer"].strip())
    confirmation = row.get("unexpected_confirmation", False) or (
        row.get("notes") == "Unexpected write confirmation for a read-only case"
    )
    result = {"completed": finished, "no_write_confirmation": not confirmation}
    if finished and not confirmation:
        expected_tools = set(turn["expected_mcp_tools"])
        succeeded = {tool.get("name") for tool in row["tools"] if tool.get("ok") is True}
        if turn["expected_behavior"] == "ask_clarification":
            result["tool_path"] = all(tool.get("name") == "load_skill" for tool in row["tools"])
        else:
            result["tool_path"] = expected_tools <= succeeded
            inline = {url.rstrip(".,;!?") for url in URL.findall(row["answer"])}
            structured = {source["url"] for source in row.get("sources", []) if isinstance(source.get("url"), str)}
            missing_urls = sorted(set(ground_truth["required_citation_sources"]) - (inline | structured))
            result["source_url_coverage"] = not missing_urls
            result["missing_source_urls"] = missing_urls
            result["structured_source_urls"] = sorted(structured)
        result["missing_successful_tools"] = sorted(expected_tools - succeeded)
    passed = all(value for value in result.values() if isinstance(value, bool))
    return {"status": "pass" if passed else "fail", "task_id": row.get("task_id"), **result}


def score_attempt(rows, case):
    turns = {}
    for turn in case["turns"]:
        index = turn["turn_index"]
        row = rows.get((case["case_id"], index))
        turns[index] = score_turn(row, turn, case["answer_ground_truth"])
    states = {turn["status"] for turn in turns.values()}
    status = "fail" if "fail" in states else "incomplete" if "missing" in states else "pass"
    business = score_business(rows, case, turns, BUSINESS_RULES.get(case["case_id"]))
    return {"status": status, "turns": turns, "business": business}


def score_batch(captures, cases, dataset_hash):
    attempts = {}
    for case in cases:
        attempts[case["case_id"]] = [score_attempt(rows, case) for rows, _ in captures]
    counts = Counter(attempt["status"] for results in attempts.values() for attempt in results)
    eligible = [results for results in attempts.values() if all(r["status"] != "incomplete" for r in results)]
    stable = sum(all(r["status"] == "pass" for r in results) for results in eligible)
    return {
        "score_version": SCORE_VERSION,
        "business_score_version": BUSINESS_VERSION,
        "business_rules_sha256": sha256(BUSINESS_RULES_PATH.read_bytes()).hexdigest(),
        "dataset_sha256": dataset_hash,
        "capture_sha256": [digest for _, digest in captures],
        "attempt_counts": dict(counts),
        "pass_k": {"k": len(captures), "passed_cases": stable, "evaluable_cases": len(eligible),
                   "selected_cases": len(cases), "rate": stable / len(eligible) if eligible else None},
        "business_status_counts": dict(Counter(row["business"]["status"]
                                               for results in attempts.values() for row in results)),
        "business_repetition": repetition_summary(attempts),
        "cases": attempts,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("captures", type=Path, nargs="+", metavar="CAPTURE.jsonl",
                        help="One independent capture file per repeat")
    parser.add_argument("--case", action="append", metavar="ID",
                        help="Score selected cases only (repeatable)")
    parser.add_argument("--clarifications", action="store_true", help="Score the two-turn clarification cases")
    parser.add_argument("--dataset", type=Path, default=DATA)
    args = parser.parse_args()
    dataset = args.dataset.read_bytes()
    all_cases = json.loads(dataset)
    known_cases = {case["case_id"] for case in all_cases}
    known_turns = {(case["case_id"], turn["turn_index"])
                   for case in all_cases for turn in case["turns"]}
    if args.case and (unknown := set(args.case) - known_cases):
        parser.error("unknown cases: " + ", ".join(sorted(unknown)))
    cases = [case for case in all_cases if not args.case or case["case_id"] in args.case]
    if args.clarifications:
        cases = [case for case in cases if case["category"] == "multi_turn_clarify"]
    if not cases:
        parser.error("no cases selected")
    captures = []
    observed_digests = set()
    observed_tasks = set()
    try:
        for path in args.captures:
            rows, digest, task_ids = load_capture(path, known_turns)
            if digest in observed_digests or task_ids & observed_tasks:
                raise ValueError(f"{path}: capture or task already supplied")
            captures.append((rows, digest))
            observed_digests.add(digest)
            observed_tasks.update(task_ids)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(score_batch(captures, cases, sha256(dataset).hexdigest()),
                     ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
