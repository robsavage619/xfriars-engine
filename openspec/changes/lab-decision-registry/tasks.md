# Build order

## 1. Schema
- [x] 1.1 Add `evidence_manifest` and `decision_dependencies` to storage/schemas.py and bump SCHEMA_VERSION to 28. Test: a fresh and a v27 database both end at 28 with both tables, and `pad init` on an existing database is a no-op.

## 2. Registrar
- [x] 2.1 Add the `decision` event kind to learn/lab.py reusing `record`. Registration runs in one transaction with manifest and dependency inserts.
- [x] 2.2 Test every spec scenario above, plus an unchanged existing lab test suite. Race test uses two real connections to a temporary file database.

## 3. Read side and CLI
- [x] 3.1 Derived `current` and reasons in one read function. Test A/B isolation and unchanged stored bytes.
- [x] 3.2 `pad study register` and `pad study decisions` with the documented exit codes and one copyable invocation in docs/evaluation.md.
- [x] 3.3 Run repository checks (ruff, pyright, pytest). Stop before any live forecast, agent or publication path.
