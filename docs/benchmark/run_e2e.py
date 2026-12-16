"""Capture local Agent SSE tests; final fact and citation scores require human review."""

import argparse
from contextlib import contextmanager, nullcontext
import csv
from getpass import getpass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
from secrets import randbelow, token_hex, token_urlsafe
from statistics import median, quantiles
import time

import requests


DATA = Path(__file__).resolve().parent / "eval_dataset_50.json"
ROOT = DATA.parents[2]
MAX_CALLS = 65
METRICS = ("clarify_ok", "tool_match", "fact_pass", "citation_ok", "power_misattributed")


def ms(start):
    return round((time.perf_counter() - start) * 1000, 3)


def events(response):
    kind, data = "message", []
    for line in response.iter_lines(chunk_size=1, decode_unicode=True):
        if not line:
            if data:
                raw = "\n".join(data)
                if kind == "done" and raw == "[DONE]":
                    yield kind, {}
                else:
                    yield kind, json.loads(raw)
            kind, data = "message", []
        elif line.startswith("event:"):
            kind = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].strip())


def observe(session, base, question, conversation):
    started = time.perf_counter()
    result = {"status": "FAILED", "sse_first_event_ms": None, "sse_first_progress_ms": None,
              "sse_first_text_ms": None, "answer": "", "tools": [], "notes": "",
              "task_id": None, "conversation_id": conversation, "unexpected_confirmation": False,
              "conversation_observed": False,
              "sources": [], "skill_loads": [], "total_ms": None, "finish_status": None,
              "done_observed": False, "failure_kind": None}
    tools = {}
    sources = {}
    skill_loads = {}
    params = {"question": question}
    if conversation:
        params["conversationId"] = conversation
    try:
        with session.get(base + "/agent/v1/chat", params=params, stream=True,
                         timeout=(5, 100), allow_redirects=False) as response:
            if response.status_code != 200 or "text/event-stream" not in response.headers.get("Content-Type", ""):
                result["notes"] = f"HTTP {response.status_code} or wrong response type"
                result["failure_kind"] = "http_or_content_type"
                return result, conversation
            response.encoding = "utf-8"
            finished = False
            for kind, payload in events(response):
                event_ms = ms(started)
                if result["sse_first_event_ms"] is None:
                    result["sse_first_event_ms"] = event_ms
                    result["first_event_type"] = kind
                if kind == "done":
                    result["done_observed"] = True
                    if finished and result["answer"].strip():
                        result["status"] = "OK"
                    break
                if not isinstance(payload, dict):
                    continue
                if kind == "meta":
                    conversation = payload.get("conversationId", conversation)
                    result["conversation_id"] = conversation
                    result["conversation_observed"] = bool(payload.get("conversationId"))
                    result["task_id"] = payload.get("taskId")
                if kind in ("hint", "message", "block") and result["sse_first_progress_ms"] is None:
                    result["sse_first_progress_ms"] = event_ms
                if kind == "message" and payload.get("type") == "answer":
                    delta = payload.get("delta") or ""
                    if delta.strip() and result["sse_first_text_ms"] is None:
                        result["sse_first_text_ms"] = event_ms
                    result["answer"] += delta
                if kind == "block" and payload.get("kind") == "tool":
                    key = payload.get("toolCallId")
                    if key:
                        item = tools.setdefault(key, {"tool_call_id": key})
                        item.update({field: payload[field] for field in ("name", "status", "ok", "durationMs",
                                     "durationSource", "callIndex", "batchId") if payload.get(field) is not None})
                        if payload.get("ok") is True and isinstance(payload.get("sources"), list):
                            item["source_urls"] = [source["url"] for source in payload["sources"]
                                                   if isinstance(source, dict) and isinstance(source.get("url"), str)]
                        evidence = payload.get("catalogueEvidence")
                        if payload.get("ok") is True and isinstance(evidence, dict):
                            allowed = ("level", "phone", "accessory", "phoneVersion", "accessoryVersion")
                            item["charging_evidence"] = {key: evidence[key] for key in allowed
                                                         if isinstance(evidence.get(key), str)}
                            if isinstance(evidence.get("phone"), str) and isinstance(evidence.get("accessory"), str):
                                item["arguments"] = {"model": evidence["phone"], "accessory": evidence["accessory"]}
                                item["arguments_source"] = "matched_public_catalogue"
                        if payload.get("name") == "load_skill" and payload.get("ok") is True:
                            material = payload.get("result") or ""
                            digest = payload.get("loadedSkillBodySha256")
                            if isinstance(digest, str) and re.fullmatch(r"[a-f0-9]{64}", digest):
                                skill_loads[key] = {"tool_call_id": key, "scope": "full_skill_body",
                                                    "material_sha256": digest}
                            elif material:
                                skill_loads.setdefault(key, {"tool_call_id": key, "scope": "visible_tool_preview",
                                                            "material_sha256": sha256(material.encode()).hexdigest()})
                    for source in (payload.get("sources") or []) if payload.get("ok") is True else []:
                        if isinstance(source, dict) and isinstance(source.get("url"), str):
                            sources.setdefault(source["url"], source)
                if kind == "finish":
                    result["finish_status"] = payload.get("messageStatus")
                    finished = payload.get("messageStatus") in ("NORMAL", None)
                if kind == "confirm":
                    result["unexpected_confirmation"] = True
                    result["notes"] = "Unexpected write confirmation for a read-only case"
                    result["failure_kind"] = "unexpected_confirmation"
                    break
            if result["status"] != "OK" and not result["notes"]:
                result["notes"] = "Completed answer not observed"
                result["failure_kind"] = "partial_answer" if result["answer"].strip() else "no_completed_answer"
    except (requests.RequestException, ValueError) as error:
        result["notes"] = type(error).__name__
        result["failure_kind"] = "timeout" if isinstance(error, requests.Timeout) else "stream_error"
    finally:
        result["total_ms"] = ms(started)
        result["tools"] = list(tools.values())
        result["sources"] = list(sources.values())
        result["skill_loads"] = list(skill_loads.values())
    return result, conversation


def api_data(response, operation):
    response.raise_for_status()
    result = response.json()
    if result.get("code") != "0":
        raise RuntimeError(f"SpecAgent {operation} failed (code {result.get('code')})")
    return result.get("data")


def login(session, base, username, password):
    response = session.post(base + "/auth/login", json={"username": username, "password": password},
                            timeout=10, allow_redirects=False)
    token = (api_data(response, "login") or {}).get("token")
    if not token:
        raise RuntimeError("SpecAgent login did not return a token")
    session.headers.update({"Authorization": token})


def loaded_skill_records(session, base):
    response = session.get(base + "/agent-skills", params={"current": 1, "size": 100},
                           timeout=10, allow_redirects=False)
    page = api_data(response, "read skill configuration")
    codes = {"store_charging_compatibility", "store_charging_troubleshooting"}
    result = {}
    for row in page["records"]:
        if row["skillCode"] in codes:
            response = session.get(base + "/agent-skills/" + str(row["id"]), timeout=10, allow_redirects=False)
            item = api_data(response, "read skill content")
            result[item["skillCode"]] = {"enabled": item["enabled"],
                                          "sha256": sha256(item["content"].encode()).hexdigest()}
    return {code: result.get(code) for code in sorted(codes)}


def preflight(session, base, cases, dataset):
    settings = api_data(session.get(base + "/system/settings", timeout=10, allow_redirects=False), "read settings")
    engine = settings["engine"]["type"]
    report = {"engine": engine, "preflight": "unready", "dataset_sha256": sha256(dataset).hexdigest(),
              "catalogue_input_sha256": sha256((ROOT / "resources/store-catalog/records.json").read_bytes()).hexdigest()}
    try:
        report["source_head"] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                                        stderr=subprocess.DEVNULL, text=True, timeout=5).strip()
        delta = subprocess.check_output(["git", "diff", "--binary", "HEAD"], cwd=ROOT, stderr=subprocess.DEVNULL,
                                        timeout=10)
        report["tracked_worktree_diff_sha256"] = sha256(delta).hexdigest()
    except (OSError, subprocess.SubprocessError):
        report["source_head"] = None
    if engine != "agent" or settings["agent"] is None:
        report["reason"] = "agent_controller_not_selected"
        return report
    meta = api_data(session.get(base + "/agent/v1/meta", timeout=10, allow_redirects=False), "read Agent meta")
    active = sorted(meta.get("mcpToolIds", ()))
    required = sorted({tool for case in cases for turn in case["turns"] for tool in turn["expected_mcp_tools"]
                       if tool.startswith("store_")})
    missing = sorted(set(required) - set(active))
    agent = settings["agent"]
    report.update(agent_model_configured=agent["chat"], long_term_enabled=agent["memory"]["longTermEnabled"],
                  mcp_required=required, mcp_registered=active, mcp_missing=missing,
                  skill_records=loaded_skill_records(session, base), live_model_probe=False)
    if missing:
        report["reason"] = "required_mcp_tools_missing"
    else:
        report["preflight"] = "ready"
    return report


@contextmanager
def conflicting_memory(port, user_id, username):
    import psycopg

    memory_id = str(8_000_000_000_000_000_000 + randbelow(1_000_000_000_000_000_000))
    with psycopg.connect(host="127.0.0.1", port=port, dbname="specagent_eval",
                         autocommit=True, connect_timeout=5) as conn:
        found = conn.execute("SELECT 1 FROM t_user WHERE id=%s AND username=%s",
                             (user_id, username)).fetchone()
        if not found:
            raise RuntimeError("Disposable PostgreSQL does not contain the user created by this run")
        conn.execute("INSERT INTO t_agent_memory(id,user_id,content,source_type) VALUES(%s,%s,%s,%s)",
                     (memory_id, user_id, "用户以前常用 Xiaomi 17 Pro。", "BACKGROUND"))
        try:
            yield
        finally:
            conn.execute("DELETE FROM t_agent_memory WHERE id=%s AND user_id=%s", (memory_id, user_id))


@contextmanager
def isolated_user(admin, base, memory_port=None, *, on_create=None):
    username = "eval_" + token_hex(9)
    password = token_urlsafe(24)
    response = admin.post(base + "/users", json={"username": username, "password": password, "role": "user"},
                          timeout=10, allow_redirects=False)
    user_id = api_data(response, "create evaluation user")
    if not isinstance(user_id, str) or not user_id.isdecimal():
        raise RuntimeError(f"SpecAgent did not return an ID for evaluation user {username}")
    try:
        if on_create is not None:
            on_create(user_id)
        memory = conflicting_memory(memory_port, user_id, username) if memory_port else nullcontext()
        with memory, requests.Session() as session:
            session.trust_env = False
            login(session, base, username, password)
            yield session
    finally:
        response = admin.delete(base + "/users/" + user_id, timeout=10, allow_redirects=False)
        api_data(response, f"remove evaluation user {username}")


def timing(rows):
    result = {}
    for name in ("sse_first_event_ms", "sse_first_progress_ms", "sse_first_text_ms", "total_ms"):
        values = [row[name] for row in rows if row[name] is not None]
        result[name] = {"n": len(values), "p50": median(values) if values else None,
                        "p95": quantiles(values, n=20, method="inclusive")[18] if len(values) > 1 else None}
    return result


def summarize(rows):
    completed = [row for row in rows if row["status"] == "OK"]
    return {"rows": len(rows), "ok": sum(row["status"] == "OK" for row in rows),
            "status_counts": {status: sum(row["status"] == status for row in rows)
                              for status in ("OK", "FAILED", "SKIPPED", "NOT_RUN")},
            "timing_by_observed_tool_calls": {"0-1": timing([r for r in completed if r["tool_count"] <= 1]),
                                              "2+": timing([r for r in completed if r["tool_count"] >= 2])},
            "timing_by_category": {key: timing([r for r in completed if r["category"] == key])
                                   for key in sorted({r["category"] for r in rows})}}


def blank_row(case, turn, note):
    return {"case_id": case["case_id"], "category": case["category"], "turn_index": turn["turn_index"],
            "status": "NOT_RUN", **dict.fromkeys(METRICS),
            "risk": int(case["power_misattribution_risk"]), "tool_count": 0, "tools": None,
            "local_mcp_tool_ms": None,
            "sse_first_event_ms": None, "sse_first_progress_ms": None, "sse_first_text_ms": None,
            "first_event_type": None, "total_ms": None, "notes": note}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--port", type=int, default=29090)
    parser.add_argument("--dataset", type=Path, default=DATA)
    parser.add_argument("--username", default="admin")
    parser.add_argument("--case", action="append", metavar="ID", help="Run selected cases only (repeatable)")
    parser.add_argument("--clarifications", action="store_true", help="Run only the 10 two-turn clarification cases")
    parser.add_argument("--isolate-users", action="store_true",
                        help="Create and remove a fresh local user per case, using the supplied admin login")
    parser.add_argument("--record-skill-state", action="store_true")
    parser.add_argument("--preflight-only", action="store_true",
                        help="Inspect the local engine, MCP registrations, model configuration and Skill hashes")
    parser.add_argument("--require-preflight", action="store_true",
                        help="Abort the capture if the Agent mode or required catalogue tools are unavailable")
    parser.add_argument("--conflicting-memory-pg-port", type=int,
                        help="Seed an older phone for each new user in disposable local DB specagent_eval")
    parser.add_argument("--skip-warmup", action="store_true", help="Use after warm-up in a prior capture")
    parser.add_argument("--unavailable", action="store_true", help="Write a clearly unscored roster without making requests")
    args = parser.parse_args()
    if args.unavailable and (args.preflight_only or args.require_preflight):
        parser.error("offline roster mode cannot query the live preflight endpoints")
    if args.conflicting_memory_pg_port and (not args.isolate_users or not 1 <= args.conflicting_memory_pg_port <= 65535):
        parser.error("conflicting-memory takes a valid local PostgreSQL port and requires --isolate-users")
    dataset = args.dataset.read_bytes()
    cases = json.loads(dataset)
    if args.case:
        unknown = set(args.case) - {case["case_id"] for case in cases}
        if unknown:
            parser.error("unknown cases: " + ", ".join(sorted(unknown)))
        cases = [case for case in cases if case["case_id"] in args.case]
    if args.clarifications:
        cases = [case for case in cases if case["category"] == "multi_turn_clarify"]
    if not cases:
        parser.error("no cases selected")
    args.out.mkdir(parents=True, exist_ok=True)
    for name in ("e2e_eval_results.csv", "e2e_summary.json", "e2e_local_raw.jsonl", "preflight.json"):
        if (args.out / name).exists():
            parser.error("use a fresh --out directory for each run")
    rows = [blank_row(case, turn, "Model service not available") for case in cases for turn in case["turns"]]
    skill_records = None
    agent_settings = None
    seeded_cases = 0
    if not args.unavailable:
        base = f"http://127.0.0.1:{args.port}/api/specagent"
        session = requests.Session()
        session.trust_env = False
        password = os.environ.get("STORE_AGENT_EVAL_PASSWORD") or getpass("Local SpecAgent password: ")
        login(session, base, args.username, password)
        if args.preflight_only or args.require_preflight:
            ready = preflight(session, base, cases, dataset)
            with (args.out / "preflight.json").open("x", encoding="utf-8") as output:
                json.dump(ready, output, ensure_ascii=False, indent=2)
            if ready["preflight"] != "ready":
                parser.exit(2, f"Local evaluation preflight failed: {ready['reason']}\n")
            if args.preflight_only:
                return
        if args.record_skill_state:
            skill_records = loaded_skill_records(session, base)
            response = session.get(base + "/system/settings", timeout=10, allow_redirects=False)
            agent = api_data(response, "read agent settings")["agent"]
            agent_settings = {"chat": agent["chat"], "long_term_enabled": agent["memory"]["longTermEnabled"]}
        calls = 0
        consecutive_failures = 0
        index = 0
        with (args.out / "e2e_local_raw.jsonl").open("x", encoding="utf-8") as raw:
            warmup = () if args.skip_warmup else ("小米商城优惠券能叠加吗？", "红米K90的典型电池容量是多少？")
            for query in warmup:
                calls += 1
                scope = isolated_user(session, base) if args.isolate_users else nullcontext(session)
                with scope as account:
                    result, _ = observe(account, base, query, None)
                raw.write(json.dumps({"case_id": "WARMUP", "turn": calls, **result},
                                     ensure_ascii=False) + "\n")
                raw.flush()
                consecutive_failures = 0 if result["status"] == "OK" else consecutive_failures + 1
            for case in cases:
                conversation = None
                previous_ok = True
                if calls >= MAX_CALLS or consecutive_failures >= 3:
                    for row in rows[index:]:
                        row["notes"] = "Run stopped after consecutive failures or the request cap"
                    break
                scope = (isolated_user(session, base, args.conflicting_memory_pg_port)
                         if args.isolate_users else nullcontext(session))
                with scope as account:
                    seeded_cases += int(bool(args.conflicting_memory_pg_port))
                    for turn in case["turns"]:
                        row = rows[index]
                        index += 1
                        if calls >= MAX_CALLS or consecutive_failures >= 3:
                            row["notes"] = "Run stopped after consecutive failures or the request cap"
                            continue
                        if turn["turn_index"] > 1 and (not previous_ok or not conversation):
                            row.update(status="SKIPPED", notes="Previous turn did not complete with a conversation ID")
                            continue
                        calls += 1
                        result, conversation = observe(account, base, turn["user_query"], conversation)
                        previous_ok = result["status"] == "OK"
                        raw.write(json.dumps({"case_id": row["case_id"], "turn": row["turn_index"],
                                             **result}, ensure_ascii=False) + "\n")
                        raw.flush()
                        consecutive_failures = 0 if result["status"] == "OK" else consecutive_failures + 1
                        tool_calls = result["tools"]
                        row.update({field: result.get(field) for field in (
                            "status", "sse_first_event_ms", "sse_first_progress_ms", "sse_first_text_ms",
                            "first_event_type", "total_ms", "notes")})
                        row["tool_count"] = len(tool_calls)
                        row["tools"] = json.dumps(tool_calls, ensure_ascii=False)
                        row["local_mcp_tool_ms"] = "|".join(str(t["durationMs"]) for t in tool_calls
                            if str(t.get("name", "")).startswith("store_") and t.get("durationSource") == "tool"
                            and t.get("durationMs") is not None) or None
                        print(row["case_id"], row["turn_index"], row["status"], flush=True)
    with (args.out / "e2e_eval_results.csv").open("x", newline="", encoding="utf-8-sig") as output:
        writer = csv.DictWriter(output, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    summary = summarize(rows)
    summary["dataset_sha256"] = sha256(dataset).hexdigest()
    summary["skill_records"] = skill_records
    summary["agent_settings"] = agent_settings
    summary["cases_with_conflicting_memory"] = seeded_cases
    summary["user_isolation"] = "not_run" if args.unavailable else "per_case" if args.isolate_users else "shared"
    (args.out / "e2e_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
