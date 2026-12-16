"""Verify catalogue version reporting against two synthetic effective snapshots."""

import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import store_catalog as catalog


def check(baseline):
    row = {"id": "synthetic-clip", "kind": "accessory", "name": "合成配件", "series": "测试组",
           "checked_on": "2026-05-01", "region": "CN", "source_url": "https://www.mi.com/",
           "details": {"fields": {"额定输出": "合成旧值"}}}
    newer = deepcopy(row)
    newer["checked_on"] = "2026-05-02"
    newer["details"]["fields"]["额定输出"] = "合成新值"
    with TemporaryDirectory(dir=ROOT, prefix=".catalogue-test-") as temp:
        root = Path(temp)
        index = root / "sources.json"
        index.write_text("[]", encoding="utf-8")
        result = []
        for name, effective in (("requested", row), ("kept_newer", newer)):
            snap = root / f"{name}.json"
            snap.write_text(json.dumps([effective], ensure_ascii=False), encoding="utf-8")
            docs = root / name
            rows = catalog.effective_document_rows([row], snap)
            catalog.write_documents(rows, docs)
            input_hash = catalog.coverage([row], index, root / "absent.json")["snapshot_sha256"]
            document_hash = sha256((docs / "store-synthetic-clip.md").read_bytes()).hexdigest()
            result.append({"scenario": name, "input_sha256": input_hash, "document_sha256": document_hash,
                           "effective_checked_on": effective["checked_on"]})
            if not baseline:
                manifest = catalog.document_manifest([row], rows, docs, database_effective=True)
                assert manifest["documents"][0]["sha256"] == document_hash
                result[-1]["manifest"] = manifest
        first, second = result
        assert first["input_sha256"] == second["input_sha256"]
        assert first["document_sha256"] != second["document_sha256"]
        if not baseline:
            assert first["manifest"]["requested_sha256"] == second["manifest"]["requested_sha256"]
            assert first["manifest"]["effective_sha256"] != second["manifest"]["effective_sha256"]
            assert second["manifest"]["newer_effective_ids"] == ["synthetic-clip"]
    return {"source": "synthetic_effective_snapshots", "results": result}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = check(args.baseline)
    if args.out:
        with args.out.open("x", encoding="utf-8") as output:
            json.dump(result, output, ensure_ascii=False, indent=2)
    print("PASS: same requested snapshot, different effective document and version")
