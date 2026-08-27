import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import type { FinalPatentDraftPayload } from '../lib/finalCompliance'
import { FinalDraftView, FinalFiguresView, resolveDialogTabTarget } from './FinalDraftView'

function makePayload(): FinalPatentDraftPayload {
  return {
    title: '一种测试方法',
    technical_field: '测试领域',
    background_art: '背景技术',
    invention_content: '发明内容',
    beneficial_effects: ['提高准确率'],
    figure_descriptions: ['图1为方法流程图。'],
    embodiments: '具体实施方式',
    claims: [{ number: 1, text: '一种测试方法。', is_independent: true }],
    abstract_text: '说明书摘要',
    references: [],
    avoidance_notes: [],
    abstract_figure_index: 2,
  }
}

const figures = [
  { index: 1, name: 'gen_flow.svg', url: '/api/projects/p1/figures/1', editable: true },
  { index: 2, name: 'structure.svg', url: '/api/projects/p1/figures/2', editable: false },
]

describe('final figures tab', () => {
  it('keeps keyboard focus inside the figure lightbox', () => {
    expect(resolveDialogTabTarget(2, 0, true)).toBe(1)
    expect(resolveDialogTabTarget(2, 1, false)).toBe(0)
    expect(resolveDialogTabTarget(2, -1, false)).toBe(0)
    expect(resolveDialogTabTarget(2, 0, false)).toBeNull()
  })

  it('renders one centralized figure manager with all figures and abstract selection', () => {
    const html = renderToStaticMarkup(
      <FinalFiguresView
        projectId="p1"
        figures={figures}
        abstractFigureIndex={2}
        busy={false}
        onGenerate={vi.fn()}
        onAbstractFigureChange={vi.fn()}
      />,
    )

    expect(html).toContain('说明书附图')
    expect(html).toContain('共 2 张')
    expect(html).toContain('重新生成')
    expect(html).toContain('设置摘要附图')
    expect(html).toContain('图1')
    expect(html).toContain('图2')
    expect(html.match(/<img/g)).toHaveLength(2)
    expect(html).toMatch(/<option value="2" selected="">图2/)
    expect(html.match(/编辑附图/g)).toHaveLength(1)
  })

  it('shows a usable generation action when no figures exist', () => {
    const html = renderToStaticMarkup(
      <FinalFiguresView
        projectId="p1"
        figures={[]}
        abstractFigureIndex={null}
        busy={false}
        onGenerate={vi.fn()}
        onAbstractFigureChange={vi.fn()}
      />,
    )

    expect(html).toContain('暂无说明书附图')
    expect(html).toContain('生成附图')
    expect(html).not.toContain('设置摘要附图')
  })

  it('adds figures as the fourth final tab without rendering figure management elsewhere', () => {
    const html = renderToStaticMarkup(
      <FinalDraftView
        projectId="p1"
        payload={makePayload()}
        report={null}
        locateIssue={null}
        figures={figures}
        busy={false}
        onChange={vi.fn()}
        onGenerateFigures={vi.fn()}
        onAbstractFigureChange={vi.fn()}
      />,
    )

    expect(html.match(/role="tab"/g)).toHaveLength(4)
    expect(html).toMatch(/说明书摘要[\s\S]*说明书附图/)
    expect(html).not.toContain('abstract-figure-section')
    expect(html).not.toContain('final-figures-grid')
  })
})
