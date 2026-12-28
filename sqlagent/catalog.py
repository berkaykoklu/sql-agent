"""What the user tells the agent about their data:
{"rules": ["Sales are without tax and minus returns."],
 "tables": {name: {"description": str, "columns": {col: str}, "open": [col], "private": [col], "values": [col]}}}.

With one "open" list, every column and table that no list names is closed. {"open": "all"} opens everything but the private columns.
With {"rows": "hidden"}, the model gets no value of a row. A "values" list names the columns, such as codes, that are an exception."""
import csv
import io
import json
import sys
from pathlib import Path

Catalog = dict


def load(path: Path | str) -> Catalog:
    return json.loads(Path(path).read_text())


def _entry(catalog: Catalog | None, table: str) -> dict:
    tables = (catalog or {}).get("tables", {})
    return next((v for k, v in tables.items() if k.lower() == table.lower()), {})


def rules(catalog: Catalog | None) -> list[str]:
    """The definitions of the company, in its own words."""
    found = (catalog or {}).get("rules", [])
    if not isinstance(found, list) or not all(isinstance(r, str) for r in found):
        raise ValueError('"rules" must be a list of sentences')
    return [" ".join(r.split()) for r in found if r.strip()]


def table_note(catalog: Catalog | None, table: str) -> str:
    return _entry(catalog, table).get("description", "")


def column_note(catalog: Catalog | None, table: str, column: str) -> str:
    columns = _entry(catalog, table).get("columns", {})
    return next((v for k, v in columns.items() if k.lower() == column.lower()), "")


def _listed(catalog: Catalog | None, key: str) -> set[tuple[str, str]]:
    """The (table, column) pairs of one kind of list, in lower case."""
    tables = (catalog or {}).get("tables", {})
    # a misspelled key must not leave a private column open
    unknown = (catalog or {}).keys() - {"tables", "open", "rows", "rules"}
    unknown = unknown.union(*(entry.keys() - {"description", "columns", "open", "private", "values"} for entry in tables.values()))
    if unknown:
        raise ValueError(f"unknown catalog key: {', '.join(sorted(unknown))}")
    for name, entry in tables.items():
        if not isinstance(entry.get(key, []), list):
            raise ValueError(f'"{key}" of {name} must be a list of column names')  # noqa: TRY004 - a wrong file, like the others
    return {(t.lower(), c.lower()) for t, entry in tables.items() for c in entry.get(key, [])}


def private_columns(catalog: Catalog | None) -> set[tuple[str, str]]:
    """Columns that no query may read."""
    return _listed(catalog, "private")


def open_columns(catalog: Catalog | None) -> set[tuple[str, str]] | None:
    """The only columns that a query may read; None if the catalog has no "open" list."""
    columns = _listed(catalog, "open")
    has_list = any("open" in entry for entry in (catalog or {}).get("tables", {}).values())
    if "open" in (catalog or {}):
        if (catalog or {})["open"] != "all":
            raise ValueError('"open" at the top of the catalog can be only "all"')
        if has_list:
            raise ValueError('use "open": "all" or the "open" lists of the tables, not both')
    if not has_list:
        return None
    if both := columns & private_columns(catalog):
        raise ValueError(f"open and private: {', '.join(sorted(f'{t}.{c}' for t, c in both))}")
    return columns


def shown_values(catalog: Catalog | None) -> set[tuple[str, str]] | None:
    """The only columns with values that the model may see; None if it may see all rows."""
    columns = _listed(catalog, "values")
    if "rows" not in (catalog or {}):
        return None
    if (catalog or {})["rows"] != "hidden":
        raise ValueError('"rows" in the catalog can be only "hidden"')
    return columns


def chosen(catalog: Catalog | None) -> Catalog:
    """Refuse a catalog without a choice, so that nobody opens a whole database by accident."""
    if catalog is None or (open_columns(catalog) is None and "open" not in catalog):
        raise ValueError('nothing is open: the model provider gets values of the open columns. Name them in the catalog, for example '
                         '{"tables": {"orders": {"open": ["order_date", "status"]}}}. To open everything, write {"open": "all"}')
    return catalog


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
