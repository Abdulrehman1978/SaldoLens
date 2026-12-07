# SaldoLens architecture

SaldoLens is a local, single-user browser app. `python app.py` starts a Python standard-library HTTP server and
serves plain HTML, CSS and JavaScript from [`web/`](../web/). There is no separate frontend build or backend
service to configure.

```text
DKB CSV -> finance.py + fresh_import.py -> SQLite ledger
                                                |
                          review_engine.py: decisions and suggestions
                                                |
                          review_dashboard.py + analytics.py -> browser
```

## Follow a CSV import

1. [`app.py`](../app.py) starts the server. [`review_app.py`](../review_app.py) handles imports, manual review
   actions and the JSON data the dashboard and assistant read.
2. [`finance.py`](../finance.py) parses supported DKB CSV formats.
   [`fresh_import.py`](../fresh_import.py) records the import and row outcomes, avoids re-importing identical
   files, and distinguishes clear overlaps from possible duplicates that need review.
3. The SQLite ledger stores imported bookings, their source records and confirmed review actions.
   [`review_storage.py`](../review_storage.py) handles migration and backups.
4. [`review_engine.py`](../review_engine.py) builds proposals and reconstructs active decisions from saved
   actions. A suggested category or relationship is not a confirmation. Explicit user actions record decisions
   such as keeping a possible duplicate, assigning a category or confirming a transfer.
5. [`review_dashboard.py`](../review_dashboard.py) combines those records into dashboard views, with
   recurring payments and other derived analysis in [`analytics.py`](../analytics.py). The frontend presents
   the results and sends user actions back to the server; charts and suggested classifications are not new
   ledger entries.

## Optional quality assistant

[`quality_assistant.py`](../quality_assistant.py) presents the quality review and handles explicit decisions.
[`quality_worker.py`](../quality_worker.py) computes suggestions with a local model using
[`ollama_runtime.py`](../ollama_runtime.py). Model output is advisory: it does not itself approve or change
bookings. The ordinary import, manual review and dashboard do not require Ollama.

## Where to start debugging

| Symptom | Start here |
|---|---|
| A CSV is rejected or a re-import creates the wrong rows | [`fresh_import.py`](../fresh_import.py), [`tests/test_fresh_import.py`](../tests/test_fresh_import.py) |
| A decision, proposal or relationship looks wrong | [`review_engine.py`](../review_engine.py), [`tests/test_review.py`](../tests/test_review.py) |
| A tile or chart disagrees with the reviewed ledger | [`review_dashboard.py`](../review_dashboard.py), [`tests/test_analytics.py`](../tests/test_analytics.py) |

From the repository root, run the same standard-library checks as CI with Python 3.14:

```powershell
py -3.14 -m compileall -q .
py -3.14 -B -m unittest discover -s tests -t .
```

Use the equivalent `python3.14` commands if the Windows launcher is unavailable. The standard suite needs
neither Chrome nor Ollama; see [Contributing](../CONTRIBUTING.md#local-checks) for browser tests.

## Local data boundary

The server binds to `127.0.0.1`. It is intended for one user on a trusted computer, with no login separating
local users. Do not expose it on a LAN, through a reverse proxy or over the internet. The ledger, backups
and quality artifacts are local and may contain sensitive financial data. Use only synthetic exports,
fictitious accounts and temporary databases when developing. Never commit or attach real exports, ledgers,
backups, quality artifacts or private screenshots.
