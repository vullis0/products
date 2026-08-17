/* 知识库管理 · 三库 Mock 数据 */

// 资料共享库
export const SHARE_DOCS = [
  { id: 1, name: '罗阳镇饮用水改造工程招投标文件.pdf', dept: '县水利局', type: 'PDF', uploadTime: '2026-06-28', size: '2.3 MB' },
  { id: 2, name: '2024年重点企业排污许可台账.xlsx', dept: '生态环境分局', type: 'Excel', uploadTime: '2026-06-20', size: '1.1 MB' },
  { id: 3, name: '2019宅基地审批材料（王某某）.pdf', dept: '自然资源分局', type: 'PDF', uploadTime: '2026-05-11', size: '4.7 MB' },
  { id: 4, name: '司前镇征地补偿标准文件.docx', dept: '县征收办', type: 'Word', uploadTime: '2026-04-30', size: '0.8 MB' },
]

export const SHARE_DEPTS = [
  '县水利局', '生态环境分局', '自然资源分局', '县征收办',
  '县住建局', '县府办', '政务公开科',
]

export const SHARE_TYPES = ['PDF', 'Excel', 'Word', '图片', '其他']

// 公开网站库
export const WEB_SITES = [
  { id: 1, name: '法定主动公开内容', org: '泰顺县人民政府办公室', alias: '县府办', url: 'https://www.ts.gov.cn/col/col1229886249/index.html', cat: '主动公开', status: '已收录' },
  { id: 2, name: '财政预决算公开', org: '泰顺县人民政府办公室', alias: '县府办', url: 'https://www.ts.gov.cn/col/col1229247579/index.html', cat: '财政', status: '已收录' },
  { id: 3, name: '重大建设项目', org: '泰顺县人民政府办公室', alias: '县府办', url: 'https://www.ts.gov.cn/col/col1229742911/index.html', cat: '工程', status: '已收录' },
  { id: 4, name: '征地补偿信息', org: '泰顺县人民政府办公室', alias: '县府办', url: 'https://www.ts.gov.cn/col/col1229740454/index.html', cat: '征地', status: '已收录' },
  { id: 5, name: '政策文件公开', org: '泰顺县人民政府办公室', alias: '县府办', url: 'https://www.ts.gov.cn/col/col1229669638/index.html', cat: '政策', status: '待同步' },
]

export const WEB_CATS = ['主动公开', '财政', '工程', '征地', '政策', '民生', '其他']

// 法律法规库
export const LAW_LIST = [
  { id: 1, name: '中华人民共和国政府信息公开条例', docNo: '国令第711号', scope: '公开办理 · 文书法条引用', status: '现行有效', effectDate: '2019-05-15' },
  { id: 2, name: '中华人民共和国行政复议法', docNo: '主席令第108号', scope: '复议程序参考', status: '现行有效', effectDate: '2023-09-01' },
  { id: 3, name: '政府信息公开申请处理办法（浙江省）', docNo: '浙政办发〔2020〕42号', scope: '省级实施细则', status: '现行有效', effectDate: '2020-08-01' },
]
