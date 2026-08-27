import { useEffect, useRef, useState } from 'react'

// Lightweight annotatable long-text editor.
// - contentEditable div for editing (plain text content, preserves newlines)
// - on text selection, shows a popover to "批注" the quote
// Keeps the bundle tiny (no ProseMirror). For this use case (patent prose
// paragraphs) it delivers the same edit + quote-to-annotate UX.
export function RichField({
  value, onChange, onAnnotate
}: {
  value: string
  onChange: (v: string) => void
  onAnnotate?: (quote: string) => void
}) {
  const ref = useRef<HTMLDivElement>(null)
  const [pop, setPop] = useState<{ x: number; y: number; quote: string } | null>(null)

  // sync external value in without clobbering caret while typing
  useEffect(() => {
    if (ref.current && ref.current.innerText !== value) {
      ref.current.innerText = value || ''
    }
  }, [value])

  function checkSelection() {
    const sel = window.getSelection()
    if (!sel || sel.isCollapsed || !ref.current) { setPop(null); return }
    const text = sel.toString().trim()
    if (!text || !ref.current.contains(sel.anchorNode)) { setPop(null); return }
    const rect = sel.getRangeAt(0).getBoundingClientRect()
    setPop({ x: rect.left + rect.width / 2, y: rect.top - 8, quote: text })
  }

  return (
    <div style={{ position: 'relative' }}>
      <div
        ref={ref}
        className="doc"
        contentEditable
        suppressContentEditableWarning
        onInput={e => onChange((e.target as HTMLDivElement).innerText)}
        onMouseUp={checkSelection}
        onKeyUp={checkSelection}
        onBlur={() => setTimeout(() => setPop(null), 150)}
      />
      {pop && onAnnotate && (
        <div className="anno-pop" style={{ left: pop.x, top: pop.y, transform: 'translate(-50%,-100%)' }}>
          <button onMouseDown={e => { e.preventDefault(); onAnnotate(pop.quote); setPop(null) }}>
            ✎ 批注这句
          </button>
        </div>
      )}
    </div>
  )
}
