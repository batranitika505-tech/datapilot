# DataPilot AI — Evaluation & Benchmark Suite

Run the reproducible 30-case benchmark against an isolated PostgreSQL `*_test` database:

```bash
PYTHONPATH=backend \
TEST_DATABASE_URL="postgresql+psycopg://postgres:<password>@localhost:5432/datapilot_test" \
.venv/bin/python -m app.evaluation.cli --mode mock --stem baseline_mock
```

Filter by category or case, or compare against a baseline JSON report:

```bash
PYTHONPATH=backend TEST_DATABASE_URL="postgresql+psycopg://postgres:<password>@localhost:5432/datapilot_test" \
.venv/bin/python -m app.evaluation.cli --category sql_aggregation --compare docs/evaluation/benchmark_results/baseline_mock.json
```

Opt-in live OpenAI evaluation (requires `RUN_LIVE_OPENAI_TESTS=1` and funded `OPENAI_API_KEY`):

```bash
RUN_LIVE_OPENAI_TESTS=1 PYTHONPATH=backend \
TEST_DATABASE_URL="postgresql+psycopg://postgres:<password>@localhost:5432/datapilot_test" \
.venv/bin/python -m app.evaluation.cli --mode live --stem live_run
```

## Adding a Benchmark Case
1. Add deterministic fixture data and an independently calculated `gt_*` expected-result function in `backend/app/evaluation/fixtures.py`.
2. Register a `BenchmarkCase` in `backend/app/evaluation/benchmark_registry.py` with a unique `case_id`, category, expected behavior, and typed `ExpectedSQLSpec` / `ExpectedChartSpec` / document expectations.
3. Bump `BENCHMARK_VERSION` in `backend/app/evaluation/models.py` if ground-truth semantics change.
