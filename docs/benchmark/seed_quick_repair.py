"""Prepare a PostgreSQL keyword fixture for the repository's public quick-repair document."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from build_dataset import chunk, RECORDS

ROOT = Path(__file__).resolve().parents[2]
KB_ID = "960000000000000041"
DOC_ID = "960000000000000042"
CHUNK_ID = "960000000000000043"
COLLECTION = "specagent_quick_repair_ab"


def quote(value):
    return "'" + value.replace("'", "''") + "'"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    args.out.mkdir(exist_ok=False)
    record = RECORDS["quick-repair"]
    data = chunk(record)
    source = data["source_url"]
    content = f"{data['text']}\n核对日期：{record['checked_on']}\n官方出处：{source}"
    digest = sha256(content.encode()).hexdigest()
    metadata = json.dumps({"doc_id": DOC_ID, "chunk_index": 0, "source_url": source})
    title = record["name"]
    seed = f"""
BEGIN;
INSERT INTO t_knowledge_base (id, name, embedding_model, collection_name, created_by)
VALUES ('{KB_ID}', {quote(title)}, 'qwen-emb-8b', '{COLLECTION}', '1')
ON CONFLICT (id) DO NOTHING;
INSERT INTO t_knowledge_document
    (id, kb_id, doc_name, chunk_count, file_url, file_type, mime_type, file_size, status,
     source_type, source_location, created_by)
VALUES ('{DOC_ID}', '{KB_ID}', {quote(title)}, 1, {quote(source)}, 'md', 'text/markdown', {len(content.encode())},
        'success', 'url', {quote(source)}, '1')
ON CONFLICT (id) DO UPDATE SET file_size = EXCLUDED.file_size
WHERE t_knowledge_document.kb_id = EXCLUDED.kb_id
    AND t_knowledge_document.source_location = EXCLUDED.source_location;
INSERT INTO t_knowledge_chunk (id, kb_id, doc_id, chunk_index, content, content_hash, char_count, created_by)
VALUES ('{CHUNK_ID}', '{KB_ID}', '{DOC_ID}', 0, {quote(content)}, '{digest}', {len(content)}, '1')
ON CONFLICT (id) DO UPDATE SET content = EXCLUDED.content, content_hash = EXCLUDED.content_hash,
    char_count = EXCLUDED.char_count
WHERE t_knowledge_chunk.kb_id = EXCLUDED.kb_id AND t_knowledge_chunk.doc_id = EXCLUDED.doc_id;
INSERT INTO t_knowledge_vector (id, collection_name, content, metadata, embedding)
VALUES ('{CHUNK_ID}', '{COLLECTION}', {quote(content)}, {quote(metadata)}::jsonb, NULL)
ON CONFLICT (id) DO UPDATE SET content = EXCLUDED.content, metadata = EXCLUDED.metadata
WHERE t_knowledge_vector.collection_name = EXCLUDED.collection_name
    AND t_knowledge_vector.metadata->>'doc_id' = EXCLUDED.metadata->>'doc_id'
    AND t_knowledge_vector.embedding IS NULL;
DO $verify$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM t_knowledge_base kb
        JOIN t_knowledge_document d ON d.kb_id = kb.id
        JOIN t_knowledge_chunk c ON c.doc_id = d.id
        JOIN t_knowledge_vector v ON v.id = c.id AND v.collection_name = kb.collection_name
        WHERE kb.id = '{KB_ID}' AND d.id = '{DOC_ID}' AND c.id = '{CHUNK_ID}'
            AND c.content_hash = '{digest}' AND c.content = v.content
            AND v.metadata->>'doc_id' = d.id AND v.embedding IS NULL
    ) THEN
        RAISE EXCEPTION 'quick-repair document and keyword fixture disagree';
    END IF;
END
$verify$;
ANALYZE t_knowledge_vector;
COMMIT;
"""
    (args.out / "seed.sql").write_text(seed, encoding="utf-8")
    query_path = ROOT / "rag/src/main/resources/keyword/search-pg.sql"
    query = query_path.read_text(encoding="utf-8").rstrip().removesuffix(";")
    dataset = json.loads((Path(__file__).parent / "eval_dataset_50.json").read_bytes())
    case = next(row for row in dataset if row["case_id"] == "AS-04")
    probe = f"""
SELECT indexname FROM pg_indexes WHERE tablename = 't_knowledge_vector'
    AND indexname IN ('idx_store_kw_lexemes', 'idx_store_kw_trigrams') ORDER BY indexname;
SELECT id, collection_name, metadata->>'source_url', embedding IS NULL AS keyword_only
FROM t_knowledge_vector WHERE id = '{CHUNK_ID}';
SELECT id, collection_name, score FROM (
{query.replace(':query', quote(case['turns'][0]['user_query'])).replace(':limit', '10')}
) hits;
"""
    (args.out / "probe.sql").write_text(probe, encoding="utf-8")
    manifest = {"collection": COLLECTION, "document_id": DOC_ID, "chunk_id": CHUNK_ID, "public_source": source,
                "catalogue_id": record["id"], "checked_on": record["checked_on"], "content_sha256": digest,
                "retriever_sha256": sha256(query_path.read_bytes()).hexdigest(), "indexed": "PostgreSQL keyword",
                "embedding": None, "probe_case": case["case_id"], "probe_query": case["turns"][0]["user_query"]}
    (args.out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
