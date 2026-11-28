"""The approved 18-case formula security corpus.

Every attack string must produce the pinned stable error code with no panic and
no Python traceback. Execution uses the production tokenizer/parser.
"""

from typing import Any

import pytest

from app.services.payroll.formula import (
    ENGINE_VERSION,
    FieldCatalog,
    FormulaError,
    compile_formula,
    evaluate,
)
from tests.payroll.golden_fixtures import (
    SECURITY_CORPUS_PATH,
    base_fields,
    base_params,
    load_json,
)

CORPUS = load_json(SECURITY_CORPUS_PATH)


def _catalog() -> FieldCatalog:
    return FieldCatalog(
        fields=base_fields().values(),
        parameter_keys=base_params().keys(),
    )


def test_security_corpus_version_and_count() -> None:
    assert CORPUS["engine_version"] == ENGINE_VERSION
    assert len(CORPUS["items"]) == 18


@pytest.mark.parametrize(
    "item", CORPUS["items"], ids=[item["id"] for item in CORPUS["items"]]
)
def test_security_case_returns_the_expected_error(item: dict[str, Any]) -> None:
    with pytest.raises(FormulaError) as raised:
        compiled = compile_formula(
            item["formula"], field_key="security_case", catalog=_catalog()
        )
        evaluate(
            compiled.ast,
            values={},
            params={},
            field_key="security_case",
        )

    assert raised.value.code.value == item["expected"]["code"]
    assert raised.value.message
