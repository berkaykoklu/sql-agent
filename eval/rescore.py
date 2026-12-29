import argparse
import json
from collections.abc import Mapping
from pathlib import Path

from sqlagent.db import QueryError, bird_sqlite, same_result

FIXES = Path(__file__).parent / "gold_fixes.json"


def rescore(rows: list[dict], fixes: Mapping[int, str | None], db_for) -> list[dict]:
    """Score again with the corrected queries. A question whose query is None has another text, so its rows are left out."""
    out = []
    for r in rows:
        query = fixes.get(r["question_id"])
        if query is None and r["question_id"] in fixes:
            continue
        r = dict(r)
        if r["status"] == "ok" and query is not None:
            db = db_for(r["db_id"])
            try:
                gold = db.execute(query)
                r["correct"] = bool(r["sql"].strip()) and same_result(db.execute(r["sql"]), gold)
            except QueryError:
                r["correct"] = False
            r["gold_fixed"] = True
        out.append(r)
    return out


def main() -> None:
    p = argparse.ArgumentParser(description="Re-score results against corrected reference queries; original files stay untouched")
    p.add_argument("paths", nargs="+")
    p.add_argument("--fixes", type=Path, default=FIXES, help="for example eval/arcwise_fixes.json")
    a = p.parse_args()
    name = ".fixed.jsonl" if a.fixes == FIXES else f".{a.fixes.stem}.fixed.jsonl"
    fixes = {f["question_id"]: f["sql"] for f in json.loads(a.fixes.read_text())}
    for path in map(Path, a.paths):
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        out = path.with_suffix(name)
        out.write_text("".join(json.dumps(r) + "\n" for r in rescore(rows, fixes, bird_sqlite)))
        print(f"{path} -> {out}")


if __name__ == "__main__":
    main()
