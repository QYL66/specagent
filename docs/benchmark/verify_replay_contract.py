"""Assert the replay plan, mock SSE framing and conservative receipt handling."""

import argparse
from decimal import Decimal
from io import BytesIO
import json

from replay_acceptance import plan
from replay_model import Handler, Meter, RESERVE


def main():
    full, _ = plan(argparse.Namespace(mode="plan", suite=None, case_limit=None, repeats=None, window_turns=None))
    assert [len(phase["cases"]) * phase["repeats"] for phase in full["phases"]] == [42, 30, 30, 30, 30]
    assert full["window"]["characters"] == 100_000
    assert full["trim"]["turns_per_arm"] == 8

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
