import {
  type AttendanceAdjustmentPublic,
  AttendanceAdjustmentsService,
  type AttendanceAdjustmentValues,
  AttendanceHolidaysService,
  AttendanceImportsService,
  type AttendanceMonthPublic,
  AttendanceMonthsService,
  AttendanceRosterService,
  AttendanceRulesService,
  AttendanceSchedulePlansService,
  AttendanceShiftsService,
  type CalcRunPublic,
  type CalcSchemePublic,
  CompaniesService,
  type CompanyPublic,
  type CompositionPublic,
  type ContractType,
  type CostCenterPublic,
  CostCentersService,
  type DepartmentPublic,
  DepartmentsService,
  type EmployeePublic,
  type EmployeeStatus,
  EmployeesService,
  type ExportJobsPublic,
  type FieldDefPublic,
  type HolidayDayType,
  type HolidayPublic,
  LoginService,
  PayrollCalcSchemesService,
  PayrollCompositionsService,
  PayrollExportsService,
  PayrollFieldDefsService,
  PayrollInputsService,
  PayrollMonthsService,
  PayrollPositionConfigsService,
  PayrollResultsService,
  PayrollWorkdayParamsService,
  type PlanDayInput,
  type PositionConfigPublic,
  type PositionPublic,
  PositionsService,
  type RosterEntryPublic,
  type RosterState,
  type SalaryFieldCalcMode,
  type SalaryFieldCategory,
  type SchedulePlanPublic,
  type ScheduleScopeType,
  type ShiftPublic,
  type WorkdayParamPublic,
} from "../../src/client"
import { client } from "../../src/client/client.gen"
import { getErrorDetail } from "../../src/lib/api-error"
import { firstSuperuser, firstSuperuserPassword } from "../config"
import { todayShanghai } from "./date"
import {
  randomCompanyCode,
  randomCompanyName,
  randomDepartmentCode,
  randomEmployeeName,
  randomEmployeeNo,
  randomPositionCode,
  randomShiftCode,
  randomShiftName,
} from "./random"

const API_URL = process.env.VITE_API_URL ?? "http://localhost:8000"

export type ApiCompany = CompanyPublic
export type ApiDepartment = DepartmentPublic
export type ApiPosition = PositionPublic
export type ApiCostCenter = CostCenterPublic
export type ApiEmployee = EmployeePublic
export type ApiShift = ShiftPublic
export type ApiHoliday = HolidayPublic

let authentication: Promise<void> | null = null

/** Configure the generated client with the dev API and a superuser token. */
async function ensureAuthenticated(): Promise<void> {
  if (authentication === null) {
    authentication = (async () => {
      client.setConfig({ baseURL: API_URL })
      const response = await LoginService.loginAccessToken({
        body: {
          username: firstSuperuser,
          password: firstSuperuserPassword,
        },
      })
      const accessToken = response.data.access_token
      client.setConfig({ auth: () => accessToken })
    })()
  }
  return authentication
}

export async function createCompany(input: {
  company_code: string
  company_name: string
}): Promise<ApiCompany> {
  await ensureAuthenticated()
  const response = await CompaniesService.createCompany({
    body: { ...input, is_active: true },
  })
  return response.data
}

export async function createComposition(input: {
  company_id: string
  comp_code: string
  comp_name: string
  note?: string | null
  is_active?: boolean
  amounts?: Partial<{
    base_salary: string
    hightemp_subsidy: string
    performance_salary: string
    overtime_pay: string
    confidentiality_allowance: string
    social_subsidy: string
    noncompete_subsidy: string
  }>
}): Promise<CompositionPublic> {
  await ensureAuthenticated()
  const amounts = {
    base_salary: "10000.00",
    hightemp_subsidy: "300.00",
    performance_salary: "2000.00",
    overtime_pay: "1000.00",
    confidentiality_allowance: "500.00",
    social_subsidy: "200.00",
    noncompete_subsidy: "0.00",
    ...input.amounts,
  }
  const totalCents = Object.values(amounts).reduce(
    (total, value) => total + Math.round(Number(value) * 100),
    0,
  )
  const response = await PayrollCompositionsService.createComposition({
    body: {
      company_id: input.company_id,
      comp_code: input.comp_code,
      comp_name: input.comp_name,
      note: input.note ?? null,
      is_active: input.is_active ?? true,
      ...amounts,
      total_package: (totalCents / 100).toFixed(2),
    },
  })
  return response.data
}

/** Update one field's default formula with optimistic concurrency. */
export async function updateFieldDefDefault(
  fieldId: string,
  baseRevisionNo: number,
  defaultFormula: string,
): Promise<void> {
  await ensureAuthenticated()
  await PayrollFieldDefsService.updateFieldDef({
    path: { field_def_id: fieldId },
    body: {
      default_formula: defaultFormula,
      base_revision_no: baseRevisionNo,
    },
  })
}

/** Create one custom field through the public API. */
export async function createFieldDef(input: {
  field_key: string
  label: string
  category?: SalaryFieldCategory
  calc_mode?: SalaryFieldCalcMode
  default_formula?: string | null
  visible?: boolean
}): Promise<FieldDefPublic> {
  await ensureAuthenticated()
  const response = await PayrollFieldDefsService.createFieldDef({
    body: {
      field_key: input.field_key,
      label: input.label,
      category: input.category ?? "addon",
      calc_mode: input.calc_mode ?? "formula",
      default_formula: input.default_formula ?? null,
      visible: input.visible ?? true,
    },
  })
  return response.data
}

/** Read every global payroll field definition (system and custom). */
export async function readAllFieldDefs(): Promise<FieldDefPublic[]> {
  await ensureAuthenticated()
  const response = await PayrollFieldDefsService.readFieldDefs({
    query: { skip: 0, limit: 500 },
  })
  return response.data.data
}

/** Reset a system field's default formula so specs start from the shipped state. */
export async function ensureSystemFieldDefault(
  fieldKey: string,
  defaultFormula: string,
): Promise<void> {
  await ensureAuthenticated()
  const response = await PayrollFieldDefsService.readFieldDefs({
    query: { keyword: fieldKey, skip: 0, limit: 10 },
  })
  const field = response.data.data.find((item) => item.field_key === fieldKey)
  if (!field) throw new Error(`Field ${fieldKey} not found`)
  if (field.default_formula === defaultFormula) return
  await updateFieldDefDefault(field.id, field.revision_no, defaultFormula)
}

export async function createCalcScheme(input: {
  company_id: string
  calc_code: string
  calc_name: string
}): Promise<CalcSchemePublic> {
  await ensureAuthenticated()
  const response = await PayrollCalcSchemesService.createCalcScheme({
    body: {
      company_id: input.company_id,
      calc_code: input.calc_code,
      calc_name: input.calc_name,
      is_active: true,
    },
  })
  return response.data
}

/** Replace a scheme's complete override set through the aggregate PUT. */
export async function replaceCalcSchemeFormulas(
  schemeId: string,
  baseRevisionNo: number,
  formulas: Array<{ field_key: string; formula: string }>,
): Promise<void> {
  await ensureAuthenticated()
  await PayrollCalcSchemesService.replaceCalcSchemeFormulas({
    path: { scheme_id: schemeId },
    body: { formulas, base_revision_no: baseRevisionNo },
  })
}

export async function createWorkdayParam(input: {
  company_id: string
  workday_code: string
  workday_name: string
  work_hours?: string
  min_wage?: string
  is_active?: boolean
}): Promise<WorkdayParamPublic> {
  await ensureAuthenticated()
  const response = await PayrollWorkdayParamsService.createWorkdayParam({
    body: {
      company_id: input.company_id,
      workday_code: input.workday_code,
      workday_name: input.workday_name,
      work_hours: input.work_hours ?? "8.00",
      min_wage: input.min_wage ?? "2000.00",
      is_active: input.is_active ?? true,
    },
  })
  return response.data
}

export async function assemblePosition(input: {
  position_id: string
  comp_id: string
  calc_scheme_id: string
  workday_param_id: string
  note?: string | null
  base_revision_no?: number
  change_note?: string | null
}): Promise<PositionConfigPublic> {
  await ensureAuthenticated()
  const response = await PayrollPositionConfigsService.upsertPositionConfig({
    path: { position_id: input.position_id },
    body: {
      comp_id: input.comp_id,
      calc_scheme_id: input.calc_scheme_id,
      workday_param_id: input.workday_param_id,
      note: input.note ?? null,
      base_revision_no: input.base_revision_no ?? 0,
      change_note: input.change_note ?? null,
    },
  })
  return response.data
}

export async function createDepartment(input: {
  company_id: string
  dept_code: string
  dept_name: string
  parent_id?: string | null
}): Promise<ApiDepartment> {
  await ensureAuthenticated()
  const response = await DepartmentsService.createDepartment({ body: input })
  return response.data
}

export async function createPosition(input: {
  company_id: string
  position_code: string
  position_name: string
  dept_id?: string | null
  is_active?: boolean
}): Promise<ApiPosition> {
  await ensureAuthenticated()
  const response = await PositionsService.createPosition({
    body: { ...input, is_active: input.is_active ?? true },
  })
  return response.data
}

/**
 * Create the minimum organization for a payroll test: a company, one
 * department, and one position that the caller can assign to employees.
 */
export async function createCompanyWithOrg(): Promise<{
  company: ApiCompany
  department: ApiDepartment
  position: ApiPosition
}> {
  const company = await createCompany({
    company_code: randomCompanyCode(),
    company_name: randomCompanyName(),
  })
  const department = await createDepartment({
    company_id: company.id,
    dept_code: randomDepartmentCode(),
    dept_name: "总部",
  })
  const position = await createPosition({
    company_id: company.id,
    position_code: randomPositionCode(),
    position_name: "专员",
    dept_id: department.id,
  })
  return { company, department, position }
}

export async function createCostCenter(input: {
  company_id: string
  cost_org_code: string
  cost_org_name: string
  parent_id?: string | null
  budget?: number | string
  warn_pct?: number
  order_no?: number
  is_active?: boolean
}): Promise<ApiCostCenter> {
  await ensureAuthenticated()
  const response = await CostCentersService.createCostCenter({ body: input })
  return response.data
}

export async function updateCostCenter(
  costCenterId: string,
  input: {
    cost_org_name?: string
    parent_id?: string | null
    budget?: number | string
    warn_pct?: number
    order_no?: number
    is_active?: boolean
    note?: string | null
  },
): Promise<ApiCostCenter> {
  await ensureAuthenticated()
  const response = await CostCentersService.updateCostCenter({
    path: { cost_center_id: costCenterId },
    body: input,
  })
  return response.data
}

/** Sum the gross payroll results attributed to one cost center subtree. */
export async function payrollGrossForCostCenter(
  companyId: string,
  month: string,
  costOrgId: string,
): Promise<string> {
  await ensureAuthenticated()
  const response = await PayrollResultsService.readPayrollResults({
    query: {
      company_id: companyId,
      month,
      cost_org_id: costOrgId,
      include_descendants: true,
      skip: 0,
      limit: 1,
    },
  })
  return Number(response.data.totals.values.gross ?? 0).toFixed(2)
}

/** Sum gross payroll results for the whole company-month. */
export async function payrollGrossTotal(
  companyId: string,
  month: string,
): Promise<string> {
  await ensureAuthenticated()
  const response = await PayrollResultsService.readPayrollResults({
    query: { company_id: companyId, month, skip: 0, limit: 1 },
  })
  return Number(response.data.totals.values.gross ?? 0).toFixed(2)
}

export async function createShift(input: {
  company_id: string
  shift_code: string
  shift_name: string
  start_time?: string
  end_time?: string
  cross_day?: boolean
  break_start?: string | null
  break_end?: string | null
  rest_minutes?: number
  color?: string | null
  note?: string | null
  is_active?: boolean
}): Promise<ApiShift> {
  await ensureAuthenticated()
  const response = await AttendanceShiftsService.createShift({
    body: {
      company_id: input.company_id,
      shift_code: input.shift_code,
      shift_name: input.shift_name,
      start_time: input.start_time ?? "08:30:00",
      end_time: input.end_time ?? "17:30:00",
      cross_day: input.cross_day ?? false,
      break_start: input.break_start ?? null,
      break_end: input.break_end ?? null,
      rest_minutes: input.rest_minutes ?? 60,
      color: input.color ?? null,
      note: input.note ?? null,
      is_active: input.is_active ?? true,
    },
  })
  return response.data
}

export async function readShift(shiftId: string): Promise<ApiShift> {
  await ensureAuthenticated()
  const response = await AttendanceShiftsService.readShift({
    path: { shift_id: shiftId },
  })
  return response.data
}

export async function createHoliday(input: {
  company_id: string
  date: string
  name: string
  day_type?: HolidayDayType
  note?: string | null
}): Promise<ApiHoliday> {
  await ensureAuthenticated()
  const response = await AttendanceHolidaysService.createHoliday({
    body: {
      company_id: input.company_id,
      date: input.date,
      name: input.name,
      day_type: input.day_type ?? "holiday",
      note: input.note ?? null,
    },
  })
  return response.data
}

export async function readHolidays(
  companyId: string,
  year: number,
): Promise<ApiHoliday[]> {
  await ensureAuthenticated()
  const response = await AttendanceHolidaysService.readHolidays({
    query: { company_id: companyId, year, skip: 0, limit: 500 },
  })
  return response.data.data
}

export async function resignEmployee(
  employeeId: string,
  resignDate?: string,
): Promise<ApiEmployee> {
  await ensureAuthenticated()
  const response = await EmployeesService.updateEmployee({
    path: { employee_id: employeeId },
    body: {
      status: "resigned",
      resign_date: resignDate ?? todayShanghai(),
    },
  })
  return response.data
}

export async function createEmployee(input: {
  employee_no: string
  name: string
  dept_id: string
  position_id: string
  cost_org_id?: string | null
  manager_id?: string | null
  status?: EmployeeStatus
  hire_date?: string
  contract_type?: ContractType
}): Promise<ApiEmployee> {
  await ensureAuthenticated()
  const response = await EmployeesService.createEmployee({
    body: {
      ...input,
      hire_date: input.hire_date ?? todayShanghai(),
      contract_type: input.contract_type ?? "full_time",
      status: input.status ?? "active",
    },
  })
  return response.data
}

export async function createSchedulePlan(input: {
  company_id: string
  month: string
  plan_name: string
  scope_type?: ScheduleScopeType
  scope_ids?: string[]
  days?: PlanDayInput[]
  note?: string | null
}): Promise<SchedulePlanPublic> {
  await ensureAuthenticated()
  const response = await AttendanceSchedulePlansService.createSchedulePlan({
    body: {
      company_id: input.company_id,
      month: input.month,
      plan_name: input.plan_name,
      scope_type: input.scope_type ?? "all",
      scope_ids: input.scope_ids ?? [],
      days: input.days ?? [],
      note: input.note ?? null,
    },
  })
  return response.data
}

export async function readSchedulePlans(
  companyId: string,
  month: string,
): Promise<SchedulePlanPublic[]> {
  await ensureAuthenticated()
  const response = await AttendanceSchedulePlansService.readSchedulePlans({
    query: { company_id: companyId, month, limit: 500 },
  })
  return response.data.data
}

export async function createManualRosterEntry(input: {
  employee_id: string
  work_date: string
  state: RosterState
  shifts?: Array<{ seq: number; shift_id: string }>
  note?: string | null
}): Promise<RosterEntryPublic> {
  await ensureAuthenticated()
  const response = await AttendanceRosterService.createRosterEntry({
    body: {
      employee_id: input.employee_id,
      work_date: input.work_date,
      state: input.state,
      shifts: input.shifts ?? [],
      note: input.note ?? null,
    },
  })
  return response.data
}

export async function readRosterEntries(
  companyId: string,
  month: string,
  employeeId?: string,
): Promise<RosterEntryPublic[]> {
  await ensureAuthenticated()
  const response = await AttendanceRosterService.readRosterEntries({
    query: {
      company_id: companyId,
      month,
      employee_id: employeeId,
      limit: 500,
    },
  })
  return response.data.data
}

/** Upload one punch text through preview + commit; returns the committed batch id. */
export async function importPunchText(input: {
  company_id: string
  month: string
  text: string
}): Promise<string> {
  await ensureAuthenticated()
  const preview = await AttendanceImportsService.previewImports({
    body: {
      company_id: input.company_id,
      data_type: "punch",
      month: input.month,
      text: input.text,
    },
  })
  const batchId = preview.data.batch.id
  await AttendanceImportsService.commitImport({ path: { batch_id: batchId } })
  return batchId
}

export async function calculateMonth(
  companyId: string,
  month: string,
): Promise<CalcRunPublic> {
  await ensureAuthenticated()
  const response = await AttendanceMonthsService.calculateMonth({
    path: { month },
    query: { company_id: companyId },
  })
  return response.data
}

export async function confirmMonth(
  companyId: string,
  month: string,
): Promise<AttendanceMonthPublic> {
  await ensureAuthenticated()
  const response = await AttendanceMonthsService.confirmMonth({
    path: { month },
    query: { company_id: companyId },
  })
  return response.data
}

export async function lockMonth(
  companyId: string,
  month: string,
): Promise<AttendanceMonthPublic> {
  await ensureAuthenticated()
  const response = await AttendanceMonthsService.lockMonth({
    path: { month },
    query: { company_id: companyId },
  })
  return response.data
}

export async function unlockMonth(
  companyId: string,
  month: string,
  reason: string,
): Promise<AttendanceMonthPublic> {
  await ensureAuthenticated()
  const response = await AttendanceMonthsService.unlockMonth({
    path: { month },
    query: { company_id: companyId },
    body: { reason },
  })
  return response.data
}

/**
 * Attempt a payroll calculation and return the domain error code on failure.
 * Successful calls return `null`; the test can then read the month API.
 */
export async function tryCalculatePayrollMonth(
  companyId: string,
  month: string,
  refreshAttendance = false,
): Promise<string | null> {
  await ensureAuthenticated()
  try {
    await PayrollMonthsService.calculatePayrollMonth({
      path: { month },
      query: {
        company_id: companyId,
        refresh_attendance: refreshAttendance,
      },
    })
    return null
  } catch (error) {
    return getErrorDetail(error)?.code ?? "unknown"
  }
}

/** Change one rule field so calculated months become stale. */
export async function updateAttendanceRule(
  companyId: string,
  input: { late_grace_min?: number },
): Promise<void> {
  await ensureAuthenticated()
  await AttendanceRulesService.updateCompanyRule({
    query: { company_id: companyId },
    body: input,
  })
}

/** Create one manual adjustment version through the public API. */
export async function createAdjustment(input: {
  company_id: string
  employee_id: string
  work_date: string
  base_version: number
  adjusted_values: AttendanceAdjustmentValues
  reason: string
}): Promise<AttendanceAdjustmentPublic> {
  await ensureAuthenticated()
  const response = await AttendanceAdjustmentsService.createAdjustment({
    body: input,
  })
  return response.data
}

export type AttendanceBootstrap = {
  company: ApiCompany
  department: ApiDepartment
  position: ApiPosition
  employee: ApiEmployee
  employeeNo: string
  shift: ApiShift
}

export type AttendanceBootstrapOptions = {
  employeeName?: string
  employeeNo?: string
  shiftName?: string
  /** When present, creates `work` roster rows and punches and calculates. */
  workDates?: string[]
  month?: string
}

/**
 * Create a minimal isolated attendance company used by one test.
 *
 * Every data-driven Playwright attendance test owns its company so shards
 * never share filters, states, or counts, and no test depends on the
 * development seed. Specs that need the full E101–E113 fixture roster build it
 * themselves (see attendance-imports.spec.ts).
 */
export async function bootstrapAttendanceCompany(
  options: AttendanceBootstrapOptions = {},
): Promise<AttendanceBootstrap> {
  const company = await createCompany({
    company_code: randomCompanyCode(),
    company_name: randomCompanyName(),
  })
  const department = await createDepartment({
    company_id: company.id,
    dept_code: randomDepartmentCode(),
    dept_name: "生产部",
  })
  const position = await createPosition({
    company_id: company.id,
    position_code: randomPositionCode(),
    position_name: "操作工",
    dept_id: department.id,
  })
  const employeeNo = options.employeeNo ?? randomEmployeeNo()
  const employee = await createEmployee({
    employee_no: employeeNo,
    name: options.employeeName ?? randomEmployeeName(),
    dept_id: department.id,
    position_id: position.id,
    hire_date: "2026-01-01",
  })
  const shift = await createShift({
    company_id: company.id,
    shift_code: randomShiftCode(),
    shift_name: options.shiftName ?? randomShiftName(),
  })
  if (options.workDates && options.workDates.length > 0) {
    for (const workDate of options.workDates) {
      await createManualRosterEntry({
        employee_id: employee.id,
        work_date: workDate,
        state: "work",
        shifts: [{ seq: 0, shift_id: shift.id }],
      })
    }
    const month = options.month ?? options.workDates[0].slice(0, 7)
    await importPunchText({
      company_id: company.id,
      month,
      text: [
        "工号,考勤日期,打卡时间,打卡结果",
        ...options.workDates.flatMap((workDate) => [
          `${employeeNo},${workDate},${workDate} 08:20,正常`,
          `${employeeNo},${workDate},${workDate} 17:35,正常`,
        ]),
      ].join("\n"),
    })
    await calculateMonth(company.id, month)
  }
  return { company, department, position, employee, employeeNo, shift }
}

/** Set manual payroll input values before a calculation. */
export async function updatePayrollInput(
  companyId: string,
  month: string,
  employeeId: string,
  values: Array<{ field_key: string; value: string | null }>,
): Promise<void> {
  await ensureAuthenticated()
  await PayrollInputsService.updatePayrollInput({
    query: { company_id: companyId },
    path: { month, employee_id: employeeId },
    body: { values },
  })
}

export async function confirmPayrollMonth(
  companyId: string,
  month: string,
): Promise<void> {
  await ensureAuthenticated()
  await PayrollMonthsService.confirmPayrollMonth({
    path: { month },
    query: { company_id: companyId },
  })
}

export async function unconfirmPayrollMonth(
  companyId: string,
  month: string,
): Promise<void> {
  await ensureAuthenticated()
  await PayrollMonthsService.unconfirmPayrollMonth({
    path: { month },
    query: { company_id: companyId },
  })
}

export async function payPayrollMonth(
  companyId: string,
  month: string,
): Promise<void> {
  await ensureAuthenticated()
  await PayrollMonthsService.payPayrollMonth({
    path: { month },
    query: { company_id: companyId },
  })
}

export async function unlockPayrollMonth(
  companyId: string,
  month: string,
  reason: string,
): Promise<void> {
  await ensureAuthenticated()
  await PayrollMonthsService.unlockPayrollMonth({
    path: { month },
    query: { company_id: companyId },
    body: { reason },
  })
}

/** Export audit list, used to wait for a batch worker without UI polling. */
export async function readPayrollExports(
  companyId: string,
  month: string,
): Promise<ExportJobsPublic> {
  await ensureAuthenticated()
  const response = await PayrollExportsService.readPayrollExports({
    query: { company_id: companyId, month, skip: 0, limit: 100 },
  })
  return response.data
}
