"""Make a Turkish copy of mini-dev: the questions of BIRDTurk with the SQL and the databases of mini-dev.

    uv run python eval/make_turkish.py data/birdturk/dev_tr.json     # writes data/minidev_tr.json

Then only the language of the question is different, and a run can be compared with an English run.
BIRDTurk (https://huggingface.co/datasets/metunlp/birdturk) has the licence CC BY-NC-SA 4.0, so its questions are not in this repository.
"""
import argparse
import json
import re
from pathlib import Path

from sqlagent.db import QUESTIONS

# mini-dev changed the meaning of these three after BIRDTurk translated them: four players, not five; the owner, not the editor;
# the average of all heroes, not of each hero
EDITED = {581, 791, 1135}


def literals(sql: str) -> set[str]:
    """The values in a query. BIRDTurk translates the names of tables and columns, but not the values."""
    texts = re.findall(r"'((?:[^']|'')*)'", sql)
    rest = re.sub(r"'(?:[^']|'')*'|`[^`]*`|\"[^\"]*\"", " ", sql)
    return {t.lower() for t in texts} | {f"{float(n):g}" for n in re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?!\w)", rest)}


def turkish(minidev: list[dict], translated: list[dict]) -> tuple[list[dict], list[int]]:
    """The Turkish questions, and the numbers of the questions whose query has other values than the query of mini-dev."""
    by_id = {q["question_id"]: q for q in translated}
    names: dict[str, str] = {}
    english: dict[str, str] = {}
    questions, changed = [], []
    for q in {q["question_id"]: q for q in minidev if q["question_id"] not in EDITED}.values():
        if (other := by_id.get(q["question_id"])) is None:
            raise SystemExit(f"question {q['question_id']} has no translation")
        # one English name for each Turkish name, and the other way round
        if names.setdefault(q["db_id"], other["db_id"]) != other["db_id"] or english.setdefault(other["db_id"], q["db_id"]) != q["db_id"]:
            raise SystemExit(f"question {q['question_id']} is about another database, so the numbers are not the same")
        if literals(q["SQL"]) != literals(other["SQL"]):
            changed.append(q["question_id"])
        questions.append(q | {"question": other["question"], "evidence": ""})  # its hint has the translated column names
    return questions, changed


def main() -> None:
    p = argparse.ArgumentParser(description="Put the Turkish questions of BIRDTurk into mini-dev")
    p.add_argument("dev_tr", type=Path)
    p.add_argument("--out", type=Path, default=Path("data/minidev_tr.json"))
    a = p.parse_args()
    questions, changed = turkish(json.loads(QUESTIONS.read_text()), json.loads(a.dev_tr.read_text()))
    a.out.write_text(json.dumps(questions, ensure_ascii=False, indent=1))
    print(f"{len(questions)} questions -> {a.out}; other values in the query: {changed}")


if __name__ == "__main__":
    main()
