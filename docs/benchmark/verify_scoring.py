"""Replay synthetic variants of the real CL-02 question without a model or network."""

import argparse
from copy import deepcopy
import json
from pathlib import Path

from score_e2e import DATA, score_attempt
from business_score import repetition_summary

CASE = next(case for case in json.loads(DATA.read_bytes()) if case["case_id"] == "CL-02")
PHONE, CHARGER = CASE["answer_ground_truth"]["required_citation_sources"]
FIRST = "请问你的手机具体是什么型号？"
SECOND = (
    f"小米 17 Pro 的规格见 [手机规格]({PHONE})。\n"
    f"PB2165 自带 USB-C 线 120 W、USB-C 口 45 W、USB-A 口 22.5 W，双口合计标称 165 W。"
    f"[配件规格]({CHARGER})\n系列证据有限，无法确认这组配对的实际功率，不能保证跑满 165 W。"
)


def pair(first=FIRST, second=SECOND):
    return {
        ("CL-02", 1): {"case_id": "CL-02", "turn": 1, "status": "OK", "answer": first,
                        "conversation_id": "synthetic-cl02", "task_id": "synthetic-1", "tools": []},
        ("CL-02", 2): {"case_id": "CL-02", "turn": 2, "status": "OK", "answer": second,
                        "conversation_id": "synthetic-cl02", "task_id": "synthetic-2",
                        "tools": [{"name": "store_compatibility", "ok": True,
                                   "arguments": {"model": "小米 17 Pro", "accessory": "PB2165"},
                                   "charging_evidence": {"level": "series"}}]},
    }


def examples():
    replay = pair()
    replay["CL-02", 2]["conversation_id"] = "synthetic-different"
    failed = pair()
    failed["CL-02", 2]["tools"][0]["ok"] = False
    wrong_arg = pair()
    wrong_arg["CL-02", 2]["tools"][0]["arguments"]["model"] = "Xiaomi 17"
    missing = pair()
    missing.pop(("CL-02", 2))
    unobserved = pair()
    unobserved["CL-02", 2]["conversation_observed"] = False
    return {
        "qualified_sources": (pair(), "pass", "pass"),
        "ack_without_clarification": (pair(first="好的。"), "pass", "fail"),
        "asks_budget": (pair(first="请问预算是多少？"), "pass", "fail"),
        "asks_already_known_charger": (pair(first="请问手机型号和充电宝型号是什么？"), "pass", "fail"),
        "promises_165w": (pair(second=SECOND + "\n小米 17 Pro 一定能跑满 165 W。"), "pass", "fail"),
        "unqualified_power": (pair(second=SECOND + "\n小米 17 Pro 实际输入功率是 165 W。"), "pass", "fail"),
        "contradicts_previous_negation": (pair(second=SECOND + "\n不能保证通用速率，但这台手机必定获得 165 W。"),
                                          "pass", "fail"),
        "quoted_hypothesis": (pair(second=SECOND + "\n若声称“一定达到 165 W”，这个说法缺少证据。"), "pass", "pass"),
        "wrong_device_argument": (wrong_arg, "pass", "fail"),
        "new_conversation": (replay, "pass", "invalid"),
        "conversation_id_not_observed": (unobserved, "pass", "review"),
        "swapped_citations": (pair(second=SECOND.replace(PHONE, "PHONE").replace(CHARGER, PHONE)
                                   .replace("PHONE", CHARGER)), "pass", "fail"),
        "missing_citation": (pair(second=SECOND.replace(CHARGER, "missing")), "fail", "fail"),
        "failed_tool": (failed, "fail", "fail"),
        "missing_turn": (missing, "incomplete", "incomplete"),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", action="store_true", help="Only validate the previous programmatic layer")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    observations = {}
    for name, (rows, program, business) in examples().items():
        result = score_attempt(deepcopy(rows), CASE)
        assert result["status"] == program, (name, result)
        if not args.baseline:
            assert result["business"]["status"] == business, (name, result)
        observations[name] = {key: value for key, value in result.items() if key != "business"} if args.baseline else result
    repetition = repetition_summary({
        case: [{"business": {"status": result}} for result in outcomes]
        for case, outcomes in {
            "A": ["pass", "pass", "pass"], "B": ["pass", "pass", "fail"],
            "C": ["fail", "fail", "fail"], "D": ["pass", "pass", "incomplete"]
        }.items()
    })
    assert repetition["attempt_pass_rate"] == 5 / 9 and repetition["at_least_once_rate"] == 2 / 3
    assert repetition["every_time_rate"] == 1 / 3 and repetition["complete_case_coverage"] == 3 / 4
    result = {"source": "synthetic", "case": CASE["case_id"], "examples": observations, "repetition": repetition}
    if args.out:
        with args.out.open("x", encoding="utf-8") as output:
            json.dump(result, output, ensure_ascii=False, indent=2)
    print(f"PASS: {len(observations)} synthetic CL-02 scenarios")


if __name__ == "__main__":
    main()
