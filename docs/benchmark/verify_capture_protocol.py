"""Verify preflight and SSE event classifications with an in-process HTTP substitute."""

import json

from run_e2e import DATA, observe, preflight


class Response:
    status_code = 200
    headers = {"Content-Type": "text/event-stream"}

    def __init__(self, payload=None, events=()):
        self.payload = payload
        self.events = events

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def raise_for_status(self):
        pass

    def json(self):
        return {"code": "0", "data": self.payload}

    def iter_lines(self, **_):
        for event, data in self.events:
            yield "event: " + event
            yield "data: " + (json.dumps(data) if data is not None else "[DONE]")
            yield ""


class LocalFixture:
    def __init__(self, engine="agent", tools=None, events=()):
        self.engine = engine
        self.tools = tools or []
        self.events = events

    def get(self, url, **_):
        if url.endswith("/system/settings"):
            agent = {"chat": {"model": "synthetic"}, "memory": {"longTermEnabled": True}}
            return Response({"engine": {"type": self.engine}, "agent": agent if self.engine == "agent" else None})
        if url.endswith("/agent/v1/meta"):
            return Response({"mcpToolIds": self.tools})
        if url.endswith("/agent-skills"):
            return Response({"records": []})
        if url.endswith("/agent/v1/chat"):
            return Response(events=self.events)
        raise AssertionError(url)


def verify():
    roster = DATA.read_bytes()
    cases = [case for case in json.loads(roster) if case["case_id"] == "CL-02"]
    assert preflight(LocalFixture("workflow"), "", cases, roster)["reason"] == "agent_controller_not_selected"
    assert preflight(LocalFixture(), "", cases, roster)["mcp_missing"] == ["store_compatibility"]
    assert preflight(LocalFixture(tools=["store_compatibility"]), "", cases, roster)["preflight"] == "ready"

    def replay(timeline):
        return observe(LocalFixture(events=timeline), "", "synthetic", "prior")[0]

    meta = ("meta", {"conversationId": "recorded", "taskId": "synthetic"})
    progress = ("hint", {"label": "retrieving"})
    answer = ("message", {"type": "answer", "delta": "已完成"})
    done = ("done", None)
    progress_only = replay([meta, progress, ("finish", {"messageStatus": "ERROR"}), done])
    assert progress_only["sse_first_progress_ms"] is not None and progress_only["sse_first_text_ms"] is None
    assert progress_only["status"] == "FAILED" and progress_only["done_observed"]
    partial = replay([meta, progress, answer, ("finish", {"messageStatus": "STOPPED"}), done])
    assert partial["failure_kind"] == "partial_answer" and partial["finish_status"] == "STOPPED"
    assert partial["conversation_observed"] and partial["conversation_id"] == "recorded"
    confirmed = replay([answer, ("confirm", {})])
    assert confirmed["failure_kind"] == "unexpected_confirmation" and not confirmed["conversation_observed"]
    digest = "a" * 64
    tool = ("block", {"kind": "tool", "toolCallId": "local-tool", "name": "store_compatibility", "ok": True,
                      "catalogueEvidence": {"phone": "xiaomi-17-pro", "accessory": "pb2165", "phoneVersion": digest,
                                            "accessoryVersion": digest, "level": "series_only", "external": "remove"}})
    success = replay([meta, tool, answer, ("finish", {"messageStatus": "NORMAL"}), done])
    assert success["status"] == "OK"
    assert success["tools"][0]["charging_evidence"]["phoneVersion"] == digest
    assert success["tools"][0]["arguments_source"] == "matched_public_catalogue"
    assert "external" not in success["tools"][0]["charging_evidence"]
    assert success["sse_first_event_ms"] <= success["sse_first_progress_ms"] <= success["sse_first_text_ms"]
    loaded = ("block", {"kind": "tool", "toolCallId": "local-skill", "name": "load_skill", "ok": True,
                        "result": "a truncated preview", "loadedSkillBodySha256": digest})
    reported = replay([meta, loaded, loaded, answer, ("finish", {"messageStatus": "NORMAL"}), done])
    assert reported["skill_loads"] == [{"tool_call_id": "local-skill", "scope": "full_skill_body",
                                        "material_sha256": digest}]
    print("PASS: readiness, missing tools, progress without body, partial answer, confirmation, public evidence and success")


if __name__ == "__main__":
    verify()
