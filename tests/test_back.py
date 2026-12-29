import json

import pytest
from test_agent import FakeClient, reply

from eval import back
from sqlagent.explain import explain

SAME, OTHER = "<verdict>SAME</verdict>", "<verdict>DIFFERENT</verdict><difference>It counts rows,\n not fruits.</difference>"


def test_the_writer_never_sees_the_question_and_the_judge_never_sees_the_sql(database):
    client = FakeClient([reply("How many rows of items are there?"), reply(OTHER)])
    sql = "SELECT count(*) AS secret_alias FROM items WHERE name <> 'zzz'"
    answered, cost = explain(client, sql, database)
    verdict, difference, more = back.judge(client, "How many fruits?", answered)
    assert (verdict, difference) == ("DIFFERENT", "It counts rows, not fruits.") and cost > 0 and more > 0
    writer, judge = (json.dumps(c["messages"], ensure_ascii=False) for c in client.calls)
    assert "secret_alias" in writer and "items.name: " in writer and "fruits" not in writer
    assert "How many fruits?" in judge and "How many rows of items" in judge and "secret_alias" not in judge


@pytest.mark.parametrize(("text", "verdict"), [
    (SAME, "SAME"), (OTHER, "DIFFERENT"), (SAME + "<difference>none</difference>", "SAME"),
    ("", "INVALID"), ("SAME", "INVALID"), (SAME + OTHER, "INVALID"), ("<verdict>DIFFERENT</verdict>", "INVALID"), ("<verdict>DIFFERENT</verdict><difference> </difference>", "INVALID")])
def test_the_verdict(text, verdict):
    got, difference, _ = back.judge(FakeClient([reply(text)]), "a", "b")
    assert got == verdict and bool(difference) == (verdict == "DIFFERENT")


def run(monkeypatch, tmp_path, database, replies, *more):
    answers = [{"question_id": i, "db_id": "shop", "status": "ok", "sql": sql, "correct": True} for i, sql in ((1, "SELECT 1"), (2, "SELECT 2"), (3, " "))]
    (tmp_path / "a.jsonl").write_text("".join(json.dumps(r) + "\n" for r in [*answers, {"question_id": 1, "status": "error"}]))
    (tmp_path / "q.json").write_text(json.dumps([{"question_id": i, "question": f"q{i}"} for i in (1, 2, 3)]))
    monkeypatch.setattr(back, "bird_sqlite", lambda db_id: database)
    monkeypatch.setattr(type(back.LUNA), "client", lambda self: FakeClient(replies))
    monkeypatch.setattr("sys.argv", ["back.py", str(tmp_path / "a.jsonl"), "--questions", str(tmp_path / "q.json"), "--out", str(tmp_path / "o.jsonl"), "--workers", "1", *more])
    back.main()
    return [json.loads(line) for line in (tmp_path / "o.jsonl").read_text().splitlines()]


def test_a_run_scores_with_the_corrected_key_and_continues(monkeypatch, tmp_path, database, capsys):
    (tmp_path / "f.json").write_text(json.dumps([{"question_id": 1, "sql": "SELECT 1"}, {"question_id": 2, "sql": "SELECT 9"}, {"question_id": 3, "sql": None}]))
    fixes = ("--fixes", str(tmp_path / "f.json"))
    first = run(monkeypatch, tmp_path, database, [reply("one"), reply(SAME)], *fixes, "--limit", "1")
    assert [(r["question_id"], r["correct"], r["answered"], r["verdict"]) for r in first] == [(1, True, "one", "SAME")]
    both = run(monkeypatch, tmp_path, database, [reply("two"), reply(OTHER)], *fixes)
    assert [(r["question_id"], r["correct"], r["verdict"]) for r in both] == [(1, True, "SAME"), (2, False, "DIFFERENT")]
    assert "right answers: 0 of 1 with a warning\nwrong answers: 1 of 1 with a warning" in capsys.readouterr().out


def test_a_run_stops_at_the_limit_of_the_cost(monkeypatch, tmp_path, database):
    assert len(run(monkeypatch, tmp_path, database, [reply("one"), reply(SAME)], "--max-cost", "0.0000001")) == 1
