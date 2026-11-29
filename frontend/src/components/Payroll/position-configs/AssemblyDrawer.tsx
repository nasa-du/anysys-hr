import { zodResolver } from "@hookform/resolvers/zod"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { useEffect } from "react"
import { useForm } from "react-hook-form"
import { z } from "zod"

import {
  PayrollCalcSchemesService,
  PayrollCompositionsService,
  PayrollPositionConfigsService,
  PayrollWorkdayParamsService,
  type PositionConfigPublic,
} from "@/client"
import { FormDrawer } from "@/components/BasicManagement/shared/FormDrawer"
import { Button } from "@/components/ui/button"
import {
  Form,
  FormControl,
  FormDescription,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from "@/components/ui/form"
import { LoadingButton } from "@/components/ui/loading-button"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Textarea } from "@/components/ui/textarea"
import useCustomToast from "@/hooks/useCustomToast"
import { getErrorDetail, getRequestErrorMessage } from "@/lib/api-error"
import { calcSchemesQueryKey } from "../calc-schemes/queries"
import { compositionsQueryKey } from "../compositions/queries"
import { applyServerFieldErrors } from "../shared/form-errors"
import { RevisionHistory } from "../shared/RevisionHistory"
import { workdayParamsQueryKey } from "../workday-params/queries"
import {
  invalidatePositionConfigQueries,
  positionConfigRevisionsQueryKey,
} from "./queries"

const schema = z.object({
  comp_id: z.string().min(1, "请选择薪资构成"),
  calc_scheme_id: z.string().min(1, "请选择计算方案"),
  workday_param_id: z.string().min(1, "请选择工作日参数"),
  note: z.string().max(500, "备注不能超过 500 个字符"),
  change_note: z.string().max(500, "修订说明不能超过 500 个字符"),
})

type AssemblyValues = z.infer<typeof schema>

const EMPTY_VALUES: AssemblyValues = {
  comp_id: "",
  calc_scheme_id: "",
  workday_param_id: "",
  note: "",
  change_note: "",
}

function valuesFrom(position: PositionConfigPublic): AssemblyValues {
  return {
    comp_id: position.composition?.id ?? "",
    calc_scheme_id: position.calc_scheme?.id ?? "",
    workday_param_id: position.workday_param?.id ?? "",
    note: position.note ?? "",
    change_note: "",
  }
}

const shorterId = (value: unknown) =>
  typeof value === "string" ? value.slice(0, 8) : "—"

interface AssemblyDrawerProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  companyId: string
  position: PositionConfigPublic | null
  onSaved: (position: PositionConfigPublic) => void
}

/** Create or replace one position's three payroll references. */
export function AssemblyDrawer({
  open,
  onOpenChange,
  companyId,
  position,
  onSaved,
}: AssemblyDrawerProps) {
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const form = useForm<AssemblyValues>({
    resolver: zodResolver(schema),
    mode: "onBlur",
    defaultValues: position ? valuesFrom(position) : EMPTY_VALUES,
  })

  useEffect(() => {
    if (open) form.reset(position ? valuesFrom(position) : EMPTY_VALUES)
  }, [form, open, position])

  const compositionsQuery = useQuery({
    queryKey: compositionsQueryKey(companyId, {
      keyword: "",
      status: "active",
    }),
    queryFn: async () => {
      const response = await PayrollCompositionsService.readCompositions({
        query: { company_id: companyId, is_active: true, skip: 0, limit: 500 },
      })
      return response.data.data
    },
    enabled: open,
  })

  const schemesQuery = useQuery({
    queryKey: calcSchemesQueryKey(companyId, { keyword: "", status: "active" }),
    queryFn: async () => {
      const response = await PayrollCalcSchemesService.readCalcSchemes({
        query: { company_id: companyId, is_active: true, skip: 0, limit: 500 },
      })
      return response.data.data
    },
    enabled: open,
  })

  const workdaysQuery = useQuery({
    queryKey: workdayParamsQueryKey(companyId, {
      keyword: "",
      status: "active",
    }),
    queryFn: async () => {
      const response = await PayrollWorkdayParamsService.readWorkdayParams({
        query: { company_id: companyId, is_active: true, skip: 0, limit: 500 },
      })
      return response.data.data
    },
    enabled: open,
  })

  const revisionsQuery = useQuery({
    queryKey: positionConfigRevisionsQueryKey(position?.position_id ?? "none"),
    queryFn: async () => {
      const response =
        await PayrollPositionConfigsService.readPositionConfigRevisions({
          path: { position_id: position?.position_id ?? "" },
          query: { skip: 0, limit: 500 },
        })
      return response.data
    },
    enabled: open && (position?.revision_no ?? 0) > 0,
  })

  const compositions = compositionsQuery.data ?? []
  const schemes = schemesQuery.data ?? []
  const workdays = workdaysQuery.data ?? []

  const compositionLabels = compositions.map((composition) => ({
    id: composition.id,
    code: composition.comp_code,
    name: composition.comp_name,
  }))
  const schemeLabels = schemes.map((scheme) => ({
    id: scheme.id,
    code: scheme.calc_code,
    name: scheme.calc_name,
  }))
  const workdayLabels = workdays.map((workday) => ({
    id: workday.id,
    code: workday.workday_code,
    name: workday.workday_name,
  }))

  const labelFor = (
    rows: Array<{ id: string; code: string; name: string }>,
    value: unknown,
  ) => {
    const match = rows.find((row) => row.id === value)
    return match ? `${match.code}` : shorterId(value)
  }

  const mutation = useMutation({
    mutationFn: async (data: AssemblyValues) => {
      if (!position) throw new Error("未选择岗位")
      const response = await PayrollPositionConfigsService.upsertPositionConfig(
        {
          path: { position_id: position.position_id },
          body: {
            comp_id: data.comp_id,
            calc_scheme_id: data.calc_scheme_id,
            workday_param_id: data.workday_param_id,
            note: data.note.trim() === "" ? null : data.note.trim(),
            base_revision_no: position.configured
              ? (position.revision_no ?? 0)
              : 0,
            change_note:
              data.change_note.trim() === "" ? null : data.change_note.trim(),
          },
        },
      )
      return response.data
    },
    onSuccess: (saved) => {
      showSuccessToast(
        `岗位薪资装配已保存；当前修订 r${saved.revision_no ?? 0}`,
      )
      onOpenChange(false)
      onSaved(saved)
    },
    onError: (error) => {
      const detail = getErrorDetail(error)
      if (detail?.code === "config_revision_conflict") {
        onOpenChange(false)
        showErrorToast(detail.message)
        invalidatePositionConfigQueries(queryClient)
        return
      }
      if (applyServerFieldErrors(form, error) === 0) {
        showErrorToast(getRequestErrorMessage(error))
      }
    },
    onSettled: () => {
      invalidatePositionConfigQueries(queryClient)
    },
  })

  const configured = position?.configured ?? false
  const revisions = revisionsQuery.data?.data ?? []

  return (
    <FormDrawer
      open={open}
      onOpenChange={onOpenChange}
      title={
        configured
          ? `编辑岗位薪资装配 · ${position?.position_name ?? ""}`
          : `装配岗位薪资 · ${position?.position_name ?? ""}`
      }
      description="一个岗位只能装配一份薪资构成、计算方案与工作日参数；三项都必须启用且属于当前公司。保存后写入配置修订。"
    >
      <Form {...form}>
        <form
          onSubmit={form.handleSubmit((data) => mutation.mutate(data))}
          className="space-y-5"
        >
          <div className="rounded-md border bg-muted/40 px-3 py-2 text-sm">
            <span className="font-medium">
              {position?.position_code} {position?.position_name}
            </span>
            {!position?.position_is_active && (
              <span className="ml-2 text-xs text-muted-foreground">
                岗位已停用
              </span>
            )}
          </div>

          <FormField
            control={form.control}
            name="comp_id"
            render={({ field }) => (
              <FormItem>
                <FormLabel>
                  薪资构成 <span className="text-destructive">*</span>
                </FormLabel>
                <Select value={field.value} onValueChange={field.onChange}>
                  <FormControl>
                    <SelectTrigger aria-label="薪资构成">
                      <SelectValue placeholder="选择薪资构成" />
                    </SelectTrigger>
                  </FormControl>
                  <SelectContent className="max-h-72">
                    {compositions.map((composition) => (
                      <SelectItem key={composition.id} value={composition.id}>
                        {composition.comp_code} {composition.comp_name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <FormMessage />
                {!compositionsQuery.isLoading && compositions.length === 0 && (
                  <FormDescription>
                    暂无启用的薪资构成，请先在「薪资构成」页面创建。
                  </FormDescription>
                )}
              </FormItem>
            )}
          />

          <FormField
            control={form.control}
            name="calc_scheme_id"
            render={({ field }) => (
              <FormItem>
                <FormLabel>
                  计算方案 <span className="text-destructive">*</span>
                </FormLabel>
                <Select value={field.value} onValueChange={field.onChange}>
                  <FormControl>
                    <SelectTrigger aria-label="计算方案">
                      <SelectValue placeholder="选择计算方案" />
                    </SelectTrigger>
                  </FormControl>
                  <SelectContent className="max-h-72">
                    {schemes.map((scheme) => (
                      <SelectItem key={scheme.id} value={scheme.id}>
                        {scheme.calc_code} {scheme.calc_name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <FormMessage />
                {!schemesQuery.isLoading && schemes.length === 0 && (
                  <FormDescription>
                    暂无启用的计算方案，请先在「计算方案」页面创建。
                  </FormDescription>
                )}
              </FormItem>
            )}
          />

          <FormField
            control={form.control}
            name="workday_param_id"
            render={({ field }) => (
              <FormItem>
                <FormLabel>
                  工作日参数 <span className="text-destructive">*</span>
                </FormLabel>
                <Select value={field.value} onValueChange={field.onChange}>
                  <FormControl>
                    <SelectTrigger aria-label="工作日参数">
                      <SelectValue placeholder="选择工作日参数" />
                    </SelectTrigger>
                  </FormControl>
                  <SelectContent className="max-h-72">
                    {workdays.map((workday) => (
                      <SelectItem key={workday.id} value={workday.id}>
                        {workday.workday_code} {workday.workday_name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <FormMessage />
                {!workdaysQuery.isLoading && workdays.length === 0 && (
                  <FormDescription>
                    暂无启用的工作日参数，请先在「工作日参数」页面创建。
                  </FormDescription>
                )}
              </FormItem>
            )}
          />

          <FormField
            control={form.control}
            name="note"
            render={({ field }) => (
              <FormItem>
                <FormLabel>备注</FormLabel>
                <FormControl>
                  <Textarea rows={2} {...field} />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />

          <FormField
            control={form.control}
            name="change_note"
            render={({ field }) => (
              <FormItem>
                <FormLabel>修订说明</FormLabel>
                <FormControl>
                  <Textarea rows={2} {...field} />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />

          <div className="flex justify-end gap-2">
            <Button
              type="button"
              variant="outline"
              disabled={mutation.isPending}
              onClick={() => onOpenChange(false)}
            >
              取消
            </Button>
            <LoadingButton type="submit" loading={mutation.isPending}>
              保存装配
            </LoadingButton>
          </div>
        </form>
      </Form>

      {(position?.revision_no ?? 0) > 0 && (
        <div className="mt-6 border-t pt-4">
          <h3 className="mb-2 text-sm font-medium">装配修订</h3>
          <div data-testid="position-config-revisions">
            <RevisionHistory
              revisions={revisions}
              entityLabel="岗位薪资装配"
              revisionTestId={(versionNo) =>
                `position-config-revision-${versionNo}`
              }
              summary={(revision) => {
                const snapshot = revision.snapshot as Record<string, unknown>
                return (
                  <span className="text-xs text-muted-foreground">
                    构成 {labelFor(compositionLabels, snapshot.comp_id)} · 方案{" "}
                    {labelFor(schemeLabels, snapshot.calc_scheme_id)} · 工作日{" "}
                    {labelFor(workdayLabels, snapshot.workday_param_id)}
                  </span>
                )
              }}
            />
          </div>
        </div>
      )}
    </FormDrawer>
  )
}
