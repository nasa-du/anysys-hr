"""Payroll domain error codes and their user-facing Chinese messages.

Top-level codes are used in ``DomainError``; ``FormulaErrorCode`` values appear
only inside ``formula_errors[]`` and never as a top-level error code.
"""

from enum import StrEnum


class PayrollErrorCode(StrEnum):
    # Shared references and resources
    NOT_FOUND = "not_found"
    CROSS_COMPANY = "cross_company"
    INVALID_REFERENCE = "invalid_reference"
    INACTIVE_REFERENCE = "inactive_reference"
    REFERENCED = "referenced"
    DEACTIVATE_BLOCKED = "deactivate_blocked"
    DUPLICATE_CODE = "duplicate_code"

    # Configuration editing
    CONFIG_REVISION_CONFLICT = "config_revision_conflict"
    COMPOSITION_VERSION_CONFLICT = "composition_version_conflict"
    INVALID_GLOBAL_PARAM = "invalid_global_param"
    INVALID_WORKDAY_PARAM = "invalid_workday_param"
    INVALID_FIELD_DEF = "invalid_field_def"
    FORMULA_INVALID = "formula_invalid"

    # Assembly and calculation prerequisites
    POSITION_UNCONFIGURED = "position_unconfigured"


class FormulaErrorCode(StrEnum):
    SYNTAX_ERROR = "formula_syntax_error"
    UNKNOWN_FIELD = "formula_unknown_field"
    UNKNOWN_PARAMETER = "formula_unknown_parameter"
    UNKNOWN_FUNCTION = "formula_unknown_function"
    ARITY_ERROR = "formula_arity_error"
    RESERVED_KEY = "formula_reserved_key"
    CYCLE = "formula_cycle"
    LIMIT_EXCEEDED = "formula_limit_exceeded"
    MISSING_VALUE = "formula_missing_value"
    DIVISION_BY_ZERO = "formula_division_by_zero"
    TYPE_ERROR = "formula_type_error"
    VALUE_SCALE = "formula_value_scale"
    VALUE_RANGE = "formula_value_range"
    INACTIVE_FIELD = "formula_inactive_field"


FORMULA_ERROR_MESSAGES: dict[FormulaErrorCode, str] = {
    FormulaErrorCode.SYNTAX_ERROR: "公式语法不正确",
    FormulaErrorCode.UNKNOWN_FIELD: "公式引用了未知字段",
    FormulaErrorCode.UNKNOWN_PARAMETER: "公式引用了未知参数",
    FormulaErrorCode.UNKNOWN_FUNCTION: "公式使用了未知函数",
    FormulaErrorCode.ARITY_ERROR: "函数参数个数不正确",
    FormulaErrorCode.RESERVED_KEY: "字段键名与保留字冲突",
    FormulaErrorCode.CYCLE: "公式存在循环引用",
    FormulaErrorCode.LIMIT_EXCEEDED: "公式超出安全限制",
    FormulaErrorCode.MISSING_VALUE: "公式引用的值缺失",
    FormulaErrorCode.DIVISION_BY_ZERO: "公式除数不能为零",
    FormulaErrorCode.TYPE_ERROR: "公式类型不正确",
    FormulaErrorCode.VALUE_SCALE: "金额精度不符合要求",
    FormulaErrorCode.VALUE_RANGE: "计算结果超出允许范围",
    FormulaErrorCode.INACTIVE_FIELD: "公式引用了已停用字段",
}

PAYROLL_ERROR_MESSAGES: dict[PayrollErrorCode, str] = {
    PayrollErrorCode.NOT_FOUND: "资源不存在",
    PayrollErrorCode.CROSS_COMPANY: "不能引用其他公司的数据",
    PayrollErrorCode.INVALID_REFERENCE: "引用无效",
    PayrollErrorCode.INACTIVE_REFERENCE: "引用已停用",
    PayrollErrorCode.REFERENCED: "资源仍被引用",
    PayrollErrorCode.DEACTIVATE_BLOCKED: "资源仍被引用，无法停用",
    PayrollErrorCode.DUPLICATE_CODE: "编码已存在",
    PayrollErrorCode.CONFIG_REVISION_CONFLICT: "配置已被他人修改，请刷新后重试",
    PayrollErrorCode.COMPOSITION_VERSION_CONFLICT: "薪资构成已有新版本，请刷新后重试",
    PayrollErrorCode.INVALID_GLOBAL_PARAM: "全局参数值不合法",
    PayrollErrorCode.INVALID_WORKDAY_PARAM: "工作日参数值不合法",
    PayrollErrorCode.INVALID_FIELD_DEF: "字段定义不合法",
    PayrollErrorCode.FORMULA_INVALID: "公式校验未通过",
    PayrollErrorCode.POSITION_UNCONFIGURED: "该岗位未配置薪资装配",
}
