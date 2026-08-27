import type { StageName } from './api'

export interface FieldSpec {
  key: string
  label: string
  type: 'text' | 'textarea' | 'list' | 'longtext' | 'claims'  // longtext = rich editor + annotate, claims = Claim对象数组
}

export interface StageSpec {
  name: StageName
  label: string
  desc: string
  fields: FieldSpec[]
}

export const STAGES: StageSpec[] = [
  {
    name: 'intake', label: '交底归一化', desc: '',
    fields: [
      { key: 'title_candidate', label: '拟定标题', type: 'text' },
      { key: 'technical_field', label: '技术领域', type: 'text' },
      { key: 'background', label: '背景', type: 'longtext' },
      { key: 'problem_statement', label: '要解决的问题', type: 'longtext' },
      { key: 'existing_solutions', label: '现有方案', type: 'longtext' },
      { key: 'proposed_solution', label: '本方案', type: 'longtext' },
      { key: 'innovation_points', label: '创新点', type: 'list' },
      { key: 'keywords', label: '关键词', type: 'list' }
    ]
  },
  {
    name: 'disclosure', label: '技术交底书', desc: '',
    fields: [
      { key: 'title', label: '发明名称', type: 'text' },
      { key: 'technical_field', label: '一、技术领域', type: 'longtext' },
      { key: 'background_overview', label: '2.1 背景技术介绍', type: 'longtext' },
      { key: 'closest_prior_art', label: '2.2 最接近的现有技术', type: 'longtext' },
      { key: 'background_problems', label: '2.3 存在的问题和缺点', type: 'longtext' },
      { key: 'core_innovation_points', label: '三、核心发明点和保护点', type: 'list' },
      { key: 'method_flow', label: '4.1 核心方法流程（步骤 S1/S2…）', type: 'list' },
      { key: 'system_design', label: '4.2 系统框架（可选，模块1/2/3）', type: 'longtext' },
      { key: 'beneficial_effects', label: '4.3 有益效果（定量）', type: 'list' },
      { key: 'implementation_details', label: '5.1 具体实施方式（逐步细化）', type: 'longtext' },
      { key: 'experiment_plan', label: '5.2 对比实验数据及分析（可选）', type: 'longtext' },
      { key: 'figure_descriptions', label: '六、附图说明（图1/图2…）', type: 'list' }
    ]
  },
  {
    name: 'search', label: '专利检索', desc: '',
    fields: []  // custom UI (terms + progress + citations)
  },
  {
    name: 'comparison', label: '对比分析', desc: '',
    fields: [
      { key: 'overall_risk_summary', label: '整体风险', type: 'longtext' },
      { key: 'defendable_differentiators', label: '可防守差异点', type: 'list' },
      { key: 'recommended_claim_focus', label: '权利要求聚焦建议', type: 'list' },
      { key: 'wording_risks', label: '措辞风险', type: 'list' }
    ]
  },
  {
    name: 'final_draft', label: '专利终稿', desc: '',
    fields: [
      { key: 'title', label: '发明名称', type: 'text' },
      { key: 'technical_field', label: '技术领域', type: 'longtext' },
      { key: 'background_art', label: '背景技术', type: 'longtext' },
      { key: 'invention_content', label: '发明内容', type: 'longtext' },
      { key: 'beneficial_effects', label: '有益效果', type: 'list' },
      { key: 'figure_descriptions', label: '附图说明', type: 'list' },
      { key: 'embodiments', label: '具体实施方式', type: 'longtext' },
      { key: 'abstract_text', label: '摘要', type: 'longtext' },
      { key: 'claims', label: '权利要求书', type: 'claims' }
    ]
  }
]

export const stageSpec = (name: StageName) => STAGES.find(s => s.name === name)!
