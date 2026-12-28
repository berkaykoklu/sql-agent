"""Ask the agent the questions of eval/firma/questions.json. The rows have the format of eval/run.py.

    PYTHONPATH=. uv run --env-file .env python eval/firma/run.py --repeat 3 --out results_firma.jsonl

Cost: about $0.03 for one run of the 60 questions.
"""
import argparse
import json
import math
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from openai import APIError

from eval.firma.make_firma import TODAY, make
from sqlagent.agent import agent
from sqlagent.catalog import load
from sqlagent.db import Database, QueryError
from sqlagent.model import LUNA

FOLDER = Path(__file__).parent


def questions() -> list[dict]:
    return json.loads((FOLDER / "questions.json").read_text())


def _same(value, expected) -> bool:
    if isinstance(value, int | float) and isinstance(expected, float):
        return math.isclose(value, expected, rel_tol=1e-5, abs_tol=0.051)  # the agent may round
    return value == expected


def right(rows: list[tuple], expected: list[tuple]) -> bool:
    """Each expected row is in the answer. The answer may show more columns and another order, but not more rows."""
    left = list(rows)
    for row in expected:
        match = next((r for r in left if all(any(_same(v, e) for v in r) for e in row)), None)
        if match is None:
            return False
        left.remove(match)
    return not left


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--catalog", type=Path, default=FOLDER / "catalog.json", help="other notes, for example from sqlagent-scan")
    a = p.parse_args()
    client = LUNA.client()
    with tempfile.TemporaryDirectory() as folder:
        make(Path(folder) / "firma.sqlite")
        make(Path(folder) / "reference.sqlite", helpers=True)
        firma = Database.sqlite(Path(folder) / "firma.sqlite", load(a.catalog))
        reference = Database.sqlite(Path(folder) / "reference.sqlite")

        def one(job: tuple[int, dict]) -> dict:
            turn, q = job
            row = {k: q[k] for k in ("question_id", "db_id", "difficulty")} | {"condition": f"firma:{turn}", "model": LUNA.name}
            try:
                r = agent(client, q["question"], "", firma, today=TODAY)
            except APIError as e:
                return row | {"status": "error", "error": type(e).__name__}
            try:
                ok = right(firma.execute(r.sql), reference.execute(q["SQL"])) if q["SQL"] and r.sql else bool(r.no_answer) and not q["SQL"]
            except QueryError:
                ok = False
            return row | {"status": "ok", "correct": ok, "sql": r.sql, "no_answer": r.no_answer, "steps": r.steps, "cost": r.cost}

        with ThreadPoolExecutor(8) as pool:
            rows = list(pool.map(one, [(n, q) for n in range(1, a.repeat + 1) for q in questions()]))
    a.out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    for q in questions():
        good = [r.get("correct", False) for r in rows if r["question_id"] == q["question_id"]]
        if not all(good):
            print(f"{sum(good)} of {len(good)}", q["question_id"], q["question"])
    total, correct = Counter(r["difficulty"] for r in rows), Counter(r["difficulty"] for r in rows if r.get("correct"))
    for kind, n in total.items():
        print(f"{kind}: {correct[kind]} of {n}")
    print(f"all: {correct.total()} of {total.total()}, cost ${sum(r.get('cost', 0) for r in rows):.4f}")


if __name__ == "__main__":
    main()
