"""Ask the real model the example questions of the demo, and one conversation. It costs about $0.01.

    uv run --env-file .env python demo/check.py
"""
import json
import re
import tempfile
from collections import Counter
from datetime import date
from pathlib import Path

from demo.make_demo import make
from sqlagent.agent import agent, dates_agree
from sqlagent.catalog import load
from sqlagent.db import Database, QueryError
from sqlagent.model import LUNA
from sqlagent.sentence import sentence

FOLDER = Path(__file__).parent
TODAY = date(2026, 6, 15)
PERIOD = "SELECT count(*) FROM orders WHERE order_date BETWEEN '{0}' AND '{1}'"
# one conversation: question, reference SQL, and the dates that the agent must tell the person
CONVERSATION = [
    ("Geçen ay kaç sipariş aldık?", PERIOD.format("2026-05-01", "2026-05-31"), ("2026-05-01", "2026-05-31")),
    ("Peki ya önceki ay?", PERIOD.format("2026-04-01", "2026-04-30"), ("2026-04-01", "2026-04-30")),
    ("Yalnızca uygulamadan gelenler?", PERIOD.format("2026-04-01", "2026-04-30") + " AND channel = 'app'", ("2026-04-01", "2026-04-30")),
    ("Which city has the most business customers?", "SELECT city FROM customers WHERE segment = 'business' GROUP BY city ORDER BY count(*) DESC LIMIT 1", ()),
]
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
        tokens: Counter = Counter()
        earlier: list[tuple[str, str]] = []
        for question, sql, dates in [(q, s, ()) for q, s in questions.items()] + CONVERSATION:
            in_talk = (question, sql, dates) in CONVERSATION
            r = agent(client, question, "", shop, today=TODAY, earlier=earlier[-4:])
            if in_talk:
                earlier.append((question, r.written))
            cost += r.cost
            tokens += Counter({"input": r.input_tokens, "cached": r.cached_tokens, "written": r.written_tokens, "output": r.output_tokens})
            try:
                ok = right(shop.execute(r.sql), full.execute(sql)) if sql and r.sql else bool(r.no_answer) and sql is None
            except QueryError:
                ok = False
            ok = ok and bool(r.reading) and dates_agree(r.reading, r.sql) if sql else ok
            ok = ok and not any("?" in line for line in r.reading)  # a statement, not the question again
            if not question.isascii():  # the Turkish questions of the conversation
                ok = ok and not re.search(r"\b(I|the|from|to|and|orders)\b", " ".join(r.reading))
            ok = ok and all(day in r.reading[0] for day in dates)
            said, more, raw = "", 0.0, ""
            if ok and sql:
                said, more, raw = sentence(client, question, r.reading, *shop.fetch(r.sql), sql=r.sql)
                ok = bool(said) or not raw  # the numbers of the sentence are in the rows; a long result has no sentence
            cost += more
            wrong += not ok
            print("ok   " if ok else "WRONG", question, "=>", r.no_answer or " ".join(r.sql.split()), "\n        ", " | ".join(r.reading), "\n        ", said or raw)
    print(f"{wrong} wrong, cost ${cost:.4f}, tokens {dict(tokens)}")
    if wrong > MAX_WRONG:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
