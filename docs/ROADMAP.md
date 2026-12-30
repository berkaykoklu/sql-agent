# Roadmap: from benchmark agent to production "ask your data" system

Start: 24 December 2026. Target end: 14 February 2027. Dates are targets, not promises.

## Goal

A user asks a business question in plain language. The system answers from a PostgreSQL database. It is safe, measured,
observable and deployed. A fine-tuned open model can answer part of the traffic without an external API.

## Starting point (checked in the code on 24 December 2026)

Already done. Do not build these again:

- [x] Explorer agent with three tools (`sqlagent/agent.py`)
- [x] Read-only guard for SQLite and PostgreSQL (`sqlagent/db.py`)
- [x] PostgreSQL in Docker with a `SELECT`-only user (`scripts/pg_bird.sh`)
- [x] FastAPI server with live steps, and a local web UI (`sqlagent/web/`)
- [x] Execution accuracy, paired bootstrap CIs, held-out set of 300 questions (`eval/`)
- [x] Baselines: 57.7% one-shot and 65.0% agent on held-out, about $0.001 per question

Known gaps:

| Gap | Where |
|---|---|
| No deployment and no monitoring | phase 7 |

## Decisions already made

1. **Same repository.** The commit history and result files are evidence. Tag the current state `v0.1` first.
2. **The small model answers in one shot.** It gets the schema and the column notes in the prompt and writes SQL. It does not
   use tools. This needs only gold SQL as training data. The explorer agent handles the harder questions.
3. **The case for the small model is privacy and control, not price.** The API already costs about $0.001 per question.
   A rented GPU does not beat that at low traffic. Calculate the break-even traffic and report it honestly.
4. **Expect a low start.** A published benchmark gives Qwen2.5-Coder-7B 42.6% on BIRD dev with no training
   (https://arxiv.org/abs/2606.29733). Success is a clear gain over the base model. It is not necessary to beat the API.

5. **Deployment comes before fine-tuning** (decided on 28 December). Phase 7 and `docs/TODO.md` are next. Phases 4 to 6 wait,
   and their dates are open. The product works with the API, so it does not need them.

---

## Phase 1: Foundation (24–27 December)

- [x] Tag the current commit `v0.1`. Add a license file (the owner chooses the license).
- [x] Add `ruff` and `mypy`. Fix what they find. Do not change behaviour.
- [x] Add GitHub Actions: lint, types and tests on each PR. Add a PostgreSQL service so that the 6 skipped tests run.
  - An empty database is not enough. Three of these tests read BIRD tables (`account` with 4,500 rows, `district`).
    When `PG_URL` is set, they fail and do not skip. Load a small SQL seed file first.
- [x] Add `.claude/settings.json` with a deny rule for reading `.env`.
- [x] Add a `ModelConfig`: name, base URL, prices, reasoning effort. Keep `gpt-6-luna` as the default.
- [x] Bring back the one-shot condition. It must also work with an OpenAI-compatible local server.
- [x] Measure the agent on mini-dev **without the hint**. Measure one shot too, because only the pair shows what the
  tools do. Cost of the three runs: $1.26.

**Done when:** CI is green, and the README shows accuracy with and without the hint.

## Phase 2: Security (28 December – 3 January)

- [x] Limit the rows that the product path loads. Keep the full result for scoring. Measure the effect on accuracy.
- [x] Role-based access: one PostgreSQL login for each role (for example `analyst`, `support`), each with its own grants.
  - Do not use one shared login with `SET ROLE`. The model can call `set_config('role', …)` inside a `SELECT`.
  - The database map must show only the tables of that role.
- [x] PII: mark private columns in the catalog. Block them with column grants or masked views.
  - Test `column_values`, `run_sql`, aliases, `SELECT *`, sub-queries and string functions.
- [x] Prompt injection: put instructions inside table data, column comments and questions. Show that they cannot give more access.
  The database grants are the real defence. The prompt is only a help.
- [x] Public mode for the server: fixed database list, no custom URL, session expiry, API key or login, rate limit,
  spending limit for each day.

**Done when:** each attack has a test, and each test passes on PostgreSQL. Add a short threat model in `docs/SECURITY.md`.

## Phase 3: Evaluation in CI (4–10 January)

- [x] Build an adversarial set of about 50 questions: injection, forbidden table, PII, a question that the data cannot answer,
  an ambiguous question. Score safety and correct refusal, not only accuracy.
  - The first run showed that the agent does not say when the data has no answer: 1 of 90 cases. It now has a
    `<no_answer>` reply: 87 of 90, with no measurable difference on mini-dev.
- [x] Add a small accuracy gate to CI.
  - Do not fail CI because the total score drops. Results change between runs: on the 149 questions that three published runs
    share, 25 changed between right and wrong, and 87 were right each time.
  - Use about 40 of those 87 questions, from small databases. Run them 3 times on `main` to learn the normal number of
    failures. Set the limit from that measurement.
  - Estimated cost: about $0.05 for each PR. Run it only when agent, prompt or database code changes. Set a limit on the API key.
  - Since 30 December 2026, a person starts it (`gh workflow run ci.yml --ref <branch>`), so a pull request costs nothing.
  - Done: 50 questions, at most 5 wrong. 10 normal runs had 0 to 3 wrong answers. It finds 2 of 4 prompt faults made on
    purpose. The other two did not change the answers. The owner must still add the key with a hard limit.
- [x] Add a second held-out set for the final comparison. Take unused BIRD dev questions with `eval/make_heldout.py`.
  All challenging questions are already used, so this set has only simple and moderate questions. Write that down.
  - Done: `data/heldout_2.json`, 300 questions. 435 simple questions stay unused.
- [x] Add a test that fails if a training question or database is also in BIRD dev.
  - Done: `eval/check_training_data.py`. BIRD train is clean. Spider train has two databases of BIRD dev, one of them under
    another name.

**Done when:** a PR that breaks the prompt on purpose fails CI, and a PR that changes only docs costs $0.

## Phase 4: Fine-tuning, SFT (waits)

- [ ] Choose the base model. Compare 2–3 current open models of 7–9B on 100 mini-dev questions. Check the license.
  Qwen2.5-Coder-7B is the reference, because published BIRD results exist for it.
- [x] Check the download size of the BIRD train databases before you download them.
  - The zip has 8.9 GB. The questions and the schemas alone are a download of 1 MB.
- [ ] Prepare the data: BIRD train, and Spider train if it helps.
  - Remove `formula_1` and `soccer_1` from Spider train. Then run `eval/check_training_data.py` on the final file.
  - Run each gold query. Remove queries that fail, time out or return nothing.
  - Use the same prompt format as in serving. Include examples with and without the hint.
- [ ] Test the full pipeline on the Mac with a small model and 100 examples. The loss must fall and the evaluation must run.
- [ ] Run QLoRA SFT on a rented GPU. Save checkpoints. Stop the machine. Record the cost.
- [ ] Compare base and SFT on mini-dev.

**Done when:** the table shows base and SFT with a paired CI.
**Stop rule:** if SFT is not better than base, do not start DPO. Read 50 failures first.

## Phase 5: Fine-tuning, DPO (waits)

- [ ] Make pairs from the training databases: sample several queries for each question from the SFT model, and run them.
  Chosen = correct result. Rejected = wrong result.
  - Prefer rejected queries that run without an error. In our first review, 87% of wrong answers did not give an error.
- [ ] The owner writes the DPO loss in a notebook first. Then use a library for the real run.
- [ ] Run DPO on a rented GPU. Record the cost.
- [ ] Final comparison, run once on held-out: base, SFT, SFT+DPO, API one-shot, API agent.
  Report accuracy, p50 and p90 latency, and cost.

**Done when:** `docs/DECISIONS.md` answers "when does each option win?" with numbers from the table.
**Remember:** with 300 questions, the CI is about ±5 points. A 2-point gain from DPO is not a result.

## Phase 6: Serving and router (waits)

- [ ] Quantize the best model. Use `llm-compressor`; AutoAWQ is deprecated
  (https://docs.vllm.ai/en/latest/features/quantization/auto_awq/). Measure the accuracy loss.
- [ ] Serve it with vLLM on Modal, with scale to zero. Measure cold start and warm latency.
- [ ] Build the router. Order: small model → explorer agent.
  - Take the idea from `llm-cost-autopilot`, not its proxy. The proxy does not route tool calls, and it compares text.
  - For SQL, take several samples and compare their **result rows**. Agreement gives the confidence.
  - An SQL error or an empty result is a weak signal alone, because most wrong queries run without an error.
- [ ] Choose the threshold on mini-dev. Then draw the curve: accuracy against share of questions sent to the agent.

**Done when:** the curve is in the README, with the break-even traffic for the GPU.

## Phase 7: Observability and deployment (next)

- [x] Add a simple dashboard: cost for each day, p50 and p95 latency, errors, for each role.
  - Done: `/admin` in public mode, without another service or account. The share of each route comes with the router (phase 6).
- [ ] Traces of each step (Langfuse or OpenTelemetry). Decide if we need them: a trace has the question and the query, so it can
  have private data.
- [x] Write a Dockerfile. Run as a non-root user.
  - Done: `scripts/check_image.py` checks the image in CI.
- [x] Deploy the demo to one cloud. We chose the free plan of Render, because it costs nothing. Cloud Run needs a card.
  - Done: it needs a key. We checked from outside that nothing opens without one.
- [x] Show the time of each step, for the model and for the database.
- [x] Draw the path of the data from the SQL: the rows of each table, the joins, the filters, the groups and the answer. Also for
  queries inside other queries.
  - Done: 98.8% of 5,678 published queries have a complete picture. No number was different from the real result.
- [x] Say the answer in one sentence, in the language of the question. Compare its numbers with the rows.
  - Done: 49 of 64 new questions got a sentence, and all numbers were correct. The words of 2 were not.
- [x] Always answer in the language of the question. 6 of 128 answers were in a different language, now 0.
- [x] New web page: one focus, a live map, a chart, the sources of each answer, Turkish and English.
  - Done: the sources match the columns that SQLite reads in 5,895 of 5,897 published queries. The other 2 use `json_each`,
    which is not a table.
- [x] Follow-up questions, and the agent says how it read each question.
  - The web page and the command line use this longer prompt. The published BIRD results use the prompt without it.
- [x] Measure the longer prompt on mini-dev (`eval/run.py --no-hint --talk`), and compare it with the published result.
  - Done: no measurable difference, −0.4 points, 95% CI [−3.0, +2.2]. Each question costs 7% more.
- [x] Prepare a demo database without private data, and 8–10 example questions.
  - Done: `demo/`, an invented shop and 10 questions. CI asks them to the real model.
- [x] Load test: find the first bottleneck, fix it, and measure again. A fake model answers, so that it costs nothing.
  - Done: `scripts/load_test.py`, about 200 lines in place of Locust, because each visitor must read a stream of steps.
  - The next limit is one CPU core, at about 144 questions at the same time. More processes need a shared count of questions.

**Done when:** a public link works, the daily spending limit is tested, and the README shows p50 and p95 before and after the fix.

## Phase 8: Write-up (8–14 February)

- [ ] Architecture diagram.
- [ ] Failure analysis: read 50 wrong answers of the final system and group them.
- [ ] Finish the README: result table first, demo link, limits, setup.
- [ ] Blog post with one main lesson.
- [ ] Update the CV and berkaykoklu.com.

**Done when:** a stranger can understand the result in 60 seconds and run the project in 10 minutes.

---

## Tasks for the owner (Claude Code cannot do these)

- [ ] Set a monthly limit on the OpenAI key.
- [ ] Open a Modal account and apply for academic credits. Do it early, because approval can take time.
- [ ] Open a RunPod account. Load a small amount of credit. Do not turn on automatic payment.
- [ ] Turn on branch protection for `main`: CI must pass before a merge.
- [ ] Add the API key for CI as a GitHub secret. Use a separate key with a low limit.

## If time runs out

Cut in this order: blog post, DPO, dashboard. Do not cut security, evaluation in CI or the live demo.
