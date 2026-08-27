export function selectComparisonBatch<T extends { id: string }>(
  patents: T[],
  comparisons: Record<string, unknown>,
): T[] {
  const missing = patents.filter(patent => !comparisons[patent.id])
  return missing.length ? missing : patents
}
