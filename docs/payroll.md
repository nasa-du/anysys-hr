# Payroll Management

Payroll Management (薪资管理) is the second large module after Basic Management
and Attendance Management. It reads the company, department, position, cost
center, and employee records owned by Basic Management, reads locked attendance
month summaries owned by Attendance Management, and never writes either
module.

The authoritative contract is
[`docs/specs/payroll-management.md`](./specs/payroll-management.md) (21 tables,
81 endpoints, 10 default formulas, the C4 seed, CI gates, and the 18-step
demo). This file is the implementation and demo guide.

- Domain vocabulary: [`GLOSSARY.md`](../GLOSSARY.md)
- Architecture decisions: [`docs/adr/`](./adr/)
- Golden cases and security corpus:
  [`docs/specs/payroll-golden-cases/`](./specs/payroll-golden-cases/)
- Import template:
  [`docs/specs/payroll-import-template.csv`](./specs/payroll-import-template.csv)
- Interaction prototype:
  [`docs/prototypes/payroll-ia/index.html`](./prototypes/payroll-ia/index.html)
- Basic Management guide: [`docs/basic-management.md`](./basic-management.md)
- Attendance guide: [`docs/attendance.md`](./attendance.md)

The UI is Simplified Chinese only (ADR-0002). Every logged-in user has full
payroll access through the `payroll_access` dependency alias; this effort
introduces no RBAC and no field-level permissions.

## Module Scope

- **Compensation compositions**: company-scoped identity plus immutable amount
  versions; seven line items and `total_package`.
- **Calculation schemes**: company-scoped formula overrides only; no amounts
  and no workday parameters.
- **Workday parameters**: average pay days, daily work hours, three overtime
  multipliers, and minimum wage.
- **Position payroll assembly**: a one-to-one binding between a position and
  one composition, calculation scheme, and workday parameter set. An
  unconfigured position blocks calculation.
- **Salary fields and formulas**: 32 system fields, custom fields, default
  formulas, scheme-level overrides, revision history, and trial calculation.
- **Monthly import and manual input**: preview and commit CSV/TSV/XLSX/paste
  for payroll-owned columns; current state plus import-batch audit;
  `input_version`.
- **Attendance read contract**: reads the nine month-summary values of locked
  attendance months and stores the source snapshot and staleness.
- **Calculation and month lifecycle**: draft → calculated → confirmed → paid;
  failed runs are retained, payroll month snapshots are immutable, and unlock
  requires a reason.
- **Payroll list and detail**: dynamic columns, filters, totals, sorting, the
  detail drawer, and the payroll-detail Excel export.
- **Payslips and reports**: preview and official payslips, batch ZIP, merged
  PDF, department payroll summary, asynchronous export jobs, and the 24-hour
  TTL.
- **Cost expenditure statistics**: frozen cost-center paths, the unassigned
  row, budget utilization rates, the three-state warning, and drill-down.

## Development Seed Data: C4 明德薪资演示

`backend/app/seed_dev.py` runs only when `FASTAPI_ENV=development` and inserts
missing rows by business key; `prestart.sh` never calls it. `main()` uses
`FULL_SCALE`; the test suite uses `SMALL_SCALE`. Both scales include the
complete C4 dataset.

C4 organization and demo edge cases:

- 7 departments (`HQ` → `PROD` → `PROD-W1`/`PROD-W2`, plus `FIN`, `TECH`, and
  `ADMIN`).
- 6 positions; `POS-DRIVER` (司机) stays unconfigured to drive the 2026-12
  blocker demo.
- 6 cost centers with budgets: `CC-PROD` 100,000, `CC-MINE` 20,000,
  `CC-SMELT` 22,000, `CC-TECH` 25,000, `CC-ADMIN` 24,000, and `CC-EMPTY` 0.
- Exactly 15 employees `E4001`–`E4015`: two employees named 张伟, `E4010`
  without a cost center, `E4012` resigned on 2026-08-31, `E4013` hired on
  2026-09-15, and `E4014` hired on 2026-12-01.

Payroll configuration (created through the real configuration services):

- Compensation compositions: `STD` v1 12,300 / v2 13,300 / v3 14,000; `OP` v1
  6,500 / v2 7,100; `ADMIN` v1 8,500.
- Calculation schemes: `STD`, `OP` (overrides `performance` and `ot_subsidy`),
  and `ADMIN`.
- Workday parameters: `STD` 21.75 days / 8 hours, `PROD` 26 days / 8 hours,
  and `ADM` 21.75 days / 7.5 hours, all with a 2,040 minimum wage.
- Position assemblies: `POS-LEAD`/`POS-OP` → OP/OP/PROD, `POS-ACC`/`POS-ADMIN`
  → ADMIN/ADMIN/ADM, and `POS-TECH` → STD/STD/STD.

Attendance and payroll states (all through the real schedule → import →
calculate → confirm → lock flow):

- C4 attendance 2026-09/10/11 is locked; each month has one successful
  attendance run and one lock snapshot. C3 remains calculated but unlocked.
- Payroll 2026-10: import → calculate → confirm → pay, producing payroll month
  snapshot v1.
- Payroll 2026-11: a failed run is retained because attendance is not locked,
  then attendance is locked and calculation succeeds; the failed run stays for
  the demo.
- 2026-11 monthly input is committed twice through the real payroll import
  service; the first batch is superseded by the second, and one superseded
  historical batch is retained. `E4013` is absent from the file and is
  therefore zeroed by the commit. `E4004`'s phone allowance is entered
  manually as 300.00.
- 2026-12 is never created; opening it returns a synthetic draft whose
  checklist shows the missing attendance month and the unconfigured 司机
  position.
- Every amount comes from real service paths; the seed never writes a result
  value by hand.

Seed idempotency keys: `company_code`, `dept_code`, `position_code`,
`employee_no`, `cost_org_code`, `(comp_code, version_no)`, `calc_code`,
`workday_code`, `position_id`, `(company, month, committed)`, and
`(company, month)`. Re-running only inserts missing rows, never overwrites user
edits, and skips steps when a paid month or a successful run already exists.
`test_seed_dev.py` seeds twice and compares a fingerprint.

The seed amounts naturally produce the three-state budget demo: `CC-PROD` is
normal (about 44.8%), `CC-SMELT` is near the warning threshold (about 96.7%),
`CC-MINE`/`CC-TECH`/`CC-ADMIN` are over budget, `CC-EMPTY` is unbudgeted, and
`E4010` appears in the unassigned row.

## API and Error Model

- 81 operations under `/api/v1/payroll`; collections return `{data, count}` and
  use `skip`/`limit` pagination.
- Business errors use the Chinese envelope
  `{"detail": {"code", "message", "field_errors", "blockers",
  "formula_errors", "violations"}}`.
- Business errors default to 409. Exceptions: `not_found` and
  `export_job_not_found` → 404, `export_expired` → 410, `file_too_large` → 413,
  and `unsupported_file_type` → 415.
- Formula detail codes appear only in `formula_errors[]`; import row-level
  errors appear only in the batch rows endpoint.
- The error-code matrix is closed by
  [`backend/tests/payroll/test_error_code_matrix.py`](../backend/tests/payroll/test_error_code_matrix.py):
  all 81 operations return 401 anonymously; all top-level, import-row,
  import-warning, and formula-detail codes are referenced by a payroll test or
  the golden/security corpus; and the domain-to-HTTP mapping is pinned.

## Data and Migrations

- 21 payroll tables in four migrations: `payroll_config`, `payroll_months`,
  `payroll_inputs`, and `payroll_exports`.
- Each migration supports an independent `upgrade → downgrade → upgrade` round
  trip; the full chain supports `upgrade → downgrade base → upgrade`.
  Migrations insert no data rows.
- Startup defaults (32 system salary fields and 6 global statutory parameters)
  are written by `ensure_payroll_defaults` in
  `app/services/payroll/defaults.py` with `ON CONFLICT DO NOTHING`; both
  `prestart` and the test isolation fixture call it.
- Rollback: use `docker compose down -v` locally; for shared environments run
  `pg_dump` first and downgrade exports → inputs → months → config.

## Tests and CI Gates

- Golden cases: 17/17 plus the 18/18 security corpus; formula engine version
  `1.0.0`.
- Coverage: global backend ≥ 90%; `app/services/payroll/formula/*` and
  `app/services/payroll/calc/*` ≥ 95%.
- Performance: 1,000-employee calculation ≤ 60 s; payroll list, department
  summary, and cost statistics p95 < 2 s; a single payslip < 1 s; a
  500-employee ZIP ≤ 60 s and merged PDF ≤ 120 s; 500 employees × 40 fields
  ≤ 2 s.
- Migrations/schema/defaults/seed: `tests/test_migrations.py`,
  `tests/test_payroll_schema.py`, `tests/payroll/test_defaults.py`, and
  `tests/scripts/test_seed_dev.py`.
- Docker Compose: the worker starts and polls, the `payroll-exports` volume is
  writable in the worker and read-only in the backend, the image contains
  Pango/HarfBuzz/Noto Sans SC, and a Chinese PDF smoke test passes.
- The generated client is produced by `bash scripts/generate-client.sh`; CI
  verifies `frontend/openapi.json` and `frontend/src/client` have no diff.

### Playwright coverage (11 spec areas / 14 files / 63 tests)

| Spec area | Files |
|---|---|
| navigation | `payroll-navigation.spec.ts` |
| compositions | `payroll-compositions.spec.ts` |
| schemes-fields | `payroll-calc-schemes.spec.ts`, `payroll-field-defs.spec.ts`, `payroll-global-params.spec.ts` |
| workday-assembly | `payroll-workday-params.spec.ts`, `payroll-position-configs.spec.ts` |
| imports | `payroll-imports.spec.ts` |
| calc | `payroll-calc.spec.ts` |
| results | `payroll-results.spec.ts` |
| payslips | `payroll-payslips.spec.ts` |
| cost-stats | `payroll-cost-stats.spec.ts` |
| states | `payroll-states.spec.ts` (loading/empty/error, locked/stale, dark, narrow) |
| isolation | `payroll-isolation.spec.ts` |

Each payroll spec builds the companies, departments, positions, employees, and
payroll pipeline it needs through API helpers. No payroll spec depends on the
development seed or asserts a global count. Only `scripts/demo_payroll.py`
uses the C4 seed.

## 18-Step Demo

Prerequisites: a migrated and seeded local database; the backend running with
`FASTAPI_ENV=development`; the export worker running; and optionally the Vite
dev server for step 18's shell check. Run from `backend`:

```bash
DATABASE_URL=postgresql://postgres:changethis@localhost:5432/app \
  uv run python scripts/demo_payroll.py
```

The script executes the 18 steps from spec §21.3 and asserts each one:

1. Log in, switch to C4, and verify the organization, configuration, and 15
   employees.
2. Compensation composition version history, usage positions, the
   `total_package` strong check, and an appended immutable version.
3. Calculation-scheme overrides, valid and cyclic formula validation,
   dependency order, and an employee trial calculation.
4. Workday parameters, position assembly, the unconfigured 司机 position and
   its affected headcount, and a temporary assembly that is removed.
5. Save-time formula validation (an invalid formula is rejected with
   `formula_syntax_error`), a custom reference field, revision history, a
   global statutory parameter revision, and Chinese labels in the formula
   catalog (editor insertion is covered by `payroll-field-defs.spec.ts`).
6. 2026-11 active and superseded batches, the attendance source card, and a
   preview with unknown/duplicate/resigned rows, a name mismatch, missing
   employees zeroed, and ignored columns. The error preview is discarded; a
   clean file with every in-scope employee is then committed, showing the
   `input_version` bump and needs-recalculation.
7. Payroll list filters, totals, sorting, and the detail drawer (source,
   formula, attendance, snapshot, consistency).
8. Manual phone allowance for E4004; `input_version` increments.
9. Checklist; unlock attendance → blocked calculation → retained failed run;
   restore attendance → calculate → confirm.
10. Preview payslip PDF for 2026-11 and official payslip PDF for 2026-10.
11. Pay 2026-11, producing a payroll month snapshot, an official payslip, and
    month events.
12. ZIP, merged PDF, and payroll-detail Excel; asynchronous progress, TTL,
    expired 410, and export audit.
13. Department payroll summary: frozen paths, inclusive roll-up, and Excel.
14. Cost expenditure statistics: KPIs, three-state budgets, unassigned, and
    drill-down with a payroll-list deep link.
15. Unlock → unconfirm → recalculate → confirm → pay again; the new run's
    configuration snapshot is asserted equal to the last successful run's.
16. 2026-10 paid protection: recalculation and input edits are rejected, the
    snapshot is self-contained, and a real composition version change does not
    alter the paid amounts.
17. Cross-company access 404, formula cycle, invalid import, 2026-12
    attendance/unconfigured blockers, and expired export 410.
18. Month list and C1/C2 without payroll data; the frontend shell is reachable
    (layout details are covered by Playwright `payroll-states`).

The script is re-runnable: it first returns 2026-11 from paid to calculated
while retaining its snapshots, so each run appends a new payroll month
snapshot version.

## Differences from the Requirement Prototype (Spec §13.5)

The requirement prototype stacks payroll panels in one long page with top tabs
and mixes attendance, payroll, permissions, and employee H5. The payroll IA
separates configuration (low-frequency, company-level, versioned) from monthly
work (high-frequency, month-contextual, stateful):

- Independent module navigation: five monthly pages plus six configuration
  pages, with a month context shared across monthly pages.
- An explicit month state machine with visible calculation runs, failed-run
  retention, payroll month snapshots, and unlock-with-reason.
- A real import preview/commit model with source coloring, row-level
  errors/warnings, superseded history, `input_version`, and manual-input
  provenance.
- A production formula engine with syntax/unknown/arity/cycle/scale/range
  validation, dependency order, aggregate coverage, and employee/synthetic
  trial; the prototype uses a simplified JS evaluator.
- Dynamic payroll columns, a provenance-rich detail drawer, WeasyPrint PDF
  payslips, asynchronous ZIP/merged PDF/Excel exports with a TTL, and
  frozen-path department and cost reports.
- Three-state cost budgets over frozen cost paths with an unassigned row and
  drill-down; deleted cost-center ghost rows are not replayed.
- Login-only permissions (`payroll_access`); RBAC and department scopes remain
  out of scope.

These differences are implementation decisions covered by ADR-0001–0003 and
ADR-0006–0012. No new ADR was added.
