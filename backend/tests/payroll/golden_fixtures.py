"""Shared loaders for the approved payroll golden-case fixtures.

The three engine contract tests (golden cases, security corpus, performance)
read the same base catalog and parameters; this module keeps that loading in
one place so the fixtures cannot drift between them.
"""

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.enums import SalaryFieldCalcMode, SalaryFieldCategory
from app.services.payroll.formula import FieldCatalog, FieldMeta

REPO_ROOT = Path(__file__).resolve().parents[3]
GOLDEN_DIR = REPO_ROOT / "docs" / "specs" / "payroll-golden-cases"
BASE_DIR = GOLDEN_DIR / "base"
CASES_DIR = GOLDEN_DIR / "cases"
SCHEMA_PATH = GOLDEN_DIR / "schema.json"
SECURITY_SCHEMA_PATH = GOLDEN_DIR / "security-schema.json"
SECURITY_CORPUS_PATH = GOLDEN_DIR / "security-corpus.json"

_CASE_PATHS = sorted(CASES_DIR.glob("*.json"))


def load_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as file:
        return json.load(file)


def case_paths() -> list[Path]:
    return list(_CASE_PATHS)


def field_meta_from_fixture(
    raw: dict[str, Any], *, existing: FieldMeta | None = None
) -> FieldMeta:
    """Build a FieldMeta from a case/base fixture, merging onto an existing one."""
    fixed_value = raw.get("fixed_value")
    return FieldMeta(
        field_key=raw["field_key"],
        label=raw["label"],
        category=SalaryFieldCategory(raw["category"]),
        calc_mode=SalaryFieldCalcMode(raw["calc_mode"]),
        source_key=raw.get("source_key"),
        default_formula=raw.get("default_formula"),
        fixed_value=Decimal(fixed_value) if fixed_value is not None else None,
        display_order=raw.get(
            "display_order",
            existing.display_order if existing is not None else 0,
        ),
        visible=raw.get("visible", existing.visible if existing is not None else True),
        is_system=raw.get(
            "is_system", existing.is_system if existing is not None else False
        ),
        is_active=raw.get(
            "is_active", existing.is_active if existing is not None else True
        ),
    )


def base_fields() -> dict[str, FieldMeta]:
    return {
        raw["field_key"]: field_meta_from_fixture(raw)
        for raw in load_json(BASE_DIR / "field-defs.json")["fields"]
    }


def base_params() -> dict[str, Decimal]:
    workday = load_json(BASE_DIR / "workday-params.json")
    globals_ = load_json(BASE_DIR / "global-params.json")
    raw = {
        key: value
        for key, value in {**workday, **globals_}.items()
        if key not in {"workday_code", "workday_name"}
    }
    return {key: Decimal(value) for key, value in raw.items()}


def params_for_case(case: dict[str, Any]) -> dict[str, Decimal]:
    params = base_params()
    params.update(
        {key: Decimal(value) for key, value in case["input"].get("params", {}).items()}
    )
    return params


def catalog_for_case(case: dict[str, Any]) -> FieldCatalog:
    fields = base_fields()
    for raw in case["input"].get("field_defs", []):
        fields[raw["field_key"]] = field_meta_from_fixture(
            raw, existing=fields.get(raw["field_key"])
        )
    return FieldCatalog(
        fields=fields.values(), parameter_keys=params_for_case(case).keys()
    )
