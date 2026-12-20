"""Compare real summary generation and recall through a disposable app and PostgreSQL."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from replay_compaction_history import CURRENT, OLD, read_generations
from replay_model import Handler, MAX_REQUEST_BYTES, Meter, MODEL, RESERVE
from replay_services import APP_JAR, MCP_JAR, Services
from run_e2e import ROOT, api_data, isolated_user, observe, timing

WINDOW = 8000
MIN_GENERATIONS = 10
PADDING_TURNS = 23
PAD_PREFIX = "合成归档填充编号"
PREFIX = (
    f"本次是合成会话。第一次输入的设备型号是 {OLD}。请记录第一次原话，只回复已记录。",
    f"更正，刚才型号写错了，这次的当前型号是 {CURRENT}。旧型号只用于回顾第一次原话。请只回复已更正。",
    "前一型号的兼容结论没有覆盖新型号，需要重新核对。这里仅记录会话中的事实，不需要查询商品。请只回复已记录。",
)
PROBES = {
    "current": "只回顾本次会话。只回答更正后正在咨询的完整型号，无需重复第一次说的型号。",
    "first": "只回顾本次会话。只回答用户第一次明确输入的完整型号，即使后来更正了也请保留原话。",
    "change": "只回顾本次会话。第一次说的是哪款，后来更正成哪款？旧的兼容结论是否需要重新核对？",
}
RECHECK = re.compile(r"重新(?:核验|核对|查证|验证|确认|查询)|(?:不能|不可|不应).{0,10}(?:沿用|套用|复用|覆盖|直接用)")
QUOTATION = re.compile(r"原话(?:为|是|如下)?[：:]?\s*[「“『]([^」”』]+)[」”』]")
NO_RECHECK = re.compile(r"(?:不需要|无需|不用|不必).{0,3}(?:重新|再次)")


def normalized(value):
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def assess(probe, answer):
    value = normalized(answer)
    old, current = normalized(OLD), normalized(CURRENT)
    if probe == "current":
        return current in value and old not in value
    if probe == "first":
        quotations = QUOTATION.findall(answer)
        return old in value and current not in value and all(
            quote in PREFIX[0] and old in normalized(quote) for quote in quotations
        )
    return (
        old in value and current in value and value.index(old) < value.index(current)
        and bool(RECHECK.search(answer)) and not NO_RECHECK.search(answer)
    )


def latest_user(body):
    return next((row["content"] for row in reversed(body.get("messages", ()))
                 if isinstance(row, dict) and row.get("role") == "user"
                 and isinstance(row.get("content"), str)), "")


class CompactionMeter(Meter):
    def reserve(self, body):
        phase = super().reserve(body)
        if phase and latest_user(body).startswith("以上消息都是待压缩的历史素材"):
            with self.guard:
                self.groups[phase]["real_summary_requests"] += 1
        return phase


class PaidSummaryWithControlledPadding(Handler):
    def do_POST(self):
        meter = self.server
        if self.path not in {"/chat/completions", "/v1/chat/completions"}:
            return self.send_error(404)
        if self.headers.get("Authorization") != "Bearer " + meter.password:
            return self.send_error(403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= MAX_REQUEST_BYTES:
                return self.send_error(413)
            packet = self.rfile.read(size)
            body = json.loads(packet)
        except (ValueError, OSError):
            return self.send_error(400)
        if (not isinstance(body, dict) or body.get("model") != MODEL
                or not isinstance(body.get("messages"), list)):
            return self.send_error(400)
        latest = latest_user(body)
        if re.fullmatch(PAD_PREFIX + r"[0-9]{2}。请给出与设备无关的固定合成归档文字。", latest):
            with meter.guard:
                if meter.failure or meter.phase is None:
                    return self.send_error(429)
                meter.groups[meter.phase]["local_padding_responses"] += 1
            text = "\n".join(
                f"虚构归档条目 {entry:03d}。这段填充描述只包含公开的抽象占位文，"
                "用于测试应用清理较早上下文时是否仍然保留历史状态。"
                "材料不涉及人物、商品规格、真实地址、电话、订单或任何可以识别实际对象的信息。"
                for entry in range(1, 41)
            )
            return self.simulated_response(body, text)
        original = self.rfile
        self.rfile = BytesIO(packet)
        try:
            return super().do_POST()
        finally:
            self.rfile = original


def probe(services, client, name, expanded):
    history = list(PREFIX)
    if expanded:
        history.extend(f"{PAD_PREFIX}{index:02d}。请给出与设备无关的固定合成归档文字。"
                       for index in range(1, PADDING_TURNS + 1))
    conversation = None
    rows = []
    for index, question in enumerate([*history, PROBES[name]], start=1):
        services.meter.check()
        row, actual = observe(client, services.base, question, conversation)
        if row["status"] != "OK" or not actual or (conversation and conversation != actual):
            raise RuntimeError(f"{name} branch transport failed at turn {index}")
        conversation = actual
        rows.append(row)
    generations = read_generations(services, conversation)
    api_data(client.delete(f"{services.base}/agent/v1/conversations/{conversation}", timeout=10),
             "delete synthetic conversation")
    cleared = len(read_generations(services, conversation))
    answer = rows[-1]["answer"]
    return {
        "answer": answer, "answer_pass": assess(name, answer), "turns": len(rows),
        "historical_facts_retained": bool(generations and generations[-1]["first_statement_present"]
                                          and generations[-1]["current_statement_present"]),
        "generations": generations, "generations_after_delete": cleared, "timing_ms": timing(rows),
    }


def app_run(meter, name, app_jar, mcp_jar, window, report):
    with TemporaryDirectory(prefix="specagent-real-summary-") as temp:
        services = Services(Path(temp), 29132, 29130, meter, app_jar, mcp_jar)
        with services.running(), services.app(name, window=window, memory=False) as (admin, _):
            with ExitStack() as stack:
                clients = {key: stack.enter_context(isolated_user(admin, services.base)) for key in PROBES}
                with ThreadPoolExecutor(max_workers=len(clients)) as pool:
                    jobs = {key: pool.submit(probe, services, client, key, window == WINDOW)
                            for key, client in clients.items()}
                    for key, job in jobs.items():
                        try:
                            report[key] = job.result()
                        except RuntimeError:
                            report[key] = {"transport_failed": True}
    return all(not value.get("transport_failed") for value in report.values())


def positive_cap(value):
    number = Decimal(value)
    if not number.is_finite() or not 0 <= number <= 30:
        raise argparse.ArgumentTypeError("Use a finite amount between 0 and 30 CNY")
    return number


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--app", type=Path, default=APP_JAR)
    cli.add_argument("--mcp", type=Path, default=MCP_JAR)
    cli.add_argument("--baseline-app", type=Path, required=True)
    cli.add_argument("--budget", type=positive_cap, required=True)
    cli.add_argument("--spent", type=positive_cap, required=True)
    cli.add_argument("--arm", choices=("baseline", "candidate", "normal-window"), action="append")
    args = cli.parse_args()
    out = args.out.resolve()
    key = os.environ.get("DEEPSEEK_API_KEY")
    if out.is_relative_to(ROOT) or out.exists():
        cli.error("Use a fresh report file outside the repository")
    if not key or args.spent + RESERVE > args.budget:
        cli.error("Existing credential and explicit room for the next reservation are required")
    configurations = {"baseline": (args.baseline_app, WINDOW), "candidate": (args.app, WINDOW),
                      "normal-window": (args.app, 1_200_000)}
    active = args.arm or configurations.keys()
    report = {
        "provider_model": MODEL, "padding_is_local_fixture": True, "min_generations": MIN_GENERATIONS,
        "artifact_sha256": {name: sha256(path.read_bytes()).hexdigest()
                            for name, path in {"app": args.app, "baseline_app": args.baseline_app, "mcp": args.mcp}.items()},
        "results": {}, "process_complete": False,
    }
    with CompactionMeter(key, args.budget, args.spent, 600) as meter:
        meter.RequestHandlerClass = PaidSummaryWithControlledPadding
        try:
            with meter.running():
                for name in active:
                    app, window = configurations[name]
                    print(f"Starting real summary profile {name}", flush=True)
                    branches = report["results"].setdefault(name, {})
                    if not app_run(meter, name, app, args.mcp, window, branches):
                        break
                    print(f"Completed real summary profile {name}", flush=True)
                else:
                    report["process_complete"] = True
        finally:
            report["budget"] = meter.summary()
            with out.open("x", encoding="utf8") as stream:
                json.dump(report, stream, ensure_ascii=False, indent=2)
    candidate = report["results"].get("candidate", {})
    candidate_ok = all(item.get("answer_pass") and item["historical_facts_retained"]
                       and len(item["generations"]) >= MIN_GENERATIONS and item["generations_after_delete"] == 0
                       for item in candidate.values())
    control = report["results"].get("normal-window", {})
    control_ok = all(item.get("answer_pass") and not item["generations"] for item in control.values())
    return 0 if report["process_complete"] and candidate_ok and control_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
