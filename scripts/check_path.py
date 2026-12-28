"""Draw the path of the data for each published query, and compare each picture with the real result. No model, no cost.

    uv run python scripts/check_path.py [each nth query, default 1]
"""
import json
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from sqlagent.db import QueryError, bird
from sqlagent.path import FIRST, path


def problem(found: dict, rows: list[list]) -> str:
    """The numbers of one block must agree with each other, and the last block with the real result."""
    last = found["blocks"][-1]
    if last["count"] is not None and len(rows) < FIRST and last["count"] != len(rows):
        return "wrong: the last block is not the result"
    missing = last["count"] is None
    for b in found["blocks"]:
        if b["links"] and len(b["to"]) != len(b["links"]) or any(i is not None and i >= len(b["rows"]) for i in b["to"]):
            return "wrong: a link to an answer that is not there"
        for table in filter(None, (b["groups"], b["sorted"])):
            if len(table["rows"]) != len(table["to"]) or any(i is not None and i >= len(b["rows"]) for i in table["to"]):
                return "wrong: a group that is not in the answer"
        if b["groups"] and len(b["groups"]["of"]) != len(b["links"]):
            return "wrong: a row without a group"
        for link in b["links"]:
            if any(i is not None and i >= len(t["sample"]) for t, i in zip(b["tables"], link, strict=True)):
                return "wrong: a link to a row that is not there"
        if b["each_row"]:
            continue
        counts = [s["rows"] for s in b["steps"] if s["op"] != "sort"]
        if None not in (b["count"], *counts[-1:]) and counts and counts[-1] != b["count"]:
            return "wrong: the last step is not the block"
        missing |= None in counts or b["count"] is None
    return "a number is missing (no time)" if missing else "complete"


def check(job: tuple[str, list[str]]) -> list[tuple[str, bool, float]]:
    name, queries = job
    db, out = bird(name), []
    for sql in queries:
        try:
            _, rows = db.fetch(sql)
        except QueryError:
            continue  # the query of the model has an error, so there is no answer to draw
        start = time.monotonic()
        found = path(sql, db, rows)
        nested = found is not None and len(found["blocks"]) > 1
        out.append((problem(found, rows) if found else "no picture", nested, time.monotonic() - start))
    return out


def main() -> None:
    queries = defaultdict(set)
    for file in Path().glob("results_*.jsonl"):
        for line in file.read_text().splitlines():
            row = json.loads(line)
            if row.get("sql") and row.get("db_id"):
                queries[row["db_id"]].add(row["sql"])
    step = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    picked = {name: sorted(q)[::step] for name, q in sorted(queries.items())}
    jobs = [(name, q[i:i + 25]) for name, q in picked.items() for i in range(0, len(q), 25)]
    with ProcessPoolExecutor(4) as pool:
        done = [r for part in pool.map(check, jobs) for r in part]
    for what, n in Counter(r[0] for r in done).most_common():
        print(f"{n:5} {n / len(done):6.1%} {what}")
    times = sorted(r[2] for r in done)
    print(f"{len(done)} queries, {sum(r[1] for r in done)} with a query inside; p50 {times[len(times) // 2]:.2f} s, p95 {times[int(len(times) * .95)]:.2f} s")


if __name__ == "__main__":
    main()
