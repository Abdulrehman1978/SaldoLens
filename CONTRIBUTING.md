# Contributing to SaldoLens

Thanks for helping improve SaldoLens! Small, focused pull requests are welcome. You can contribute in English without knowing German.

## Find a task

- Browse [good first issues](https://github.com/AndManGames/SaldoLens/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22) for beginner-friendly tasks.
- Browse [help wanted issues](https://github.com/AndManGames/SaldoLens/issues?q=is%3Aissue+is%3Aopen+label%3A%22help+wanted%22) for other contributions.
- For substantial changes, discuss the approach in an issue before coding to avoid duplicate work.
- Check for an existing issue or pull request before opening a new one.

## Language policy

**GitHub issues, pull request descriptions, code reviews, and technical contributor documentation should be written in English.** The product is deliberately German-language: **all user-facing labels, messages, financial categories and help text must remain in German**, unless an issue explicitly proposes a language change. Keep exact German UI labels when referring to them in English discussions; optionally add an English explanation.

You do not need a German bank account to contribute. Use synthetic data for every test and example. When modifying German wording, briefly explain the change in English and preserve established UI terminology.

## Development workflow

1. Choose an issue and mention it in your pull request. External contributors should fork the repository and create a topic branch.
2. Keep the scope small; describe what changed, why it is needed, and how you tested it.
3. Run the existing tests using a fresh or temporary **synthetic** dataset. Never use your personal banking data for contributor work.
4. Open a pull request against `main`. CI and maintainer review are required before merging. Do not expect write or merge access.

## Codebase overview

See [Architecture](docs/architecture.md) for the import-to-dashboard flow and where to start debugging.

## Local checks

Windows and **Python 3.14** are the documented development baseline. No third-party Python packages are needed for the standard test suite. Run these commands in the repository root:

```powershell
py -3.14 -m compileall -q .
py -3.14 -B -m unittest discover -s tests -t .
```

The required GitHub Actions check is named **Windows / Python 3.14** and runs on pull requests targeting `main` and pushes to `main`. The standard suite discovers `tests/test_*.py` in the `tests` package; it does not require Chrome or Ollama.

Browser tests are separate, require Chrome, and may use `CHROME_BIN` to locate the browser:

```powershell
py -3.14 -B -m unittest discover -s tests -t . -p 'browser_*.py'
```

When running `audit_finances.py` manually for tests, always provide disposable synthetic locations via `--db` and `--sources`; **never use the default paths for contributor testing**.

## Community standards

Please follow our [Code of Conduct](CODE_OF_CONDUCT.md) in issues, pull requests, code reviews, and other project discussions. Report abuse using the private or GitHub reporting paths described there; do not post sensitive allegations publicly.

## Privacy and security

- **Never attach or commit real banking exports, CSVs, transactions, SQLite databases, backups, audit results, AI logs/artifacts, access credentials, or screenshots from a private installation.** Redacting names alone is not sufficient. Generate completely fictional account identifiers and transaction data.
- CSV import changes should cover format detection, error paths, re-imports, and overlapping exports using synthetic fixtures.
- Respect the [MIT license](LICENSE); contribute only material you are entitled to license and preserve existing third-party copyright/license notices.
- Report security vulnerabilities **privately** according to [SECURITY.md](SECURITY.md), not in public issues.
- SaldoLens is a local, single-user application; do not expose its unauthenticated HTTP server to a network.

## Pull request checklist

- [ ] My change is focused and its rationale is described.
- [ ] Tests or manual verification steps are included, or I explained why they do not apply.
- [ ] New user-facing text remains in German.
- [ ] No real financial or other sensitive data is included.
