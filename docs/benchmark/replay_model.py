"""Loopback DeepSeek proxy for acceptance replay with aggregate-only spend accounting."""

from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from secrets import token_urlsafe
from threading import Condition, Thread
from time import time
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from run_paid_ab import BEIJING, ENDPOINT, MODEL, PRICE, NoRedirect, json_bytes, normalize_usage, time_band


MAX_OUTPUT = 2048
MAX_REQUEST_BYTES = 750_000
# At peak, reserve the full documented 1M context plus the explicit output cap.
RESERVE = Decimal("2.02")
USAGE_FIELDS = ("uncached_input", "cache_read", "cache_write", "output")


class Meter(ThreadingHTTPServer):
    def __init__(self, key, ceiling, prior, max_calls):
        super().__init__(("127.0.0.1", 0), Handler)
        self.key, self.ceiling, self.prior, self.max_calls = key, ceiling, prior, max_calls
        self.password = token_urlsafe(30)
        self.guard = Condition()
        self.phase = None
        self.total = prior
        self.calls = self.pending = 0
        self.failure = None
        self.receipt_ids = set()
        self.groups = defaultdict(Counter)
        self.costs = defaultdict(Decimal)
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_port}"

    @contextmanager
    def running(self):
        thread = Thread(target=self.serve_forever, daemon=True)
        thread.start()
        try:
            yield self
        finally:
            self.shutdown()
            self.server_close()
            thread.join()

    def select(self, phase):
        with self.guard:
            if not self.guard.wait_for(lambda: not self.pending, timeout=65):
                raise RuntimeError("Outstanding provider requests did not finish")
            self.check()
            self.phase = phase

    def check(self):
        if self.failure:
            raise RuntimeError(self.failure)

    def reserve(self, body):
        with self.guard:
            if self.failure or self.phase is None:
                return None
            if self.calls >= self.max_calls or (self.key and self.total + RESERVE > self.ceiling):
                self.failure = "Model request limit or budget reached"
                return None
            if self.key:
                self.total += RESERVE
                self.pending += 1
            self.calls += 1
            counts = self.groups[self.phase]
            counts["requests"] += 1
            content = "\n".join(message["content"] for message in body.get("messages", [])
                                if isinstance(message, dict) and isinstance(message.get("content"), str))
            counts["seeded_memory_seen"] += "用户以前常用 Xiaomi 17 Pro。" in content
            counts["handbook_seen"] += "以下是这类任务的处理手册" in content
            return self.phase

    def settle(self, phase, identifier, usage, fault):
        with self.guard:
            self.pending -= 1
            if fault or not isinstance(identifier, str) or not identifier or identifier in self.receipt_ids or usage is None:
                self.failure = "Incomplete, duplicate or invalid provider receipt; reserve retained"
            else:
                band, tokens = usage
                cost = sum(Decimal(rate) * tokens[key] for key, rate in zip(USAGE_FIELDS, PRICE[band], strict=True)) / 1_000_000
                if cost > RESERVE:
                    self.failure = "Provider receipt exceeds the configured reservation"
                self.total += cost - RESERVE
                self.receipt_ids.add(identifier)
                self.groups[phase]["complete_receipts"] += 1
                self.groups[phase].update(tokens)
                self.costs[phase] += cost
            self.guard.notify_all()

    def summary(self):
        with self.guard:
            return {"simulated": not bool(self.key), "request_count": self.calls,
                    "complete_paid_receipts": len(self.receipt_ids), "prior_cny": str(self.prior),
                    "accounted_or_reserved_cny": str(self.total), "budget_cny": str(self.ceiling),
                    "failure": self.failure, "by_phase": {name: {**counts, "cny": str(self.costs[name])}
                                                         for name, counts in self.groups.items()}}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        meter = self.server
        if self.path not in {"/chat/completions", "/v1/chat/completions"}:
            return self.send_error(404)
        if self.headers.get("Authorization") != "Bearer " + meter.password:
            return self.send_error(403)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_REQUEST_BYTES:
                return self.send_error(413)
            body = json.loads(self.rfile.read(length))
        except (ValueError, OSError):
            return self.send_error(400)
        if not isinstance(body, dict) or body.get("model") != MODEL or not isinstance(body.get("messages"), list):
            return self.send_error(400)
        phase = meter.reserve(body)
        if phase is None:
            return self.send_error(429)
        if not meter.key:
            self.simulate(body, phase)
            return

        body.pop("max_completion_tokens", None)
        body.pop("reasoning_effort", None)
        body["max_tokens"] = MAX_OUTPUT
        body["thinking"] = {"type": "disabled"}
        if body.get("stream"):
            body["stream_options"] = {"include_usage": True}
        req = Request(ENDPOINT, json_bytes(body), {"Content-Type": "application/json", "Authorization": "Bearer " + meter.key})
        receipt = identifier = None
        fault, forwarded, complete = False, False, False
        start = datetime.now(BEIJING)
        try:
            with meter.opener.open(req, timeout=60) as response:
                kind = response.headers.get_content_type()
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.end_headers()
                forwarded = True
                if kind == "text/event-stream":
                    for line in response:
                        if line.startswith(b"data:"):
                            payload = line[5:].strip()
                            if payload == b"[DONE]":
                                self.wfile.write(line + b"\n")
                                complete = True
                                break
                            event = json.loads(payload)
                            receipt = event.get("usage") or receipt
                            identifier = event.get("id") or identifier
                        self.wfile.write(line)
                else:
                    data = response.read()
                    event = json.loads(data)
                    receipt, identifier = event.get("usage"), event.get("id")
                    self.wfile.write(data)
                    complete = True
        except (HTTPError, OSError, ValueError, AttributeError, TypeError):
            fault = True
            if not forwarded:
                self.send_error(502)
        finally:
            band = "peak" if "peak" in (time_band(start), time_band(datetime.now(BEIJING))) else "off_peak"
            tokens = normalize_usage(receipt, max_output=MAX_OUTPUT)
            meter.settle(phase, identifier, (band, tokens) if tokens is not None else None, fault or not complete)

    def simulate(self, body, phase):
        messages = [item for item in body["messages"] if isinstance(item, dict) and isinstance(item.get("content"), str)]
        latest = next((item["content"] for item in reversed(messages) if item.get("role") == "user"), "")
        inputs = "\n".join(item["content"] for item in messages)
        content = "隔离复跑冒烟回复。" * (220 if phase.startswith(("window-", "trim-")) else 1)
        if "以上消息都是待压缩的历史素材" in latest:
            content = "隔离复跑的受控摘要。"
        elif not body.get("stream") and "decisions" in inputs and "长期记忆" in inputs:
            content = '{"decisions":[],"explanation":"simulation"}'
        self.simulated_response(body, content)

    def simulated_response(self, body, content):
        event = {"id": "simulation-" + token_urlsafe(9), "model": MODEL, "created": int(time())}
        part = {"role": "assistant", "content": content}
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream" if body.get("stream") else "application/json")
        self.end_headers()
        if body.get("stream"):
            for delta, end in ((part, None), ({}, "stop")):
                chunk = {**event, "object": "chat.completion.chunk",
                         "choices": [{"index": 0, "delta": delta, "finish_reason": end}]}
                self.wfile.write(b"data: " + json.dumps(chunk, ensure_ascii=False).encode() + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            self.wfile.write(json_bytes({**event, "object": "chat.completion",
                                         "choices": [{"index": 0, "message": part, "finish_reason": "stop"}]}))
