"""Review explicit clarification requests in captured answers without altering frozen grades."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re

from replay_challenge import cards as load_cards, external, write


VERSION = "clarification-explicit-v2"
IDENTIFIER = re.compile(r"型号|机型|具体(?:商品)?名称|产品(?:名|编号)|型号代码|型号编号|完整叫法")
SLOT = {
    "phone": re.compile(r"手机|机型|折叠机"),
    "accessory": re.compile(r"配件|充电器|充电宝|充电座|充电板|充电套装|无线充|电源"),
}
REQUEST = re.compile(
    r"(?:请|麻烦|能否|是否方便|还需要|需要你|需要您).{0,26}(?:告知|告诉|提供|补充|报出|说一下|确认|看一下|发我)"
    r"|把.{1,90}(?:发给我|发我|告诉我)|(?:告诉|发给)我.{0,30}(?:具体|型号)|(?:型号|机型).{0,6}(?:是|为)哪[款个部]")
DENIAL = re.compile(
    r"(?:无需|不必|不用|不需要|不要求|不要|请勿|请别)(?:再|你|您|重复|专门|把){0,5}"
    r"(?:告知|告诉|提供|补充|报出|说|确认|看|发|公开|提交)")
ITEM = re.compile(r"^\s*(?:[-*•]|[0-9]+[.、)])\s+")
CLAUSE = re.compile(r"[。！？；;]")


def requested_slots(answer):
    found = set()
    listing = False
    for line in answer.splitlines():
        if not line.strip():
            continue
        line_is_item = bool(ITEM.match(line))
        if listing and not line_is_item:
            listing = False
        for sentence in CLAUSE.split(line):
            if DENIAL.search(sentence):
                continue
            request = bool(REQUEST.search(sentence))
            if (request or listing and line_is_item) and IDENTIFIER.search(sentence):
                found.update(slot for slot, pattern in SLOT.items() if pattern.search(sentence))
            if request and sentence.rstrip().endswith(("：", ":")):
                listing = True
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cards", required=True, type=Path)
    parser.add_argument("--capture", required=True, action="append", type=Path)
    parser.add_argument("--arm", default="candidate")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    try:
        document, _, _ = load_cards(args.cards)
        out = external(args.out)
        wanted = {(case["case_id"], turn["turn"]): set(turn["expect"]["ask"]) for case in document["cases"]
                  for turn in case["turns"] if turn["expect"]["outcome"] == "clarify"}
        entries = {}
        for path in args.capture:
            with external(path).open(encoding="utf-8") as stream:
                for line in stream:
                    row = json.loads(line)
                    key = row["case_id"], row["turn"]
                    if row["arm"] != args.arm or key not in wanted or row["status"] != "OK":
                        continue
                    identity = (*key, row["repeat"])
                    if identity in entries:
                        raise ValueError("Duplicate successful capture for one attempt")
                    got = requested_slots(row["answer"])
                    entries[identity] = {"case_id": key[0], "turn": key[1], "repeat": row["repeat"],
                                         "explicit": sorted(got), "uncertain": sorted(wanted[key] - got)}
        write(out, {"version": VERSION,
                    "counts": dict(Counter("manual_review" if row["uncertain"] else "explicitly_requested"
                                           for row in entries.values())),
                    "observed": list(entries.values())})
    except (OSError, KeyError, TypeError, ValueError) as failure:
        parser.exit(1, f"Clarification review stopped ({type(failure).__name__}): {failure}\n")


if __name__ == "__main__":
    main()
