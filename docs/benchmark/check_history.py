"""Recalculate historical metrics without a model or database."""

import argparse
import csv
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean, median, quantiles


ROOT = Path(__file__).resolve().parent
VARIANTS = ("vec_only", "vec_rerank", "pg_hybrid_rrf_rerank")


def indexed(rows, key):
    result = {}
    for row in rows:
        identifier = key(row)
        if identifier in result:
            raise ValueError(f"duplicate row: {identifier}")
        result[identifier] = row
    return result


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def metrics(scores):
    available = [value for value in scores if value != ""]
    if any(value not in ("0", "1") for value in available):
        raise ValueError(f"invalid binary score: {available}")
    return {"passed": available.count("1"), "rated": len(available)}


def retrieval_rows(cases, chunks, rows):
    gold = {key: set(row["retrieval_ground_truth"]["gold_chunk_ids"])
            for key, row in cases.items() if row["in_rag_ablation"]}
    actual = indexed(rows, lambda row: (row["case_id"], row["config_group"]))
    if len(gold) != 30 or set(actual) != {(key, group) for key in gold for group in VARIANTS}:
        raise ValueError("retrieval roster differs from the 30 frozen cases × 3 variants")
    scores = {}
    before_rerank = []
    evidence_coverage = {group: [] for group in VARIANTS}
    for (key, group), row in actual.items():
        top = row["top5_chunk_ids"].split("|")
        if len(top) != 5 or len(set(top)) != 5 or (set(top) | gold[key]) - chunks:
            raise ValueError(f"invalid Top 5 or gold chunks in {key}/{group}")
        hits = [rank for rank, value in enumerate(top, 1) if value in gold[key]]
        scores[key, group] = [int(bool(hits)), len(hits) / len(gold[key]), 1 / hits[0] if hits else 0]
        required_docs = set(cases[key]["retrieval_ground_truth"]["gold_doc_ids"])
        if required_docs:
            observed_docs = {chunk.rsplit("#", 1)[0] for chunk in top}
            evidence_coverage[group].append({"case": key, "required": sorted(required_docs),
                                             "observed": sorted(required_docs & observed_docs),
                                             "complete": required_docs <= observed_docs})
        if group in VARIANTS[1:]:
            pool = row["candidate_ids"].split("|")
            if len(pool) != 20 or len(set(pool)) != 20 or not set(top) <= set(pool) or set(pool) - chunks:
                raise ValueError(f"invalid recorded candidate pool: {key}/{group}")
        if group == VARIANTS[2]:
            first = [rank for rank, item in enumerate(pool[:5], 1) if item in gold[key]]
            before_rerank.append({"case": key, "top5": pool[:5], "hit_at_5": int(bool(first)),
                                  "recall_at_5": len(first) / len(gold[key]),
                                  "mrr_at_5": 1 / first[0] if first else 0})
    labels = ("hit_at_5", "recall_at_5", "mrr_at_5")
    return {
        "cases": len(gold), "chunks": len(chunks),
        "recorded_hybrid_without_rerank": {key: mean(row[key] for row in before_rerank) for key in labels},
        "recorded_hybrid_without_rerank_per_case": before_rerank,
        "document_level": {group: {"scorable": len(rows), "complete": sum(row["complete"] for row in rows),
                                    "cases": rows} for group, rows in evidence_coverage.items()},
        "groups": {group: dict(zip(labels, (mean(column) for column in
                   zip(*(scores[key, group] for key in gold))), strict=True)) for group in VARIANTS},
        "per_case": [{"case": key,
                      **{group: dict(zip(labels, scores[key, group], strict=True)) for group in VARIANTS},
                      "hybrid_minus_vector_reranked": dict(zip(labels,
                          (a - b for a, b in zip(scores[key, VARIANTS[2]], scores[key, VARIANTS[1]], strict=True)),
                          strict=True))} for key in gold],
    }


def latency(rows):
    values = [float(row["sse_first_text_ms"]) for row in rows if row["sse_first_text_ms"]]
    return {"n": len(values), "p50_ms": median(values) if values else None,
            "p95_ms": quantiles(values, n=20, method="inclusive")[18] if len(values) > 1 else None}


def dialogue_rows(cases, rows):
    expected = {(key, turn["turn_index"]): turn for key, case in cases.items() for turn in case["turns"]}
    actual = indexed(rows, lambda row: (row["case_id"], int(row["turn_index"])))
    if len(cases) != 50 or len(expected) != 60 or set(actual) != set(expected):
        raise ValueError("dialogue roster differs from the 50 cases/60 expected turns")
    if any(row["risk"] != str(int(cases[key]["power_misattribution_risk"]))
           or row["category"] != cases[key]["category"] for (key, _), row in actual.items()):
        raise ValueError("dialogue row does not match frozen labels")
    graded_power = {}
    for (key, turn), row in actual.items():
        clarification = expected[key, turn]["expected_behavior"] == "ask_clarification"
        applicable = {"clarify_ok": clarification, "fact_pass": not clarification,
                      "citation_ok": not clarification, "tool_match": True,
                      "power_misattributed": row["risk"] == "1"}
        if row["status"] == "OK" and any(bool(row[field]) != rated for field, rated in applicable.items()):
            raise ValueError(f"missing or inapplicable rating: {key}/{turn}")
        mark = row["power_misattributed"]
        if mark:
            if mark not in ("0", "1") or row["risk"] != "1":
                raise ValueError(f"invalid power-misattribution label for {key}")
            graded_power[key] = max(graded_power.get(key, 0), int(mark))
    groups = {"0-1": [], "2+": [], "knowledge_search": []}
    calls = Counter()
    for row in rows:
        tools = json.loads(row["tools"] or "[]")
        if len(tools) != int(row["tool_count"]):
            raise ValueError(f"tool roster length mismatch: {row['case_id']}")
        calls.update(tool["name"] for tool in tools)
        if row["status"] == "OK":
            groups["0-1" if len(tools) <= 1 else "2+"].append(row)
            if any(tool["name"] == "search_knowledge" for tool in tools):
                groups["knowledge_search"].append(row)
    scores = {field: metrics(row[field] for row in rows)
              for field in ("fact_pass", "citation_ok", "clarify_ok", "tool_match")}
    paired = Counter(f"facts_{row['fact_pass']}_citation_{row['citation_ok']}"
                     for row in rows if row["fact_pass"] and row["citation_ok"])
    return {"completed": {"passed": sum(row["status"] == "OK" for row in rows), "rated": len(expected)},
            **scores, "fact_and_citation": metrics(str(int(row["fact_pass"] == row["citation_ok"] == "1"))
                                                   for row in rows if row["fact_pass"] and row["citation_ok"]),
            "fact_and_citation_cells": dict(paired),
            "observed_tool_calls": dict(calls),
            "power_misattribution": {"errors": sum(graded_power.values()), "rated_cases": len(graded_power),
                                      "risk_cases": sum(case["power_misattribution_risk"] for case in cases.values())},
            "first_visible_text": {key: latency(group) for key, group in groups.items()},
            "knowledge_search_turns": [[row["case_id"], int(row["turn_index"])] for row in groups["knowledge_search"]]}


def verify_recording(path, dialogue):
    raw = path.read_bytes()
    captured = indexed((json.loads(line) for line in raw.splitlines()),
                       lambda row: (row["case_id"], row["turn"]))
    archived = indexed(dialogue, lambda row: (row["case_id"], int(row["turn_index"])))
    if set(captured) != set(archived):
        raise ValueError("recording and published timeline have different turns")
    timing = ("sse_first_event_ms", "sse_first_progress_ms", "sse_first_text_ms")
    for key, entry in captured.items():
        grade = archived[key]
        if (entry["status"] != grade["status"] or entry["first_event_type"] != grade["first_event_type"]
                or entry["tools"] != json.loads(grade["tools"] or "[]")
                or any(entry.get(field) != (float(grade[field]) if grade[field] else None) for field in timing)
                or (entry["status"] == "OK" and not entry["answer"].strip())):
            raise ValueError(f"recording differs from published timeline: {key}")
    return {"sha256": sha256(raw).hexdigest(), "matched_turns": len(captured),
            "raw_answers_retained_in_private_input": True}


def check(directory, recording=None):
    dataset = directory / "eval_dataset_50.json"
    manifest = directory / "corpus_manifest.json"
    retrieval = directory / "rag_ablation_results.csv"
    dialogue = directory / "e2e_eval_results.csv"
    cases = indexed(json.loads(dataset.read_bytes()), lambda row: row["case_id"])
    chunks = indexed(json.loads(manifest.read_bytes())["chunks"], lambda row: row["id"])
    dialogue_data = csv_rows(dialogue)
    result = {"sha256": {path.name: sha256(path.read_bytes()).hexdigest()
                         for path in (dataset, manifest, retrieval, dialogue)},
              "retrieval": retrieval_rows(cases, set(chunks), csv_rows(retrieval)),
              "dialogue": dialogue_rows(cases, dialogue_data)}
    retrieval_ids = {row["case"] for row in result["retrieval"]["per_case"]}
    used = {key for key, _ in result["dialogue"]["knowledge_search_turns"]}
    increased = {row["case"] for row in result["retrieval"]["per_case"]
                 if row["hybrid_minus_vector_reranked"]["recall_at_5"] > 0}
    decreased = {row["case"] for row in result["retrieval"]["per_case"]
                 if row["hybrid_minus_vector_reranked"]["recall_at_5"] < 0}
    result["retrieval_dialogue_overlap"] = {
        "recall_improved": sorted(increased), "recall_regressed": sorted(decreased),
        "recall_unchanged": len(retrieval_ids - increased - decreased),
        "retrieval_cases_with_observed_search": sorted(retrieval_ids & used),
        "improved_cases_with_observed_search": sorted(increased & used),
    }
    catalogue = directory.parent.parent / "resources/store-catalog/records.json"
    if catalogue.is_file():
        accessories = [row for row in json.loads(catalogue.read_bytes()) if row["kind"] == "accessory"]
        prepared = {row["id"]: row["details"]["compatibility"] for row in accessories
                    if row["details"].get("compatibility")}
        result["published_accessory_evidence"] = {
            "catalogue_sha256": sha256(catalogue.read_bytes()).hexdigest(),
            "accessories": len(accessories), "with_evidence": sorted(prepared),
            "exact_pair_entries": sum(bool(item.get("phoneId")) for values in prepared.values() for item in values),
            "series_entries": sum(bool(item.get("phoneSeries")) for values in prepared.values() for item in values),
        }
    if recording:
        result["historical_recording"] = verify_recording(recording, dialogue_data)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=ROOT)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--recording", type=Path, help="Verify an optional private historical JSONL")
    args = parser.parse_args()
    report = json.dumps(check(args.input, args.recording), indent=2) + "\n"
    if args.out:
        with args.out.open("x", encoding="utf-8") as output:
            output.write(report)
    else:
        print(report, end="")
