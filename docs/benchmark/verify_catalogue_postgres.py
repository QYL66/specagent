"""Exercise production catalogue upserts, snapshots and rendering in a fresh Compose database."""

import argparse
from base64 import b64decode
from copy import deepcopy
import json
from pathlib import Path
import re
from secrets import token_hex
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import store_catalog as catalog


def record(suffix, value, checked="2026-05-02", revision=None):
    details = {"fields": {"测试标签": value, "演练资料": "合成样本"}}
    if revision is not None:
        details["catalogueRevision"] = revision
    return {"id": f"fixture-{suffix}", "kind": "policy", "name": f"Catalog fixture {suffix}",
            "series": "import-fixture", "region": "CN", "source_url": "https://www.mi.com/",
            "checked_on": checked, "details": details}


def run(compose, database, out):
    def psql(db, sql, transaction=True):
        args = [*compose, "exec", "-T", "postgres", "psql", "-X", "-U", "postgres", "-d", db,
                "-v", "ON_ERROR_STOP=1", "-Atq", "-f", "-"]
        if transaction:
            args.append("--single-transaction")
        return subprocess.run(args, input=sql.encode(), capture_output=True, timeout=40)

    def execute(db, sql, transaction=True):
        response = psql(db, sql, transaction)
        if response.returncode:
            raise RuntimeError(response.stderr.decode(errors="replace"))
        return response.stdout.strip()

    execute("postgres", f"CREATE DATABASE {database};", transaction=False)
    execute(database, (ROOT / "mcp-server/src/main/resources/db/specagent.sql").read_text(encoding="utf-8"))

    def import_rows(name, rows, *, after_commit=False):
        root = out / name
        root.mkdir()
        (root / "input.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        requested = catalog.read_snapshot(root / "input.json")
        effective_file = root / "effective.json"
        effective_file.write_bytes(b64decode(execute(database, catalog.sql_for(requested, True)), validate=True))
        if after_commit:
            return None
        effective = catalog.effective_document_rows(requested, effective_file)
        docs = root / "docs"
        catalog.write_documents(effective, docs)
        manifest = catalog.document_manifest(requested, effective, docs, database_effective=True)
        (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return manifest

    def persisted(suffix):
        return execute(database, "SELECT details->'fields'->>'测试标签' FROM store_catalog "
                       f"WHERE id='fixture-{suffix}';").decode()

    initial = [record("a", "A1", revision=1), record("b", "B1"), record("c", "C2")]
    change = [record("a", "A2", revision=2), record("c", "C1", "2026-05-01")]
    original = import_rows("01-initial", initial)
    failed_sql = catalog.sql_for(change, True) + "SELECT 1/0;"
    failed = psql(database, failed_sql)
    assert failed.returncode and b"division by zero" in failed.stderr
    assert [persisted(suffix) for suffix in "abc"] == ["A1", "B1", "C2"]

    import_rows("02-interrupted-after-commit", change, after_commit=True)
    assert [persisted(suffix) for suffix in "abc"] == ["A2", "B1", "C2"]
    repaired = import_rows("03-rerun", change)
    repeated = import_rows("04-rerun", change)
    assert repaired == repeated and repaired["newer_effective_ids"] == ["fixture-c"]
    assert {doc["record_id"] for doc in repaired["documents"]} == {"fixture-a", "fixture-c"}

    stale = import_rows("05-old-batch-replayed", initial)
    assert stale["same_day_preserved_ids"] == ["fixture-a"] and persisted("a") == "A2"
    assert {row["record_id"]: row["sha256"] for row in stale["documents"]} == (
        {row["record_id"]: row["sha256"] for row in original["documents"]}
        | {row["record_id"]: row["sha256"] for row in repaired["documents"]})
    unversioned = deepcopy(initial[0])
    del unversioned["details"]["catalogueRevision"]
    import_rows("06-unversioned-replay", [unversioned])
    assert persisted("a") == "A2"

    before_style = [record("legacy", "old")]
    import_rows("07-legacy-initial", before_style)
    import_rows("08-legacy-change", [record("legacy", "new")])
    import_rows("09-legacy-replay", before_style)
    assert persisted("legacy") == "old"
    return {"postgres": execute(database, "SHOW server_version;").decode(), "database": database,
            "cases": {"rollback_after_upsert": "passed", "restart_after_commit_before_document_render": "passed",
                      "two_repeat_manifests_equal": "passed", "same_day_versioned_replay_protected": "passed",
                      "unversioned_replay_of_versioned_record_protected": "passed",
                      "unversioned_legacy_replay_observed": "last accepted input overwrites equal date"},
            "final": {suffix: persisted(suffix) for suffix in "abc"}, "index_status": "outside this fixture"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compose-project", required=True)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"specagent-[a-z0-9-]+-review-[a-z0-9-]+", args.compose_project):
        parser.error("Use a dedicated SpecAgent review Compose project.")
    args.out.mkdir(parents=True, exist_ok=False)
    compose = ["docker", "compose", "-p", args.compose_project, "--env-file", str(args.env_file.resolve()),
               "-f", str(ROOT / "local/compose.yaml")]
    report = run(compose, "catalogue_review_" + token_hex(4), args.out)
    (args.out / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"PASS: {len(report['cases'])} PostgreSQL catalogue checks")
