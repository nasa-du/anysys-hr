"""The formula engine is a pure, stdlib-only boundary.

Source-level checks keep the promises that cannot be observed from behaviour:
no ``eval``/``exec``/``compile``/``ast.parse`` on user formulas, no third-party
formula library, and no SQLAlchemy or FastAPI imports inside the engine.
"""

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
ENGINE_DIR = REPO_ROOT / "backend" / "app" / "services" / "payroll" / "formula"
ENGINE_SUPPORT_FILES = (
    REPO_ROOT / "backend" / "app" / "services" / "payroll" / "errors.py",
)

FORBIDDEN_MODULE_ROOTS = frozenset(
    {
        "sqlalchemy",
        "sqlmodel",
        "fastapi",
        "starlette",
        "simpleeval",
        "asteval",
        "formulas",
        "pycel",
        "sympy",
        "numpy",
        "pandas",
    }
)
FORBIDDEN_CALL_NAMES = frozenset({"eval", "exec", "compile", "__import__", "open"})


def _engine_sources() -> list[Path]:
    return sorted(ENGINE_DIR.glob("*.py")) + list(ENGINE_SUPPORT_FILES)


def test_engine_imports_no_database_or_web_framework() -> None:
    for path in _engine_sources():
        tree = ast.parse(path.read_text("utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in FORBIDDEN_MODULE_ROOTS, (
                        f"{path.name} imports {alias.name}"
                    )
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                assert node.module.split(".")[0] not in FORBIDDEN_MODULE_ROOTS, (
                    f"{path.name} imports from {node.module}"
                )


def test_engine_never_calls_eval_exec_compile_or_ast_parse() -> None:
    for path in _engine_sources():
        tree = ast.parse(path.read_text("utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Name):
                assert node.func.id not in FORBIDDEN_CALL_NAMES, (
                    f"{path.name} calls {node.func.id}"
                )
            elif isinstance(node.func, ast.Attribute):
                assert not (
                    isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "ast"
                    and node.func.attr == "parse"
                ), f"{path.name} calls ast.parse"
