import json

from eval.rescore import main, rescore


def row(qid, sql, correct, status="ok"):
    return {"question_id": qid, "db_id": "shop", "condition": "explorer", "status": status, "sql": sql, "correct": correct}


def test_rescore_rechecks_only_fixed_questions(database):
    fixes = {1: "SELECT name FROM items WHERE id = 2"}
    rows = [
        row(1, "SELECT name FROM items WHERE id = 2", False),  # matches the fixed gold → flips
        row(1, "SELECT name FROM items WHERE id = 1", True),   # matched only the old gold → flips back
        row(1, "", False),                                      # no SQL stays wrong
        row(2, "SELECT 1", True),                               # not fixed → untouched
        {"question_id": 1, "condition": "explorer", "status": "error"},
    ]
    out = rescore(rows, fixes, lambda db_id: database)
    assert [r.get("correct") for r in out] == [True, False, False, True, None]
    assert out[0]["gold_fixed"] is True and "gold_fixed" not in out[3]


def test_rescore_leaves_out_a_question_without_a_query(database):
    rows = [row(1, "SELECT 1", True), row(2, "SELECT 1", True), {"question_id": 1, "condition": "explorer", "status": "error"}]
    assert [r["question_id"] for r in rescore(rows, {1: None}, lambda db_id: database)] == [2]


def test_main_keeps_the_original_and_names_the_file_after_the_fixes(tmp_path, monkeypatch):
    results, fixes = tmp_path / "results_x.jsonl", tmp_path / "other_fixes.json"
    results.write_text(json.dumps(row(1, "SELECT 1", True)) + "\n")
    fixes.write_text('[{"question_id": 1, "sql": null}]')
    before = results.read_text()
    monkeypatch.setattr("sys.argv", ["rescore.py", str(results), "--fixes", str(fixes)])
    main()
    assert results.read_text() == before
    assert (tmp_path / "results_x.other_fixes.fixed.jsonl").read_text() == ""
