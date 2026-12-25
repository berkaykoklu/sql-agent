import json

import pytest

from eval import check_training_data
from eval.check_training_data import overlaps


def schema(db_id, **tables):
    """A schema in the format of tables.json in BIRD and Spider."""
    columns = [[i, name] for i, names in enumerate(tables.values()) for name in names]
    return {"db_id": db_id, "table_names_original": list(tables), "column_names_original": [[-1, "*"], *columns]}


DEV = [{"question_id": 41, "db_id": "football", "question": "How many players are there?"}]
DEV_SCHEMAS = [schema("football", Player=["id", "name", "height", "foot"], Match=["id", "match_date", "stage"])]
SHOP = schema("shop", items=["id", "name", "price"], player=["id", "height", "stage", "score"])  # 4 of its 6 columns are equal


def question(text="What is the lowest price?", db_id="shop"):
    return {"question": text, "db_id": db_id}


def test_other_questions_on_another_database_are_clean():
    assert overlaps([question()], [SHOP, schema("football")], DEV, DEV_SCHEMAS) == []


def test_the_same_question_is_found_in_another_spelling():
    found = overlaps([question(), question("how many PLAYERS are there")], [SHOP], DEV, DEV_SCHEMAS)
    assert found == ["question 1 (shop) is question 41 of BIRD dev"]


@pytest.mark.parametrize("copy, share", [
    (schema("Football", other=["a", "b"]), "0%"),
    (schema("soccer", tbl_players=["ID", "Name", "height", "foot"], tbl_games=["MatchDate", "referee"]), "83%"),  # other names
    (schema("one_table", player=["id", "name"]), "100%"),
    (schema("sports", Player=["id", "name", "height", "foot"], Match=["match_date", "stage"], more=list("abcdefghijk")), "100%")])
def test_a_database_of_bird_dev_is_found_by_its_name_or_its_columns(copy, share):
    found = overlaps([question(db_id=copy["db_id"])] * 2, [copy], DEV, DEV_SCHEMAS)
    assert found == [f"database {copy['db_id']} is football of BIRD dev: {share} equal columns, 2 questions"]


def test_a_second_schema_with_the_same_name_does_not_hide_the_first():
    copy = schema("soccer", player=["id", "name", "height", "foot", "stage"])
    assert len(overlaps([question(db_id="soccer")], [copy, schema("soccer", dummy=["x"])], DEV, DEV_SCHEMAS)) == 1


def test_a_database_with_four_of_five_equal_columns_is_still_clean():
    assert overlaps([question(db_id="gym")], [schema("gym", member=["id", "name", "height", "foot", "fee"])], DEV, DEV_SCHEMAS) == []


@pytest.mark.parametrize("schemas", [[], [schema("shop")]])
def test_a_database_without_a_schema_is_not_clean(schemas):
    assert overlaps([question()], schemas, DEV, DEV_SCHEMAS) == ["database shop has no schema, so nothing can compare it"]


@pytest.mark.parametrize("text, code", [("What is the lowest price?", 0), ("How many players are there?", 1)])
def test_the_command_fails_when_it_finds_something(tmp_path, monkeypatch, text, code):
    files = {"train": [question(text)], "tables": [SHOP], "DEV": DEV, "DEV_SCHEMAS": DEV_SCHEMAS}
    for name, content in files.items():
        (tmp_path / name).write_text(json.dumps(content))
    monkeypatch.setattr(check_training_data, "DEV", tmp_path / "DEV")
    monkeypatch.setattr(check_training_data, "DEV_SCHEMAS", tmp_path / "DEV_SCHEMAS")
    monkeypatch.setattr("sys.argv", ["check", str(tmp_path / "train"), str(tmp_path / "tables")])
    with pytest.raises(SystemExit) as stop:
        check_training_data.main()
    assert stop.value.code == code
