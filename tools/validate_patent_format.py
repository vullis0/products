#!/usr/bin/env python3
"""
专利格式验证工具：检查生成的专利是否符合国家标准格式

使用方法：
  python tools/validate_patent_format.py <project_id>

输出：格式检查报告，包含：
  - 段落编号检查（说明书）
  - 权利要求书格式检查
  - 章节完整性检查
  - 术语规范性检查
"""

import sys
import re
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from app import store, config
from app.models import StageName


class FormatValidator:
    """专利格式验证器"""

    def __init__(self):
        self.issues = []
        self.warnings = []
        self.score = 100

    def add_issue(self, category: str, message: str, severity: str = "error"):
        """添加问题"""
        item = {"category": category, "message": message, "severity": severity}
        if severity == "error":
            self.issues.append(item)
            self.score -= 5
        else:
            self.warnings.append(item)
            self.score -= 2

    def check_paragraph_numbers(self, text: str, section_name: str) -> bool:
        """检查段落编号 [0001] [0002] 等"""
        if not text or not text.strip():
            return True

        # 检查是否包含段落编号
        pattern = r'\[0*(\d+)\]'
        matches = re.findall(pattern, text)

        if not matches:
            self.add_issue(
                f"{section_name}段落编号",
                f"{section_name}缺少段落编号 [0001] [0002] 等",
                "error"
            )
            return False

        # 检查编号是否连续
        numbers = [int(m) for m in matches]
        for i in range(len(numbers) - 1):
            if numbers[i+1] != numbers[i] + 1:
                self.add_issue(
                    f"{section_name}段落编号",
                    f"{section_name}段落编号不连续：[{numbers[i]:04d}] 后是 [{numbers[i+1]:04d}]",
                    "warning"
                )

        return True

    def check_claims_format(self, claims: list) -> bool:
        """检查权利要求书格式"""
        if not claims or len(claims) == 0:
            self.add_issue("权利要求书", "缺少权利要求", "error")
            return False

        has_independent = False
        has_correct_format = True

        for i, claim in enumerate(claims):
            text = claim.get('text', '')
            is_independent = claim.get('is_independent', False)

            if is_independent:
                has_independent = True
                # 检查独立权利要求是否有"其特征在于"
                if "其特征在于" not in text:
                    self.add_issue(
                        "权利要求书格式",
                        f"权利要求 {i+1} 是独立权利要求，应包含'其特征在于'",
                        "error"
                    )
                    has_correct_format = False

                # 检查是否以"一种"开头
                if not text.strip().startswith("一种"):
                    self.add_issue(
                        "权利要求书格式",
                        f"权利要求 {i+1} 独立权利要求应以'一种...'开头",
                        "warning"
                    )
            else:
                # 检查从属权利要求是否有正确引用
                if not re.match(r'如权利要求\d+', text):
                    self.add_issue(
                        "权利要求书格式",
                        f"权利要求 {i+1} 是从属权利要求，应以'如权利要求X所述的...'开头",
                        "error"
                    )
                    has_correct_format = False

            # 检查是否只有一个句号
            period_count = text.count('。')
            if period_count != 1:
                self.add_issue(
                    "权利要求书格式",
                    f"权利要求 {i+1} 应该是一个句子（仅结尾一个句号），当前有 {period_count} 个句号",
                    "warning"
                )

            # 检查是否包含禁用语
            forbidden = ["如图所示", "如说明书", "如上所述"]
            for word in forbidden:
                if word in text:
                    self.add_issue(
                        "权利要求书格式",
                        f"权利要求 {i+1} 包含禁用语'{word}'",
                        "error"
                    )
                    has_correct_format = False

        if not has_independent:
            self.add_issue("权利要求书", "缺少独立权利要求", "error")
            return False

        if len(claims) < 8:
            self.add_issue(
                "权利要求书",
                f"权利要求数量偏少（{len(claims)}条），建议至少8条",
                "warning"
            )

        return has_correct_format

    def check_specification_structure(self, draft: dict) -> bool:
        """检查说明书结构完整性"""
        required_fields = [
            ('technical_field', '技术领域'),
            ('background_art', '背景技术'),
            ('invention_content', '发明内容'),
            ('embodiments', '具体实施方式'),
        ]

        all_present = True
        for field, name in required_fields:
            if not draft.get(field) or not draft[field].strip():
                self.add_issue("说明书结构", f"缺少{name}章节", "error")
                all_present = False

        # 检查技术领域格式
        tech_field = draft.get('technical_field', '')
        if tech_field and not re.search(r'本申请.*涉及.*技术领域', tech_field):
            self.add_issue(
                "说明书格式",
                "技术领域应以'本申请涉及...技术领域'开头",
                "warning"
            )

        # 检查发明内容是否明确说明解决的问题
        invention = draft.get('invention_content', '')
        if invention and not re.search(r'(用于解决|以解决|解决.*问题)', invention):
            self.add_issue(
                "说明书格式",
                "发明内容应明确说明'用于解决...的问题'",
                "warning"
            )

        return all_present

    def check_abstract(self, abstract_text: str) -> bool:
        """检查说明书摘要"""
        if not abstract_text or not abstract_text.strip():
            self.add_issue("说明书摘要", "缺少说明书摘要", "error")
            return False

        length = len(abstract_text)
        if length > 300:
            self.add_issue(
                "说明书摘要",
                f"摘要长度超过300字（当前{length}字）",
                "warning"
            )

        # 检查是否有段落编号（不应该有）
        if re.search(r'\[\d+\]', abstract_text):
            self.add_issue(
                "说明书摘要格式",
                "摘要不应包含段落编号",
                "error"
            )

        # 检查是否包含权利要求式表述
        if "其特征在于" in abstract_text or "所述" in abstract_text:
            self.add_issue(
                "说明书摘要格式",
                "摘要应为陈述性说明文字，不应使用权利要求式表述（'其特征在于'、'所述'等）",
                "warning"
            )

        return True

    def validate_draft(self, draft: dict) -> dict:
        """验证完整的终稿"""
        self.issues = []
        self.warnings = []
        self.score = 100

        # 1. 检查权利要求书
        claims = draft.get('claims', [])
        self.check_claims_format(claims)

        # 2. 检查说明书结构
        self.check_specification_structure(draft)

        # 3. 检查段落编号
        sections = [
            ('technical_field', '技术领域'),
            ('background_art', '背景技术'),
            ('invention_content', '发明内容'),
            ('embodiments', '具体实施方式'),
        ]

        for field, name in sections:
            text = draft.get(field, '')
            if text:
                self.check_paragraph_numbers(text, name)

        # 4. 检查摘要
        self.check_abstract(draft.get('abstract_text', ''))

        # 生成报告
        return {
            'score': max(0, self.score),
            'issues': self.issues,
            'warnings': self.warnings,
            'summary': self._generate_summary()
        }

    def _generate_summary(self) -> str:
        """生成验证摘要"""
        lines = []
        lines.append(f"格式符合度评分: {self.score}/100")
        lines.append(f"严重问题: {len(self.issues)} 个")
        lines.append(f"警告: {len(self.warnings)} 个")

        if self.score >= 90:
            lines.append("✓ 格式基本符合国家标准")
        elif self.score >= 70:
            lines.append("⚠ 格式存在部分问题，建议修正")
        else:
            lines.append("✗ 格式问题较多，需要重点优化")

        return '\n'.join(lines)


def validate_project(project_id: str):
    """验证项目的终稿格式"""
    print(f"正在验证项目 {project_id} 的终稿格式...\n")

    # 加载终稿数据
    try:
        draft = store.get_stage_payload(project_id, StageName.FINAL_DRAFT)
    except Exception as e:
        print(f"✗ 无法加载终稿数据: {e}")
        return

    # 验证
    validator = FormatValidator()
    result = validator.validate_draft(draft.model_dump())

    # 打印报告
    print("=" * 80)
    print("专利格式验证报告")
    print("=" * 80)
    print(result['summary'])
    print()

    if result['issues']:
        print(f"【严重问题】({len(result['issues'])}个)")
        print("-" * 80)
        for issue in result['issues']:
            print(f"  [{issue['category']}] {issue['message']}")
        print()

    if result['warnings']:
        print(f"【警告】({len(result['warnings'])}个)")
        print("-" * 80)
        for warning in result['warnings']:
            print(f"  [{warning['category']}] {warning['message']}")
        print()

    if not result['issues'] and not result['warnings']:
        print("✓ 未发现格式问题\n")

    print("=" * 80)

    # 返回评分
    return result['score']


if __name__ == '__main__':
    if len(sys.argv) < 2:
        print("使用方法: python tools/validate_patent_format.py <project_id>")
        print("\n示例: python tools/validate_patent_format.py proj_abc123")
        sys.exit(1)

    project_id = sys.argv[1]
    score = validate_project(project_id)

    # 退出码：90+返回0，其他返回1
    sys.exit(0 if score and score >= 90 else 1)
