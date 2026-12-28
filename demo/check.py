"""Ask the real model the example questions of the demo. It costs about $0.01.

    uv run --env-file .env python demo/check.py
"""
import json
import tempfile
from pathlib import Path

from demo.make_demo import make
from sqlagent.agent import agent
from sqlagent.catalog import load
from sqlagent.db import Database, QueryError
from sqlagent.model import LUNA

FOLDER = Path(__file__).parent
MAX_WRONG = 2  # the answers of the model change a little between runs


def _values(row) -> set[str]:
    return {str(round(v, 1)) if isinstance(v, float) else str(v) for v in row}


def right(rows: list, expected: list) -> bool:
    """Each expected row is in the answer. The answer may show more columns, but not more rows."""
    left = [_values(row) for row in rows]
    for row in map(_values, expected):
        if (match := next((r for r in left if row <= r), None)) is None:
            return False
        left.remove(match)
    return not left


def main() -> None:
    questions = json.loads((FOLDER / "questions.json").read_text())
    wrong, cost = 0, 0.0
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "shop.sqlite"
        make(path)
        shop, full = Database.sqlite(path, load(FOLDER / "shop.json")), Database.sqlite(path)
        client = LUNA.client()
        for question, sql in questions.items():
            r = agent(client, question, "", shop)
            cost += r.cost
            try:
                ok = right(shop.execute(r.sql), full.execute(sql)) if sql and r.sql else bool(r.no_answer) and sql is None
            except QueryError:
                ok = False
            wrong += not ok
            print("ok   " if ok else "WRONG", question, "=>", r.no_answer or " ".join(r.sql.split()))
    print(f"{wrong} wrong, cost ${cost:.4f}")
    if wrong > MAX_WRONG:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
