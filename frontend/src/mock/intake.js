/**
 * src/mock/intake.js
 * 智能收件登记 · 前端 mock 数据
 * 来源：泰顺依申请公开件系统-演示.html 的 KW_SEED / classify result
 * 注：OCR 字段识别已改为调用真实后端接口（api.intakeOcr），故移除 ocrFieldsMock。
 */

/** AI 自动提取的申请内容关键词（KW_SEED） */
export const keywordsSeed = [
  '罗阳镇农村饮用水改造工程',
  '2023年度',
  '立项批复',
  '招投标文件',
  '财政拨款明细',
]

/** AI 判类模拟结果 */
export const classifyResultMock = {
  topLabel:   '依申请公开件',
  confidence: 96,
  reason:
    '申请内容明确指向政府工程项目的立项批复、招投标文件及财政拨款明细，属于《政府信息公开条例》第2条规定的政府信息，且申请人、证件号、联系方式等关键信息齐全，符合依申请公开件受理条件。',
  items: [
    { label: '依申请公开件',  prob: 96 },
    { label: '咨询',          prob: 3  },
    { label: '信访/投诉举报', prob: 1  },
  ],
}
