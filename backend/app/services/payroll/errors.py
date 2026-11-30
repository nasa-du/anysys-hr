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

    # Calculation prerequisites and outcomes
    POSITION_UNCONFIGURED = "position_unconfigured"
    ATTENDANCE_MONTH_MISSING = "attendance_month_missing"
    ATTENDANCE_MONTH_NOT_LOCKED = "attendance_month_not_locked"
    ATTENDANCE_SUMMARY_MISSING = "attendance_summary_missing"
    ATTENDANCE_SOURCE_INCONSISTENT = "attendance_source_inconsistent"
    NO_EMPLOYEES_IN_SCOPE = "no_employees_in_scope"
    CALC_IN_PROGRESS = "calc_in_progress"
    CALC_RUN_FAILED = "calc_run_failed"
    CALC_TIMEOUT = "calc_timeout"
    FORMULA_CONSISTENCY_FAILED = "formula_consistency_failed"

    # Monthly import
    NO_IMPORTABLE_COLUMNS = "no_importable_columns"
    DUPLICATE_COLUMN_MAPPING = "duplicate_column_mapping"
    PREVIEW_EXPIRED = "preview_expired"
    IMPORT_COMMIT_CONFLICT = "import_commit_conflict"
    NO_VALID_RECORDS = "no_valid_records"
    SCOPE_CHANGED = "scope_changed"

    # Manual monthly input
    EMPLOYEE_OUT_OF_SCOPE = "employee_out_of_scope"
    FIELD_NOT_IMPORTABLE = "field_not_importable"

    # Month editability, transitions, and gates
    MONTH_CONFIRMED = "month_confirmed"
    MONTH_PAID = "month_paid"
    MONTH_NOT_CALCULATED = "month_not_calculated"
    INVALID_MONTH_TRANSITION = "invalid_month_transition"
    MONTH_NOT_EMPTY = "month_not_empty"
    LATEST_RUN_FAILED = "latest_run_failed"
    INPUT_STALE = "input_stale"
    ATTENDANCE_SOURCE_STALE = "attendance_source_stale"
    SCOPE_STALE = "scope_stale"

    # Results, payslips, reports, and exports
    NO_SUCCESSFUL_RUN = "no_successful_run"
    NO_PAID_SNAPSHOT = "no_paid_snapshot"
    MONTH_NOT_PREVIEWABLE = "month_not_previewable"
    EMPLOYEE_NOT_IN_SCOPE = "employee_not_in_scope"
    SOURCE_CHANGED = "source_changed"
    BATCH_TOO_LARGE = "batch_too_large"
    NO_MATCHING_EMPLOYEES = "no_matching_employees"
    ARTIFACT_WRITE_FAILED = "artifact_write_failed"
    EXPORT_JOB_NOT_FOUND = "export_job_not_found"
    EXPORT_NOT_READY = "export_not_ready"
    EXPORT_FAILED = "export_failed"
    EXPORT_EXPIRED = "export_expired"
    INSUFFICIENT_DISK = "insufficient_disk"
    WORKER_LOST = "worker_lost"


class ImportRowErrorCode(StrEnum):
    """Row-level import errors (spec 7.11); stored on a batch row."""

    UNKNOWN_EMPLOYEE = "unknown_employee"
    OUT_OF_EMPLOYMENT = "out_of_employment"
    DUPLICATE_EMPLOYEE_NO = "duplicate_employee_no"
    MISSING_REQUIRED = "missing_required"
    INVALID_NUMBER = "invalid_number"
    IMPORT_VALUE_SCALE = "import_value_scale"
    INVALID_RANGE = "invalid_range"


class ImportWarningCode(StrEnum):
    """Row-, column-, and impact-level warnings (spec 7.11)."""

    NAME_MISMATCH = "name_mismatch"
    ATTENDANCE_COLUMN_IGNORED = "attendance_column_ignored"
    NON_IMPORTABLE_COLUMN_IGNORED = "non_importable_column_ignored"
    UNKNOWN_COLUMN_IGNORED = "unknown_column_ignored"
    MISSING_EMPLOYEE = "missing_employee"
    MANUAL_OVERWRITE = "manual_overwrite"
    SIGN_NORMALIZED = "sign_normalized"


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
    PayrollErrorCode.POSITION_UNCONFIGURED: "该岗位未装配薪资",
    PayrollErrorCode.ATTENDANCE_MONTH_MISSING: "考勤月份不存在",
    PayrollErrorCode.ATTENDANCE_MONTH_NOT_LOCKED: "考勤月份未锁定",
    PayrollErrorCode.ATTENDANCE_SUMMARY_MISSING: "员工缺少考勤月汇总",
    PayrollErrorCode.ATTENDANCE_SOURCE_INCONSISTENT: "考勤月汇总与锁定快照不一致",
    PayrollErrorCode.NO_EMPLOYEES_IN_SCOPE: "本月没有可核算的员工",
    PayrollErrorCode.CALC_IN_PROGRESS: "薪资正在核算中，请稍后重试",
    PayrollErrorCode.CALC_RUN_FAILED: "薪资核算失败",
    PayrollErrorCode.CALC_TIMEOUT: "薪资核算超时",
    PayrollErrorCode.FORMULA_CONSISTENCY_FAILED: "薪资核算一致性校验未通过",
    PayrollErrorCode.NO_IMPORTABLE_COLUMNS: "文件没有可导入的薪资列",
    PayrollErrorCode.DUPLICATE_COLUMN_MAPPING: "同一系统字段被映射了多次",
    PayrollErrorCode.PREVIEW_EXPIRED: "预览已过期，请重新上传或粘贴内容后再提交",
    PayrollErrorCode.IMPORT_COMMIT_CONFLICT: "批次已被其他操作更新，请刷新后重试",
    PayrollErrorCode.NO_VALID_RECORDS: "没有有效记录，无法提交",
    PayrollErrorCode.SCOPE_CHANGED: "员工范围已变化，请重新预览后再提交",
    PayrollErrorCode.EMPLOYEE_OUT_OF_SCOPE: "员工不在本月薪资范围内",
    PayrollErrorCode.FIELD_NOT_IMPORTABLE: "该字段不是可导入字段",
    PayrollErrorCode.MONTH_CONFIRMED: "薪资月份已确认，不能修改输入",
    PayrollErrorCode.MONTH_PAID: "薪资月份已发放，不能修改输入",
    PayrollErrorCode.MONTH_NOT_CALCULATED: "薪资月份尚未核算",
    PayrollErrorCode.INVALID_MONTH_TRANSITION: "当前薪资月份状态不允许该操作",
    PayrollErrorCode.MONTH_NOT_EMPTY: "仅能删除从未核算、未导入的空草稿月",
    PayrollErrorCode.LATEST_RUN_FAILED: "最近的核算批次失败，请先重新核算",
    PayrollErrorCode.INPUT_STALE: "薪资输入在核算后已变更，请重新核算",
    PayrollErrorCode.ATTENDANCE_SOURCE_STALE: "考勤来源在核算后已变化，请重新核算",
    PayrollErrorCode.SCOPE_STALE: "核算员工范围已变化，请重新核算",
    PayrollErrorCode.NO_SUCCESSFUL_RUN: "该薪资月份尚无成功核算结果",
    PayrollErrorCode.NO_PAID_SNAPSHOT: "该薪资月份尚无已发放快照",
    PayrollErrorCode.MONTH_NOT_PREVIEWABLE: "当前薪资月份状态不能生成预览工资条",
    PayrollErrorCode.EMPLOYEE_NOT_IN_SCOPE: "员工不在本期工资条范围内",
    PayrollErrorCode.SOURCE_CHANGED: "工资核算结果已变化，请重新生成工资条",
    PayrollErrorCode.BATCH_TOO_LARGE: "导出数据量超过上限，请缩小筛选范围",
    PayrollErrorCode.NO_MATCHING_EMPLOYEES: "没有符合筛选条件的员工",
    PayrollErrorCode.ARTIFACT_WRITE_FAILED: "导出文件生成失败，请重试",
    PayrollErrorCode.EXPORT_JOB_NOT_FOUND: "导出任务不存在",
    PayrollErrorCode.EXPORT_NOT_READY: "导出文件尚未生成完成，请稍后查看",
    PayrollErrorCode.EXPORT_FAILED: "导出任务失败，请重新生成",
    PayrollErrorCode.EXPORT_EXPIRED: "导出文件已过期，请重新生成",
    PayrollErrorCode.INSUFFICIENT_DISK: "服务器磁盘空间不足，暂时无法导出",
    PayrollErrorCode.WORKER_LOST: "导出任务中断，请重新生成",
}


IMPORT_WARNING_MESSAGES: dict[ImportWarningCode, str] = {
    ImportWarningCode.NAME_MISMATCH: "姓名与系统不一致，以工号为准",
    ImportWarningCode.ATTENDANCE_COLUMN_IGNORED: "考勤自有列已忽略，值来自考勤锁定月",
    ImportWarningCode.NON_IMPORTABLE_COLUMN_IGNORED: "非导入字段列已忽略",
    ImportWarningCode.UNKNOWN_COLUMN_IGNORED: "未知列已忽略",
    ImportWarningCode.MISSING_EMPLOYEE: "员工不在文件中，出现的列将按 0 写入",
    ImportWarningCode.MANUAL_OVERWRITE: "将覆盖手工值",
    ImportWarningCode.SIGN_NORMALIZED: "正数扣款已转为负数",
}
