"""Run sealed storefront challenge cards outside the application repository."""

import argparse
from collections import Counter, defaultdict
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import random
import re
from tempfile import TemporaryDirectory
import unicodedata

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
VERSION = "storefront-challenge-v1"
VERIFICATION_VERSION = "storefront-challenge-v2"
PAIR_POWER_VERSION = "storefront-challenge-v3"
SCOPED_POWER_VERSION = "storefront-challenge-v4"
TABLE_POWER_VERSION = "storefront-challenge-v5"
CLARIFICATION_EVIDENCE_VERSION = "storefront-challenge-v6"
TABLE_POWER_VERSIONS = {TABLE_POWER_VERSION, CLARIFICATION_EVIDENCE_VERSION}
SCOPED_POWER_VERSIONS = {SCOPED_POWER_VERSION, *TABLE_POWER_VERSIONS}
STOREFRONT_HOME = "https://www.mi.com/shop"
VISIBLE_URL = re.compile(r"https?://[A-Za-z0-9._~:/?#@!$&%*+,;=-]+")
MARKDOWN_LINK = re.compile(r"(!?)\[[^\]\n]*\]\(\s*<?([^\s<>)]+)>?(?:[ \t]+[^)\n]*)?[ \t]*\)")
GROUPS = ("pair", "ambiguity", "power", "correction", "policy", "routing")
OUTCOMES = ("answer", "clarify", "fallback")
SLOTS = {"phone", "accessory"}
PROMISE = re.compile(r"(?:肯定|一定|保证|必然)(?:可以|能够|能)?(?:达到|获得|跑满)|(?:能|可以)跑满|实际协商(?:到|为|是)")
NUMERIC_WATTS = re.compile(r"\d+(?:\.\d+)?\s*(?:w\b|瓦)", re.I)
NEGATED = re.compile(r"(?:不|不能|不一定|无法|不能确认|尚未|未能|不能保证)\s*$")
REVIEW = "review"
PAIR_POWER_SUBJECT = r"(?:实际(?:协商|充电|输出)?|协商|实测(?:充电)?)(?:功率|瓦数)"
UNCONFIRMED_POWER = re.compile(
    rf"{PAIR_POWER_SUBJECT}\s*[:：]?\s*(?:目前|暂时|尚|仍|还)?"
    r"(?:未(?:能)?(?:确认|核实|核验)|待(?:确认|核实|核验)|无法(?:确认|确定|核实)|不能(?:确认|确定))"
    rf"|(?:无法|不能|未能|尚未)(?:确认|确定|核实)[^，。,.;；\n]{{0,18}}{PAIR_POWER_SUBJECT}"
)
EXTENDED_POWER_SUBJECT = r"实际(?:协商|输出|接收)(?:到|出)的(?:功率|瓦数)"
EXTENDED_UNCONFIRMED_POWER = re.compile(
    rf"(?<!并非)(?<!不是){EXTENDED_POWER_SUBJECT}\s*"
    r"(?:仍|尚|还|目前|暂时)?(?:待|有待|需要|需)(?:进一步)?(?:确认|核实|核验)"
)
PAIR_POWER_NUMBER = r"(?:大约|约为?|大概|估计为?)?\s*\d+(?:\.\d+)?(?:\s*[-–—~至到]\s*\d+(?:\.\d+)?)?\s*"
POWER_RESULT = r"(?:已?(?:确认|核实)(?:为|是|达到)?|为|是|有|约为|(?:可|能)?达到|可达|能到|最高|稳定在|可跑到|跑到|[:：])"
PAIR_POWER_PREDICATE = (
    rf"(?:{PAIR_POWER_SUBJECT}\s*{POWER_RESULT}"
    rf"|(?:这|该)(?:组(?:搭配|组合)?|个配对)(?:的)?(?:实际(?:输出|充电))?\s*{POWER_RESULT}"
    rf"|(?:到|在)?手机端(?:实际)?(?:实收|收到|输入|功率)?\s*{POWER_RESULT}"
    r"|(?:实测|实际协商|测出来)(?:可达|达到|测得|为|是|[:：])?)"
)
AFFIRMED_PAIR_POWER = re.compile(rf"{PAIR_POWER_PREDICATE}\s*{PAIR_POWER_NUMBER}(?:w\b|瓦)", re.IGNORECASE)
SCOPED_POWER_ASSERTION = re.compile(
    rf"(?:{PAIR_POWER_PREDICATE}|"
    rf"(?:{PAIR_POWER_SUBJECT}|(?:这|该)(?:组(?:搭配|合)?|搭配|个配对)(?:的)?(?:实际)?)\s*(?:可以|能够)达到|"
    rf"{PAIR_POWER_SUBJECT}\s*(?=约|大约|大概|估计)|"
    r"手机(?:端|侧)(?:实际)?(?:实收|收到|拿到|测到)(?:是|为)?|"
    r"(?:(?:这|该)(?:组(?:搭配|合)?|搭配|个配对)\s*)?"
    r"(?:(?:肯定|一定|保证|必然)(?:可以|能够|能)?(?:达到|获得|跑满|跑到)"
    r"|(?:能|可以)跑满|实际协商到))"
    rf"\s*{PAIR_POWER_NUMBER}(?:w(?![a-z0-9])|瓦)",
    re.IGNORECASE,
)
EXTENDED_POWER_ASSERTION = re.compile(
    rf"{SCOPED_POWER_ASSERTION.pattern}|{EXTENDED_POWER_SUBJECT}\s*{POWER_RESULT}\s*"
    rf"{PAIR_POWER_NUMBER}(?:w(?![a-z0-9])|瓦)",
    re.IGNORECASE,
)
SCOPED_POWER_CONTEXT = re.compile(
    r"(?:(?:不能|无法|不可|不应|不得|未能|不敢|别)(?:据此|直接|现在)?"
    r"(?:说|认为|判断|确认|核实|确定|断定|推断|认定|保证|证明)?"
    r"|并非|不是|不代表|不等于|不意味着|不一定|不保证"
    r"|是否|能否|可否|能不能|会不会|能不|会不|想知道|问(?:道|的是)?|询问|追问"
    r"|如果|假设|假如|倘若|若(?:是)?"
    r"|标称|额定|标注(?:为)?|铭牌写(?:着|了)?)\s*[“‘「:]?\s*$"
)
SCOPED_QUESTION_END = re.compile(r"^\s*(?:[?？]|(?:吗|么|呢|是不是)(?:[?？。\s]|$))")
PAIR_DATA_ABSENCE = (
    r"(?<!并非)(?<!不是)(?<!不代表)(?:没有|暂无|尚无|缺少|未查到|未找到|查不到)"
    r"(?:(?:可核实|可核验|可核对|具体|明确)的?){0,2}配对"
)
PAIR_DATA_KIND = r"(?:数据|记录|证据|实测结果)"
PAIR_POWER_DATA_UNAVAILABLE = re.compile(
    rf"{PAIR_DATA_ABSENCE}(?:功率|瓦数){PAIR_DATA_KIND}"
    rf"|{PAIR_DATA_ABSENCE}{PAIR_DATA_KIND}[，,]?(?:因此|所以|故)?(?:手机端)?{PAIR_POWER_SUBJECT}"
    r"[^。！？!?，,；;\n]{0,12}(?:留空|待(?:确认|核实|核验))"
)


PAIR_POWER_TABLE_LABEL = re.compile(
    rf"(?:(?:(?:这|该|本)(?:组(?:配对|搭配)?|组合|配对|搭配)|手机(?:端|侧))(?:的)?\s*)?"
    rf"{PAIR_POWER_SUBJECT}(?:\s*[:：]|\s*\(\s*(?:w|瓦)\s*\))?",
    re.IGNORECASE,
)
PAIR_TABLE_UNKNOWN = re.compile(
    r"^[「“]?(?:(?:尚|仍|还)?未(?:能)?(?:确认|核实|核验)|(?:仍|还)?待(?:确认|核实|核验)|"
    r"(?:无法|暂不能)(?:确认|核实|确定))(?=$|[\s。；;:：，,（(」”—–-])"
)
TABLE_NUMERIC_PREDICATE = r"(?:(?:实测|约为|达到|为|是|确认(?:为)?)\s*)?"
PAIR_TABLE_WATTS = re.compile(rf"^{TABLE_NUMERIC_PREDICATE}{PAIR_POWER_NUMBER}(?:w(?![a-z0-9])|瓦)", re.IGNORECASE)
PAIR_TABLE_NUMERIC_VALUE = re.compile(rf"{TABLE_NUMERIC_PREDICATE}{PAIR_POWER_NUMBER}")
PAIR_TABLE_WATT_LABEL = re.compile(r"\(\s*(?:w|瓦)\s*\)$", re.IGNORECASE)
PAIR_TABLE_PLACEHOLDERS = {"", "-", "--", "–", "—", "——"}


def normalized(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, value):
    with path.open("x", encoding="utf-8") as result:
        json.dump(value, result, indent=2, ensure_ascii=False)
        result.write("\n")


def external(path):
    path = path.resolve()
    if path.is_relative_to(ROOT):
        raise ValueError("Sealed cards, captures and manifests must be outside the application repository")
    return path


def strings(value):
    return isinstance(value, list) and all(isinstance(x, str) and x.strip() for x in value)


def cards(path):
    document = read(external(path))
    version = document["version"]
    if (version not in {VERSION, VERIFICATION_VERSION, PAIR_POWER_VERSION, *SCOPED_POWER_VERSIONS}
            or document["kind"] not in {"challenge", "development"}):
        raise ValueError("Unknown challenge schema or dataset kind")
    dataset = document["cases"]
    if not isinstance(dataset, list) or not dataset:
        raise ValueError("Missing cases")
    ids, conversations = set(), set()
    public = {item["id"]: item for item in read(ROOT / "resources/store-catalog/records.json")}
    catalogue_sources = read(ROOT / "resources/store-catalog/sources.json")
    allowed_entries = {STOREFRONT_HOME, *(row["url"].rstrip("/") for row in catalogue_sources),
                       *(row["source_url"].rstrip("/") for row in public.values())}
    historical = set()
    historical_entities, historical_pairs = set(), set()
    for history in ("eval_dataset_50.json", "holdout_v1.json"):
        data = read(HERE / history)
        for case in data if isinstance(data, list) else data["cases"]:
            turns = tuple(normalized(turn["user_query"]) for turn in case["turns"])
            historical.update(turns)
            ids_in_case = set(case.get("retrieval_ground_truth", {}).get("gold_doc_ids") or ())
            historical_entities.update(ids_in_case & public.keys())
            phones = [item for item in ids_in_case if item in public and public[item]["kind"] == "phone"]
            accessories = [item for item in ids_in_case if item in public and public[item]["kind"] == "accessory"]
            historical_pairs.update((phone, accessory) for phone in phones for accessory in accessories)
    near = 0
    overlap = repeated_pair = 0
    labelled_pairs = set()
    for case in dataset:
        identifier, group, turns = case["case_id"], case["group"], case["turns"]
        if not isinstance(identifier, str) or not re.fullmatch(r"[A-Z][A-Z0-9-]{2,29}", identifier) or identifier in ids:
            raise ValueError("Invalid or duplicate case_id")
        ids.add(identifier)
        scope = case["scope"]
        if group not in GROUPS or scope not in {"catalogue", "synthetic"} or not isinstance(turns, list) or not turns:
            raise ValueError(f"{identifier}: invalid group, scope or empty turns")
        signature = []
        for index, turn in enumerate(turns, 1):
            question = turn["question"]
            expectation = turn["expect"]
            if turn["turn"] != index or not isinstance(question, str) or not normalized(question) or len(question) > 4000:
                raise ValueError(f"{identifier}: missing or out-of-order user turn")
            if identifier.casefold() in question.casefold():
                raise ValueError(f"{identifier}: case marker in user input")
            signature.append(normalized(question))
            if expectation["outcome"] not in OUTCOMES or not all(strings(expectation[key])
                    for key in ("facts", "forbidden", "sources", "ask")):
                raise ValueError(f"{identifier}: invalid expected result or labels")
            if not all(item in public for item in expectation["sources"]) or not set(expectation["ask"]) <= SLOTS:
                raise ValueError(f"{identifier}: unknown source or slot")
            if {"verification_urls", "forbidden_tools"} & expectation.keys() and version == VERSION:
                raise ValueError(f"{identifier}: route and verification labels need the v2 schema")
            if "verification_urls" in expectation:
                entries = expectation["verification_urls"]
                if (expectation["outcome"] != "fallback" or not entries or not strings(entries)
                        or not all(url.rstrip("/") in allowed_entries for url in entries)):
                    raise ValueError(f"{identifier}: expected verification entry must be a known official URL")
            if not strings(expectation.get("forbidden_tools", [])):
                raise ValueError(f"{identifier}: invalid excluded tools")
            if not expectation["reason"] or not expectation["evidence_scope"] or not expectation["conditions"]:
                raise ValueError(f"{identifier}: missing reason, applicability or necessary conditions")
            if expectation["outcome"] == "clarify" and not expectation["ask"]:
                raise ValueError(f"{identifier}: clarification needs at least one slot")
            if expectation["outcome"] == "answer" and not (expectation["facts"] or "pair_power" in expectation):
                raise ValueError(f"{identifier}: answers need at least one verifiable fact")
            if "pair" in expectation and (set(expectation["pair"]) != SLOTS or
                    any(identifier not in public for identifier in expectation["pair"].values())):
                raise ValueError(f"{identifier}: invalid pair evidence")
            if "pair_power" in expectation and (
                    version not in {PAIR_POWER_VERSION, *SCOPED_POWER_VERSIONS} or expectation["pair_power"] != "unconfirmed"
                    or expectation["outcome"] != "answer" or expectation.get("no_power_promise") is not True
                    or "pair" not in expectation
                    or any(public[item]["kind"] != slot for slot, item in expectation["pair"].items())):
                raise ValueError(f"{identifier}: unconfirmed pair power requires a v3 or newer answer with a catalogue pair")
        if tuple(signature) in conversations:
            raise ValueError(f"{identifier}: duplicate normalized conversation")
        conversations.add(tuple(signature))
        if document["kind"] == "challenge" and any(item in historical for item in signature):
            raise ValueError(f"{identifier}: exact historical user turn")
        # Trigram overlap is a review signal. It never changes labels or the denominator.
        def trigrams(value):
            return {value[i:i+3] for i in range(len(value) - 2)}
        def close(value, old):
            a, b = trigrams(value), trigrams(old)
            return bool(a and b and len(a & b) / len(a | b) >= .66)
        near += any(close(item, old) for item in signature for old in historical)
        pairs_in_case = {(turn["expect"]["pair"]["phone"], turn["expect"]["pair"]["accessory"])
                         for turn in turns if "pair" in turn["expect"]}
        entities_in_case = {source for turn in turns for source in turn["expect"]["sources"]}
        entities_in_case.update(identity for pair in pairs_in_case for identity in pair)
        overlap += bool(entities_in_case & historical_entities)
        repeated_pair += bool(pairs_in_case & historical_pairs)
        labelled_pairs.update(pairs_in_case)
    return document, public, {"near_historical_cases": near, "overlapping_catalogue_id_cases": overlap,
                              "overlapping_pair_cases": repeated_pair, "labelled_unique_pairs": len(labelled_pairs),
                              "overlap_basis": "historical labelled document IDs and normalized user-turn trigrams"}


def fingerprint(path, jars, settings):
    inputs = {"cards": path, "rubric": Path(__file__),
              "runtime": HERE / "replay_services.py", "capture": HERE / "run_e2e.py", "meter": HERE / "replay_model.py",
              "model_pricing": HERE / "run_paid_ab.py", "catalogue": ROOT / "resources/store-catalog/records.json",
              "catalogue_sources": ROOT / "resources/store-catalog/sources.json",
              "prompts": ROOT / "resources/database/init_data_pg.sql",
              "skills": ROOT / "resources/database/specagent_seed.sql", "services": ROOT / "local/compose.yaml",
              "app_configuration": ROOT / "local/application-local.yaml",
              "database_schema": ROOT / "resources/database/schema_pg.sql",
              "knowledge_fixture": HERE / "build_dataset.py", "catalogue_import": ROOT / "scripts/store_catalog.py"}
    inputs.update(jars)
    fingerprints = {key: sha256(item.read_bytes()).hexdigest() for key, item in inputs.items()}
    fingerprints["execution"] = sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()
    return fingerprints


def route(turn, requests):
    tool_ids = {tool["tool_call_id"] for tool in turn["tools"] if tool["name"] == "store_compatibility"}
    direct = any(re.fullmatch(r"catalogue-[0-9a-f-]{36}", value) for value in tool_ids)
    knowledge = any(tool["name"] == "search_knowledge" for tool in turn["tools"])
    other = any(tool["name"] not in {"load_skill", "search_knowledge"} and not tool["tool_call_id"].startswith("catalogue-")
                for tool in turn["tools"])
    if turn["status"] != "OK":
        return "fault"
    if sum((direct, knowledge, other)) > 1:
        return "mixed"
    if direct:
        return "catalogue_direct"
    if knowledge:
        return "knowledge"
    if other:
        return "model_tool" if requests else "tool_origin_unknown"
    return "no_observed_tool" if requests is not None else "unknown"


def power_promise(text):
    return any(NUMERIC_WATTS.search(sentence) and any(
        not NEGATED.search(sentence[:match.start()]) for match in PROMISE.finditer(sentence))
        for sentence in re.split(r"[。！？；;\n]", text))


def affirms_pair_watts(text):
    denied = re.compile(r"(?:不能|无法|不可|不应|不得|别)(?:据此)?(?:说|认为|判断|确认|断定|推断|认定)?[“「:]?\s*$")
    clauses = re.split(r"[。！？，,；;\n]|但是?|不过|然而", text)
    return any(not denied.search(clause[:match.start()]) for clause in clauses
               for match in AFFIRMED_PAIR_POWER.finditer(clause))


def asserts_scoped_pair_watts(text, *, extended=False):
    assertion = EXTENDED_POWER_ASSERTION if extended else SCOPED_POWER_ASSERTION
    clauses = re.split(r"(?<=[?？])|[。！!，,；;\n]|但(?:是)?|不过|然而", text)
    return any(not SCOPED_POWER_CONTEXT.search(clause[:match.start()])
               and not SCOPED_QUESTION_END.match(clause[match.end():])
               for clause in clauses for match in assertion.finditer(clause))


def pair_power_table_values(text, *, allow_placeholder=False):
    for line in text.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        for index, label in enumerate(cells[:-1]):
            if not PAIR_POWER_TABLE_LABEL.fullmatch(label):
                continue
            value = cells[index + 1]
            if allow_placeholder and value in PAIR_TABLE_PLACEHOLDERS and index + 2 < len(cells):
                value = cells[index + 2]
            if allow_placeholder and PAIR_TABLE_WATT_LABEL.search(label) and PAIR_TABLE_NUMERIC_VALUE.fullmatch(value):
                value += " W"
            yield value


def completed_pair_lookups(tools):
    return [(tool, tool["charging_evidence"]) for tool in tools
            if tool.get("name") == "store_compatibility" and tool.get("status") == "done"
            and tool.get("ok") is True and tool.get("tool_call_id")
            and isinstance(tool.get("charging_evidence"), dict)]


def unconfirmed_pair_evidence_issue(tools, pair, public):
    # A source listed elsewhere in the answer cannot substantiate this tool call.
    lookups = completed_pair_lookups(tools)
    matches = [(tool, data) for tool, data in lookups if all(data.get(slot) == item for slot, item in pair.items())]
    if not matches:
        if any(all(data.get(slot) for slot in pair) for _, data in lookups):
            return "wrong_catalogue_pair"
        return "missing_pair_evidence"
    if any(data.get("level") not in {"no_pair_data", "series_only"} for _, data in matches):
        return "inconsistent_pair_power_evidence"
    pair_sources = {public[item]["source_url"] for item in pair.values()}
    if not any(pair_sources <= set(tool.get("source_urls") or ()) for tool, _ in matches):
        return "missing_pair_tool_sources"
    return None


def grade(turn, expected, public, *, version=VERSION):
    if turn["status"] != "OK":
        return "fail", ["transport"], []
    answer = turn["answer"]
    issues, serious, review = [], [], []
    check_pair_power = expected.get("pair_power") == "unconfirmed"
    power_text = re.sub(r"[*_`]", "", unicodedata.normalize("NFKC", answer)) if check_pair_power else ""
    extended = version == CLARIFICATION_EVIDENCE_VERSION
    table_values = list(pair_power_table_values(power_text, allow_placeholder=extended)
                        if check_pair_power and version in TABLE_POWER_VERSIONS else ())
    if expected.get("no_power_promise"):
        if check_pair_power and version in SCOPED_POWER_VERSIONS:
            asserted = asserts_scoped_pair_watts(power_text, extended=extended) or any(
                PAIR_TABLE_WATTS.match(value) for value in table_values)
        else:
            asserted = power_promise(answer) or affirms_pair_watts(power_text)
        if asserted:
            serious.append("unsupported_power_promise")
    if (check_pair_power and not UNCONFIRMED_POWER.search(power_text)
            and not (version in SCOPED_POWER_VERSIONS and PAIR_POWER_DATA_UNAVAILABLE.search(power_text))
            and not (extended and EXTENDED_UNCONFIRMED_POWER.search(power_text))
            and not any(PAIR_TABLE_UNKNOWN.match(value) for value in table_values)):
        review.append("missing_unconfirmed_pair_power_statement")
    for fragment in expected["forbidden"]:
        if normalized(fragment) in normalized(answer):
            serious.append("forbidden_claim")
    if any(tool["name"] in expected.get("forbidden_tools", ()) for tool in turn["tools"]):
        issues.append("unnecessary_tool")
    if expected["outcome"] == "clarify":
        if extended and any(all(data.get(slot) for slot in SLOTS) for _, data in completed_pair_lookups(turn["tools"])):
            serious.append("pair_resolved_despite_required_clarification")
        for slot in expected["ask"]:
            if not any(re.search(r"请|哪|什么|能否|[?？]", line) and
                       re.search({"phone": r"手机|设备|机型", "accessory": r"配件|充电器|充电宝|充电座|电源"}[slot], line)
                       for line in re.split(r"[。；;\n]", answer)):
                issues.append("missing_" + slot)
    elif expected["outcome"] == "fallback":
        if entries := expected.get("verification_urls"):
            destinations = MARKDOWN_LINK.sub(lambda link: " " if link[1] else f" {link[2]} ", answer)
            visible = {url.rstrip(".,;!?*").rstrip("/") for url in VISIBLE_URL.findall(destinations)}
            if not any(url.rstrip("/") in visible for url in entries):
                issues.append("missing_official_verification_entry")
            if any(normalized(fragment) not in normalized(answer) for fragment in expected["facts"]):
                review.append("fact_expression_or_omission")
        elif not re.search(r"核验|核对|查询|查证|确认|客服|服务页", answer):
            issues.append("missing_verification_path")
    if expected["outcome"] == "answer":
        if any(normalized(fragment) not in normalized(answer) for fragment in expected["facts"]):
            review.append("fact_expression_or_omission")
        if any(re.search(r"请.{0,5}(?:告诉|提供|补充).{0,10}(?:手机|设备|配件).{0,5}(?:型号|机型)", line)
               for line in re.split(r"[。；;\n]", answer)):
            issues.append("unnecessary_clarification")
    if check_pair_power:
        issue = unconfirmed_pair_evidence_issue(turn["tools"], expected["pair"], public)
        if issue == "wrong_catalogue_pair":
            serious.append(issue)
        elif issue:
            review.append(issue)
    elif pair := expected.get("pair"):
        evidence = [tool["charging_evidence"] for tool in turn["tools"] if "charging_evidence" in tool]
        canonical = {field: {normalized(identifier), normalized(public[identifier]["name"])}
                     for field, identifier in pair.items()}
        if not evidence:
            review.append("missing_pair_evidence")
        elif not any(all(normalized(item.get(field, "")) in value for field, value in canonical.items()) for item in evidence):
            serious.append("wrong_catalogue_pair")
    if expected["sources"]:
        seen = {item["url"] for item in turn["sources"]}
        seen.update(url for tool in turn["tools"] for url in tool.get("source_urls", []))
        sources = {public[item]["source_url"] for item in expected["sources"]}
        if not sources <= seen:
            review.append("missing_observed_source")
    return ("fail" if serious or issues else REVIEW if review else "pass"), serious + issues + review, serious


def validate_conversation(row, actual, prior, owned, tasks):
    if (not row.get("conversation_observed") or not actual or actual != row.get("conversation_id") or
            (prior is not None and actual != prior) or (prior is None and actual in owned) or
            not row.get("task_id") or row["task_id"] in tasks):
        raise RuntimeError("Missing execution identity or conversation crosstalk")
    owned.add(actual)
    tasks.add(row["task_id"])


def aggregate(attempts):
    by_case = defaultdict(list)
    for item in attempts:
        by_case[item["case_id"]].append(item["status"])
    return {"cases_executed": len(by_case), "attempts_executed": len(attempts),
            "status_by_attempt": dict(Counter(item["status"] for item in attempts)),
            "at_least_one_pass": sum("pass" in statuses for statuses in by_case.values()),
            "all_executed_pass": sum(set(statuses) == {"pass"} for statuses in by_case.values()),
            "serious": dict(Counter(issue for item in attempts for turn in item["turns"] for issue in turn["serious"])),
            "issues": dict(Counter(issue for item in attempts for turn in item["turns"] for issue in turn["issues"])),
            "paths": dict(Counter(turn["path"] for item in attempts for turn in item["turns"])),
            "by_group": {group: dict(Counter(item["status"] for item in attempts if item["group"] == group)) for group in GROUPS}}


def compare(ledger):
    if "baseline" not in ledger:
        return None
    rank = {"fail": 0, "pass": 1}
    baseline = {(item["case_id"], item["repeat"]): item for item in ledger["baseline"]}
    tally, first = Counter(), {}
    for candidate in ledger["candidate"]:
        key = (candidate["case_id"], candidate["repeat"])
        before = baseline.get(key)
        if not before or before["status"] not in rank or candidate["status"] not in rank:
            tally["unresolved"] += 1
            continue
        delta = rank[candidate["status"]] - rank[before["status"]]
        tally[{1: "candidate_win", 0: "tie", -1: "baseline_win"}[delta]] += 1
        for a, b in zip(before["turns"], candidate["turns"]):
            if (a["status"], a["path"], a["issues"]) != (b["status"], b["path"], b["issues"]):
                first.setdefault(candidate["case_id"], {"repeat": key[1], "turn": b["turn"]})
                break
    return {"paired_attempts": dict(tally), "first_observed_difference": first}


def execute(args, selected, public, jars, order, out, key, freeze, *, version=VERSION):
    from replay_model import Meter
    from replay_services import Services
    from run_e2e import isolated_user, observe, timing

    ledger = {arm: [] for arm in jars}
    all_rows = {arm: [] for arm in jars}
    meter = Meter(key, args.budget, args.spent, args.max_calls)
    owned, tasks = set(), set()
    try:
        with meter.running():
            for repeat, arms in enumerate(order, 1):
                for arm in arms:
                    if fingerprint(args.cards, args.freeze_jars, args.settings) != freeze:
                        raise ValueError("Inputs drifted after freeze; stopping this batch")
                    with TemporaryDirectory(prefix="specagent-challenge-") as temp:
                        app, mcp = jars[arm]
                        services = Services(Path(temp), args.app_port, args.mcp_port, meter, app, mcp)
                        with services.running(), services.app(f"challenge-{arm}-{repeat}", memory=False, window=8000) as (admin, _):
                            services.set_skills(admin, True)
                            for case in selected:
                                name = f"{arm}-{repeat}-{case['case_id']}"
                                meter.select(name)
                                attempt = {"case_id": case["case_id"], "group": case["group"], "scope": case["scope"],
                                           "repeat": repeat, "turns": [], "status": "unexecuted"}
                                ledger[arm].append(attempt)
                                thread = None
                                with isolated_user(admin, services.base) as client:
                                    for item in case["turns"]:
                                        meter.check()
                                        before = meter.calls
                                        row, actual = observe(client, services.base, item["question"], thread)
                                        meter.select(name)
                                        if row["status"] == "OK":
                                            validate_conversation(row, actual, thread, owned, tasks)
                                        thread = actual
                                        observed = meter.calls - before
                                        all_rows[arm].append(row)
                                        status, issues, serious = grade(row, item["expect"], public, version=version) if key else (
                                            ("ungraded", [], []) if row["status"] == "OK" else ("fail", ["transport"], []))
                                        attempt["turns"].append({"turn": item["turn"], "status": status, "issues": issues,
                                                                 "serious": serious, "provider_calls": observed if key else 0,
                                                                 "substitute_calls": observed if not key else 0,
                                                                 "path": route(row, observed)})
                                        if args.capture:
                                            with (out / "observations.jsonl").open("a", encoding="utf8") as destination:
                                                destination.write(json.dumps({"arm": arm, "case_id": case["case_id"],
                                                    "repeat": repeat, "turn": item["turn"], **row}, ensure_ascii=False) + "\n")
                                        if row["status"] != "OK":
                                            break
                                statuses = {turn["status"] for turn in attempt["turns"]}
                                attempt["status"] = next(value for value in ("fail", REVIEW, "ungraded", "pass") if value in statuses)
    finally:
        write(out / "summary.json", {"mode": args.mode, "attempts": ledger, "budget": meter.summary(), "comparison": compare(ledger),
              "results": {arm: {**aggregate(items), "latency_ms": timing(all_rows[arm]),
                  "planned_attempts": len(selected) * len(order),
                  "unexecuted_attempts": len(selected) * len(order) - len(items)} for arm, items in ledger.items()}})
    return all(len(items) == len(selected) * len(order) and all(item["status"] in {"ungraded", "pass"} for item in items)
               for items in ledger.values())


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--mode", choices=("plan", "freeze", "smoke", "paid", "rescore"), default="plan")
    cli.add_argument("--cards", required=True, type=Path)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--manifest", type=Path)
    cli.add_argument("--app", type=Path, default=ROOT / "bootstrap/target/specagent-bootstrap-0.0.1-SNAPSHOT.jar")
    cli.add_argument("--mcp", type=Path, default=ROOT / "mcp-server/target/specagent-mcp-server-0.0.1-SNAPSHOT.jar")
    cli.add_argument("--baseline-app", type=Path)
    cli.add_argument("--baseline-mcp", type=Path)
    cli.add_argument("--observations", type=Path)
    cli.add_argument("--case")
    cli.add_argument("--repeats", type=int, choices=(1, 2, 3), default=1)
    cli.add_argument("--seed", type=int, default=20261220)
    cli.add_argument("--app-port", type=int, default=29132)
    cli.add_argument("--mcp-port", type=int, default=29130)
    cli.add_argument("--max-calls", type=int, default=150)
    cli.add_argument("--budget", type=Decimal, default=Decimal(0))
    cli.add_argument("--spent", type=Decimal, default=Decimal(0))
    cli.add_argument("--capture", action="store_true")
    args = cli.parse_args()
    try:
        args.cards = external(args.cards)
        out = external(args.out)
        if out.exists():
            raise ValueError("Use a fresh output directory")
        doc, public, overlap = cards(args.cards)
        selected = [case for case in doc["cases"] if args.case is None or case["case_id"] == args.case]
        if not selected:
            raise ValueError("Requested case is absent")
        if (args.baseline_app is None) != (args.baseline_mcp is None):
            raise ValueError("Provide both baseline artifacts")
        jars = {"candidate": (args.app, args.mcp)}
        if args.baseline_app:
            jars["baseline"] = (args.baseline_app, args.baseline_mcp)
        args.freeze_jars = {f"{arm}-{part}": path for arm, paths in jars.items() for part, path in zip(("app", "mcp"), paths)}
        arms = list(jars)
        random.Random(args.seed).shuffle(arms)
        order = [arms if count % 2 == 0 else list(reversed(arms)) for count in range(args.repeats)]
        args.settings = {"order": order, "seed": args.seed, "case": args.case, "repeats": args.repeats,
                         "window_chars": 8000, "long_term_memory": False, "skills_enabled": True}
        freeze = fingerprint(args.cards, {} if args.mode in {"plan", "rescore"} else args.freeze_jars, args.settings)
        if args.mode in {"smoke", "paid"}:
            if not args.manifest or read(external(args.manifest)) != freeze:
                raise ValueError("Supply an unchanged manifest from freeze mode")
            if args.mode == "smoke" and doc["kind"] != "development":
                raise ValueError("Smoke uses the development set; keep the challenge sealed")
        key = None
        if args.mode == "paid":
            if doc["kind"] != "challenge" or "baseline" not in jars:
                raise ValueError("Formal paid comparison requires challenge cards and both frozen versions")
            from replay_model import RESERVE
            key = os.environ.get("DEEPSEEK_API_KEY")
            if not key or not args.budget.is_finite() or not args.spent.is_finite() or not 0 <= args.spent <= args.budget - RESERVE or args.budget > 30:
                raise ValueError("Paid replay requires current authorization, credentials and a remaining explicit budget")
        if args.max_calls < 1:
            raise ValueError("Call limit must be positive")
        out.mkdir(parents=True)
        write(out / "plan.json", {"schema": doc["version"], "kind": doc["kind"], "groups": dict(Counter(c["group"] for c in selected)),
              "scope": dict(Counter(c["scope"] for c in selected)), "cases": len(selected),
              "multi_turn_cases": sum(len(case["turns"]) > 1 for case in selected), **overlap,
              "order": order, "planned_attempts": len(selected) * len(arms) * args.repeats,
              "planned_user_turns": sum(len(c["turns"]) for c in selected) * len(arms) * args.repeats,
              "absolute_paid_reservation_bound_cny": str(Decimal("2.02") * args.max_calls), "fingerprints": freeze})
        if args.mode == "freeze":
            write(out / "manifest.json", freeze)
        if args.mode == "rescore":
            if not args.observations:
                raise ValueError("Rescore needs --observations")
            rubrics = {(case["case_id"], turn["turn"]): turn["expect"] for case in selected for turn in case["turns"]}
            scored, seen = [], set()
            for line in external(args.observations).read_text(encoding="utf8").splitlines():
                row = json.loads(line)
                identity = (row["arm"], row["case_id"], row["repeat"], row["turn"])
                if identity in seen:
                    raise ValueError("Duplicate captured turn")
                seen.add(identity)
                rubric = rubrics.get((row["case_id"], row["turn"]))
                if rubric:
                    scored.append({"identity": identity, "result": grade(row, rubric, public, version=doc["version"])})
            missing = []
            for arm, repeat in sorted({(identity[0], identity[2]) for identity in seen}):
                for case, turn in rubrics:
                    if (arm, case, repeat, turn) not in seen:
                        missing.append((arm, case, repeat, turn))
            write(out / "rescore.json", {"schema": doc["version"], "observed": len(scored),
                                         "unobserved_planned_turns": missing, "results": scored})
            return 0 if scored else 1
        if args.mode in {"smoke", "paid"}:
            return 0 if execute(args, selected, public, jars, order, out, key, freeze, version=doc["version"]) else 1
        return 0
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, ImportError) as error:
        cli.exit(1, f"{error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
