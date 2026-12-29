"""Make eval/arcwise_fixes.json from the corrected mini-dev of Jin et al. (Arcwise-Plat-SQL).

Their file uses another edition of the questions. Some texts ask for something else, such as another date. A row with
`"sql": null` marks such a question: the saved answers read another text, so eval/rescore.py leaves it out.
"""

import argparse
import json
from pathlib import Path

from sqlagent.db import QUESTIONS


def _same(a: str | None, b: str | None) -> bool:
    return " ".join((a or "").split()).rstrip("; ") == " ".join((b or "").split()).rstrip("; ")


def fixes(ours: list[dict], theirs: list[dict]) -> list[dict]:
    by_id = {int(q["question_id"]): q for q in theirs}  # their numbers are text
    out = []
    for q in ours:
        other = by_id.get(q["question_id"])
        if other is None or not (_same(q["question"], other["question"]) and _same(q["evidence"], other["evidence"])):
            out.append({"question_id": q["question_id"], "sql": None})
        elif not _same(q["SQL"], other["SQL"]):
            out.append({"question_id": q["question_id"], "sql": other["SQL"]})
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    p.add_argument("arcwise", help="arcwise_plat_sql_only_with_diff.json")
    p.add_argument("--out", default=str(Path(__file__).parent / "arcwise_fixes.json"))
    a = p.parse_args()
    rows = fixes(json.loads(QUESTIONS.read_text()), json.loads(Path(a.arcwise).read_text()))
    Path(a.out).write_text("[\n" + ",\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n]\n")
    left_out = sum(r["sql"] is None for r in rows)
    print(f"{len(rows) - left_out} new reference queries, {left_out} questions with another text")


if __name__ == "__main__":
    main()
