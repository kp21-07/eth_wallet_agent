# Unit tests (offline)

The code's own tests: no models, no node, no network; seconds. What CI runs.

```bash
cd source && make unit-tests        # = cd source/backend && uv run pytest -q
```

- `offline/` — one file per area (approval layer, pipeline, privacy, policy, accounts, server, launcher, …)
- `fakes.py` — the fake chain, scripted models and test accounts the tests use

The live tests with the real models (agent, judge, end-to-end security), the test cases and the
results are in the top-level [`tests/`](../../../tests/README.md). So are the checks that need the
cases but no models (`tests/case_checks/`: `make -C tests tests-quick`).
