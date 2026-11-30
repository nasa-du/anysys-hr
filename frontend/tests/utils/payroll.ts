import type { FieldDefPublic, SalaryFieldCategory } from "../../src/client"
import {
  assemblePosition,
  calculateMonth,
  confirmMonth,
  createCalcScheme,
  createCompanyWithOrg,
  createComposition,
  createEmployee,
  createManualRosterEntry,
  createShift,
  createWorkdayParam,
  importPunchText,
  lockMonth,
  readAllFieldDefs,
  replaceCalcSchemeFormulas,
  tryCalculatePayrollMonth,
  updatePayrollInput,
} from "./api"
import {
  randomCalcSchemeCode,
  randomCompositionCode,
  randomEmployeeName,
  randomEmployeeNo,
  randomShiftCode,
  randomShiftName,
  randomWorkdayCode,
} from "./random"

/** The current Shanghai month, matching the payroll month-bar default. */
export const PAYROLL_MONTH = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Shanghai",
  year: "numeric",
  month: "2-digit",
}).format(new Date())

/**
 * One weekday and one Saturday, because the default formulas divide by
 * weekday_full + weekend_full and by weekend_full. A month with only weekday
 * roster entries fails the whole calculation with a division by zero.
 */
export function payrollWorkDates(month: string): string[] {
  const [year, monthIndex] = month.split("-").map(Number)
  const dayOf = (day: number) => new Date(Date.UTC(year, monthIndex - 1, day))
  const isWeekday = (day: number) =>
    dayOf(day).getUTCDay() >= 1 && dayOf(day).getUTCDay() <= 5
  let weekday = 1
  while (!isWeekday(weekday)) weekday += 1
  let saturday = 1
  while (dayOf(saturday).getUTCDay() !== 6) saturday += 1
  return [
    `${month}-${String(weekday).padStart(2, "0")}`,
    `${month}-${String(saturday).padStart(2, "0")}`,
  ]
}

const SUBTOTAL_CATEGORIES: Array<[string, SalaryFieldCategory]> = [
  ["normal_pay", "earning"],
  ["addon_sum", "addon"],
  ["deduct_sum", "deduction"],
]

/**
 * Other payroll specs create global custom fields. The calculation
 * consistency gate requires the subtotal formulas to include every active
 * field in their category, so build overrides from the live catalog.
 */
async function schemeFormulas() {
  const fields = await readAllFieldDefs()
  const active = (category: SalaryFieldCategory) =>
    fields
      .filter(
        (field: FieldDefPublic) =>
          field.is_active && field.category === category,
      )
      .map((field: FieldDefPublic) => field.field_key)
  return SUBTOTAL_CATEGORIES.flatMap(([fieldKey, category]) => {
    const keys = active(category)
    if (keys.length === 0) return []
    return [
      {
        field_key: fieldKey,
        formula: `ROUND(SUM(${keys.join(", ")}), 2)`,
      },
    ]
  })
}

export type SeededPayrollCompany = {
  companyId: string
  companyName: string
  employeeId: string
  employeeNo: string
  compCode: string
  calcCode: string
}

/**
 * Build one company with a single employee and run the real attendance →
 * payroll flow to a calculated payroll month. Every test that needs payroll
 * results starts here; nothing depends on the development seed.
 */
export async function seedPayrollCompany(): Promise<SeededPayrollCompany> {
  const workDates = payrollWorkDates(PAYROLL_MONTH)
  const { company, department, position } = await createCompanyWithOrg()
  const employee = await createEmployee({
    employee_no: randomEmployeeNo(),
    name: randomEmployeeName(),
    dept_id: department.id,
    position_id: position.id,
    hire_date: "2025-01-01",
  })

  const compCode = randomCompositionCode()
  const composition = await createComposition({
    company_id: company.id,
    comp_code: compCode,
    comp_name: "标准薪资构成",
  })
  const calcCode = randomCalcSchemeCode()
  const scheme = await createCalcScheme({
    company_id: company.id,
    calc_code: calcCode,
    calc_name: "标准计算方案",
  })
  await replaceCalcSchemeFormulas(
    scheme.id,
    scheme.revision_no,
    await schemeFormulas(),
  )
  const workday = await createWorkdayParam({
    company_id: company.id,
    workday_code: randomWorkdayCode(),
    workday_name: "标准工作日参数",
  })
  await assemblePosition({
    position_id: position.id,
    comp_id: composition.id,
    calc_scheme_id: scheme.id,
    workday_param_id: workday.id,
  })

  const shift = await createShift({
    company_id: company.id,
    shift_code: randomShiftCode(),
    shift_name: randomShiftName(),
  })
  for (const workDate of workDates) {
    await createManualRosterEntry({
      employee_id: employee.id,
      work_date: workDate,
      state: "work",
      shifts: [{ seq: 0, shift_id: shift.id }],
    })
  }
  await importPunchText({
    company_id: company.id,
    month: PAYROLL_MONTH,
    text: [
      "工号,考勤日期,打卡时间,打卡结果",
      ...workDates.flatMap((workDate) => [
        `${employee.employee_no},${workDate},${workDate} 08:20,正常`,
        `${employee.employee_no},${workDate},${workDate} 17:35,正常`,
      ]),
    ].join("\n"),
  })
  await calculateMonth(company.id, PAYROLL_MONTH)
  await updatePayrollInput(company.id, PAYROLL_MONTH, employee.id, [
    { field_key: "phone_allowance", value: "100.00" },
  ])
  await confirmMonth(company.id, PAYROLL_MONTH)
  await lockMonth(company.id, PAYROLL_MONTH)
  const error = await tryCalculatePayrollMonth(company.id, PAYROLL_MONTH)
  if (error !== null) {
    throw new Error(`payroll calculation failed: ${error}`)
  }

  return {
    companyId: company.id,
    companyName: company.company_name,
    employeeId: employee.id,
    employeeNo: employee.employee_no,
    compCode,
    calcCode,
  }
}
