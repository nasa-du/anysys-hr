import { useMutation } from "@tanstack/react-query"
import {
  Calculator,
  FlaskConical,
  GitBranch,
  History,
  Pencil,
} from "lucide-react"
import { useEffect, useMemo, useState } from "react"

import {
  type CalcSchemeFormulasPublic,
  type CalcSchemePublic,
  type ConfigRevisionPublic,
  type FormulaCatalogPublic,
  type FormulaTrialPublic,
  PayrollFormulasService,
} from "@/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { getRequestErrorMessage } from "@/lib/api-error"
import { currentShanghaiMonth } from "@/lib/month"
import { ConsistencyChecks } from "../formulas/ConsistencyChecks"
import { FormulaTrialResult } from "../formulas/FormulaTrialResult"
import { RevisionHistory } from "../shared/RevisionHistory"
import { SchemeFieldOverrideEditor } from "./SchemeFieldOverrideEditor"

interface CalcSchemeDetailProps {
  scheme: CalcSchemePublic
  formulas: CalcSchemeFormulasPublic | undefined
  revisions: ConfigRevisionPublic[]
  companyId: string
  catalog: FormulaCatalogPublic | undefined
  onEdit: () => void
  onChanged: () => void
}

function sourceBadge(source: "override" | "default") {
  return source === "override" ? (
    <Badge>覆盖</Badge>
  ) : (
    <Badge variant="secondary">默认</Badge>
  )
}

function revisionSummary(revision: ConfigRevisionPublic) {
  const snapshot = revision.snapshot as Record<string, unknown>
  const overrides = Array.isArray(snapshot.overrides)
    ? (snapshot.overrides as Array<Record<string, unknown>>)
    : []
  return (
    <div className="space-y-1 text-xs text-muted-foreground">
      <div className="flex flex-wrap items-center gap-2">
        <span>{String(snapshot.calc_name ?? "")}</span>
        <span>· {snapshot.is_active === false ? "停用" : "启用"}</span>
        <span>· 覆盖 {overrides.length} 项</span>
      </div>
      <p className="break-all font-mono text-[10px]">
        hash {String(snapshot.formula_hash ?? "")}
      </p>
      <p className="text-[10px]">
        引擎 {String(snapshot.engine_version ?? "")}
      </p>
      {overrides.map((override) => {
        const source = String(
          override.source_formula ?? override.normalized_formula ?? "",
        ).trim()
        const normalized = String(override.normalized_formula ?? "").trim()
        return (
          <code key={String(override.field_key)} className="block break-all">
            {String(override.field_key)} = {source}
            {normalized && normalized !== source ? ` → ${normalized}` : ""}
          </code>
        )
      })}
    </div>
  )
}

function SchemeTrialPanel({
  companyId,
  schemeId,
  revisionNo,
}: {
  companyId: string
  schemeId: string
  revisionNo: number
}) {
  const [requestedRevision, setRequestedRevision] = useState<number | null>(
    null,
  )
  useEffect(() => {
    setRequestedRevision(null)
  }, [])
  const trial = useMutation({
    mutationFn: async (): Promise<FormulaTrialPublic> => {
      const response = await PayrollFormulasService.trialFormula({
        body: {
          company_id: companyId,
          month: currentShanghaiMonth(),
          calc_scheme_id: schemeId,
          sample: true,
        },
      })
      return response.data
    },
    onSuccess: () => setRequestedRevision(revisionNo),
  })

  return (
    <Card data-testid="scheme-trial-panel">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          <FlaskConical className="size-4" />
          方案试算
        </CardTitle>
        <CardDescription>
          使用合成样例按已保存的公式覆盖试算，不写入结果表。
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <Button
          size="sm"
          variant="outline"
          onClick={() => trial.mutate()}
          disabled={trial.isPending}
          data-testid="scheme-trial-button"
        >
          {trial.isPending ? "试算中…" : "试算当前方案"}
        </Button>
        <FormulaTrialResult
          trial={requestedRevision === null ? undefined : trial.data}
          isLoading={trial.isPending}
          errorMessage={
            trial.isError ? getRequestErrorMessage(trial.error) : null
          }
        />
      </CardContent>
    </Card>
  )
}

/** One scheme with its aggregate override editor, effective set, and revisions. */
export function CalcSchemeDetail({
  scheme,
  formulas,
  revisions,
  companyId,
  catalog,
  onEdit,
  onChanged,
}: CalcSchemeDetailProps) {
  const fields = catalog?.fields ?? []
  const effective = formulas?.effective_formulas ?? []
  const [selectedKey, setSelectedKey] = useState<string | null>(null)

  const selected = useMemo(
    () =>
      effective.find((item) => item.field_key === selectedKey) ??
      effective[0] ??
      null,
    [effective, selectedKey],
  )

  const latestSnapshot = (revisions[0]?.snapshot ?? {}) as Record<
    string,
    unknown
  >
  const savedDefaults =
    latestSnapshot.default_formulas &&
    typeof latestSnapshot.default_formulas === "object"
      ? (latestSnapshot.default_formulas as Record<string, string>)
      : undefined
  const changedDefaults = (formulas?.overrides ?? []).filter((item) => {
    const saved = savedDefaults?.[item.field_key]
    const current = fields.find(
      (field) => field.field_key === item.field_key,
    )?.default_formula
    return (
      typeof saved === "string" &&
      typeof current === "string" &&
      saved !== current
    )
  })

  return (
    <div className="space-y-4" data-testid="calc-scheme-detail">
      <Card>
        <CardHeader>
          <CardTitle className="flex flex-wrap items-center gap-2">
            <Calculator className="size-4" />
            {scheme.calc_name}
            <Badge variant={scheme.is_active ? "default" : "secondary"}>
              {scheme.is_active ? "启用" : "停用"}
            </Badge>
            <Badge variant="outline">r{scheme.revision_no}</Badge>
          </CardTitle>
          <CardDescription>
            <code>{scheme.calc_code}</code> · 覆盖 {scheme.override_count} 项 ·
            引用岗位 {scheme.position_count} 个
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <p className="text-sm text-muted-foreground">
            {scheme.note ?? "暂无说明"}
          </p>
          <Button size="sm" onClick={onEdit} data-testid="scheme-edit-button">
            <Pencil className="mr-2 size-4" />
            编辑方案
          </Button>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base">
            <GitBranch className="size-4" />
            生效公式与覆盖
          </CardTitle>
          <CardDescription>
            点击字段编辑覆盖；留空或恢复默认后保存会删除该项覆盖。
          </CardDescription>
        </CardHeader>
        <CardContent>
          {formulas && (
            <div className="max-h-72 overflow-auto rounded-md border">
              <table className="w-full text-xs">
                <thead className="sticky top-0 bg-muted/60 text-left">
                  <tr>
                    <th className="px-2 py-1 font-medium">字段</th>
                    <th className="px-2 py-1 font-medium">来源</th>
                    <th className="px-2 py-1 font-medium">生效公式</th>
                    <th className="px-2 py-1 font-medium">依赖</th>
                    <th className="px-2 py-1 font-medium" />
                  </tr>
                </thead>
                <tbody>
                  {effective.map((item) => {
                    const fieldDefault =
                      fields.find((field) => field.field_key === item.field_key)
                        ?.default_formula ?? ""
                    return (
                      <tr
                        key={item.field_key}
                        className={
                          item.field_key === selected?.field_key
                            ? "border-t bg-primary/5"
                            : "border-t"
                        }
                        data-testid={`scheme-formula-row-${item.field_key}`}
                      >
                        <td className="px-2 py-1">
                          <span className="font-medium">{item.label}</span>
                          <code className="ml-1 text-[10px] text-muted-foreground">
                            {item.field_key}
                          </code>
                        </td>
                        <td className="px-2 py-1">
                          {sourceBadge(item.source)}
                        </td>
                        <td className="max-w-72 px-2 py-1">
                          <code className="break-all">
                            {item.normalized_formula ?? "—"}
                          </code>
                          {item.source === "override" && (
                            <p className="mt-0.5 truncate text-[10px] text-muted-foreground">
                              默认：{fieldDefault}
                            </p>
                          )}
                        </td>
                        <td className="px-2 py-1 text-[10px] text-muted-foreground">
                          {(item.dependencies ?? []).join(", ") || "—"}
                        </td>
                        <td className="px-2 py-1 text-right">
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => setSelectedKey(item.field_key)}
                            data-testid={`scheme-formula-edit-${item.field_key}`}
                          >
                            编辑
                          </Button>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}

          {formulas?.warnings && formulas.warnings.length > 0 && (
            <div className="mt-2 space-y-1 rounded-md border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900">
              {formulas.warnings.map((warning) => (
                <p key={`${warning.code}-${warning.field_key ?? ""}`}>
                  {warning.message}
                </p>
              ))}
            </div>
          )}

          {changedDefaults.length > 0 && (
            <div
              className="mt-2 space-y-1 rounded-md border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900"
              data-testid="scheme-default-changed-warning"
            >
              {changedDefaults.map((item) => (
                <p key={item.field_key}>
                  字段 {item.label}{" "}
                  的默认公式已更新；当前覆盖仍生效，恢复默认后才会采用新默认。
                </p>
              ))}
            </div>
          )}

          {formulas && selected && catalog && (
            <div className="mt-4">
              <SchemeFieldOverrideEditor
                companyId={companyId}
                schemeId={scheme.id}
                schemeLabel={`${scheme.calc_code} ${scheme.calc_name}`}
                fieldKey={selected.field_key}
                catalog={catalog}
                formulas={formulas}
                onSaved={onChanged}
                testIdPrefix="scheme-formula"
              />
            </div>
          )}

          {formulas && (
            <div className="mt-3 rounded-md border bg-muted/20 px-2 py-1 text-xs text-muted-foreground">
              <span className="font-medium">拓扑顺序：</span>
              {formulas.topological_order.join(" → ") || "—"}
              <span className="ml-3">
                引擎 {formulas.engine_version} · hash{" "}
                <code className="break-all">{formulas.formula_hash}</code>
              </span>
            </div>
          )}
        </CardContent>
      </Card>

      <SchemeTrialPanel
        companyId={companyId}
        schemeId={scheme.id}
        revisionNo={formulas?.revision_no ?? scheme.revision_no}
      />

      <ConsistencyChecks />

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base">
            <History className="size-4" />
            方案修订
          </CardTitle>
          <CardDescription>
            每次元数据或公式保存追加完整聚合快照，含归一化公式、哈希与引擎版本。
          </CardDescription>
        </CardHeader>
        <CardContent>
          <RevisionHistory
            revisions={revisions}
            entityLabel="计算方案"
            testId="scheme-revisions"
            revisionTestId={(versionNo) => `scheme-revision-${versionNo}`}
            summary={revisionSummary}
          />
        </CardContent>
      </Card>
    </div>
  )
}
