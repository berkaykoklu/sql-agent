"""Find questions and databases of BIRD dev in a training set. Mini-dev and both held-out sets are part of BIRD dev."""
import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from sqlagent.db import ROOT

DEV = ROOT / "data/bird_dev/dev.json"
DEV_SCHEMAS = ROOT / "data/minidev/MINIDEV/dev_tables.json"
# The two copies in Spider train have 99% and 100%. The most similar clean database has 67%: 2 of its 3 columns.
MAX_EQUAL_COLUMNS = 0.8


def _words(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


def _columns(schema: dict) -> set[str]:
    """The column names without their tables, because a copy can have other table names."""
    return {re.sub(r"[\W_]", "", name.lower()) for table, name in schema["column_names_original"] if table >= 0}


def overlaps(train: list[dict], schemas: list[dict], dev: list[dict], dev_schemas: list[dict]) -> list[str]:
    """One line for each database and each question of the training set that BIRD dev has too."""
    found = []
    columns: defaultdict[str, set[str]] = defaultdict(set)
    for schema in schemas:
        columns[schema["db_id"]] |= _columns(schema)
    for db_id, questions in sorted(Counter(q["db_id"] for q in train).items()):
        if not columns[db_id]:
            found.append(f"database {db_id} has no schema, so nothing can compare it")
            continue
        for schema in dev_schemas:
            theirs = _columns(schema)
            share = len(columns[db_id] & theirs) / min(len(columns[db_id]), len(theirs))
            if db_id.lower() == schema["db_id"].lower() or share > MAX_EQUAL_COLUMNS:
                found.append(f"database {db_id} is {schema['db_id']} of BIRD dev: {share:.0%} equal columns, {questions} questions")
    dev_ids = {_words(q["question"]): q["question_id"] for q in dev}
    return found + [f"question {i} ({q['db_id']}) is question {dev_ids[_words(q['question'])]} of BIRD dev"
                    for i, q in enumerate(train) if _words(q["question"]) in dev_ids]


def main() -> None:
    p = argparse.ArgumentParser(description="End with an error if a training set has a question or a database of BIRD dev")
    p.add_argument("questions", type=Path, help="JSON list with question and db_id, e.g. train.json of BIRD")
    p.add_argument("schemas", type=Path, help="schemas of these databases, e.g. train_tables.json of BIRD")
    a = p.parse_args()
    train, schemas, dev, dev_schemas = (json.loads(path.read_text()) for path in (a.questions, a.schemas, DEV, DEV_SCHEMAS))
    found = overlaps(train, schemas, dev, dev_schemas)
    print("\n".join(found) or "nothing from BIRD dev", f"\n{len(train)} questions checked")
    raise SystemExit(bool(found))


if __name__ == "__main__":
    main()
