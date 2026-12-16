"""Reproduce a real client socket reset and resume the same isolated conversation."""

import argparse
from decimal import Decimal
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import socket
import struct
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from urllib.parse import urlencode

from replay_model import Handler, Meter
from replay_services import ROOT, Services
from run_e2e import api_data, isolated_user, observe


FIRST = "fixture-disconnect-first: write a response."
NEXT = "fixture-disconnect-next: resume this conversation."
PREFIX = "连接正常时已收到的正文。"
LATE = "断开之后的迟到正文。"
RESUMED = "同一会话的新回答已完成。"


class ControlledStream(Handler):
    def simulate(self, body, phase):
        messages = body["messages"]
        question = next(message["content"] for message in reversed(messages) if message["role"] == "user")
        identifier = "local-fixture-disconnect" if question == FIRST else "local-fixture-resume"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def send(delta, finish=None):
            packet = {"id": identifier, "object": "chat.completion.chunk", "created": 0, "model": "deepseek-flash",
                      "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            self.wfile.write(b"data: " + json.dumps(packet, ensure_ascii=False).encode() + b"\n\n")
            self.wfile.flush()

        try:
            if question == FIRST:
                send({"role": "assistant", "content": PREFIX})
                if not self.server.client_disconnected.wait(20):
                    raise RuntimeError("Fixture never received the client disconnect")
                # Give the application a write after the socket reset so the servlet can detect it.
                for _ in range(80):
                    send({"content": "\n" * 256})
                    sleep(0.05)
                send({"content": LATE})
                self.server.late_packet_sent = True
            else:
                self.server.late_text_in_followup = any(LATE in str(item.get("content")) for item in messages)
                send({"role": "assistant", "content": RESUMED})
            send({}, "stop")
            self.wfile.write(b"data: [DONE]\n\n")
        except OSError:
            if question == FIRST:
                self.server.upstream_closed.set()


def disconnect_after_text(client, port):
    query = urlencode({"question": FIRST})
    with_connection = HTTPConnection("127.0.0.1", port, timeout=20)
    response = None
    try:
        with_connection.request("GET", "/api/specagent/agent/v1/chat?" + query,
                                headers={"Authorization": client.headers["Authorization"]})
        response = with_connection.getresponse()
        assert response.status == 200 and "text/event-stream" in response.getheader("Content-Type")
        event_type, conversation = None, None
        while raw := response.readline():
            line = raw.decode().strip()
            if line.startswith("event:"):
                event_type = line[6:].strip()
            elif line.startswith("data:") and event_type == "meta":
                conversation = json.loads(line[5:])["conversationId"]
            elif line.startswith("data:") and event_type == "message":
                data = json.loads(line[5:])
                if data.get("type") == "answer" and PREFIX in data.get("delta", ""):
                    assert conversation and with_connection.sock is not None
                    linger = struct.pack("HH" if os.name == "nt" else "ii", 1, 0)
                    with_connection.sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
                    return conversation
        raise AssertionError("No visible answer reached the fixture")
    finally:
        if response:
            response.close()
        with_connection.close()


def verify(services, admin, meter):
    with isolated_user(admin, services.base) as user:
        try:
            thread = disconnect_after_text(user, services.app_port)
        finally:
            meter.client_disconnected.set()
        deadline = monotonic() + 10
        assistants = []
        while monotonic() < deadline:
            rows = api_data(user.get(f"{services.base}/agent/v1/conversations/{thread}/messages", timeout=5), "read history")
            assistants = [row.get("content") or "" for row in rows if row["role"] == "assistant"]
            if assistants:
                break
            sleep(0.1)
        assert len(assistants) == 1 and assistants[0].strip() == PREFIX, "Unexpected persisted content after client reset"
        assert meter.upstream_closed.wait(5) and not meter.late_packet_sent, "Old upstream did not stop on client reset"
        next_answer, next_thread = observe(user, services.base, NEXT, thread)
        assert next_answer["status"] == "OK" and next_answer["answer"] == RESUMED and next_thread == thread
        assert meter.late_text_in_followup is False
        rows = api_data(user.get(f"{services.base}/agent/v1/conversations/{thread}/messages", timeout=5), "read resumed history")
        assistants = [row.get("content") or "" for row in rows if row["role"] == "assistant"]
        assert len(assistants) == 2 and all(LATE not in text for text in assistants)
        return {"status": "passed", "actual_client_socket_reset": True, "stop_endpoint_called": False,
                "upstream_stopped_before_late_text": True, "history_has_only_visible_prefix": True,
                "followup_completed_in_same_conversation": True, "late_text_absent": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New path for aggregate JSON evidence")
    options = parser.parse_args()
    if options.out.exists() or options.out.resolve().is_relative_to(ROOT):
        parser.error("--out must be a new path outside the release checkout")
    with TemporaryDirectory(prefix="specagent-replay-disconnect-") as scratch, Meter(None, Decimal(0), Decimal(0), 12) as meter:
        meter.RequestHandlerClass = ControlledStream
        meter.client_disconnected = Event()
        meter.upstream_closed = Event()
        meter.late_packet_sent = False
        meter.late_text_in_followup = None
        services = Services(Path(scratch), 29132, 29130, meter, ROOT / "bootstrap/target/specagent-bootstrap-0.0.1-SNAPSHOT.jar",
                            ROOT / "mcp-server/target/specagent-mcp-server-0.0.1-SNAPSHOT.jar")
        with meter.running(), services.running(), services.app("disconnect") as (admin, _):
            result = verify(services, admin, meter)
    with options.out.open("x", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
