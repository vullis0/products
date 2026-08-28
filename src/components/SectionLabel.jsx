export function SectionLabel({ children, inverted = false }) {
  return <p className={`section-label${inverted ? ' section-label--inverted' : ''}`}>{children}</p>
}

export function ArrowUpRight({ size = 16 }) {
  return <span className="arrow-mark" aria-hidden="true">↗</span>
}
