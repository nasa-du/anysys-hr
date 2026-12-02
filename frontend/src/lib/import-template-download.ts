import { client } from "@/client/client.gen"
import { type HelpTemplate, helpTemplateUrl } from "@/content/help/downloads"
import { getBlobErrorMessage, getRequestErrorMessage } from "@/lib/api-error"
import { downloadBlob } from "@/lib/download"

/**
 * Download one import template with the current session's access token.
 * The help guide and the payroll imports page share this path so both always
 * fetch the same backend-generated workbook.
 */
export async function downloadImportTemplate(
  template: HelpTemplate,
  companyId: string | null,
): Promise<void> {
  const url = helpTemplateUrl(template, companyId)
  if (!url) {
    throw new Error("请先在页面右上角选择公司，再下载薪资模板。")
  }

  try {
    const response = await client.get<Blob>({
      url,
      responseType: "blob",
      security: [{ type: "http", scheme: "bearer" }],
    })
    const data = response.data
    if (!(data instanceof Blob)) {
      throw new Error("下载文件为空，请稍后重试。")
    }
    downloadBlob(data, template.fileName)
  } catch (error) {
    const message = await getBlobErrorMessage(error)
    throw new Error(message ?? getRequestErrorMessage(error))
  }
}
