export type WorkflowView = 'search' | 'comparison'

type ToolRun = { name?: string; result?: unknown }
type AgentStep = { tools?: ToolRun[] }

function resultText(tool: ToolRun): string {
  return String(tool.result ?? '').trim()
}

export function isCommittedSearchEvent(event: { step?: string; [key: string]: unknown }): boolean {
  return event.step === 'result'
}

export function isSuccessfulWorkflowTool(tool: ToolRun): boolean {
  const result = resultText(tool)
  if (!result || /^\[[^\]]*(失败|无法执行|不可用|错误)/.test(result)) return false
  if (tool.name === 'run_search') return /^检索完成[：:]/.test(result)
  if (tool.name === 'run_comparison') {
    try {
      const summary = JSON.parse(result)
      return summary?.complete === true
    } catch {
      return false
    }
  }
  if (tool.name === 'run_novelty') return !/(失败|无法|不可用|错误)/.test(result)
  return false
}

export function completedWorkflowView(steps: AgentStep[]): WorkflowView | null {
  let view: WorkflowView | null = null
  for (const step of steps || []) {
    for (const tool of step.tools || []) {
      if (!isSuccessfulWorkflowTool(tool)) continue
      if (tool.name === 'run_search') view = 'search'
      if (tool.name === 'run_comparison' || tool.name === 'run_novelty') view = 'comparison'
    }
  }
  return view
}
