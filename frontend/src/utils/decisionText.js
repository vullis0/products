const INTERNAL_DECISION_CODE = /\b(?:BK(?:10|[1-9])|GK[1-4]|WF[1-4]|BS[1-6])\b/g
const INTERNAL_CANDIDATE_ID = /\b(?:KB\d+(?:-C\d+)?|E\d+-\d+)\b/g

export function humanizeDecisionText(value, advice = {}, evidence = []) {
  let text = String(value || '')
  if (!text) return ''

  const template = advice?.templateVerdict || {}
  const names = new Map()
  if (template.code && template.name) names.set(String(template.code), String(template.name))

  const groupItems = (advice?.groups || []).flatMap((group) => group?.items || [])
  const hits = [...groupItems, ...(advice?.hits || []), ...(evidence || [])]
  const candidateTitles = new Map(
    hits
      .filter((item) => item?.candidate_id && item?.t)
      .map((item) => [String(item.candidate_id), String(item.t)]),
  )
  for (const [candidateId, title] of candidateTitles) {
    text = text
      .replaceAll(`${title}（${candidateId}）`, title)
      .replaceAll(`${title}(${candidateId})`, title)
      .replaceAll(`《${title}》（${candidateId}）`, `《${title}》`)
      .replaceAll(`《${title}》(${candidateId})`, `《${title}》`)
  }
  text = text.replace(
    INTERNAL_CANDIDATE_ID,
    (candidateId) => (
      candidateTitles.has(candidateId)
        ? `《${candidateTitles.get(candidateId)}》`
        : '相应候选材料'
    ),
  )

  return text.replace(
    INTERNAL_DECISION_CODE,
    (code) => names.get(code) || '相应法定情形',
  )
}
