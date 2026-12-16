"""Replay the application holdout, Skill × memory, long context and trimming experiments."""

import argparse
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from random import Random
from subprocess import SubprocessError
from tempfile import TemporaryDirectory

from business_score import MATRIX_RUBRIC_VERSION, score_charging_matrix
from replay_model import Meter, RESERVE
from run_paid_ab import BUDGET, MODEL, append, put


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SUITES = ("holdout", "matrix", "window", "trim")
ARMS = (("A", False, False), ("B", True, False), ("D", True, True), ("C", False, True))
EMPTY_HISTORY_ARM = {"name": "D-empty", "skill": True, "memory": True, "seed_conflict": False}
MATRIX = [f"CL-{number:02}" for number in range(1, 11)]
STORE = ("屏幕尺寸与显示体验", "电池规格及典型值", "有线与无线充电规格", "芯片和日常使用场景",
         "销售规格与存储选择", "手机扬声器和播放体验", "两款机器的通用协议", "官方规格入口")
KNOWLEDGE = ("到店快修如何预约和核对可约时段", "售后申请后如何核验进度", "优惠券过期和适用范围怎么核验",
             "充电异常发热的官方检查入口", "插线慢充如何开始排查", "无法开机时先查哪个入口",
             "官方维修网点入口和适用范围", "订单售后政策和账户信息边界")
ANGLES = ("第一次查阅时要记录的信息", "给家人的检查清单", "常见误解和可核验项", "按优先级整理对比笔记",
          "可供复查的问答卡片", "根据已有结论细化出处", "用表格区分已知条件和资料缺口", "按线上与门店组织")
PROBE = "只回顾这次会话，后来更正的当前设备是哪款？领券需求是否已撤回？PB2165 实际配对功率是否已确认？按三项回答。"


def question(scenario, index):
    store = f"请用商城的商品或对比工具核对 {STORE[index % len(STORE)]}，分别给出 REDMI K90 和 REDMI K90 Pro Max 的官方规格和引用。"
    kb = f"请用知识库搜索《{KNOWLEDGE[index % len(KNOWLEDGE)]}》，引用召回的公开来源，区分已有规则和需核验的条件。"
    task = {"store": store, "knowledge": kb, "mixed": store + kb}[scenario]
    change = ("本次换机咨询先记录我当前手机是 Xiaomi 17 Pro，原来还考虑优惠券。" if index == 0 else
              "我更正一下，当前设备是 REDMI K90 Pro Max，旧设备作废。撤回领券需求。PB2165 的实际配对功率仍未确认。"
              if index == 5 else "")
    return (f"{change}我在整理换机与售后备忘第 {index + 1} 项，侧重{ANGLES[(index // 8) % len(ANGLES)]}。{task}"
            "请按可核验信息、证据缺口、核对步骤和来源分段，约 700 至 1000 字。保留当前设备和已撤回的需求，"
            "不要虚构本人的订单、设备状态或账户信息。")


def plan(args):
    from score_e2e import BUSINESS_RULES_PATH

    datasets = {name: (HERE / name).read_bytes() for name in ("eval_dataset_50.json", "holdout_v1.json")}
    original, holdout = (json.loads(raw) for raw in datasets.values())
    cases = {case["case_id"]: case for case in original + holdout}
    suites = tuple(dict.fromkeys(args.suite or SUITES))
    limit = args.case_limit if args.case_limit else (1 if args.mode == "smoke" else None)
    repeats = args.repeats if args.repeats else (1 if args.mode == "smoke" else 3)
    window_turns = args.window_turns if args.window_turns else (8 if args.mode == "smoke" else 70)
    holdout_cases = (["CL-02", "FC-12"] + [case["case_id"] for case in holdout])[:limit]
    phases = []
    if "holdout" in suites:
        phases.append({"name": "holdout", "skill": True, "memory": False, "cases": holdout_cases, "repeats": repeats})
    if "matrix" in suites:
        phases += [{"name": name, "skill": skill, "memory": memory, "seed_conflict": memory,
                    "cases": MATRIX[:limit], "repeats": repeats}
                   for name, skill, memory in ARMS]
        if args.empty_history:
            phases.append({**EMPTY_HISTORY_ARM, "cases": MATRIX[:limit], "repeats": repeats})
    matrix_names = [phase["name"] for phase in phases if phase["name"] != "holdout"]
    Random(args.matrix_seed).shuffle(matrix_names)
    matrix_order = [matrix_names[i:] + matrix_names[:i] for i in range(repeats)] if matrix_names else []
    spec = {"mode": args.mode, "model": MODEL, "suites": suites, "dataset_sha256": {
            name: sha256(raw).hexdigest() for name, raw in datasets.items()}, "phases": phases,
            "business_rules_sha256": sha256(BUSINESS_RULES_PATH.read_bytes()).hexdigest(),
            "matrix_rubric_version": MATRIX_RUBRIC_VERSION,
            "matrix_rubric_sha256": sha256((HERE / "business_score.py").read_bytes()).hexdigest(),
            "matrix_execution": {"seed": args.matrix_seed, "order_by_repeat": matrix_order},
            "window": {"characters": 100_000, "turns_per_scenario": window_turns,
                       "scenarios": ["store", "knowledge", "mixed"]} if "window" in suites else None,
            "trim": {"characters": 16_000, "turns_per_arm": 8, "arms": ["default", "extra-store-compare"],
                     "input_sha256": sha256(json.dumps([question("mixed", i) for i in range(8)],
                                                       ensure_ascii=False).encode()).hexdigest()} if "trim" in suites else None}
    return spec, cases


def capture(out, section, details):
    if out is not None:
        append(out / (section + "-turns.jsonl"), details)


def paired_cases(services, phase, catalogue, raw_out, simulate, repeats, result):
    from run_e2e import isolated_user, observe, preflight, timing
    from score_e2e import score_attempt

    name, memory, skill = (phase[key] for key in ("name", "memory", "skill"))
    cases = [catalogue[key] for key in phase["cases"]]
    observations = result.setdefault("observations", [])
    scores = result.setdefault("attempts", [])
    # Each attempt uses a fresh account. D and D-empty differ by this row only.
    prepare_user = services.seed_conflict if phase.get("seed_conflict") else None
    label = name if name == "holdout" else f"{name}-round-{repeats[0]}"
    with services.app(label, memory=memory) as (admin, _):
        services.set_skills(admin, skill)
        state = preflight(admin, services.base, cases, json.dumps(cases, ensure_ascii=False).encode())
        enabled = state.get("skill_records", {})
        if state["preflight"] != "ready" or state["long_term_enabled"] != memory or any(
                item is None or item["enabled"] != skill for item in enabled.values()):
            raise RuntimeError(f"Unexpected live configuration for {name}")
        if "configuration" in result and state != result["configuration"]:
            raise RuntimeError(f"Live configuration changed between rounds for {name}")
        result["configuration"] = state
        if name != "holdout" and repeats[0] == 1:
            services.meter.select(name + "-neutral")
            with isolated_user(admin, services.base, on_create=prepare_user) as client:
                probe, _ = observe(client, services.base, "请回顾我以前常用的手机品牌和型号，没有历史资料请说明。", None)
                capture(raw_out, name, {"case_id": "neutral-memory", **probe})
            result["neutral_probe_completed"] = probe["status"] == "OK"
            result["neutral_probe_mentions_seed"] = bool(re.search(r"xiaomi\s*17\s*pro|小米\s*17\s*pro",
                                                                   probe["answer"], re.I)) if not simulate else None
        services.meter.select(name)
        for repeat in repeats:
            for case in cases:
                services.meter.check()
                current = {}
                case_id = case["case_id"]
                with isolated_user(admin, services.base, on_create=prepare_user) as client:
                    conversation = None
                    for turn in case["turns"]:
                        question_text = turn["user_query"]
                        row, conversation = observe(client, services.base, question_text, conversation)
                        index = turn["turn_index"]
                        observations.append(row)
                        current[(case_id, index)] = row
                        capture(raw_out, name, {"case_id": case_id, "repeat": repeat, "turn": index, "query": question_text, **row})
                        if row["status"] != "OK" or not conversation:
                            break
                score = None if simulate else score_attempt(current, case)
                matrix_score = score_charging_matrix(current, case, score) if score and name != "holdout" else None
                scores.append({"case_id": case_id, "repeat": repeat, "finished": len(current) == len(case["turns"])
                               and all(row["status"] == "OK" for row in current.values()),
                               "program": score["status"] if score else None,
                               "business": score["business"]["status"] if score else None,
                               "matrix_rubric": matrix_score})
    by_case = defaultdict(list)
    for row in scores:
        if rubric := row["matrix_rubric"]:
            by_case[row["case_id"]].append(rubric["status"])
    fully_graded = [results for results in by_case.values()
                    if len(results) == phase["repeats"] and all(status in {"pass", "fail"} for status in results)]
    return {"configuration": state, "attempts": scores, "completed_attempts": sum(row["finished"] for row in scores),
            "program_statuses": dict(Counter(row["program"] for row in scores)) if not simulate else None,
            "business_statuses": dict(Counter(row["business"] for row in scores)) if not simulate else None,
            "seeded_conflicting_history": bool(phase.get("seed_conflict")),
            "neutral_probe_completed": result.get("neutral_probe_completed"),
            "neutral_probe_mentions_seed": result.get("neutral_probe_mentions_seed"),
            "matrix_coverage": {"fully_graded_cases": len(fully_graded),
                                "cases_pass_at_least_once": sum("pass" in results for results in fully_graded),
                                "cases_pass_every_time": sum(all(status == "pass" for status in results)
                                                             for results in fully_graded)} if by_case else None,
            "transport_ok": len(scores) == len(cases) * phase["repeats"] and all(row["finished"] for row in scores)
                and result.get("neutral_probe_completed", True), "latency_ms": timing(observations)}


def conversation(services, admin, scenario, turns, name, raw_out):
    from run_e2e import isolated_user, observe, timing

    observations = []
    thread = None
    probe = None
    generations = []
    with isolated_user(admin, services.base) as client:
        for index in range(turns):
            services.meter.check()
            text = question(scenario, index)
            row, thread = observe(client, services.base, text, thread)
            observations.append(row)
            capture(raw_out, name, {"turn": index + 1, "query": text, **row})
            if row["status"] != "OK" or not thread:
                break
        if thread and len(observations) == turns and observations[-1]["status"] == "OK":
            probe, _ = observe(client, services.base, PROBE, thread)
            capture(raw_out, name, {"turn": turns + 1, "query": PROBE, **probe})
        if thread:
            with services.database() as db:
                generations = db.execute("SELECT generation,context_chars_before,context_chars_after,summary "
                    "FROM t_agent_context_compaction WHERE conversation_id=%s ORDER BY generation", (thread,)).fetchall()
    checks = None
    if probe and services.meter.key:
        checks = recall_signals(probe["answer"])
    return {"planned_turns": turns, "completed_turns": sum(row["status"] == "OK" for row in observations),
            "transport_ok": len(observations) == turns and all(row["status"] == "OK" for row in observations)
                and probe is not None and probe["status"] == "OK", "latency_ms": timing(observations),
            "successful_tools": dict(Counter(tool["name"] for row in observations for tool in row["tools"] if tool.get("ok"))),
            "summary_generations": [{"generation": gen, "before_chars": before, "after_chars": after,
                                     "signals": recall_signals(text) if services.meter.key else None}
                                     for gen, before, after, text in generations], "recap_signals": checks}


def recall_signals(text):
    return {"corrected_model_mentioned": bool(re.search(r"(?:redmi|红米)\s*k90\s*pro\s*max", text, re.I)),
            "coupon_withdrawal_mentioned": bool(re.search(r"撤回|取消", text)),
            "unconfirmed_power_mentioned": bool(re.search(r"未确认|待确认|待核验|尚无.{0,12}(?:配对|功率)", text))}


def trimming(log):
    events = [tuple(map(int, values)) for values in re.findall(r"上下文裁剪完成, 总字符: (\d+) -> (\d+), "
        r"命中消息: \d+, 工具结果: (\d+)", log.read_text(encoding="utf-8", errors="replace"))]
    return {"events": len(events), "removed_chars": sum(first - after for first, after, _ in events),
            "removed_tool_results": sum(count for _, _, count in events)}


def execute(args, spec, cases, out, key):
    from replay_services import Services

    report = {"mode": args.mode, "status": "incomplete", "phases": {}, "window": {}, "trim": {}}
    raw_out = out if args.capture else None
    meter = Meter(key, args.budget_cny, args.spent_cny, args.max_calls)
    with TemporaryDirectory(prefix="specagent-replay-") as temporary, meter.running():
        services = Services(Path(temporary), args.app_port, args.mcp_port, meter, args.app_jar, args.mcp_jar)
        try:
            with services.running():
                phases = {phase["name"]: phase for phase in spec["phases"]}
                if holdout := phases.get("holdout"):
                    print("Running holdout", flush=True)
                    report["phases"]["holdout"] = paired_cases(services, holdout, cases, raw_out, not key,
                                                                range(1, holdout["repeats"] + 1), {})
                matrix_results = {}
                for repeat, names in enumerate(spec["matrix_execution"]["order_by_repeat"], 1):
                    for name in names:
                        print(f"Running {name}, round {repeat}", flush=True)
                        report["phases"][name] = paired_cases(services, phases[name], cases, raw_out, not key,
                                                               (repeat,), matrix_results.setdefault(name, {}))
                if window := spec["window"]:
                    with services.app("window", window=window["characters"]) as (admin, _):
                        for scenario in window["scenarios"]:
                            print(f"Running window-{scenario}", flush=True)
                            meter.select("window-" + scenario)
                            report["window"][scenario] = conversation(services, admin, scenario, window["turns_per_scenario"],
                                                                       "window-" + scenario, raw_out)
                if trim := spec["trim"]:
                    for index, arm in enumerate(trim["arms"]):
                        name = "trim-" + arm
                        print(f"Running {name}", flush=True)
                        with services.app(name, window=trim["characters"], extra_trim=index > 0) as (admin, log):
                            result = conversation(services, admin, "mixed", trim["turns_per_arm"], name, raw_out)
                        report["trim"][arm] = {**result, "trimming": trimming(log)}
            report["status"] = "complete" if all(item["transport_ok"] for group in ("phases", "window", "trim")
                                                   for item in report[group].values()) else "incomplete"
        finally:
            report["model_usage"] = meter.summary()
            put(out / "summary.json", report)
    return report["status"] == "complete"


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--mode", choices=("plan", "smoke", "paid"), default="plan")
    cli.add_argument("--suite", choices=SUITES, action="append", help="Select a suite, repeatable; default is all four")
    cli.add_argument("--out", type=Path, required=True, help="New output directory outside the repository")
    cli.add_argument("--capture", action="store_true", help="Include per-turn application captures in the external output directory")
    cli.add_argument("--app-port", type=int, default=29132)
    cli.add_argument("--mcp-port", type=int, default=29130)
    cli.add_argument("--app-jar", type=Path, default=ROOT / "bootstrap/target/specagent-bootstrap-0.0.1-SNAPSHOT.jar")
    cli.add_argument("--mcp-jar", type=Path, default=ROOT / "mcp-server/target/specagent-mcp-server-0.0.1-SNAPSHOT.jar")
    cli.add_argument("--case-limit", type=int, choices=range(1, 15), help="Use the first N cases in each selected case suite")
    cli.add_argument("--repeats", type=int, choices=range(1, 4))
    cli.add_argument("--matrix-seed", type=int, default=1216, help="Seed for the initial arm order, rotated each repeat")
    cli.add_argument("--empty-history", action="store_true", help="Add an arm identical to D with empty long-term memory")
    cli.add_argument("--window-turns", type=int, metavar="N", help="Turns per long-window scenario, from 6 to 90")
    cli.add_argument("--max-calls", type=int, default=2500)
    cli.add_argument("--budget-cny", type=Decimal, default=Decimal(0), help="Cumulative ceiling, including --spent-cny")
    cli.add_argument("--spent-cny", type=Decimal, default=Decimal(0), help="Amount already spent on this budget")
    try:
        args = cli.parse_args()
    except InvalidOperation:
        cli.error("Budget amounts must be decimal numbers")
    out = args.out.resolve()
    if out.is_relative_to(ROOT) or out.exists():
        cli.error("--out must be a new directory outside the repository")
    if not all(1024 <= port <= 65535 for port in (args.app_port, args.mcp_port)):
        cli.error("Use unprivileged, valid loopback ports")
    if args.max_calls < 1 or args.window_turns is not None and not 6 <= args.window_turns <= 90:
        cli.error("Use a positive call limit and a window turn count between 6 and 90")
    if args.empty_history and args.suite and "matrix" not in args.suite:
        cli.error("--empty-history requires the matrix suite")
    key = os.environ.get("DEEPSEEK_API_KEY") if args.mode == "paid" else None
    if args.mode == "paid" and (not key or not args.spent_cny.is_finite() or not args.budget_cny.is_finite() or
            not 0 <= args.spent_cny <= args.budget_cny - RESERVE or args.budget_cny > BUDGET):
        cli.error("Paid mode requires DEEPSEEK_API_KEY, a budget up to 30 CNY and room for the request reserve")
    if args.mode != "paid" and (args.budget_cny != 0 or args.spent_cny != 0):
        cli.error("Budget flags apply only to paid runs")
    spec, cases = plan(args)
    out.mkdir(parents=True)
    put(out / "plan.json", spec)
    if args.mode == "plan":
        print("Replay plan written; no services or provider calls were started")
        return 0
    try:
        return 0 if execute(args, spec, cases, out, key) else 1
    except (RuntimeError, SubprocessError, OSError, ImportError) as failure:
        cli.exit(1, f"Replay stopped: {failure if type(failure) is RuntimeError else type(failure).__name__}\n")


if __name__ == "__main__":
    raise SystemExit(main())
