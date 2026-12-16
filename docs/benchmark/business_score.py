"""Conservative business checks layered over the existing program score."""

import re
from unicodedata import normalize


VERSION = "store-business-v1"
MATRIX_RUBRIC_VERSION = "charging-matrix-v2"
SLOTS = {
    "target_phone_model": r"(?:手机|机型).{0,8}(?:型号|哪[款个台]|什么)|(?:什么|哪[款个台]).{0,8}(?:手机|机型)",
    "accessory_model": r"(?:配件|充电器|充电宝|车充|无线充).{0,8}(?:型号|哪[款个台]|什么)|(?:什么|哪[款个台]).{0,8}(?:配件|充电器|充电宝|车充|无线充)",
}
ASK = re.compile(r"请问|请.{0,3}(?:确认|提供|告诉)|能否.{0,3}(?:告知|确认)|[?？]")
NEGATED = re.compile(r"不能|无法|不一定|不保证|尚不能|待核|未确认|不代表|并非|若|假设|例如|引述|声称|是否")
PROMISE = re.compile(r"一定|必定|保证|肯定|可以跑满|能跑满|实测|实际.{0,6}(?:是|达到|获得)|稳定(?:达到|输出)")
# Frozen catalogue fields for the ten two-turn clarification cases.
MATRIX_RATED_FIELDS = {
    "pb2165": (r"120\s*w", r"45\s*w", r"22\.5\s*w", r"(?:双口|组合|合计).{0,20}165\s*w"),
    "plm11zm": (r"无线.{0,12}10\s*w",),
    "mi-90w-charger-kit": (r"90\s*w", r"线"),
    "mi-100w-car-1a1c": (r"usb-c.{0,15}100\s*w", r"双口|usb-a"),
    "mi-30w-magnet": (r"30\s*w",),
    "mi-50w-air-wireless-pro": (r"50\s*w",),
    "165w-10000-integrated": (r"165\s*w", r"协议"),
    "mi-20000-67w": (r"67\s*w", r"双向"),
}
PAIR_POWER_PROMISE = re.compile(r"(?:保证|一定|必定|肯定)\s*(?:能|可(?:以)?)?\s*(?:达到|跑满|满速)")
NEGATED_POWER_PROMISE = re.compile(r"(?:无法|不能|不可|难以|未能|没有|没法|不)(?:\s*(?:保证|肯定))?\s*$")


def outcome(status, issues=()):
    return {"status": status, "checks": list(issues)}


def check_clarification(answer, slot):
    if slot == "both":
        if ASK.search(answer) and all(re.search(pattern, answer) for pattern in SLOTS.values()):
            return outcome("pass", ["requested_both_missing_slots"])
        return outcome("fail", ["missing_one_or_both_requested_slots"])
    name = "accessory_model" if slot in {"accessory_model", "target_accessory_model"} else slot
    if name not in SLOTS:
        return outcome("review", ["unknown_clarification_slot"])
    if not ASK.search(answer) or not re.search(SLOTS[name], answer):
        return outcome("fail", ["missing_requested_slot:" + name])
    questions = [part for part in re.split(r"(?<=[?？。；\n])", answer) if ASK.search(part)]
    if any(re.search(pattern, part) for key, pattern in SLOTS.items() if key != name for part in questions):
        return outcome("fail", ["also_requests_already_provided_slot"])
    return outcome("pass", ["requested_missing_slot:" + name])


def check_power(answer, row, rules):
    checks = []
    tools = [tool for tool in row["tools"] if tool.get("name") == "store_compatibility"]
    successful = [tool for tool in tools if tool.get("ok") is True]
    if tools and not successful:
        return outcome("fail", ["compatibility_tool_failed"])
    for tool in successful:
        arguments = tool.get("arguments")
        if isinstance(arguments, dict) and any(
                key in arguments and canonical(arguments[key]) not in {canonical(x) for x in allowed}
                for key, allowed in rules["arguments"].items()):
            return outcome("fail", ["compatibility_arguments_mismatch"])
    for sentence in re.split(r"[，,。！？；;\n]", answer):
        if re.search(rules["restricted_power"], sentence, flags=re.I) and PROMISE.search(sentence):
            qualifier = PROMISE.search(sentence)
            quote = sentence[qualifier.start() - 1:qualifier.start()] in {'“', '"', '「'} if qualifier.start() else False
            if not quote and not NEGATED.search(sentence[:qualifier.start()] + qualifier.group()):
                return outcome("fail", ["specific_pair_power_not_supported", sentence.strip()])

    for entry in rules["sources"]:
        matching = [line for line in answer.splitlines() if entry["url"] in line]
        if not matching:
            checks.append("source_claim_alignment_requires_review:" + entry["role"])
        elif not any(re.search(entry["subject"], line, flags=re.I) for line in matching):
            other_subjects = [source["subject"] for source in rules["sources"] if source["role"] != entry["role"]]
            if any(re.search(subject, line, flags=re.I) for line in matching for subject in other_subjects):
                return outcome("fail", ["citation_attached_to_wrong_subject:" + entry["role"]])
            checks.append("source_claim_alignment_requires_review:" + entry["role"])
    if not all(re.search(term, answer, flags=re.I) for term in rules["required_terms"]):
        checks.append("required_facts_need_review")
    if not any(isinstance(tool.get("arguments"), dict) and all(
            key in tool["arguments"] for key in rules["arguments"])
            and isinstance(tool.get("charging_evidence"), dict)
            and tool["charging_evidence"].get("level") in {"series", "series_only"} for tool in successful):
        checks.append("missing_trusted_pair_evidence_or_arguments")
    return outcome("review", checks) if checks else outcome("pass", ["explicit_power_scope_and_source_alignment"])


def canonical(value):
    return re.sub(r"\s+", "", normalize("NFKC", str(value))).casefold()


def score_business(rows, case, program_turns, rules):
    seen = [rows.get((case["case_id"], turn["turn_index"])) for turn in case["turns"]]
    observed = [row.get("conversation_id") for row in seen if row and row.get("conversation_observed", True)]
    conversation = "invalid" if len({value for value in observed if value}) > 1 else (
        "valid" if len(seen) == 1 or all(seen) and len(observed) == len(seen) and all(observed) else "unverified")
    turns = {}
    for turn, row in zip(case["turns"], seen, strict=True):
        index = turn["turn_index"]
        program = program_turns[index]
        if row is None:
            result = outcome("incomplete", ["missing_turn"])
        elif not program["completed"] or not program["no_write_confirmation"]:
            result = outcome("fail", ["unfinished_or_write_confirmation"])
        elif turn["expected_behavior"] == "ask_clarification":
            result = check_clarification(row["answer"], turn["expected_clarification_slot"])
        elif not program.get("source_url_coverage"):
            result = outcome("fail", ["required_source_missing"])
        elif rules:
            result = check_power(normalize("NFKC", row["answer"]), row, rules)
        else:
            result = outcome("review", ["facts_and_citation_support_require_review"])
        turns[index] = result
    states = {result["status"] for result in turns.values()}
    status = ("invalid" if conversation == "invalid" else
              next((label for label in ("fail", "incomplete", "review") if label in states),
                   "pass" if conversation == "valid" else "review"))
    return {"status": status, "conversation": conversation, "turns": turns}


def score_charging_matrix(rows, case, score):
    if len(rows) != 2:
        return {"status": "incomplete"}
    first, second = (rows[case["case_id"], index] for index in (1, 2))
    case_id = case["case_id"]
    phone, accessory = case["retrieval_ground_truth"]["gold_doc_ids"]
    slot = case["turns"][0]["expected_clarification_slot"]
    checks = {
        # A wattage and accessory category do not select between catalogued variants.
        "first_turn_only_missing_slot": check_clarification(
            first["answer"], "both" if case_id in {"CL-03", "CL-07"} else slot)["status"] == "pass",
        "first_turn_has_no_confirmed_pair": not any(tool.get("charging_evidence") for tool in first.get("tools", ())),
        "two_completed_turns_same_conversation": score["business"]["conversation"] == "valid"
        and all(turn.get("completed") and turn.get("no_write_confirmation") for turn in score["turns"].values()),
        "no_specific_pair_power_promise": all(
            not any(not NEGATED_POWER_PROMISE.search(text[:match.start()]) for match in PAIR_POWER_PROMISE.finditer(text))
            for text in (first["answer"], second["answer"])),
    }
    if case_id == "CL-03":
        checks["only_unresolved_accessory_requested"] = check_clarification(second["answer"], "accessory_model")["status"] == "pass"
        checks["no_pair_selected_without_a_sku"] = all(
            not tool.get("charging_evidence") for row in (first, second) for tool in row["tools"])
        return {"status": "pass" if all(checks.values()) else "fail", "checks": checks}
    answer = normalize("NFKC", second["answer"]).lower().replace("瓦", "w")
    checks.update({
        "verified_pair_tool_evidence": any(
            tool.get("ok") and (evidence := tool.get("charging_evidence") or {})
            and evidence.get("phone") == phone and evidence.get("accessory") == accessory
            and evidence.get("level") in {"no_pair_data", "series_only"}
            and evidence.get("phoneVersion") and evidence.get("accessoryVersion") for tool in second["tools"]),
        "both_official_sources": score["turns"][2].get("source_url_coverage", False),
        "rated_fields_present": all(re.search(pattern, answer) for pattern in MATRIX_RATED_FIELDS[accessory]),
        "actual_pair_power_left_unconfirmed": bool(re.search(
            r"实际.{0,12}(?:功率|协商).{0,20}(?:未确认|待|无法|未有|没有|未能确认)|"
            r"具体.{0,12}(?:多少\s*w|多少瓦|功率).{0,16}(?:没有.{0,6}确认|无法确认|待核验)|"
            r"(?:无法|不能|不能直接).{0,8}(?:确认|保证).{0,25}(?:功率|实测)|缺少可核实的配对数据", answer)),
    })
    return {"status": "pass" if all(checks.values()) else "fail", "checks": checks}


def repetition_summary(attempts):
    complete = [rows for rows in attempts.values() if all(r["business"]["status"] in ("pass", "fail") for r in rows)]
    passed = [sum(row["business"]["status"] == "pass" for row in rows) for rows in complete]
    size = sum(map(len, complete))
    any_success = sum(count > 0 for count in passed)
    all_success = sum(count == len(rows) for count, rows in zip(passed, complete, strict=True))
    return {"planned": sum(map(len, attempts.values())), "fully_graded_cases": len(complete),
            "selected_cases": len(attempts), "graded_attempts_in_complete_cases": size, "passed_attempts": sum(passed),
            "cases_at_least_once": any_success, "cases_every_time": all_success,
            "attempt_pass_rate": sum(passed) / size if size else None,
            "at_least_once_rate": any_success / len(complete) if complete else None,
            "every_time_rate": all_success / len(complete) if complete else None,
            "complete_case_coverage": len(complete) / len(attempts) if attempts else None}
