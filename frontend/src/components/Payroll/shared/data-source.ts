/** Shared data-source wording for payroll report and result views. */
export type PayrollDataSource = "snapshot" | "current" | "none"

export function payrollDataSourceLabel(
  dataSource: PayrollDataSource,
  snapshotVersion?: number | null,
): string {
  if (dataSource === "snapshot") {
    return `已发快照 v${snapshotVersion ?? "?"}`
  }
  if (dataSource === "current") return "当前成功核算批次"
  return "无成功核算结果"
}
