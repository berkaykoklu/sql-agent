import json

import pytest

from eval import make_heldout
from eval.make_heldout import heldout, unseen


def test_heldout_excludes_minidev_ids_and_repeated_question_texts():
    minidev = [{"question_id": 1, "question": "How many cards?", "difficulty": "simple"}]
    dev = ([{"question_id": 1, "question": "How many cards?", "difficulty": "simple"},
            {"question_id": 2, "question": "  how many CARDS? ", "difficulty": "simple"}]
           + [{"question_id": i, "question": f"q{i}", "difficulty": d}
              for i, d in zip(range(3, 103), ["simple"] * 50 + ["moderate"] * 30 + ["challenging"] * 20)])
    picked = heldout(dev, minidev, {"simple": 5, "moderate": 3, "challenging": 50})
    assert {q["question_id"] for q in picked}.isdisjoint({1, 2})
    counts = [q["difficulty"] for q in picked]
    assert (counts.count("simple"), counts.count("moderate"), counts.count("challenging")) == (5, 3, 20)
    assert picked == heldout(dev, minidev, {"simple": 5, "moderate": 3, "challenging": 50})


def test_unseen_drops_minidev_ids_and_repeated_texts_deterministically():
    minidev = [{"question_id": 1, "question": "How many cards?"}]
    dev = [{"question_id": 1, "question": "other text"},
           {"question_id": 2, "question": "  how many CARDS? "},
           {"question_id": 3, "question": "How many sets?"}]
    assert [q["question_id"] for q in unseen(dev, minidev)] == [3]


def test_a_second_set_takes_no_question_of_the_first_set(tmp_path, monkeypatch):
    def question(i):
        return {"question_id": i, "question": f"q{i}", "difficulty": "simple"}

    def draw(*args):
        monkeypatch.setattr("sys.argv", ["make_heldout.py", str(tmp_path / "dev.json"), *args])
        make_heldout.main()

    (tmp_path / "dev.json").write_text(json.dumps([question(i) for i in range(30)]))
    (tmp_path / "minidev.json").write_text(json.dumps([question(0)]))
    monkeypatch.setattr(make_heldout, "QUESTIONS", tmp_path / "minidev.json")
    first, second = tmp_path / "first.json", tmp_path / "second.json"
    draw("--out", str(first), "--simple", "20")
    draw("--out", str(second), "--simple", "20", "--exclude", str(first))
    ids = [{q["question_id"] for q in json.loads(f.read_text())} for f in (first, second)]
    assert [len(i) for i in ids] == [20, 9] and not ids[0] & ids[1] and 0 not in ids[0] | ids[1]
    with pytest.raises(FileExistsError):  # a held-out set is evidence; a second draw must not replace it
        draw("--out", str(first))
