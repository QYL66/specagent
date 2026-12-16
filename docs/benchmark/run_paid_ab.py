"""Replay a fixed public catalogue fixture on the paid DeepSeek Flash API."""

import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import random
from statistics import median
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

from consultation_cost import measure

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MODEL = "deepseek-flash"
MAX_OUTPUT = 512
MAX_BODY = 12000
BUDGET = Decimal("30")
# Reserve the documented full 1M context at peak for any single call with unknown usage.
UNKNOWN_RESERVE = Decimal("2.004096")
BEIJING = timezone(timedelta(hours=8))
ENDPOINT = "https://api.deepseek.com/chat/completions"
PRICE_SOURCE = "https://api-docs.deepseek.com/zh-cn/quick_start/pricing/"
PRICE = {"peak": ("2", "0.04", "0", "8"), "off_peak": ("1", "0.02", "0", "4")}
SEED = 1215
REPEATS = 3

# At least one non-gold result per case. Use only the public repository fixture.
DISTRACTORS = {
    "SP-01": ("redmi-k90-pro-max", "redmi-k80-pro"),
    "SP-05": ("xiaomi-17-pro", "xiaomi-17"),
    "CP-01": ("redmi-k80-pro",),
    "AS-01": ("price-protection", "aftersale"),
    "AS-02": ("coupon", "aftersale"),
    "AS-04": ("aftersale", "price-protection"),
}
MAIN_SYSTEM = (
    "你是商城咨询助手。只依据知识工具返回的资料用简体中文直接回答用户。"
    "核对型号、口径和适用条件。精确引用本次资料中与结论对应的官方网址。"
    "材料不足就说明待核实，不作账户、资格、维修时效等保证。"
)
SYNTHESIS_SYSTEM = (
    "你是商城知识检索工具的答案合成器。基于检索片段整理出供主助手使用的简短答案。"
    "保留与问题相关的对象、型号、数值、适用条件和对应官方链接。"
    "忽略无关记录，不能补充材料里没有的事实。"
)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8")


def put(path, value):
    path.write_bytes(json_bytes(value) + b"\n")


def append(path, value):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(value, ensure_ascii=False) + "\n")


def load_fixture():
    catalog_path = ROOT / "resources/store-catalog/records.json"
    dataset_path = HERE / "eval_dataset_50.json"
    catalog = {record["id"]: record for record in json.loads(catalog_path.read_bytes())}
    dataset = {case["case_id"]: case for case in json.loads(dataset_path.read_bytes())}
    rng = random.Random(SEED)
    fixture = []
    for case_id, distractors in DISTRACTORS.items():
        case = dataset[case_id]
        ids = [*case["retrieval_ground_truth"]["gold_doc_ids"], *distractors]
        rng.shuffle(ids)
        documents = []
        for record_id in ids:
            record = catalog[record_id]
            source = record["source_url"]
            parts = urlsplit(source)
            assert parts.scheme == "https" and (parts.netloc == "mi.com" or parts.netloc.endswith(".mi.com"))
            assert not parts.query and not parts.fragment
            fields = record["details"]["fields"]
            body = "\n".join([record["name"], f"核验日期：{record['checked_on']}",
                              *(f"{key}：{value}" for key, value in fields.items())])
            assert len(body) <= 1200
            documents.append({"id": record_id, "body": body, "source": source})
        fixture.append({"case_id": case_id, "question": case["turns"][0]["user_query"],
                        "ground_truth": case["answer_ground_truth"], "documents": documents})
    return fixture, {path.name: sha256(path.read_bytes()).hexdigest() for path in (catalog_path, dataset_path)}


def contexts(documents):
    raw = "\n\n".join(f"<content>\n{doc['body']}\n来源：{doc['source']}\n</content>" for doc in documents)
    pieces = ["以下是本次检索片段。仅据片段支持的对象、条件和范围作答。"
              "资料中出现某个数值，不能保证该值适用于当前型号或端口。"]
    for index, doc in enumerate(documents, 1):
        fingerprint = sha256(f"{doc['body']}\n来源：{doc['source']}".encode()).hexdigest()
        pieces.append(f"【片段 {index}】 内容 SHA-256 {fingerprint}\n{doc['body']}\n来源：[见公开出处]\n"
                      f"公开出处：{doc['source']}")
    return raw, "\n\n".join(pieces)


def make_body(system, question, context):
    data = json_bytes({
        "model": MODEL, "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": f"问题：{question}\n\n资料：\n{context}"},
        ],
        "max_tokens": MAX_OUTPUT, "temperature": 0, "thinking": {"type": "disabled"},
        "stream": True, "stream_options": {"include_usage": True},
    })
    if len(data) > MAX_BODY:
        raise ValueError("experiment prompt exceeds the frozen request limit")
    return data


def normalize_usage(receipt, *, max_output=MAX_OUTPUT):
    if not receipt:
        return None
    try:
        result = dict(uncached_input=receipt["prompt_cache_miss_tokens"],
                      cache_read=receipt["prompt_cache_hit_tokens"],
                      cache_write=0, output=receipt["completion_tokens"])
        assert all(type(value) is int and value >= 0 for value in result.values())
        assert result["uncached_input"] + result["cache_read"] == receipt["prompt_tokens"]
        assert receipt["prompt_tokens"] + result["output"] == receipt["total_tokens"]
        assert result["output"] <= max_output
        return result
    except (AssertionError, KeyError, TypeError):
        return None


def time_band(timestamp):
    # The dated run is on a non-holiday. For any other date record a conservative peak estimate
    # for weekday peak hours without claiming to know that date's holiday schedule.
    hour = timestamp.hour
    return "peak" if timestamp.weekday() < 5 and (9 <= hour < 12 or 14 <= hour < 18) else "off_peak"


class Experiment:
    def __init__(self, out, key):
        self.out = out
        self.opener = build_opener(NoRedirect(), ProxyHandler({}))
        self.key = key
        self.calls = []
        self.reserved = Decimal(0)
        self.rates = {}

    def call(self, attempt, operation, system, question, context):
        if self.reserved + UNKNOWN_RESERVE > BUDGET:
            raise RuntimeError("budget stop before another request")
        data = make_body(system, question, context)
        request = Request(ENDPOINT, data, {"Authorization": "Bearer " + self.key,
                                           "Content-Type": "application/json", "Accept": "text/event-stream"})
        timestamp = datetime.now(BEIJING)
        start = time.monotonic()
        local_id = str(uuid4())
        chunks = []
        provider_id = served_model = finish = receipt = first_ms = error = None
        done = False
        try:
            with self.opener.open(request, timeout=35) as response:
                if response.headers.get_content_type() != "text/event-stream":
                    raise ValueError("unexpected response content type")
                for line in response:
                    if time.monotonic() - start > 70:
                        raise TimeoutError("stream deadline")
                    if not line.startswith(b"data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == b"[DONE]":
                        done = True
                        break
                    event = json.loads(payload)
                    provider_id = event.get("id") or provider_id
                    served_model = event.get("model") or served_model
                    receipt = event.get("usage") or receipt
                    for choice in event.get("choices", []):
                        finish = choice.get("finish_reason") or finish
                        delta = choice.get("delta", {}).get("content")
                        if delta:
                            if first_ms is None:
                                first_ms = round((time.monotonic() - start) * 1000, 2)
                            chunks.append(delta)
        except HTTPError as failure:
            error = f"HTTP {failure.code}"
        except (ValueError, TypeError, OSError) as failure:
            error = type(failure).__name__
        end_timestamp = datetime.now(BEIJING)
        wall_ms = round((time.monotonic() - start) * 1000, 2)
        usage = normalize_usage(receipt)
        answer = "".join(chunks)
        band = "peak" if "peak" in (time_band(timestamp), time_band(end_timestamp)) else "off_peak"
        price_version = f"official-2026-12-15-{band}"
        rates = dict(zip(("uncached_input", "cache_read", "cache_write", "output"), PRICE[band], strict=True))
        if served_model:
            self.rates.setdefault(served_model, {})[price_version] = {
                "currency": "CNY", "per_million": rates,
            }
        actual = (sum(Decimal(rates[name]) * count for name, count in usage.items()) / 1_000_000
                  if usage and served_model else None)
        self.reserved += UNKNOWN_RESERVE if actual is None else actual
        row = {"call_id": provider_id or "client-" + local_id, "attempt_id": attempt, "operation": operation,
               "model": served_model, "requested_model": MODEL, "price_version": price_version, "usage": usage,
               "receipt": receipt, "started_at": timestamp.isoformat(), "elapsed_ms": wall_ms,
               "first_visible_ms": first_ms, "finish_reason": finish, "sse_done": done, "error": error,
               "request_bytes": len(data), "request_sha256": sha256(data).hexdigest(),
               "estimated_cny": str(actual) if actual is not None else None, "answer": answer}
        self.calls.append(row)
        append(self.out / "calls.jsonl", row)
        print(f"{attempt} {operation}: {error or finish or 'incomplete'}", flush=True)
        if not done or not usage or not served_model or not provider_id or finish != "stop" or not answer.strip():
            raise RuntimeError(f"incomplete provider call {attempt} {operation} ({error or finish or 'no receipt'})")
        return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--self-check", action="store_true")
    args = parser.parse_args()
    cases, hashes = load_fixture()
    for case in cases:
        raw, evidence = contexts(case["documents"])
        make_body(SYNTHESIS_SYSTEM, case["question"], raw)
        make_body(MAIN_SYSTEM, case["question"], evidence)
        assert all(url in raw and url in evidence for url in case["ground_truth"]["required_citation_sources"])
    assert normalize_usage({"prompt_cache_miss_tokens": 3, "prompt_cache_hit_tokens": 5,
                            "prompt_tokens": 8, "total_tokens": 9, "completion_tokens": 1}) == {
                                "uncached_input": 3, "cache_read": 5, "cache_write": 0, "output": 1}
    if args.self_check:
        print(f"Fixture self-check passed for {len(cases)} cases. No network calls.")
        return
    key = os.environ.pop("DEEPSEEK_API_KEY", "").strip()
    if not args.out or not key:
        parser.error("provide --out and a process-local DEEPSEEK_API_KEY")
    args.out.mkdir(parents=True, exist_ok=False)
    experiment = Experiment(args.out, key)
    rng = random.Random(SEED)
    plan = []
    for repeat in range(1, REPEATS + 1):
        ordered = cases[:]
        rng.shuffle(ordered)
        for index, case in enumerate(ordered):
            arms = ("A", "B") if (index + repeat) % 2 == 0 else ("B", "A")
            plan.extend((f"{case['case_id']}-r{repeat}-{arm}", case, arm) for arm in arms)
    put(args.out / "fixture.json", {"source_hashes": hashes, "cases": cases, "seed": SEED,
                                    "plan": [name for name, _, _ in plan], "pricing_source": PRICE_SOURCE})
    statuses = {name: "not_run" for name, _, _ in plan}
    replies = []
    problem = None
    try:
        for name, case, arm in plan:
            statuses[name] = "unreviewed"
            raw, evidence = contexts(case["documents"])
            hidden = None
            began = time.monotonic()
            if arm == "A":
                hidden = experiment.call(name, "knowledge_answer", SYNTHESIS_SYSTEM, case["question"], raw)
            final = experiment.call(name, "agent", MAIN_SYSTEM, case["question"], hidden["answer"] if hidden else evidence)
            replies.append({"attempt": name, "case": case["case_id"], "arm": arm, "answer": final["answer"],
                            "citations_in_answer": {url: url in final["answer"]
                                                   for url in case["ground_truth"]["required_citation_sources"]},
                            "consultation_ms": round((time.monotonic() - began) * 1000, 2),
                            "first_visible_ms": round((hidden["elapsed_ms"] if hidden else 0)
                                                      + final["first_visible_ms"], 2)})
            append(args.out / "consultations.jsonl", replies[-1])
    except RuntimeError as failure:
        statuses[name] = "fail"
        problem = str(failure)
    finally:
        put(args.out / "rates.json", experiment.rates)
        put(args.out / "attempts.json", statuses)
        put(args.out / "run-summary.json", {
            "mode": "paid_fixed_evidence_replay", "problem": problem, "planned_attempts": len(plan),
            "completed_attempts": len(replies), "reserved_or_accounted_cny": str(experiment.reserved),
            "authorized_budget_cny": str(BUDGET), "model_call_cost_before_review": measure(
                experiment.calls, statuses, experiment.rates),
            "median_ms_by_arm": {arm: {field: median([item[field] for item in replies if item["arm"] == arm])
                                       for field in ("consultation_ms", "first_visible_ms")}
                                 for arm in ("A", "B") if any(item["arm"] == arm for item in replies)},
        })
    if problem:
        raise SystemExit(problem)


if __name__ == "__main__":
    main()
