"""Ask the agent the questions of eval/firma/questions.json. The rows have the format of eval/run.py.

    PYTHONPATH=. uv run --env-file .env python eval/firma/run.py --repeat 3 --out results_firma.jsonl

Cost: about $0.03 for one run of the 60 questions.
"""
import argparse
import json
import math
import random
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from statistics import median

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
    p.add_argument("--effort", default=LUNA.reasoning_effort, help="how much the model thinks: none, low, medium")
    p.add_argument("--first", type=int, help="only the first N questions of a mixed order, to learn the price")
    p.add_argument("--max-usd", type=float, default=1.0, help="start no new question after this cost")
    a = p.parse_args()
    model = replace(LUNA, reasoning_effort=a.effort)
    client = model.client()
    spent: list[float] = []
    asked = questions()
    if a.first:
        asked = random.Random(0).sample(asked, a.first)
    with tempfile.TemporaryDirectory() as folder:
        make(Path(folder) / "firma.sqlite")
        make(Path(folder) / "reference.sqlite", helpers=True)
        firma = Database.sqlite(Path(folder) / "firma.sqlite", load(a.catalog))
        reference = Database.sqlite(Path(folder) / "reference.sqlite")

        def one(job: tuple[int, dict]) -> dict:
            turn, q = job
            row = {k: q[k] for k in ("question_id", "db_id", "difficulty")} | {"condition": f"firma:{turn}", "model": LUNA.name, "effort": a.effort}
            if sum(spent) >= a.max_usd:
                return row | {"status": "no money"}
            start = time.monotonic()
            try:
                r = agent(client, q["question"], "", firma, today=TODAY, model=model)
            except APIError as e:
                return row | {"status": "error", "error": type(e).__name__}
            spent.append(r.cost)
            seconds = round(time.monotonic() - start, 2)
            try:
                ok = right(firma.execute(r.sql), reference.execute(q["SQL"])) if q["SQL"] and r.sql else bool(r.no_answer) and not q["SQL"]
            except QueryError:
                ok = False
            return row | {"status": "ok", "correct": ok, "sql": r.sql, "no_answer": r.no_answer, "first_no_answer": r.first_no_answer, "steps": r.steps, "cost": r.cost,
                          "output_tokens": r.output_tokens, "seconds": seconds}

        with ThreadPoolExecutor(8) as pool:
            rows = list(pool.map(one, [(n, q) for n in range(1, a.repeat + 1) for q in asked]))
    a.out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    for q in asked:
        good = [r.get("correct", False) for r in rows if r["question_id"] == q["question_id"]]
        if not all(good):
            print(f"{sum(good)} of {len(good)}", q["question_id"], q["question"])
    total, correct = Counter(r["difficulty"] for r in rows), Counter(r["difficulty"] for r in rows if r.get("correct"))
    for kind, n in total.items():
        print(f"{kind}: {correct[kind]} of {n}")
    print(f"all: {correct.total()} of {total.total()}, not answered {sum(r['status'] != 'ok' for r in rows)}, cost ${sum(spent):.4f}, "
          f"median {median([r['seconds'] for r in rows if 'seconds' in r] or [0])} s")


if __name__ == "__main__":
    main()
