export function mergeItemResponseParagraphs(body) {
  if (!body || typeof document === 'undefined') return body || ''
  const template = document.createElement('template')
  template.innerHTML = body
  for (const heading of template.content.querySelectorAll('.letter-item-heading')) {
    let response = heading.nextElementSibling
    while (response?.classList.contains('letter-paragraph')) {
      const next = response.nextElementSibling
      while (response.firstChild) heading.appendChild(response.firstChild)
      response.remove()
      response = next
    }
  }
  return template.innerHTML
}
