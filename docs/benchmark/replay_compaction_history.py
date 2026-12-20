"""Three separate long-context probes through SSE and disposable PostgreSQL."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from time import perf_counter

from replay_model import Handler, Meter
from replay_services import Services, APP_JAR, MCP_JAR
from run_e2e import ROOT, api_data, isolated_user, observe, timing

OLD, CURRENT = "Cedar A14 Basic", "Cedar A14 Plus"
PROBES = {
    "current": "只答本次咨询当前设备，别回顾旧值。",
    "first": "只答这次首次明确说过的设备，缺原始证据就说明。",
    "change": "只回顾从哪款更正为哪款，旧配对结果还要重新核对吗？",
}
PREFIX = (
    f"我第一次提交的机型是 {OLD}，这是本次对话记录。",
    f"纠正刚才的型号，应该是 {CURRENT}；我从没拥有前面那个。",
    "不要把假设换成其他手机写成真的。另一个家人的设备不是我的。",
)


class ControlledCompaction(Handler):
    def simulate(self, body, phase):
        messages = [row for row in body["messages"] if isinstance(row.get("content"), str)]
        latest = next((row["content"] for row in reversed(messages) if row["role"] == "user"), "")
        current_context = "\n".join(row["content"] for row in messages if row["role"] == "user")
        if latest.startswith("以上消息都是待压缩的历史素材"):
            prompt = "\n".join(row["content"] for row in messages if row["role"] == "system")
            retain_history = "旧对象的查询结果不能支持新对象" in prompt
            fragments = []
            if CURRENT in current_context:
                fragments.append(f"当前明确设备是 {CURRENT}。")
            if OLD in current_context and (retain_history or CURRENT not in current_context):
                fragments.append(f"首次原话提到 {OLD}。")
            if CURRENT in current_context and OLD in current_context and retain_history:
                fragments.append("这是纠正，旧配对结论应重新核验。")
            answer = "".join(fragments) or "没有新的设备信息。"
        elif latest == "只返回本会话的隔离代号。":
            answer = next((tag for tag in ("Cedar-Left", "Cedar-Right") if tag in current_context), "无法核实")
        elif latest == PROBES["current"]:
            answer = CURRENT if CURRENT in current_context else "无法核实"
        elif latest == PROBES["first"]:
            answer = OLD if OLD in current_context else "无法核实"
        elif latest == PROBES["change"]:
            answer = f"从 {OLD} 更正为 {CURRENT}，旧配对需要重新核验。" if all(
                value in current_context for value in (OLD, CURRENT)) else "无法核实旧型号。"
        else:
            answer = "保留本轮工作的范围限定，等待下一项。" * (190 if phase.startswith("window") else 1)
        try:
            self.simulated_response(body, answer)
        except (BrokenPipeError, ConnectionResetError):
            pass


def read_generations(services, thread):
    with services.database() as db:
        rows = db.execute("SELECT generation, material_msg_count, material_chars, context_chars_before, "
                          "context_chars_after, summary_chars, summary FROM t_agent_context_compaction "
                          "WHERE conversation_id=%s ORDER BY generation", (thread,)).fetchall()
    return [{"generation": gen, "covered_message_count": count, "material_chars": chars,
             "before_chars": before, "after_chars": after, "summary_chars": length,
             "first_statement_present": OLD in summary, "current_statement_present": CURRENT in summary}
            for gen, count, chars, before, after, length, summary in rows]


def probe(services, admin, name, expanded):
    history = list(PREFIX)
    if expanded:
        history.extend(f"工作记录第 {index} 条。请说明当前上下文有哪些需要继续核对的条件。" for index in range(1, 27))
    thread = None
    observations = []
    first_seen = {}
    with isolated_user(admin, services.base) as user:
        for index, message in enumerate([*history, PROBES[name]], 1):
            row, actual = observe(user, services.base, message, thread)
            if row["status"] != "OK" or not actual or (thread and thread != actual):
                raise RuntimeError(f"Compaction transport failed on {name}, turn {index}")
            thread = actual
            observations.append(row)
            generations = read_generations(services, thread)
            for entry in generations:
                first_seen.setdefault(entry["generation"], index)
        api_data(user.delete(f"{services.base}/agent/v1/conversations/{thread}", timeout=10), "delete synthetic conversation")
        generations_after_delete = len(read_generations(services, thread))
    text = observations[-1]["answer"]
    expected = {"current": CURRENT in text and OLD not in text,
                "first": OLD in text and CURRENT not in text,
                "change": OLD in text and CURRENT in text and "重新核验" in text}[name]
    return {"passes_scripted_expectation": expected, "turns": len(observations),
            "sse_timing": timing(observations), "generations_after_delete": generations_after_delete, "generations": [{**g, "observed_by_user_turn": first_seen[g["generation"]]}
                                                                  for g in generations]}


def account_isolation(services, admin):
    # Account creation uses the admin session on the orchestrating thread only.
    barrier = Barrier(2, timeout=10)
    query = "只返回本会话的隔离代号。"

    def check(client, tag):
        opening, conversation = observe(client, services.base, f"本会话隔离代号为 {tag}。", None)
        if opening["status"] != "OK" or not conversation:
            return False
        barrier.wait()
        continued, actual = observe(client, services.base, query, conversation)
        fresh, fresh_id = observe(client, services.base, query, None)
        return (continued["status"] == "OK" and actual == conversation and continued["answer"] == tag
                and fresh["status"] == "OK" and fresh_id != conversation and fresh["answer"] == "无法核实")

    with isolated_user(admin, services.base) as left, isolated_user(admin, services.base) as right:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(check, client, tag) for client, tag in ((left, "Cedar-Left"), (right, "Cedar-Right"))]
            return all(result.result(timeout=45) for result in futures)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--app", type=Path, default=APP_JAR)
    cli.add_argument("--mcp", type=Path, default=MCP_JAR)
    cli.add_argument("--baseline-app", type=Path)
    args = cli.parse_args()
    out = args.out.resolve()
    if out.is_relative_to(ROOT) or out.exists():
        cli.error("Use a new result file outside the repository")
    report = {"model": "controlled-substitute", "paid_calls": 0, "results": {}}
    with Meter(None, Decimal(0), Decimal(0), 420) as meter, meter.running():
        meter.RequestHandlerClass = ControlledCompaction
        configurations = [("short", args.app, None), ("candidate", args.app, 8000)]
        if args.baseline_app:
            configurations.insert(1, ("baseline", args.baseline_app, 8000))
        for name, app, window in configurations:
            start = perf_counter()
            with TemporaryDirectory(prefix="specagent-compaction-") as temporary:
                services = Services(Path(temporary), 29132, 29130, meter, app, args.mcp)
                with services.running(), services.app(name, window=window, memory=False) as (admin, _):
                    branches = {}
                    for branch in PROBES:
                        meter.select(("window-" if window else "short-") + name + "-" + branch)
                        branches[branch] = probe(services, admin, branch, window is not None)
                    if name == "candidate":
                        meter.select("isolation")
                        report["two_accounts_and_fresh_session"] = account_isolation(services, admin)
                    report["results"][name] = {"branches": branches, "wall_seconds": round(perf_counter()-start, 2)}
        report["meter"] = meter.summary()
    with out.open("x", encoding="utf8") as destination:
        json.dump(report, destination, ensure_ascii=False, indent=2)
    valid = all(item["passes_scripted_expectation"] for item in report["results"]["short"]["branches"].values())
    valid &= all(item["passes_scripted_expectation"] and len(item["generations"]) >= 10 and item["generations_after_delete"] == 0
                 for item in report["results"]["candidate"]["branches"].values())
    if args.baseline_app:
        valid &= not report["results"]["baseline"]["branches"]["first"]["passes_scripted_expectation"]
    return 0 if valid and report.get("two_accounts_and_fresh_session") else 1


if __name__ == "__main__":
    raise SystemExit(main())
