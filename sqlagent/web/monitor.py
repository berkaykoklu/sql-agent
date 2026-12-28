"""The numbers of public mode for its owner: questions, money, time and errors. It never stores a question, a query or a result."""
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from html import escape
from math import ceil
from pathlib import Path

KEEP_DAYS = 90
SHOW_DAYS = 30
OUTCOMES = ("answered", "no_answer", "failed", "refused")
STYLE = """
:root{color-scheme:light dark;--ground:light-dark(#f3f6f5,#0d1412);--ink:light-dark(#13201b,#e6eeeb);--mute:light-dark(#53635c,#9cada6);
--line:light-dark(#d9e1de,#24312c);--accent:light-dark(#0a7a59,#25a97d)}
*{box-sizing:border-box}body{margin:0 auto;padding:32px 20px 64px;max-width:1080px;background:var(--ground);color:var(--ink);font:16px/1.5 Geist,system-ui,sans-serif}
h1{font-size:28px;letter-spacing:-.02em;margin:0}h2{font-size:18px;margin:48px 0 8px}p{color:var(--mute);margin:4px 0;max-width:70ch}
dl{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:24px;margin:32px 0 0}dt{color:var(--mute);font-size:14px}
dd{margin:0;font-size:32px;font-weight:600;letter-spacing:-.02em}.scroll{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:14px;font-variant-numeric:tabular-nums}th{color:var(--mute);font-weight:400}
th,td{text-align:right;padding:8px 12px 8px 0;border-bottom:1px solid var(--line);white-space:nowrap}th:first-child,td:first-child{text-align:left}
.bar{width:30%;min-width:120px}.bar i{display:block;height:10px;min-width:1px;border-radius:0 4px 4px 0;background:var(--accent)}
"""
POLICY = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"


def today() -> str:
    return datetime.now(UTC).date().isoformat()


def percentile(values: list[float], share: float) -> float | None:
    """The nearest rank: a value that a visitor really waited."""
    return sorted(values)[ceil(share * len(values)) - 1] if values else None


class Monitor:
    def __init__(self, file: Path):
        self._file = file
        with closing(sqlite3.connect(file)) as conn, conn:
            conn.execute("CREATE TABLE IF NOT EXISTS answers (day TEXT, role TEXT, outcome TEXT, seconds REAL)")
            conn.execute("CREATE INDEX IF NOT EXISTS answers_day ON answers (day)")
            # one row for each day and role: refused requests have no limit, so they must not fill the disk
            conn.execute("CREATE TABLE IF NOT EXISTS refused (day TEXT, role TEXT, n INTEGER NOT NULL, PRIMARY KEY (day, role))")

    def add(self, role: str, outcome: str, seconds: float) -> None:
        assert outcome in OUTCOMES
        with closing(sqlite3.connect(self._file)) as conn, conn:
            if outcome == "refused":
                conn.execute("INSERT INTO refused VALUES (?, ?, 1) ON CONFLICT (day, role) DO UPDATE SET n = n + 1", (today(), role))
                return
            conn.execute("INSERT INTO answers VALUES (?, ?, ?, ?)", (today(), role, outcome, seconds))
            conn.execute("DELETE FROM answers WHERE day < ?", ((date.fromisoformat(today()) - timedelta(KEEP_DAYS)).isoformat(),))

    def numbers(self, group: str, first: str, last: str) -> dict[str, dict]:
        """The numbers of each day or each role, from the first to the last day."""
        assert group in ("day", "role")
        out: dict[str, dict] = {}

        def of(name: str) -> dict:
            return out.setdefault(name, dict.fromkeys(OUTCOMES, 0) | {"usd": 0.0, "seconds": []})

        period = (first, last)
        with closing(sqlite3.connect(self._file)) as conn:
            for name, outcome, seconds in conn.execute(f"SELECT {group}, outcome, seconds FROM answers WHERE day BETWEEN ? AND ?", period):
                of(name)[outcome] += 1
                of(name)["seconds"].append(seconds)
            for name, n in conn.execute(f"SELECT {group}, sum(n) FROM refused WHERE day BETWEEN ? AND ? GROUP BY 1", period):
                of(name)["refused"] = n
            for name, usd in conn.execute(f"SELECT {group}, sum(usd) FROM spending WHERE day BETWEEN ? AND ? GROUP BY 1", period):
                of(name)["usd"] = usd
        for row in out.values():
            seconds = row.pop("seconds")
            row |= {"questions": len(seconds), "p50": percentile(seconds, .5), "p95": percentile(seconds, .95)}
        return out

    def page(self, limits: dict[str, float]) -> str:
        """The HTML page. The limits are the dollars for each role in one day."""
        end = date.fromisoformat(today())
        days = self.numbers("day", (end - timedelta(SHOW_DAYS - 1)).isoformat(), today())
        roles = self.numbers("role", today(), today())
        empty = dict.fromkeys((*OUTCOMES, "questions"), 0) | {"usd": 0.0, "p50": None, "p95": None}
        now = days.get(today(), empty)
        most = max((d["questions"] for d in days.values()), default=0) or 1

        def time(value: float | None) -> str:
            return "–" if value is None else f"{value:.1f} s"

        def cells(d: dict) -> str:
            values = (d["questions"], f"${d['usd']:.4f}", time(d["p50"]), time(d["p95"]), d["failed"], d["no_answer"], d["refused"])
            return "".join(f"<td>{v}</td>" for v in values)

        head = "".join(f"<th>{h}</th>" for h in ("Questions", "Cost", "Time p50", "Time p95", "Failed", "No answer in the data", "Refused"))
        top = "".join(f"<div><dt>{k}</dt><dd>{v}</dd></div>" for k, v in (
            ("Questions today", now["questions"]), ("Cost today", f"${now['usd']:.4f}"), ("Time p50", time(now["p50"])),
            ("Time p95", time(now["p95"])), ("Failed", now["failed"]), ("Refused", now["refused"])))
        by_day = "".join(f'<tr><td>{escape(day)}</td><td class="bar"><i style="width:{100 * d["questions"] / most:.0f}%"></i></td>{cells(d)}</tr>'
                         for day, d in sorted(days.items(), reverse=True))
        by_role = "".join(f"<tr><td>{escape(name)}</td><td>${usd:.2f}</td>{cells(roles.get(name, empty))}</tr>" for name, usd in limits.items())
        return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>sql-agent monitor</title><style>{STYLE}</style></head><body><h1>sql-agent monitor</h1>
<p>{escape(today())}, UTC. The page has no text of a question, no query and no result: the server does not store them.</p><dl>{top}</dl>
<h2>Roles today</h2><div class="scroll"><table><tr><th>Role</th><th>Daily limit</th>{head}</tr>{by_role}</table></div>
<h2>The last {SHOW_DAYS} days</h2><div class="scroll"><table><tr><th>Day</th><th></th>{head}</tr>{by_day}</table></div>
<h2>What the numbers mean</h2>
<p>Failed: an error of the model, the network or the query. Refused: a limit stopped the question.</p>
<p>The cost comes from the token counts and the prices in the program. The bill of OpenAI is the correct number.</p></body></html>"""
