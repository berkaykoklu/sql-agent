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

from sqlagent import catalog as cat
from sqlagent import formulas
from sqlagent.catalog import Catalog
from sqlagent.db import MAX_LINE, Database, QueryError
from sqlagent.model import SOL, ModelConfig, token_counts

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


DRAFT = """<role>You turn the definitions of a company into SQL formulas for <DIALECT>.</role>

<task>You see the structure of a database and the definitions of the company. For each definition that is a calculation, write one formula.
A program puts the formula into the SELECT of a query, so other people can use it by its name.</task>

<rules>
- "sql": one expression. Write each column as table.column, also inside functions. No SELECT, no subquery, no OVER, no comment, no alias.
- Write the value for one row when the definition is about one thing, such as one order or one customer. Use SUM, AVG or COUNT only when the
  definition itself is about many rows. Say in the note which one it is.
- When a definition uses another one, write out the full calculation.
- A value in a JSON column needs a path and a cast, for example (t.info ->> 'price')::numeric. Divide with decimals, and use NULLIF for a divisor.
- "rows_of": the table with one row for each thing that the formula calculates. It needs a primary key.
- "name": lower case with _, for example net_revenue. "names": how the company calls it, with the short form too.
- "note": one short sentence with the meaning, the unit or the scale. Do not repeat the formula.
- Leave out a definition when the database does not have all its columns, or when it only explains a word or a code.
</rules>

<output>One JSON object and nothing else:
{"metrics": {"<name>": {"sql": "...", "rows_of": "<table>", "names": ["..."], "note": "..."}}}</output>"""


def drafts(client, db: Database, knowledge: list[dict], model: ModelConfig = SOL) -> tuple[dict, dict[str, str], float]:
    """(the formulas that the program can use, why it refuses the others, the cost). The model sees the definitions, and no question.
    At a company, a person reads and approves each formula. Here nobody does."""
    tables = "\n\n".join(db.describe_table(t) for t in db.table_names)
    text = "\n".join(f"- {e['knowledge']}: {' '.join(f'{e["description"]} {e["definition"]}'.split())}" for e in knowledge)
    resp = client.chat.completions.create(**model.request, max_completion_tokens=16_000, response_format={"type": "json_object"}, messages=[
        {"role": "system", "content": DRAFT.replace("<DIALECT>", db.dialect)},
        {"role": "user", "content": f"{db.overview()}\n<columns>\n{tables}\n</columns>\n<definitions>\n{text}\n</definitions>"}])
    cost = model.cost(*token_counts(resp.usage))
    try:
        made = json.loads(resp.choices[0].message.content or "{}").get("metrics")
    except json.JSONDecodeError:
        made = None
    if not made:
        raise QueryError(f"the model gave no complete list of formulas (cost ${cost:.4f}); the earlier file stays")
    found, refused, before = {}, {}, db.catalog
    for name, entry in made.items():
        try:
            db.catalog = (before or {}) | {"metrics": {name: entry}}
            formulas.check(db, None)
            found[name] = entry
        except (ValueError, QueryError) as e:
            refused[name] = str(e)
        finally:
            db.catalog = before
    return found, refused, cost


def draft_all(databases: tuple[str, ...], url: str) -> None:
    """A fourth folder of catalogs: the definitions, and the formulas that a larger model wrote from them."""
    (DATA / "ours/formulas").mkdir(exist_ok=True)
    for name in databases:
        base = cat.load(DATA / f"ours/definitions/{name}.json")
        db = Database(url.replace("{db}", name), {k: v for k, v in base.items() if k != "rules"})
        found, refused, cost = drafts(SOL.client(), db, _lines(DATA / "hf" / name / f"{name}_kb.jsonl"))
        (DATA / f"ours/formulas/{name}.json").write_text(json.dumps(base | {"metrics": found}, indent=1, ensure_ascii=False))
        print(name, f"{len(found)} formulas, {len(refused)} refused, ${cost:.4f}", *refused.items(), sep="\n  ")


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
    todo = p.add_mutually_exclusive_group(required=True)
    todo.add_argument("--gold", type=Path, help="the file that the authors send")
    todo.add_argument("--formulas", metavar="URL", help="let a larger model write the formulas of the DEV databases (about $0.50); {db} is the database")
    p.add_argument("--dbs", nargs="+", default=DEV, choices=DEV, help="only these databases")
    a = p.parse_args()
    if a.formulas and "{db}" not in a.formulas:
        p.error("--formulas needs {db} in the URL")
    if a.formulas:
        draft_all(a.dbs, a.formulas)
    else:
        prepare(DATA / "hf", a.gold, DATA / "ours")
