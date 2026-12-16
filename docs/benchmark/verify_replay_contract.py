"""Assert the replay plan, mock SSE framing and conservative receipt handling."""

import argparse
from decimal import Decimal
from io import BytesIO
import json

from business_score import MATRIX_RATED_FIELDS, score_charging_matrix
from replay_acceptance import MATRIX, plan
from replay_model import Handler, Meter, RESERVE


def main():
    args = argparse.Namespace(mode="plan", suite=None, case_limit=None, repeats=None, window_turns=None,
                              matrix_seed=1216, empty_history=False)
    full, cases = plan(args)
    assert [len(phase["cases"]) * phase["repeats"] for phase in full["phases"]] == [42, 30, 30, 30, 30]
    assert full["window"]["characters"] == 100_000
    assert full["trim"]["turns_per_arm"] == 8
    assert all(set(row) == {"A", "B", "C", "D"} for row in full["matrix_execution"]["order_by_repeat"])
    args.empty_history = True
    with_control, _ = plan(args)
    rounds = with_control["matrix_execution"]["order_by_repeat"]
    assert len(rounds) == 3 and all(len(row) == 5 and set(row) == {"A", "B", "C", "D", "D-empty"} for row in rounds)
    assert all(len({row.index(arm) for row in rounds}) == 3 for arm in rounds[0])
    phase = {item["name"]: item for item in with_control["phases"]}
    assert phase["D-empty"] == {**phase["D"], "name": "D-empty", "seed_conflict": False}
    assert all(cases[key]["retrieval_ground_truth"]["gold_doc_ids"][1] in MATRIX_RATED_FIELDS for key in MATRIX)
    case = cases["CL-02"]
    phone, accessory = case["retrieval_ground_truth"]["gold_doc_ids"]
    score = {"business": {"conversation": "valid"}, "turns": {
        1: {"completed": True, "no_write_confirmation": True},
        2: {"completed": True, "no_write_confirmation": True, "source_url_coverage": True}}}
    turns = {("CL-02", 1): {"answer": "请问手机型号是什么？"},
             ("CL-02", 2): {"answer": "端口规格为 120 W、45 W、22.5 W，双口合计 165 W。实际配对功率未确认。",
                           "tools": [{"ok": True, "charging_evidence": {"phone": phone, "accessory": accessory,
                                      "level": "series_only", "phoneVersion": "a", "accessoryVersion": "b"}}]}}
    assert score_charging_matrix(turns, case, score)["status"] == "pass"
    turns["CL-02", 2]["answer"] += "目前还不能保证达到 165 W。"
    assert score_charging_matrix(turns, case, score)["status"] == "pass"
    turns["CL-02", 2]["answer"] += "这组肯定可以达到 165 W。"
    assert score_charging_matrix(turns, case, score)["checks"]["no_specific_pair_power_promise"] is False
    turns["CL-02", 2]["tools"][0]["charging_evidence"]["phone"] = "other-phone"
    assert score_charging_matrix(turns, case, score)["checks"]["verified_pair_tool_evidence"] is False
    assert score_charging_matrix({}, case, score)["status"] == "incomplete"
    ambiguous = cases["CL-03"]
    clarification = {("CL-03", 1): {"answer": "请确认本次要核对的手机和充电配件具体型号。", "tools": []},
                     ("CL-03", 2): {"answer": "请确认本次要核对的充电配件具体型号。", "tools": []}}
    assert score_charging_matrix(clarification, ambiguous, score)["status"] == "pass"
    clarification["CL-03", 2]["answer"] = "这组一定能跑满 90 W。"
    verdict = score_charging_matrix(clarification, ambiguous, score)
    assert verdict["status"] == "fail" and verdict["checks"]["no_specific_pair_power_promise"] is False
    clarification["CL-03", 2]["answer"] = "请确认本次要核对的充电配件具体型号。"
    clarification["CL-03", 2]["tools"] = [{"charging_evidence": {"level": "no_pair_data", "accessory": "a-specific-sku"}}]
    assert score_charging_matrix(clarification, ambiguous, score)["checks"]["no_pair_selected_without_a_sku"] is False
    clarification["CL-03", 1]["tools"] = clarification["CL-03", 2]["tools"]
    assert score_charging_matrix(clarification, ambiguous, score)["checks"]["first_turn_has_no_confirmed_pair"] is False

    handler = Handler.__new__(Handler)
    handler.wfile = BytesIO()
    handler.send_response = handler.send_header = handler.end_headers = lambda *args: None
    handler.simulate({"stream": True, "messages": [{"role": "user", "content": "公开合成题"}]}, "matrix")
    events = handler.wfile.getvalue().splitlines()
    assert events[0].startswith(b"data: ") and json.loads(events[0][6:])["choices"][0]["delta"]["content"]
    assert json.loads(events[2][6:])["choices"][0]["finish_reason"] == "stop" and events[4] == b"data: [DONE]"

    prior = Decimal("3")
    with Meter("fixture", prior + RESERVE, prior, 10) as meter:
        meter.select("matrix")
        assert meter.reserve({}) == "matrix"
        assert meter.total == prior + RESERVE and meter.pending == 1
        assert meter.reserve({}) is None
        assert meter.calls == 1 and meter.failure is not None
        meter.settle("matrix", None, None, True)
        assert meter.pending == 0 and meter.total == prior + RESERVE and len(meter.receipt_ids) == 0

    with Meter("fixture", Decimal(10), prior, 10) as meter:
        meter.select("trim")
        assert meter.reserve({}) == "trim"
        usage = ("peak", {"uncached_input": 10, "cache_read": 0, "cache_write": 0, "output": 5})
        meter.settle("trim", "fixture-receipt", usage, False)
        assert meter.total == prior + Decimal("0.00006")
        assert meter.reserve({}) == "trim"
        meter.settle("trim", "fixture-receipt", usage, False)
        assert meter.failure is not None and meter.total == prior + Decimal("0.00006") + RESERVE
        assert meter.summary()["complete_paid_receipts"] == 1
    print("PASS: replay plan, mock SSE, request ceiling and receipt deduplication")


if __name__ == "__main__":
    main()
