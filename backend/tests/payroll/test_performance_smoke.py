"""Payroll foundation performance smoke.

The routine gate covers two paths that run on every deployment: seeding the
system defaults and the worker claiming one job from a 1000-row export queue.
Product calculation and full export-render budgets are separate gates.
"""

import time

import pytest
from sqlmodel import Session

from app.services.payroll.defaults import ensure_payroll_defaults
from app.worker.main import claim_next_job
from tests.utils.factories import create_company
from tests.utils.payroll_factories import build_payroll_export
from tests.utils.payroll_tables import truncate_payroll_system_tables

DEFAULT_SEED_BUDGET_SECONDS = 1.0
POLL_BUDGET_SECONDS = 0.5
QUEUED_EXPORTS = 1000


@pytest.mark.performance
def test_worker_claims_one_of_one_thousand_queued_exports_within_budget(
    db: Session,
) -> None:
    company = create_company(db)
    db.add_all(
        build_payroll_export(company_id=company.id) for _ in range(QUEUED_EXPORTS)
    )
    db.commit()

    started = time.perf_counter()
    job = claim_next_job(db)
    elapsed = time.perf_counter() - started

    assert job is not None
    assert elapsed < POLL_BUDGET_SECONDS, f"claim took {elapsed:.3f}s"


@pytest.mark.performance
def test_system_defaults_seed_within_budget(db: Session) -> None:
    truncate_payroll_system_tables(db)
    db.commit()

    started = time.perf_counter()
    ensure_payroll_defaults(db)
    elapsed = time.perf_counter() - started

    assert elapsed < DEFAULT_SEED_BUDGET_SECONDS, f"seed took {elapsed:.3f}s"
