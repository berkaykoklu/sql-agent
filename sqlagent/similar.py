"""Find values that a person wrote differently: other letters (Yildiz, YILDIZ, Yıldız), other marks, or a typing error."""
import re
import unicodedata
from collections.abc import Sequence

SHOWN = 5


def _words(text: str) -> list[str]:
    """Plain small letters and digits: "Şanlı-Urfa" is ["sanli", "urfa"]."""
    text = unicodedata.normalize("NFKD", text.casefold().replace("ı", "i").replace("ø", "o").replace("ł", "l"))
    return re.findall(r"[^\W_]+", "".join(c for c in text if not unicodedata.combining(c)))


def _distance(a: str, b: str, most: int) -> int:
    """How many letters are missing, extra, wrong or in the wrong order. It stops when there are more than `most`."""
    if abs(len(a) - len(b)) > most:
        return most + 1
    before: list[int] = []
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        before, last, row = row, before, [i]
        for j, y in enumerate(b, 1):
            cost = min(before[j] + 1, row[j - 1] + 1, before[j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                cost = min(cost, last[j - 2] + 1)
            row.append(cost)
        if min(row) > most:
            return most + 1
    return row[-1]


def similar(search: str, values: Sequence[tuple[str, int]]) -> list[tuple[str, int]]:
    """The values (each with its number of rows) that are most like the search, the best first."""
    wanted = _words(search)
    key = "".join(wanted)
    if len(key) < 3:
        return []
    # a different digit is a different thing: TR061 is not TR060, and 2012-08-24 is not 2012-08-25
    most = 0 if re.search(r"\d", key) or len(key) < 4 else 1 if len(key) < 8 else 2
    seen: dict[str, int] = {}
    found = []
    for value, count in values:
        words = _words(value)
        if key in "".join(words):
            found.append((0, len(value), -count, value))
            continue
        if not most:
            continue
        best = most + 1
        for size in range(max(1, len(wanted) - 1), len(wanted) + 2):
            for i in range(len(words) - size + 1):
                part = "".join(words[i:i + size])
                if part not in seen:
                    seen[part] = _distance(key, part, most)
                best = min(best, seen[part])
        if best <= most:
            found.append((best, len(value), -count, value))
    return [(value, -count) for _, _, count, value in sorted(found)[:SHOWN]]
