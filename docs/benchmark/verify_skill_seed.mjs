/** Verify the two catalogue Skills on a disposable PostgreSQL-WASM database. */
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const [dist] = process.argv.slice(2);
if (!dist) throw new Error("Usage: node docs/benchmark/verify_skill_seed.mjs PGLITE_DIST");
const { PGlite } = await import(pathToFileURL(resolve(dist, "index.js")).href);
const root = resolve(dirname(fileURLToPath(import.meta.url)), "../../resources/database");
const schema = await readFile(join(root, "schema_pg.sql"), "utf8");
const seed = await readFile(join(root, "specagent_seed.sql"), "utf8");
const db = await PGlite.create();
try {
  for (const table of ["t_intent_node", "t_sample_question", "t_agent_skill"]) {
    const definition = schema.match(new RegExp("CREATE TABLE " + table + " \\([\\s\\S]*?^\\);", "m"));
    assert.ok(definition, table);
    await db.exec(definition[0]);
    const indexes = schema.match(new RegExp("^CREATE (?:UNIQUE )?INDEX [^\\n]* ON " + table + " \\([^\\r\\n]+;$", "gm")) ?? [];
    for (const index of indexes) await db.exec(index);
  }
  const apply = () => db.exec("BEGIN;\n" + seed + "\nCOMMIT;");
  const skills = async () => (await db.query(
    "SELECT skill_code, enabled, deleted, tool_ids, content FROM t_agent_skill ORDER BY sort_order")).rows;
  await apply();
  const initial = await skills();
  assert.deepEqual(initial.map(({ skill_code, enabled, tool_ids }) => ({ skill_code, enabled, tool_ids })), [
    { skill_code: "store_charging_compatibility", enabled: 1, tool_ids: [] },
    { skill_code: "store_charging_troubleshooting", enabled: 1, tool_ids: [] },
  ]);
  assert.match(initial[0].content, /store_compatibility/);
  assert.match(initial[1].content, /store_support/);
  await apply();
  assert.deepEqual(await skills(), initial);
  await db.exec("UPDATE t_agent_skill SET enabled=0, content='admin edit' WHERE skill_code='store_charging_compatibility'");
  await db.exec("UPDATE t_agent_skill SET deleted=1 WHERE skill_code='store_charging_troubleshooting'");
  const changed = await skills();
  await apply();
  assert.deepEqual(await skills(), changed);
  assert.equal((await db.query("SELECT count(*)::int AS count FROM t_intent_node")).rows[0].count, 8);
  assert.equal((await db.query("SELECT count(*)::int AS count FROM t_sample_question")).rows[0].count, 4);
  console.log("PASS: PostgreSQL seed, existing catalogue entries, repeated import, retained admin edit/disable/delete");
} finally {
  await db.close();
}
