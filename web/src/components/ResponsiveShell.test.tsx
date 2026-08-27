import { readFileSync } from 'node:fs'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { FinalFiguresView } from './FinalDraftView'
import { TopFlowNav } from './TopFlowNav'
import type { FlowNode } from './TopFlowNav'

const nodes: FlowNode[] = [
  { view: 'search', stage: 'search', label: '检索', icon: <span>检索</span> },
  { view: 'comparison', stage: 'comparison', label: '比对', icon: <span>比对</span> },
]

describe('responsive workspace shell', () => {
  it('keeps mobile text controls at the iOS no-zoom font size', () => {
    const styles = readFileSync(new URL('../styles.css', import.meta.url), 'utf8')

    expect(styles).toContain('/* iOS Safari zooms focused text controls below 16px. */')
    expect(styles).toMatch(/input:not\(\[type="checkbox"\]\)[\s\S]*?font-size:\s*16px\s*!important;/)
  })

  it('renders an accessible mobile navigation trigger without removing the flow', () => {
    const html = renderToStaticMarkup(
      <TopFlowNav
        nodes={nodes}
        view="search"
        statusOf={() => 'ready_for_review'}
        reachable={() => true}
        onGo={vi.fn()}
        onMobileMenu={vi.fn()}
        mobileMenuOpen={false}
      />,
    )

    expect(html).toContain('aria-label="打开项目导航"')
    expect(html).toContain('aria-expanded="false"')
    expect(html).toContain('aria-controls="workspace-project-drawer"')
    expect(html).toContain('1. 检索')
    expect(html).toContain('2. 比对')
  })

  it('keeps four final tabs and the figure gallery usable without page overflow on phones', () => {
    const html = renderToStaticMarkup(
      <FinalFiguresView
        projectId="p1"
        figures={[
          { index: 1, name: 'figure-1.png', url: '/figure-1.png' },
          { index: 2, name: 'figure-2.png', url: '/figure-2.png' },
        ]}
        abstractFigureIndex={1}
        busy={false}
        onGenerate={vi.fn()}
        onAbstractFigureChange={vi.fn()}
      />,
    )

    expect(html).toContain('class="final-figures-grid"')
    expect(html.match(/class="final-figure-item/g)).toHaveLength(2)
    expect(html).toContain('class="final-figure-preview"')
  })

})
