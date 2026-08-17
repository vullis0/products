function findDocumentAnchor(event) {
  const target = event?.target
  const root = event?.currentTarget
  if (!(target instanceof Element) || !(root instanceof Element)) return null
  const anchor = target.closest('a[href]')
  if (!anchor || !root.contains(anchor)) return null
  return anchor
}

function safeDocumentUrl(anchor) {
  try {
    const url = new URL(anchor.getAttribute('href') || '', window.location.href)
    return ['http:', 'https:'].includes(url.protocol) ? url : null
  } catch {
    return null
  }
}

export function decorateDocumentPreviewLink(event) {
  const anchor = findDocumentAnchor(event)
  const url = anchor && safeDocumentUrl(anchor)
  if (!anchor || !url) return
  anchor.target = '_blank'
  anchor.rel = 'noopener noreferrer'
  anchor.title = '在新窗口打开'
}

export function openDocumentPreviewLink(event) {
  const anchor = findDocumentAnchor(event)
  if (!anchor) return
  event.preventDefault()
  const url = safeDocumentUrl(anchor)
  if (!url) return
  anchor.target = '_blank'
  anchor.rel = 'noopener noreferrer'
  anchor.title = '在新窗口打开'
  window.open(url.href, '_blank', 'noopener,noreferrer')
}
