/**
 * Deep-link filter state for 工资列表. Cost statistics links here with
 * ``cost_org_id``/``include_descendants`` or ``unassigned`` preselected; the
 * shared month context preserves ``month`` across filter navigation.
 */
export interface ResultsSearch {
  month?: string
  dept_id?: string
  position_id?: string
  cost_org_id?: string
  include_descendants?: boolean
  unassigned?: boolean
  keyword?: string
  sort?: string
  page?: number
}

const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

function text(value: unknown): string | undefined {
  return typeof value === "string" && value.trim() ? value.trim() : undefined
}

function uuid(value: unknown): string | undefined {
  const candidate = text(value)
  return candidate && UUID_PATTERN.test(candidate) ? candidate : undefined
}

function bool(value: unknown): boolean | undefined {
  if (value === true || value === "true") return true
  if (value === false || value === "false") return false
  return undefined
}

function positiveInt(value: unknown): number | undefined {
  if (value === undefined || value === null || value === "") return undefined
  const parsed = Number(value)
  return Number.isInteger(parsed) && parsed > 0 ? parsed : undefined
}

export function validateResultsSearch(
  search: Record<string, unknown>,
): ResultsSearch {
  return {
    month: text(search.month),
    dept_id: uuid(search.dept_id),
    position_id: uuid(search.position_id),
    cost_org_id: uuid(search.cost_org_id),
    include_descendants: bool(search.include_descendants),
    unassigned: bool(search.unassigned),
    keyword: text(search.keyword),
    sort: text(search.sort),
    page: positiveInt(search.page),
  }
}
