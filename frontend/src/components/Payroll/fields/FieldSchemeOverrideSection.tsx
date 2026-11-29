import { useQuery } from "@tanstack/react-query"
import { GitBranch } from "lucide-react"
import { useEffect, useState } from "react"

import {
  type FieldDefPublic,
  type FormulaCatalogPublic,
  PayrollCalcSchemesService,
} from "@/client"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { getErrorMessage } from "@/lib/api-error"
import { useActiveSchemes } from "../calc-schemes/active-schemes"
import { calcSchemeFormulasQueryKey } from "../calc-schemes/queries"
import { SchemeFieldOverrideEditor } from "../calc-schemes/SchemeFieldOverrideEditor"
import { ErrorState, LoadingState } from "../shared/StateViews"

interface FieldSchemeOverrideSectionProps {
  field: FieldDefPublic
  companyId: string
  catalog: FormulaCatalogPublic
}

/** Scheme overrides for one formula field, edited without leaving the field page. */
export function FieldSchemeOverrideSection({
  field,
  companyId,
  catalog,
}: FieldSchemeOverrideSectionProps) {
  const schemesQuery = useActiveSchemes(companyId)
  const schemes = schemesQuery.data ?? []
  const [schemeId, setSchemeId] = useState<string>("none")

  useEffect(() => {
    if (schemes.length === 0) {
      setSchemeId("none")
      return
    }
    if (!schemes.some((scheme) => scheme.id === schemeId)) {
      setSchemeId(schemes[0].id)
    }
  }, [schemeId, schemes])

  const selectedScheme = schemes.find((scheme) => scheme.id === schemeId)
  const formulasQuery = useQuery({
    queryKey: calcSchemeFormulasQueryKey(selectedScheme?.id ?? "none"),
    queryFn: async () => {
      const response = await PayrollCalcSchemesService.readCalcSchemeFormulas({
        path: { scheme_id: selectedScheme?.id ?? "" },
      })
      return response.data
    },
    enabled: selectedScheme !== undefined,
  })

  return (
    <Card data-testid="field-scheme-overrides">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          <GitBranch className="size-4" />
          方案覆盖
        </CardTitle>
        <CardDescription>
          选择计算方案查看并编辑该字段的覆盖；默认公式与方案覆盖互不影响。
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {schemesQuery.isLoading ? (
          <LoadingState rows={3} />
        ) : schemesQuery.isError ? (
          <ErrorState
            message={getErrorMessage(schemesQuery.error)}
            onRetry={() => {
              void schemesQuery.refetch()
            }}
          />
        ) : schemes.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            暂无启用的计算方案。在「计算方案」页面创建方案后，可在此维护该字段的方案覆盖。
          </p>
        ) : (
          <>
            <div className="w-full max-w-sm space-y-1">
              <label
                className="text-sm font-medium"
                htmlFor="field-scheme-override-select"
              >
                计算方案
              </label>
              <Select value={schemeId} onValueChange={setSchemeId}>
                <SelectTrigger
                  id="field-scheme-override-select"
                  aria-label="方案覆盖选择"
                >
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {schemes.map((scheme) => (
                    <SelectItem key={scheme.id} value={scheme.id}>
                      {scheme.calc_code} {scheme.calc_name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            {formulasQuery.isLoading ? (
              <LoadingState rows={3} />
            ) : formulasQuery.isError ? (
              <ErrorState
                message={getErrorMessage(formulasQuery.error)}
                onRetry={() => {
                  void formulasQuery.refetch()
                }}
              />
            ) : selectedScheme && formulasQuery.data ? (
              <SchemeFieldOverrideEditor
                companyId={companyId}
                schemeId={selectedScheme.id}
                schemeLabel={`${selectedScheme.calc_code} ${selectedScheme.calc_name}`}
                fieldKey={field.field_key}
                catalog={catalog}
                formulas={formulasQuery.data}
                onSaved={() => {
                  void formulasQuery.refetch()
                }}
                testIdPrefix="field-scheme-override"
              />
            ) : null}
          </>
        )}
      </CardContent>
    </Card>
  )
}
