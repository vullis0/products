import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { Comparison, overlapHtml } from './Comparison'

describe('comparison overlap highlighting', () => {
  it('does not highlight isolated matching characters', () => {
    const result = overlapHtml('甲x乙y丙', '甲a乙b丙')

    expect(result.a).not.toContain('class="ovl"')
    expect(result.b).not.toContain('class="ovl"')
  })

  it('keeps meaningful consecutive Chinese matches', () => {
    const result = overlapHtml('检测隐私政策声明内容', '解析隐私政策声明条目')

    expect(result.a).toContain('<span class="ovl">隐私政策声明</span>')
    expect(result.b).toContain('<span class="ovl">隐私政策声明</span>')
  })

  it('does not include whitespace or punctuation inside highlights', () => {
    const result = overlapHtml('API / APP', 'API / APP')

    expect(result.a).toContain('<span class="ovl">API</span>')
    expect(result.a).toContain('<span class="ovl">APP</span>')
    expect(result.a).not.toContain('<span class="ovl">API / APP</span>')
  })
})

describe('comparison primary actions', () => {
  it('uses one visual treatment for all three workflow actions and omits undo', () => {
    const html = renderToStaticMarkup(
      createElement(Comparison, { projectId: 'p-actions', citations: [], reload: vi.fn() }),
    )

    expect(html.match(/class="bigcompare"/g)).toHaveLength(3)
    expect(html).not.toContain('撤销')
    expect(html).not.toContain('decide-btn undo')
  })
})
