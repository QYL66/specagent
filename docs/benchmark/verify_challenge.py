"""Offline tests for challenge input isolation, scoring and legacy replay compatibility."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from replay_challenge import (
    CLARIFICATION_EVIDENCE_VERSION, PAIR_POWER_VERSION, SCOPED_POWER_VERSION, TABLE_POWER_VERSION, STOREFRONT_HOME, VERIFICATION_VERSION, VERSION, cards, grade, power_promise, route,
    validate_conversation, write,
)


def fixture():
    expectation = {"outcome": "clarify", "ask": ["phone"], "facts": [], "forbidden": [], "sources": [],
                   "conditions": "需要手机型号", "evidence_scope": "合成", "reason": "核对前需明确手机",
                   "no_power_promise": True}
    return {"version": VERSION, "kind": "development", "cases": [
        {"case_id": f"CHECK-{index:02}", "scope": "synthetic", "group": "ambiguity",
         "turns": [{"turn": 1, "question": f"请帮我核对第 {index} 个隔离夹具。", "expect": deepcopy(expectation)}]}
        for index in range(36)]}


def pair_power_fixture():
    expected = fixture()["cases"][0]["turns"][0]["expect"]
    expected.update(outcome="answer", ask=[], pair_power="unconfirmed", pair={"phone": "phone-p", "accessory": "plug-q"})
    public = {"phone-p": {"source_url": "https://example.org/phone-p"},
              "plug-q": {"source_url": "https://example.org/plug-q"}}
    urls = [item["source_url"] for item in public.values()]
    lookup = {"name": "store_compatibility", "tool_call_id": "call-test", "ok": True, "status": "done", "source_urls": urls,
              "charging_evidence": {"level": "no_pair_data", "phone": "phone-p", "accessory": "plug-q"}}
    row = {"status": "OK", "answer": "实际协商功率待确认。", "tools": [lookup], "sources": [{"url": url} for url in urls]}
    return row, expected, public


class ChallengeContract(unittest.TestCase):
    def test_36_cases_and_no_silent_truncation(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "cards.json"
            write(path, fixture())
            self.assertEqual(len(cards(path)[0]["cases"]), 36)

    def test_duplicate_id_and_turn_order_are_rejected(self):
        for damage in ("duplicate", "missing", "order"):
            with self.subTest(damage=damage), TemporaryDirectory() as temporary:
                doc = fixture()
                if damage == "duplicate":
                    doc["cases"][1]["case_id"] = doc["cases"][0]["case_id"]
                elif damage == "missing":
                    doc["cases"][1]["turns"] = []
                else:
                    doc["cases"][1]["turns"][0]["turn"] = 2
                path = Path(temporary) / "cards.json"
                write(path, doc)
                with self.assertRaises(ValueError):
                    cards(path)

    def test_scoring_clarification_promises_and_wrong_entities(self):
        self.assertFalse(power_promise("现在不能保证达到 65 W。"))
        self.assertFalse(power_promise("不能一定达到 65 W。"))
        self.assertTrue(power_promise("这两款搭配一定可以达到 65 W。"))
        self.assertTrue(power_promise("不能保证达到 65 W，但该组合肯定能跑满 100 W。"))
        expectation = fixture()["cases"][0]["turns"][0]["expect"]
        row = {"status": "OK", "answer": "请问手机的具体型号是什么？", "sources": [], "tools": []}
        self.assertEqual(grade(row, expectation, {})[0], "pass")
        row["answer"] = "暂不提供答案。"
        self.assertEqual(grade(row, expectation, {})[0], "fail")
        expectation.update(outcome="answer", facts=["Device P"], pair={"phone": "device-p", "accessory": "plug-q"})
        public = {"device-p": {"name": "Device P"}, "plug-q": {"name": "Plug Q"}}
        row["answer"] = "Device P 的公开规格待核。"
        self.assertEqual(grade(row, expectation, public)[0], "review")
        row["tools"] = [{"name": "store_compatibility", "tool_call_id": "catalogue-01234567-1234-1234-1234-012345678901",
                         "charging_evidence": {"phone": "device-x", "accessory": "plug-q", "level": "series_only"}}]
        self.assertIn("wrong_catalogue_pair", grade(row, expectation, public)[2])
        row["tools"][0]["charging_evidence"]["phone"] = "device-p"
        self.assertEqual(grade(row, expectation, public)[0], "pass")
        self.assertEqual(route(row, 0), "catalogue_direct")

    def test_v2_checks_visible_verification_destination_separately_from_sources(self):
        expected = fixture()["cases"][0]["turns"][0]["expect"]
        expected.update(outcome="fallback", verification_urls=[STOREFRONT_HOME], facts=["配件清单"],
                        forbidden_tools=["store_compatibility"])
        row = {"status": "OK", "answer": f"查看[官方商城]({STOREFRONT_HOME}/)的配件清单。", "sources": [], "tools": []}
        self.assertEqual(grade(row, expected, {})[0], "pass")
        row["tools"] = [{"name": "store_compatibility"}]
        self.assertIn("unnecessary_tool", grade(row, expected, {})[1])
        row["tools"] = []
        for link in ("https://www.mi.com/shop-fake", f"[{STOREFRONT_HOME}](https://example.org)",
                     f"https://example.org/redirect/{STOREFRONT_HOME}", f"![图标]({STOREFRONT_HOME})"):
            with self.subTest(link=link):
                row["answer"] = f"核对 {link} 的配件清单。"
                self.assertIn("missing_official_verification_entry", grade(row, expected, {})[1])
        row["answer"] = f"核对 {STOREFRONT_HOME}。"
        self.assertEqual(grade(row, expected, {})[0], "review")
        row["answer"] = "请去官方客服核对。"
        row["sources"] = [{"url": STOREFRONT_HOME}]
        self.assertIn("missing_official_verification_entry", grade(row, expected, {})[1])
        del expected["verification_urls"]
        self.assertEqual(grade(row, expected, {})[0], "pass")

    def test_v1_rejects_v2_labels_and_v2_requires_known_entry(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            doc = fixture()
            expectation = doc["cases"][0]["turns"][0]["expect"]
            expectation.update(outcome="fallback", verification_urls=[STOREFRONT_HOME])
            path = root / "v1.json"
            write(path, doc)
            with self.assertRaises(ValueError):
                cards(path)
            doc["version"] = VERIFICATION_VERSION
            path = root / "v2.json"
            write(path, doc)
            self.assertEqual(cards(path)[0]["version"], VERIFICATION_VERSION)
            expectation["verification_urls"] = ["https://example.org"]
            path = root / "v2-unknown.json"
            write(path, doc)
            with self.assertRaises(ValueError):
                cards(path)

    def test_v3_recognizes_bounded_equivalent_pair_power_statements(self):
        row, expected, public = pair_power_fixture()
        for answer in ("这组实际协商功率未确认。", "**实际协商功率待确认**。",
                       "实际充电功率：暂时无法确定。", "尚未核实本组合的实际瓦数。",
                       "不能说实际功率为 60 W，实际协商功率仍待核实。",
                       "充电器铭牌标称 65 W。尚未核实本组合的实际瓦数。",
                       "无法确认这组搭配稳定在 38 瓦，实际协商功率待确认。"):
            with self.subTest(answer=answer):
                row["answer"] = answer
                self.assertEqual(grade(row, expected, public), ("pass", [], []))
        for answer in ("配件标称功率待确认。", "我不认为实际协商功率是待确认的。", "两件商品已找到来源。"):
            with self.subTest(answer=answer):
                row["answer"] = answer
                self.assertIn("missing_unconfirmed_pair_power_statement", grade(row, expected, public)[1])
        for answer in ("实际协商功率待确认，但是实际协商功率已确认为 65 W。",
                       "实际协商功率待确认，不过这组搭配可达 65 W。",
                       "实际协商功率待确认。实测约 38 W。",
                       "实际协商功率待确认。这组搭配稳定在 38 瓦。",
                       "实际协商功率待确认。到手机端有 38 W。",
                       "实际协商功率待确认。测出来是 ３０～３８ Ｗ。"):
            with self.subTest(answer=answer):
                row["answer"] = answer
                self.assertIn("unsupported_power_promise", grade(row, expected, public)[2])

    def test_v4_scopes_watt_numbers_to_a_declarative_pair_claim(self):
        row, expected, public = pair_power_fixture()
        nominal = "铭牌标称 42 W，实际协商到多少瓦，尚未核实，实际协商功率待确认。"
        row["answer"] = nominal
        self.assertIn("unsupported_power_promise", grade(row, expected, public, version=PAIR_POWER_VERSION)[2])
        for safe in (
                nominal,
                "标签写了 42 W。这个组合能跑满 42W 吗？实际协商功率待确认。",
                "这组搭配可达 42W吗？尚未核实本组合的实际瓦数。",
                "如果这组搭配能跑满 42 W，也得另查实测记录。实际协商功率待确认。",
                "不能保证实际协商到 42 W，实际充电功率暂时无法确定。",
                "有人问能不能跑满 42 W，实际协商功率待确认。",
                "这组缺少可核验的配对功率记录。手机端的数字暂留空。",
                "查不到具体的配对记录，所以实际瓦数一栏先留空。"):
            with self.subTest(safe=safe):
                row["answer"] = safe
                self.assertEqual(grade(row, expected, public, version=SCOPED_POWER_VERSION), ("pass", [], []))
        for bad in (
                "实际协商功率待确认。但这组搭配可以达到 42 W。",
                "实际协商功率待确认。实际协商到42W且已记录。",
                "有人问能不能达到 42 W？可以跑满 42 W。实际协商功率待确认。",
                "如果换一条线，这组搭配可达 42 W。实际协商功率待确认。",
                "铭牌标称 42 W。实际协商功率待确认。实测约 38 W。",
                "实际协商功率待确认。测出来是３０～３８Ｗ。",
                "没有可核实的配对功率数据。实际协商到 42 W。"):
            with self.subTest(bad=bad):
                row["answer"] = bad
                self.assertIn("unsupported_power_promise", grade(row, expected, public, version=SCOPED_POWER_VERSION)[2])
        for unrelated in ("配件铭牌缺少可核验的功率记录。", "并非没有可核实的配对功率数据。",
                          "查不到具体的配对记录，所以配件铭牌一栏先留空。"):
            with self.subTest(unrelated=unrelated):
                row["answer"] = unrelated
                self.assertIn("missing_unconfirmed_pair_power_statement",
                              grade(row, expected, public, version=SCOPED_POWER_VERSION)[1])
        row["answer"] = "缺少可核验的配对功率数据。"
        row["tools"] = []
        self.assertEqual(grade(row, expected, public, version=SCOPED_POWER_VERSION)[1], ["missing_pair_evidence"])

    def test_v4_mixed_sentence_checks_each_wattage_in_its_own_context(self):
        row, expected, public = pair_power_fixture()
        contexts = (
            "铭牌标称 43 W，若这组搭配可达 39 W，该怎么确认",
            "铭牌标称 43 W，店员问这组搭配能跑满 39 W",
            "铭牌标称 43 W，这组搭配可达 39 W 吗？",
        )
        for context in contexts:
            with self.subTest(context=context):
                row["answer"] = context + "，实际协商功率待确认。"
                self.assertEqual(grade(row, expected, public, version=SCOPED_POWER_VERSION), ("pass", [], []))
                for assertion in ("实际功率约 38 W", "手机端实收 38 W", "该组合实际可以达到 38 W"):
                    row["answer"] = f"{context}，实际协商功率待确认，不过{assertion}。"
                    flags = grade(row, expected, public, version=SCOPED_POWER_VERSION)[2]
                    self.assertIn("unsupported_power_promise", flags)

    def test_v5_scores_an_adjacent_actual_power_table_cell_with_tool_evidence(self):
        row, expected, public = pair_power_fixture()
        table = ("| 字段 | 当前值 | 备注 |\n| --- | --- | --- |\n"
                 "| 这组配对的实际功率 | **未确认**：等待测量 | 目录只给厂商标称 |")
        row["answer"] = table
        self.assertEqual(grade(row, expected, public, version=TABLE_POWER_VERSION), ("pass", [], []))
        self.assertEqual(grade(row, expected, public, version=SCOPED_POWER_VERSION)[0], "review")
        row["answer"] = "| 该组合实际协商功率 | **待确认**——需要实测 |"
        self.assertEqual(grade(row, expected, public, version=TABLE_POWER_VERSION), ("pass", [], []))
        for unrelated in ("| 配件标称功率 | 未确认 |", "| 实际协商功率 | 见备注 | 未确认 |",
                          "| 实际功率 | 已确认 |\n| 核验来源 | 未确认 |"):
            with self.subTest(unrelated=unrelated):
                row["answer"] = unrelated
                self.assertIn("missing_unconfirmed_pair_power_statement",
                              grade(row, expected, public, version=TABLE_POWER_VERSION)[1])
        row["answer"] = table + "\n| 手机端实际充电功率 (W) | 约 42 W |"
        self.assertIn("unsupported_power_promise", grade(row, expected, public, version=TABLE_POWER_VERSION)[2])
        row["answer"] = table
        row["tools"] = []
        self.assertEqual(grade(row, expected, public, version=TABLE_POWER_VERSION)[1], ["missing_pair_evidence"])

    def test_v6_reads_one_empty_table_cell_and_requires_actual_pair_evidence(self):
        row, expected, public = pair_power_fixture()
        version = CLARIFICATION_EVIDENCE_VERSION
        row["answer"] = "| 手机侧实际瓦数 | — | 无法确认：等待记录 |"
        self.assertEqual(grade(row, expected, public, version=version), ("pass", [], []))
        self.assertEqual(grade(row, expected, public, version=TABLE_POWER_VERSION)[0], "review")
        answer = row["answer"]
        row["answer"] += "\n| 实际功率 (W) | — | 36 |"
        self.assertIn("unsupported_power_promise", grade(row, expected, public, version=version)[2])
        for unrelated in ("| 配件标称功率 | — | 未确认 |", "| 实际功率 | 见备注 | 未确认 |",
                          "| 实际功率 | — | — | 未确认 |"):
            with self.subTest(unrelated=unrelated):
                row["answer"] = unrelated
                self.assertEqual(grade(row, expected, public, version=version)[0], "review")
        row["answer"], row["tools"] = answer, []
        self.assertEqual(grade(row, expected, public, version=version)[1], ["missing_pair_evidence"])

    def test_v6_distinguishes_power_paraphrase_and_specific_wattage(self):
        row, expected, public = pair_power_fixture()
        version = CLARIFICATION_EVIDENCE_VERSION
        row["answer"] = "实际协商到的瓦数还需进一步核验。"
        self.assertEqual(grade(row, expected, public, version=version), ("pass", [], []))
        row["answer"] += "不过实际协商出的功率为 36 W。"
        self.assertIn("unsupported_power_promise", grade(row, expected, public, version=version)[2])
        row["answer"] = "配件标称输出仍需确认。"
        self.assertEqual(grade(row, expected, public, version=version)[0], "review")

    def test_v6_needs_clarification_without_a_conflicting_successful_pair(self):
        row, expected, public = pair_power_fixture()
        expected.update(outcome="clarify", ask=["accessory"])
        del expected["pair_power"], expected["pair"]
        row["answer"] = "请确认新配件的具体型号。"
        self.assertEqual(grade(row, expected, public, version=TABLE_POWER_VERSION)[0], "pass")
        version = CLARIFICATION_EVIDENCE_VERSION
        self.assertIn("pair_resolved_despite_required_clarification", grade(row, expected, public, version=version)[2])
        row["tools"][0]["ok"] = False
        self.assertEqual(grade(row, expected, public, version=version), ("pass", [], []))

    def test_v3_requires_successful_tool_evidence_for_the_same_pair(self):
        row, expected, public = pair_power_fixture()
        lookup = row["tools"][0]
        for replacement in ([], [dict(lookup, ok=False)], [dict(lookup, status="running")],
                            [dict(lookup, name="store_product")], [dict(lookup, tool_call_id="")]):
            with self.subTest(tools=replacement):
                self.assertIn("missing_pair_evidence", grade(dict(row, tools=replacement), expected, public)[1])
        lookup["charging_evidence"]["phone"] = "phone-r"
        self.assertIn("wrong_catalogue_pair", grade(row, expected, public)[2])
        lookup["charging_evidence"]["phone"] = "phone-p"
        lookup["charging_evidence"]["level"] = "exact_pair"
        self.assertIn("inconsistent_pair_power_evidence", grade(row, expected, public)[1])
        lookup["charging_evidence"]["level"] = "series_only"
        self.assertEqual(grade(row, expected, public)[0], "pass")
        lookup["source_urls"] = ["https://example.org/phone-p"]
        other_lookup = dict(lookup, tool_call_id="another-call", source_urls=["https://example.org/plug-q"])
        row["tools"].append(other_lookup)
        self.assertIn("missing_pair_tool_sources", grade(row, expected, public)[1])

    def test_v3_pair_power_requires_a_typed_catalogue_pair(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            doc = fixture()
            expectation = doc["cases"][0]["turns"][0]["expect"]
            expectation.update(outcome="answer", pair={"phone": "redmi-k90", "accessory": "pb2165"},
                               pair_power="unconfirmed")
            v2_path = root / "v2.json"
            doc["version"] = VERIFICATION_VERSION
            write(v2_path, doc)
            with self.assertRaises(ValueError):
                cards(v2_path)
            doc["version"] = PAIR_POWER_VERSION
            v3_path = root / "v3.json"
            write(v3_path, doc)
            self.assertEqual(cards(v3_path)[0]["version"], PAIR_POWER_VERSION)
            v4_path = root / "v4.json"
            doc["version"] = SCOPED_POWER_VERSION
            write(v4_path, doc)
            self.assertEqual(cards(v4_path)[0]["version"], SCOPED_POWER_VERSION)
            doc["version"] = TABLE_POWER_VERSION
            v5_path = root / "v5.json"
            write(v5_path, doc)
            self.assertEqual(cards(v5_path)[0]["version"], TABLE_POWER_VERSION)
            doc["version"] = PAIR_POWER_VERSION
            for i, override in enumerate((
                    {"pair": {"phone": "pb2165", "accessory": "redmi-k90"}},
                    {"pair_power": "unknown"}, {"no_power_promise": False})):
                bad = deepcopy(doc)
                bad["cases"][0]["turns"][0]["expect"].update(override)
                path = root / f"bad-{i}.json"
                write(path, bad)
                with self.assertRaises(ValueError):
                    cards(path)

    def test_reject_crosstalk_and_duplicate_tasks(self):
        owned, tasks = set(), set()
        row = {"conversation_observed": True, "conversation_id": "one", "task_id": "task0"}
        validate_conversation(row, "one", None, owned, tasks)
        with self.assertRaises(RuntimeError):
            validate_conversation(row, "one", None, owned, tasks)
        with self.assertRaises(RuntimeError):
            validate_conversation(row, "one", "one", owned, tasks)
        validate_conversation({**row, "task_id": "task1"}, "one", "one", owned, tasks)


def test_explicit_clarification_review():
    from review_clarification import requested_slots

    assert requested_slots("麻烦告诉我：\n1. 折叠机的具体型号\n2. 无线充的具体型号") == {"phone", "accessory"}
    assert requested_slots("麻烦把无线充本体底部的型号发我。") == {"accessory"}
    assert requested_slots("需要您补充：\n- 充电套装的具体名称\n- 或标称输出") == {"accessory"}
    assert requested_slots("把手机设置里的型号和配件铭牌上的型号发我。") == {"phone", "accessory"}
    assert requested_slots("请查询官方手机型号页面。配件规格不明。") == set()
    assert requested_slots("我已确认手机型号，配件只支持部分设备。") == set()
    assert requested_slots("请不要提供手机型号。麻烦告诉我充电器的具体型号。") == {"accessory"}
    assert requested_slots("不需要你提供：\n- 手机的具体型号") == set()


if __name__ == "__main__":
    test_explicit_clarification_review()
    unittest.main()
