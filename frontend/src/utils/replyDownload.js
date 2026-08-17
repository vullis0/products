import { ElMessageBox } from 'element-plus'

export async function confirmReplyDownload() {
  try {
    await ElMessageBox.confirm(
      '为确保答复内容准确、稳妥，建议尽量待上级复核后，再向申请人正式答复。是否继续下载？',
      '下载答复函提示',
      {
        type: 'warning',
        confirmButtonText: '继续下载',
        cancelButtonText: '暂不下载',
      },
    )
    return true
  } catch {
    return false
  }
}
