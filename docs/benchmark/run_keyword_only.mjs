/** PostgreSQL-WASM SQL check on the frozen corpus, using an external local PGlite installation. */
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const [pgliteDirectory, out] = process.argv.slice(2);
if (!pgliteDirectory || !out) throw new Error("Usage: node docs/benchmark/run_keyword_only.mjs PGLITE_DIST NEW_OUT_DIR");
const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, "../..");
const { PGlite } = await import(pathToFileURL(path.join(pgliteDirectory, "index.js")).href);
const { pg_trgm } = await import(pathToFileURL(path.join(pgliteDirectory, "contrib/pg_trgm.js")).href);
const migration = await readFile(path.join(root, "resources/database/upgrades/specagent/pg-keyword.sql"), "utf8");
const query = await readFile(path.join(root, "rag/src/main/resources/keyword/search-pg.sql"), "utf8");
const fixture = JSON.parse(execFileSync("python", ["-X", "utf8", "-c",
  "from build_dataset import chunk, RECORDS; import json; print(json.dumps(list(map(chunk, RECORDS.values()))))"],
{ cwd: here, encoding: "utf8" }));
const rosterBytes = await readFile(path.join(here, "eval_dataset_50.json"));
const catalogueBytes = await readFile(path.join(root, "resources/store-catalog/records.json"));
const checksum = (input) => createHash("sha256").update(input).digest("hex");
const { snapshot_sha256: expected, chunks } = JSON.parse(await readFile(path.join(here, "corpus_manifest.json")));
assert.equal(checksum(catalogueBytes), expected);
assert.deepEqual(fixture.map(({ id }) => id), chunks.map(({ id }) => id));
const cases = JSON.parse(rosterBytes).filter((item) => item.in_rag_ablation);
assert.equal(cases.length, 30);
assert.equal(fixture.length, 121);

const db = await PGlite.create({ extensions: { pg_trgm } });
try {
  await db.exec("CREATE TABLE t_knowledge_vector(id text PRIMARY KEY, content text, collection_name text)");
  await db.exec(migration);
  await db.transaction(async (tx) => {
    for (const row of fixture) await tx.query("INSERT INTO t_knowledge_vector VALUES ($1,$2,'frozen')", [row.id, row.text]);
  });
  const sql = query.replace(":query", "$1").replace(":limit", "$2").replace("/* scope */ TRUE", "v.collection_name='frozen'");
  const results = [];
  for (const item of cases) {
    const { rows } = await db.query(sql, [item.turns[0].user_query, 20]);
    const gold = new Set(item.retrieval_ground_truth.gold_chunk_ids);
    const ranked = rows.slice(0, 5).map(({ id }) => id);
    const hitRanks = ranked.flatMap((id, index) => gold.has(id) ? [index + 1] : []);
    results.push({ case: item.case_id, category: item.category, candidate_count: rows.length,
      candidates: rows.map(({ id }) => id),
      top5: ranked, gold: [...gold], hit_at_5: Number(hitRanks.length > 0),
      recall_at_5: hitRanks.length / gold.size, mrr_at_5: hitRanks.length ? 1 / hitRanks[0] : 0 });
  }
  function summary(rows) {
    return Object.fromEntries(["hit_at_5", "recall_at_5", "mrr_at_5"].map((key) =>
      [key, rows.reduce((total, row) => total + row[key], 0) / rows.length]));
  }
  const categories = new Set(results.map(({ category }) => category));
  const [{ version }] = (await db.query("SELECT version()")).rows;
  const result = { version, source: "new keyword-only SQL run in PGlite", dataset_sha256: checksum(rosterBytes),
    catalogue_sha256: expected, sql_sha256: checksum(query), sample_count: results.length,
    pooled_candidates_limit: 20, summary: summary(results), categories: Object.fromEntries([...categories].map((category) => {
      const rows = results.filter((r) => r.category === category);
      return [category, { n: rows.length, ...summary(rows) }];
    })), results };
  await mkdir(out);
  await writeFile(path.join(out, "keyword-only.json"), JSON.stringify(result, null, 2) + "\n", { flag: "wx" });
  console.log(JSON.stringify(result.summary));
} finally {
  await db.close();
}
