import json
import sys
from pathlib import Path

import pytest

for folder in ("src", "lab"):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / folder))

from paper import ch007_options, db, journal, runtime


@pytest.fixture(autouse=True)
def _own_ledger(tmp_path):
    original = db._DATA_DIR
    db.reset_for_tests(str(tmp_path))
    yield
    db.reset_for_tests(original)


def test_level_inputs_are_stored_with_the_signal():
    inputs = {"price": 128.71, "atr": 2.3, "atr_is_fallback": False}
    sid = journal.record_signal({"symbol": "DUK", "decision": "REJECT", "level_inputs": inputs}, strategy="s")
    row = db.query_one("SELECT detail_json FROM audit WHERE entity_id=? AND event='level_inputs'", (sid,))
    assert json.loads(row["detail_json"]) == inputs


def test_backup_carries_the_options_test_after_the_shadow_log():
    from paper import shadow_log
    db.connect()
    Path(shadow_log.path()).parent.mkdir(parents=True, exist_ok=True)
    import sqlite3
    sqlite3.connect(shadow_log.path()).execute("create table t(x)").connection.close()
    ch007_options.step()
    out = runtime.backup_now("test")
    names = list(json.loads((Path(out["path"]) / "MANIFEST.json").read_text())["files"])
    shadows = [n for n in names if n.startswith("shadow__")]
    assert out["ok"] and shadows[-1] == "shadow__ch007_options.db" and len(shadows) == 2
