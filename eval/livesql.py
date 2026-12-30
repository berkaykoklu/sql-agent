"""LiveSQLBench-Base-Full-v1 (https://livesqlbench.ai, CC BY 4.0) in the format of eval/run.py.

    PYTHONPATH=. uv run python eval/livesql.py --gold data/livesqlbench/gold.jsonl

The reference queries come by e-mail from the authors. Do not commit them: the authors keep them out of public pages.
"""
import argparse
import json
import textwrap
from collections import Counter
from collections.abc import Iterator
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from itertools import islice, product
from pathlib import Path

from sqlagent.catalog import Catalog
from sqlagent.db import MAX_LINE

DATA = Path("data/livesqlbench")
# Databases that are like the data of a company. We tune on DEV only. HELD_OUT is for one final comparison: do not read its questions.
DEV = ("reverse_logistics", "crypto_exchange", "virtual_idol", "cybermarket_pattern")
HELD_OUT = ("cold_chain_pharma_compliance", "hulushows", "solar_panel", "labor_certification_applications")


def _fields(meaning, path: str) -> Iterator[str]:
    if isinstance(meaning, dict):
        for name, inner in meaning.items():
            yield from _fields(inner, f"{path} -> {name}")
    else:
        yield f"{path}: {meaning}"


def _rule(entry: dict) -> list[str]:
    """The agent cuts a rule at MAX_LINE, so a long definition becomes several rules."""
    name = entry["knowledge"]
    text = " ".join(f"{entry['description']} {entry['definition']}".split())
    return [f"{name}: {part}" for part in textwrap.wrap(text, MAX_LINE - len(name) - 2)]


def catalog(meanings: dict, knowledge: list[dict], hidden: bool = False) -> Catalog:
    tables: dict[str, dict] = {}
    for key, meaning in meanings.items():
        _, table, column = key.split("|")
        entry = tables.setdefault(table, {"columns": {}})
        # describe_table cuts the line of a column, but not the description of a table
        more = _fields(meaning["fields_meaning"], column) if isinstance(meaning, dict) else [f"{column}: {meaning}"] if len(meaning) > MAX_LINE - 100 else []
        if text := "\n  ".join(filter(None, [entry.get("description"), *more])):
            entry["description"] = text
        if isinstance(meaning, dict):
            meaning = meaning["column_meaning"]
        entry["columns"][column] = meaning
    found: Catalog = {"open": "all", "rows": "hidden" if hidden else "visible", "tables": tables}
    if knowledge:
        found["rules"] = [part for entry in knowledge for part in _rule(entry)]
    return found


def questions(public: list[dict], gold: dict[str, dict], databases: tuple[str, ...] | list[str]) -> list[dict]:
    found = []
    for q in public:
        if q["category"] != "Query" or q["selected_database"] not in databases:
            continue
        sql = gold.get(q["instance_id"], {}).get("sol_sql", [])
        if len(sql) != 1:
            raise SystemExit(f"{q['instance_id']} has {len(sql)} reference queries, not 1")
        found.append({"question_id": q["instance_id"], "db_id": q["selected_database"], "difficulty": "high_level" if q["high_level"] else "direct",
                      "question": q["query"], "evidence": "", "SQL": sql[0].strip().rstrip(";"), "ordered": q["conditions"]["order"]})
    return found


def _plain(value):
    if isinstance(value, Decimal | float):
        try:
            return float(Decimal(str(value)).quantize(Decimal("0.01"), ROUND_HALF_UP))
        except InvalidOperation:  # infinite, or too many digits
            return float(value)
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    return value


def plain(rows: list[tuple]) -> list[tuple]:
    """Two decimals, dates without the time and JSON as text: the official rules."""
    return [tuple(v.strftime("%Y-%m-%d") if isinstance(v, date) else json.dumps(_plain(v), sort_keys=True, default=str) if isinstance(v, dict | list)
                  else _plain(v) for v in row) for row in rows]


def same(rows: list[tuple], reference: list[tuple], ordered: bool) -> bool:
    """The official comparison. The official program also removes DISTINCT and ROUND from the two queries. We do not, so we are a little stricter."""
    left, right = plain(rows), plain(reference)
    return bool(left and right) and (left == right if ordered else set(left) == set(right))


def covers(rows: list[tuple], reference: list[tuple]) -> bool:
    """The answer has the rows of the reference. It may show more columns, and another order of rows and columns."""
    if not rows or len(rows) != len(reference):
        return False
    shown, wanted = [list(c) for c in zip(*plain(rows), strict=True)], [list(c) for c in zip(*plain(reference), strict=True)]
    counts = [Counter(c) for c in shown]
    options = [[n for n, count in enumerate(counts) if count == Counter(column)] for column in wanted]
    target = Counter(zip(*wanted, strict=True))
    # ponytail: 1,000 ways to pair the columns; more needs many columns with the same values
    return any(len(set(pick)) == len(pick) and Counter(zip(*(shown[n] for n in pick), strict=True)) == target
               for pick in islice(product(*options), 1000))


def _lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def prepare(source: Path, gold: Path, out: Path) -> None:
    public, references = _lines(source / "livesqlbench_data.jsonl"), {r["instance_id"]: r for r in _lines(gold)}
    for part, databases in (("dev", DEV), ("held_out", HELD_OUT)):
        found = questions(public, references, databases)
        out.mkdir(parents=True, exist_ok=True)
        (out / f"{part}.json").write_text(json.dumps(found, indent=1, ensure_ascii=False))
        print(part, len(found), "questions")
    for db in (*DEV, *HELD_OUT):
        meanings = json.loads((source / db / f"{db}_column_meaning_base.json").read_text())
        knowledge = _lines(source / db / f"{db}_kb.jsonl")
        for name, made in (("definitions", catalog(meanings, knowledge)), ("no_definitions", catalog(meanings, [])),
                           ("hidden", catalog(meanings, knowledge, hidden=True))):
            (out / name).mkdir(exist_ok=True)
            (out / name / f"{db}.json").write_text(json.dumps(made, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--gold", type=Path, required=True, help="the file that the authors send")
    a = p.parse_args()
    prepare(DATA / "hf", a.gold, DATA / "ours")
