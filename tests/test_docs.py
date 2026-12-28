import ast
import re
from pathlib import Path


def test_the_architecture_document_names_only_code_that_exists():
    text = Path("docs/ARCHITECTURE.md").read_text()
    references = re.findall(r"`([\w/]+\.py)`: ((?:`\w+`(?:, )?)+)", text)
    assert len(references) >= 9
    for path, names in references:
        code = {n.name for n in ast.walk(ast.parse(Path(path).read_text())) if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
        assert set(re.findall(r"`(\w+)`", names)) <= code, path
    assert not re.search(r"\.py:\d", text)  # a line number is wrong after the next change
