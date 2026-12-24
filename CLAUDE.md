# sql-agent

A text-to-SQL agent. We are turning it into a production "ask your data" system.
Plan and current status: `docs/ROADMAP.md`. Read it before you start a task.

## Commands

- Install: `uv sync`
- All tests: `uv run pytest -q` (PostgreSQL tests run only when `PG_URL` is set)
- One test file: `uv run pytest tests/test_db.py -q`
- Lint and types: `uv run ruff check . && uv run mypy`
- Web UI: `uv run --env-file .env sqlagent-web`
- Eval on 60 questions: `uv run --env-file .env python eval/run.py --sample 60 --out results_x.jsonl`
- Report: `uv run python eval/report.py A.jsonl B.jsonl --baseline <condition>`
- PostgreSQL with BIRD: see "Run it" in `README.md`

## Rules for measurement

- Tune only on mini-dev. Never tune, choose or debug on a held-out question.
- Never train on a BIRD dev question. Mini-dev and held-out are both part of BIRD dev.
- Report each comparison with a paired 95% CI from `eval/report.py`. If the CI contains 0, write "no measurable difference".
- Two runs of the same setup differ by about ±2 points on 496 questions. Do not explain a smaller change.
- A change to a prompt, a tool output or a row limit can change accuracy. Measure it before you merge it.
- Report bad results too. The README has a section for them.

## Rules for money

- Before a paid run, print the estimated cost and wait for approval. This applies to API runs above $1 and to every GPU run.
- The GPU budget for the whole project is $20. Record each run in `docs/COSTS.md`.
- A GPU script must save checkpoints and stop the machine when it ends or fails.

## Things that are easy to get wrong

- The `results_*.jsonl` files in the root are published evidence. Do not edit or overwrite them.
- `evidence` in the eval is a hint that BIRD gives with each question. Real users do not give one.
- A table list on a server database only focuses the agent. It does not protect data. Only database grants do that.
- Tool outputs go to the model provider. Mask private data before the tool returns, not in the final answer.
- The model name and prices are constants in `sqlagent/prices.py`. They were verified on 2026-10-04.

## Way of working

- One roadmap task = one branch = one small PR. Show the command and its output as proof.
- Write the test first for security and scoring code.
- Libraries for training and serving change fast. Read their current docs before you write code for them.
- Write docs in Simplified Technical English: short sentences, one meaning per word.
- When a task is done, tick it in `docs/ROADMAP.md` in the same PR.
