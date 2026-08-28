export function OpeningOverlay() {
  return (
    <div className="opening-overlay" data-motion-opening aria-hidden="true">
      <div className="opening-overlay__panel" data-opening-panel />
      <div className="opening-overlay__identity">
        <span data-opening-label>VULLIS / 01</span>
        <span data-opening-label>AI DESIGNER</span>
      </div>
      <span className="opening-overlay__line" data-opening-line />
      <span className="opening-overlay__sweep" data-opening-sweep />
    </div>
  )
}
