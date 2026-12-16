"""Run five equal-candidate retrieval variants on the frozen public-catalogue benchmark."""

import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
from statistics import mean
import time

from build_dataset import CATALOGUE, DESTINATION, RECORDS, ROOT, chunk


VEC_MODEL = "bge-small-zh-v1.5"
RERANK_MODEL = "bge-reranker-base"
VARIANTS = ("vec_only", "vec_rerank", "pg_hybrid_rrf_rerank", "pg_keyword_only", "pg_hybrid_rrf_only")
POOL = 20
FINAL = 5
RRF_K = 20
COLLECTION = "store-eval"
MIGRATION = ROOT / "resources/database/upgrades/specagent/pg-keyword.sql"
KEYWORD_SQL = ROOT / "rag/src/main/resources/keyword/search-pg.sql"


def milliseconds(start):
    return round((time.perf_counter() - start) * 1000, 3)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_lexical(db, keyword):
    expected = ("支持 90w 澎湃秒充", "小米 14pro 参数", "支持 90w 澎湃秒充")
    got = db.execute("SELECT store_keyword_text(%s),store_keyword_text(%s),store_keyword_text(%s)",
                     ("支持90W澎湃秒充", "小米14Pro参数", "支持90 W澎湃秒充")).fetchone()
    assert got == expected, (got, expected)
    temp = "test-lexical"
    other = "test-other"
    with db.transaction():
        for identifier, scope, content in [
            ("test-pro", temp, "小米14Pro支持90W澎湃秒充，" + "屏幕与影像参数。" * 35),
            ("test-ultra", temp, "小米14Ultra支持120W充电。"),
            ("test-other", other, "小米14Pro支持90W澎湃秒充。"),
        ]:
            db.execute("INSERT INTO t_knowledge_vector(id,collection_name,content) VALUES(%s,%s,%s)",
                       (identifier, scope, content))
        short = [row[0] for row in db.execute(keyword, ("澎湃秒充", temp, POOL))]
        model = [row[0] for row in db.execute(keyword, ("14 Pro 90 W", temp, POOL))]
        assert short == ["test-pro"], short
        assert model[0] == "test-pro" and "test-other" not in model, model
        db.execute("UPDATE t_knowledge_vector SET content = '已更正为小米18Ultra' WHERE id='test-pro'")
        assert not list(db.execute(keyword, ("90 W", temp, POOL)))
        db.execute("DELETE FROM t_knowledge_vector WHERE id='test-ultra'")
        assert not list(db.execute(keyword, ("120w", temp, POOL)))
        db.execute("DELETE FROM t_knowledge_vector WHERE collection_name IN (%s,%s)", (temp, other))
    print("Verified attached tokens, long-chunk Chinese search, filtering, update and delete", flush=True)


def check_existing_rows_migrate(db, migration, keyword):
    with db.transaction(force_rollback=True):
        db.execute("CREATE SCHEMA store_eval_upgrade")
        db.execute("SET LOCAL search_path TO store_eval_upgrade,public")
        db.execute("CREATE TABLE t_knowledge_vector("
                   "id varchar(20) PRIMARY KEY, collection_name varchar(64) NOT NULL, "
                   "content text, metadata jsonb, embedding vector(1536))")
        db.execute("INSERT INTO t_knowledge_vector(id,collection_name,content) "
                   "VALUES('previous','old','旧记录支持90W澎湃秒充')")
        db.execute(migration)
        db.execute(migration)
        assert [r[0] for r in db.execute(keyword, ("90W", "old", POOL))] == ["previous"]
        indexes = {r[0] for r in db.execute("SELECT indexname FROM pg_indexes "
                                             "WHERE schemaname='store_eval_upgrade'")}
        assert {"idx_store_kw_lexemes", "idx_store_kw_trigrams"}.issubset(indexes)
        db.execute("SET LOCAL enable_seqscan=off")
        for expression, expected in (
            ("to_tsvector('simple', store_keyword_text(content)) @@ to_tsquery('simple','90w')",
             "idx_store_kw_lexemes"),
            ("store_keyword_text(content) %> '澎湃秒充'", "idx_store_kw_trigrams"),
        ):
            plan = "\n".join(r[0] for r in db.execute(
                "EXPLAIN (COSTS OFF) SELECT id FROM t_knowledge_vector WHERE " + expression))
            assert expected in plan, plan
    print("Verified idempotent keyword migration on an existing 1536-dimensional table", flush=True)


def get_models(models, threads):
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    import torch
    from transformers import AutoModel, AutoModelForSequenceClassification, AutoTokenizer

    torch.set_num_threads(threads)
    encoder = AutoModel.from_pretrained(models / VEC_MODEL, use_safetensors=True).eval()
    embed_tokenizer = AutoTokenizer.from_pretrained(models / VEC_MODEL)
    reranker = AutoModelForSequenceClassification.from_pretrained(
        models / RERANK_MODEL, use_safetensors=True).eval()
    rank_tokenizer = AutoTokenizer.from_pretrained(models / RERANK_MODEL)

    def embed(values):
        matrix = []
        for offset in range(0, len(values), 16):
            model_inputs = embed_tokenizer(values[offset:offset + 16], return_tensors="pt",
                                          padding=True, truncation=True, max_length=384)
            with torch.inference_mode():
                vectors = encoder(**model_inputs).last_hidden_state[:, 0]
                matrix.extend(torch.nn.functional.normalize(vectors, dim=1).tolist())
        return matrix

    def rerank(query, candidates, contents):
        included = [contents[identifier] for identifier in candidates]
        scores = []
        for offset in range(0, len(included), 8):
            subset = included[offset:offset + 8]
            model_inputs = rank_tokenizer([query] * len(subset), subset, return_tensors="pt",
                                          padding=True, truncation=True, max_length=384)
            with torch.inference_mode():
                scores.extend(reranker(**model_inputs).logits.flatten().tolist())
        return sorted(candidates, key=dict(zip(candidates, scores, strict=True)).__getitem__, reverse=True)

    return embed, rerank


def evaluate(dataset, embed, rerank, prepare_candidates, *, keyword_timing_available=True):
    chunks = {row["id"]: row["text"] for row in map(chunk, RECORDS.values())}
    chunk_ids = sorted(chunks)
    vector_search, keyword_search = prepare_candidates(chunk_ids, chunks, embed([chunks[key] for key in chunk_ids]))
    rerank("手机参数", chunk_ids[:2], chunks)
    observations = []
    for case in dataset:
        query = case["turns"][0]["user_query"]
        gold = set(case["retrieval_ground_truth"]["gold_chunk_ids"])
        began = time.perf_counter()
        query_vec = embed(["为这个句子生成表示以用于检索相关文章：" + query])[0]
        vector = vector_search(query_vec)
        vec_ms = milliseconds(began)
        began = time.perf_counter()
        lexical = keyword_search(case["case_id"], query)
        lexical_ms = milliseconds(began) if keyword_timing_available else None
        rank_score = {}
        for channel in (vector, lexical):
            for rank, identifier in enumerate(channel, 1):
                rank_score[identifier] = rank_score.get(identifier, 0) + 1 / (RRF_K + rank)
        hybrid = sorted(rank_score, key=lambda key: (-rank_score[key], key))[:POOL]
        hybrid_ms = vec_ms + lexical_ms + milliseconds(began) if lexical_ms is not None else None
        assert len(vector) == len(hybrid) == POOL
        combinations = ((vector, vec_ms, False), (vector, vec_ms, True), (hybrid, hybrid_ms, True),
                        (lexical, lexical_ms, False), (hybrid, hybrid_ms, False))
        for variant, (pool, retrieval_ms, use_rerank) in zip(VARIANTS, combinations, strict=True):
            began = time.perf_counter()
            ordered = rerank(query, pool, chunks) if use_rerank else pool
            rank_ms = milliseconds(began) if use_rerank else 0
            top = ordered[:FINAL]
            first = next((index for index, key in enumerate(top, 1) if key in gold), 0)
            observations.append({
                "case_id": case["case_id"], "category": case["category"], "config_group": variant,
                "candidate_count": len(pool), "reranker_inputs": len(pool) if use_rerank else 0,
                "candidate_ids": "|".join(pool), "top5_chunk_ids": "|".join(top),
                "first_gold_rank": first, "hit_at_5": int(first > 0),
                "recall_at_5": len(gold.intersection(top)) / len(gold),
                "rr_at_5": 1 / first if first else 0, "retrieval_ms": retrieval_ms, "rerank_ms": rank_ms,
            })
        print(case["case_id"], flush=True)
    return observations


def postgres_candidates(db, keyword):
    def prepare(chunk_ids, chunks, vectors):
        db.execute("DELETE FROM t_knowledge_vector WHERE collection_name=%s", (COLLECTION,))
        with db.cursor() as cur:
            cur.executemany("INSERT INTO t_knowledge_vector(id,collection_name,content,embedding) "
                            "VALUES(%s,%s,%s,%s::vector)",
                            [(key, COLLECTION, chunks[key], json.dumps(vector))
                             for key, vector in zip(chunk_ids, vectors, strict=True)])
        db.execute("ANALYZE t_knowledge_vector")

        def vector_search(query_vec):
            return [row[0] for row in db.execute(
                "SELECT id FROM t_knowledge_vector WHERE collection_name=%s "
                "ORDER BY embedding <=> %s::vector, id LIMIT %s", (COLLECTION, json.dumps(query_vec), POOL))]

        def keyword_search(_case, query):
            return [row[0] for row in db.execute(keyword, (query, COLLECTION, POOL))]

        return vector_search, keyword_search

    return prepare


def offline_candidates(path, dataset_path, cases):
    import numpy as np

    evidence = json.loads(path.read_bytes())
    if (evidence["dataset_sha256"] != sha(dataset_path) or evidence["catalogue_sha256"] != sha(CATALOGUE)
            or evidence["sql_sha256"] != sha(KEYWORD_SQL) or evidence["pooled_candidates_limit"] != POOL):
        raise ValueError("keyword input hashes or candidate budget differ")
    recorded = {row["case"]: row["candidates"] for row in evidence["results"]}
    if len(recorded) != len(evidence["results"]) or set(recorded) != {case["case_id"] for case in cases}:
        raise ValueError("keyword input has missing, duplicate or unexpected cases")

    def prepare(chunk_ids, chunks, vectors):
        for case, ids in recorded.items():
            if len(ids) > POOL or len(ids) != len(set(ids)) or set(ids) - chunks.keys():
                raise ValueError(f"invalid keyword candidates for {case}")
        matrix = np.array(vectors, dtype=np.float32)
        if matrix.shape != (len(chunks), 512):
            raise ValueError("expected 512-dimensional embeddings")

        def vector_search(query_vec):
            scores = matrix @ np.asarray(query_vec, dtype=np.float32)
            return [chunk_ids[index] for index in np.argsort(-scores, kind="stable")[:POOL]]

        return vector_search, lambda case, _query: recorded[case]

    return prepare


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--port", type=int, default=29432)
    parser.add_argument("--database", default="store_eval")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--sql-only", action="store_true")
    parser.add_argument("--keyword-observations", type=Path,
                        help="Use recorded PostgreSQL-WASM keyword candidates and in-memory exact cosine")
    args = parser.parse_args()
    if not re.fullmatch(r"store_eval(?:_[a-z0-9_]+)?", args.database):
        parser.error("use a dedicated store_eval database")
    if args.sql_only and args.keyword_observations:
        parser.error("--sql-only requires native PostgreSQL")
    if not args.sql_only:
        if args.models is None or args.out is None or args.out.resolve() == DESTINATION.resolve():
            parser.error("provide --models and a fresh --out directory outside the historical baseline")
        args.out.mkdir(parents=True, exist_ok=False)
    manifest = json.loads((DESTINATION / "corpus_manifest.json").read_text(encoding="utf-8"))
    if sha(CATALOGUE) != manifest["snapshot_sha256"]:
        raise RuntimeError("Catalog file drifted from the frozen benchmark")
    dataset_path = DESTINATION / "eval_dataset_50.json"
    kept = [case for case in json.loads(dataset_path.read_bytes()) if case["in_rag_ablation"]]
    if args.keyword_observations:
        candidates = offline_candidates(args.keyword_observations, dataset_path, kept)
        observations = evaluate(kept, *get_models(args.models, args.threads), candidates,
                                keyword_timing_available=False)
        engine = "PGlite keyword SQL candidates + in-memory exact cosine"
    else:
        import psycopg

        keyword = KEYWORD_SQL.read_text(encoding="utf-8").replace(
            "/* scope */ TRUE", "v.collection_name = :collection"
        ).replace("%>", "%%>").replace(":query", "%s").replace(":collection", "%s").replace(":limit", "%s")
        with psycopg.connect(host="127.0.0.1", port=args.port, dbname=args.database, user="postgres",
                             autocommit=True, connect_timeout=5) as db:
            db.execute("CREATE EXTENSION IF NOT EXISTS vector")
            db.execute("CREATE TABLE IF NOT EXISTS t_knowledge_vector("
                       "id text PRIMARY KEY, collection_name text NOT NULL, content text, embedding vector(512))")
            migration = MIGRATION.read_text(encoding="utf-8")
            db.execute(migration)
            db.execute(migration)
            check_lexical(db, keyword)
            check_existing_rows_migrate(db, migration, keyword)
            if args.sql_only:
                return
            candidates = postgres_candidates(db, keyword)
            observations = evaluate(kept, *get_models(args.models, args.threads), candidates)
            engine = "native PostgreSQL + pgvector"
    path = args.out / "rag_ablation_results.csv"
    with path.open("x", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=observations[0])
        writer.writeheader()
        writer.writerows(observations)
    scores = {}
    for variant in VARIANTS:
        rows = [row for row in observations if row["config_group"] == variant]
        scores[variant] = {metric: mean(row[metric] for row in rows)
                           for metric in ("hit_at_5", "recall_at_5", "rr_at_5")}
    base, hybrid = (scores[variant] for variant in VARIANTS[1:3])
    gain = hybrid["recall_at_5"] - base["recall_at_5"]
    reduction = gain / (1 - base["recall_at_5"]) if base["recall_at_5"] < 1 else None
    summary = {"cases": len(kept), "chunks": len(manifest["chunks"]), "scores": scores,
               "engine": engine, "dataset_sha256": sha(dataset_path), "keyword_sql_sha256": sha(KEYWORD_SQL),
               "keyword_observations_sha256": sha(args.keyword_observations) if args.keyword_observations else None,
               "recall_gain": gain, "relative_miss_reduction": reduction,
               "offline_gate_passed": ((gain >= 0.05 or (reduction or 0) >= 0.25)
                                       and hybrid["rr_at_5"] >= base["rr_at_5"]),
               "snapshot": manifest["snapshot_sha256"], "model_hashes": {
                   model: sha(args.models / model / "model.safetensors")
                   for model in (VEC_MODEL, RERANK_MODEL)}}
    (args.out / "rag_ablation_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
