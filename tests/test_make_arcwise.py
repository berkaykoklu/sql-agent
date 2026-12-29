from eval.make_arcwise import fixes


def question(qid, text="How many?", evidence="", sql="SELECT 1"):
    return {"question_id": qid, "question": text, "evidence": evidence, "SQL": sql}


def test_keeps_only_new_queries_and_marks_questions_with_another_text():
    ours = [question(i) for i in range(1, 7)]
    theirs = [
        question("1", sql="SELECT 1 ;"),              # same query → not in the file
        question("2", sql="SELECT 2"),                # new query
        question("3", text="How many in 2012?"),      # another question
        question("4", evidence="count the rows"),     # another hint
        question("5", text="How  many?", evidence=None),  # only white space and a missing hint → same
    ]
    assert fixes(ours, theirs) == [
        {"question_id": 2, "sql": "SELECT 2"},
        {"question_id": 3, "sql": None},
        {"question_id": 4, "sql": None},
        {"question_id": 6, "sql": None},              # not in their file
    ]
