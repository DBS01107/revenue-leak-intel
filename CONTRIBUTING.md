# Contributing to Atlas

Thanks for helping. This project values **correct, honest, reproducible** work over speed of
features. Please read the rules below before opening a pull request.

## Set up

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest
ruff check .
```

Python 3.11+. Web UI tests need Node 20+ (`cd web && node --test`); no `npm install` is needed.

## Ground rules

1. **Never present synthetic results as real.** Anything computed on simulator data is labelled as
   such, in code, docs and UI.
2. **Sealed truth.** Estimators and the API must not read ground truth (columns starting `true_`,
   the simulator's `truth` table). Only `atlas.evaluation` may. `tests/test_estimators.py` and
   `tests/test_api.py` scan the source and will fail if you break this.
3. **No invented numbers or citations.** If you quote a result, it must be reproducible with a
   command in the repo. If you cite a paper or dataset, link it and say what you verified.
4. **Report flaws plainly.** If you find a leak, bias or bug (including your own), say so in the PR.
   Negative results are welcome and belong in `docs/FINDINGS.md`.
5. **Say what you ran.** In a PR, state which tests/lint you ran and what you did not.
6. **Keep scope under control.** No new infrastructure (queues, databases, orchestration) without a
   concrete need written down in the PR.
7. **Missing data is unknown, never zero.** The importer refuses to guess (for example ambiguous
   `dd/mm` vs `mm/dd` dates) and lists every assumption it makes.

## Code style

- `ruff check .` must pass. We run a **stricter rule set than the one in `pyproject.toml`** (the
  maintainers are moving it into the repo). Write code that avoids: quoted annotations (UP037),
  `ValueError` for type checks (use `TypeError`, TRY004), redundant `int()` casts (RUF046), `zip()`
  over successive pairs (use `itertools.pairwise`, RUF007), unused unpacked variables (RUF059),
  blind `except Exception` without a `noqa: BLE001` and a comment (BLE001).
- Do not assign lambdas to names.
- Line length 100. Type hints on public functions. Docstrings state *why*, not just *what*.
- Tests use fixed seeds and must be deterministic. Prefer small simulated worlds (a few stores,
  tens of SKUs, 100-365 days) so the suite stays under about 15 seconds.

## Label your code

State the maturity in the PR and, where useful, the module docstring: **illustrative**,
**initial implementation**, or **tested** (and by what).

## Making changes

| If you are... | Do this |
|---|---|
| Adding an estimator | Implement it in `src/atlas/estimators/`, add its name to `METHODS` in `baselines.py`, return `est_lost_units` (and `est_lost_sd` if it is probabilistic), add tests, run `python -m atlas.evaluation --methods yourmethod --out results/yours.csv`, and add a row to `docs/FINDINGS.md` with the command. Compare it against `covariate_cond` and the oracles. |
| Adding an API endpoint | Update `api/openapi.yaml` **first**, then `src/atlas/api/service.py`, then add a contract test in `tests/test_api.py` (responses are validated against the spec), then regenerate fixtures: `python -m atlas.api --config configs/baseline.yaml --export-fixtures api/fixtures`. |
| Changing the UI | Edit `web/`, run `cd web && node --test`. Never use `innerHTML`; build nodes with `h()` so API text can never become markup. The server sends a strict Content-Security-Policy: no inline scripts or styles. |
| Changing the simulator | Keep default configs bit-for-bit identical unless you say otherwise; draw new randomness from a separate RNG stream. Add a stress scenario in `evaluation/calibrate.py` for any new knob. |
| Changing the data contract | It is a public interface: update the validator, the importer's mapping, the API spec, docs and tests together, and call it out in the PR. |

## Pull request checklist

- [ ] `pytest` and `ruff check .` pass (state what you ran)
- [ ] `cd web && node --test` passes if you touched `web/`
- [ ] New behaviour has tests; numbers quoted in docs are reproducible
- [ ] OpenAPI spec and fixtures updated if the API changed
- [ ] No ground-truth access outside `atlas.evaluation`
- [ ] Synthetic results are labelled as synthetic

## Good first issues

- Parquet persistence for uploaded datasets (currently CSV only)
- Importer: decimal-comma numbers, and aggregating transaction-level sales into daily rows
- Web UI: accessibility pass with a screen reader; keyboard shortcuts; an import wizard
- Docs: a worked example of adding an estimator
- A FastAPI wrapper around `atlas.api.service.handle_request` (only when a deployment needs it)

## Licence

No licence has been chosen yet; see the README. Please open an issue before large contributions.
