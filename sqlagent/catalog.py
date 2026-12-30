"""What the user tells the agent about their data:
{"rules": ["Sales are without tax and minus returns."],
 "tables": {name: {"description": str, "columns": {col: str}, "open": [col], "private": [col], "values": [col]}}}.

With one "open" list, every column and table that no list names is closed. {"open": "all"} opens everything but the private columns.
The model gets no value of a row, unless the catalog says {"rows": "visible"}. With {"rows": "hidden"}, a "values" list names the
columns, such as codes, that are an exception.

"metrics" has the approved formulas: {"net_revenue": {"sql": "SUM(items.price)", "rows_of": "items", "note": "Without tax.",
"names": ["net sales"], "unit": "EUR", "approved_by": "finance"}}. "rows_of" is the table that the formula adds up (see sqlagent/formulas.py)."""
import csv
import io
import json
import re
import sys
from pathlib import Path

Catalog = dict


def _once(pairs: list[tuple[str, object]]) -> dict:
    """json keeps the last of two equal names, so a second entry for a table would remove its private list."""
    if len(found := dict(pairs)) < len(pairs):
        names = [name for name, _ in pairs]
        raise ValueError(f"two times in the catalog: {', '.join(sorted({n for n in names if names.count(n) > 1}))}")
    return found


def load(path: Path | str) -> Catalog:
    return json.loads(Path(path).read_text(), object_pairs_hook=_once)


def _entry(catalog: Catalog | None, table: str) -> dict:
    tables = (catalog or {}).get("tables", {})
    return next((v for k, v in tables.items() if k.lower() == table.lower()), {})


def rules(catalog: Catalog | None) -> list[str]:
    """The definitions of the company, in its own words."""
    found = (catalog or {}).get("rules", [])
    if not isinstance(found, list) or not all(isinstance(r, str) for r in found):
        raise ValueError('"rules" must be a list of sentences')
    return [" ".join(r.split()) for r in found if r.strip()]


def metrics(catalog: Catalog | None) -> dict[str, dict]:
    """The approved formulas. sqlagent/formulas.py checks them with the database."""
    found = (catalog or {}).get("metrics", {})
    if not isinstance(found, dict):
        raise ValueError('"metrics" must be {name: formula}')  # noqa: TRY004 - a wrong file, like the others
    for name, entry in found.items():
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name) or name.lower() in ("select", "with", "from", "distinct", "all", "case", "not", "null"):
            raise ValueError(f"the name {name!r} of a formula must be one word, such as net_revenue, and not a word of SQL")
        if not isinstance(entry, dict) or (unknown := entry.keys() - {"sql", "rows_of", "note", "names", "unit", "approved_by"}):
            raise ValueError(f"the formula {name} has an unknown key: {', '.join(sorted(unknown)) if isinstance(entry, dict) else entry}")
        for key in ("sql", "rows_of", "note"):
            if not isinstance(entry.get(key), str) or not entry[key].strip():
                raise ValueError(f'the formula {name} needs "{key}"')
        if not isinstance(names := entry.get("names", []), list) or not all(isinstance(n, str) for n in names):
            raise ValueError(f'"names" of the formula {name} must be a list of words')
    return found


def table_note(catalog: Catalog | None, table: str) -> str:
    return _entry(catalog, table).get("description", "")


def column_note(catalog: Catalog | None, table: str, column: str) -> str:
    columns = _entry(catalog, table).get("columns", {})
    return next((v for k, v in columns.items() if k.lower() == column.lower()), "")


def _listed(catalog: Catalog | None, key: str) -> set[tuple[str, str]]:
    """The (table, column) pairs of one kind of list, as the catalog writes them."""
    tables = (catalog or {}).get("tables", {})
    # a misspelled key must not leave a private column open
    unknown = (catalog or {}).keys() - {"tables", "open", "rows", "rules", "metrics"}
    unknown = unknown.union(*(entry.keys() - {"description", "columns", "open", "private", "values"} for entry in tables.values()))
    if unknown:
        raise ValueError(f"unknown catalog key: {', '.join(sorted(unknown))}")
    for name, entry in tables.items():
        if not isinstance(entry.get(key, []), (list, dict) if key == "values" else list):
            raise ValueError(f'"{key}" of {name} must be a list of column names')  # noqa: TRY004 - a wrong file, like the others
    return {(t, c) for t, entry in tables.items() for c in entry.get(key, [])}


def private_columns(catalog: Catalog | None) -> set[tuple[str, str]]:
    """Columns that no query may read, in lower case."""
    return {(t.lower(), c.lower()) for t, c in _listed(catalog, "private")}


def open_columns(catalog: Catalog | None) -> set[tuple[str, str]] | None:
    """The only columns that a query may read, as the catalog writes them; None if the catalog has no "open" list."""
    columns = _listed(catalog, "open")
    has_list = any("open" in entry for entry in (catalog or {}).get("tables", {}).values())
    if "open" in (catalog or {}):
        if (catalog or {})["open"] != "all":
            raise ValueError('"open" at the top of the catalog can be only "all"')
        if has_list:
            raise ValueError('use "open": "all" or the "open" lists of the tables, not both')
    if not has_list:
        return None
    if both := {(t.lower(), c.lower()) for t, c in columns} & private_columns(catalog):
        raise ValueError(f"open and private: {', '.join(sorted(f'{t}.{c}' for t, c in both))}")
    return columns


def shown_values(catalog: Catalog | None) -> dict[tuple[str, str], list | None] | None:
    """The only columns with values that the model may see, each with the agreed values, or None for all its values.
    The result is None if the model may see all rows."""
    columns = _listed(catalog, "values")
    rows = (catalog or {}).get("rows", "visible")  # chosen() hides them for each database that is not a public benchmark
    if rows not in ("hidden", "visible"):
        raise ValueError('"rows" in the catalog can be only "hidden" or "visible"')
    if rows == "visible":
        if columns:
            raise ValueError('"values" needs "rows": "hidden"; without it, the model sees all rows')
        return None
    out: dict[tuple[str, str], list | None] = {}
    for t, entry in (catalog or {}).get("tables", {}).items():
        values = entry.get("values", [])
        out |= {(t, c): values[c] if isinstance(values, dict) else None for c in values}
    return out


def chosen(catalog: Catalog | None) -> Catalog:
    """Refuse a catalog without a choice, so that nobody opens a whole database by accident. The rows are hidden if it does not say more."""
    if catalog is None or (open_columns(catalog) is None and "open" not in catalog):
        raise ValueError('nothing is open: the model can use only the open columns. Name them in the catalog, for example '
                         '{"tables": {"orders": {"open": ["order_date", "status"]}}}. To open everything, write {"open": "all"}')
    return {"rows": "hidden"} | catalog


def from_bird_csv(folder: Path | str) -> Catalog:
    tables = {}
    for path in sorted(Path(folder).glob("*.csv")):
        text = path.read_bytes().decode("utf-8-sig", errors="replace")  # 4 BIRD files are not UTF-8
        columns = {}
        for row in csv.DictReader(io.StringIO(text)):
            name = (row.get("original_column_name") or "").strip()
            parts: list[str] = []
            for key in ("column_name", "column_description"):
                value = " ".join((row.get(key) or "").split())
                if value and value.lower() != name.lower() and value not in parts:
                    parts.append(value)
            # one BIRD file (financial/account.csv) has an unnamed trailing header field holding the value codes
            raw = [row.get("value_description") or ""] + [v for k, v in row.items() if not k and isinstance(v, str)]
            values = " ".join(" ".join(raw).split())
            if values:
                parts.append(f"values: {values}")
            if name and parts:
                columns[name] = "; ".join(parts)
        tables[path.stem] = {"columns": columns}  # file names don't always match the table's case
    return {"tables": tables}


if __name__ == "__main__":
    json.dump(from_bird_csv(sys.argv[1]), sys.stdout, indent=1, ensure_ascii=False)
