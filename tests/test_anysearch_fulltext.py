import json

from app.patents import (
    clean_patent_fulltext,
    has_patent_substance,
    parse_google_patent_html,
    parse_google_patent_markdown,
    parse_lens_patent_record,
)
from app.search.anysearch import AnySearchProvider


def _provider(tmp_path, proxy_url=None):
    kwargs = {"proxy_url": proxy_url} if proxy_url is not None else {}
    return AnySearchProvider("test-key", tmp_path, **kwargs)


def test_extract_unwraps_json_content(tmp_path, monkeypatch):
    provider = _provider(tmp_path)
    markdown = (
        "## Abstract\n" + "公开摘要" * 30
        + "\n\n## Description\n" + "说明书正文" * 30
        + "\n\n## Claims\n" + "权利要求" * 30
    )
    monkeypatch.setattr(
        provider,
        "_call_tool",
        lambda *args, **kwargs: json.dumps({
            "url": "https://example.test/patent",
            "title": "Patent",
            "content": markdown,
        }),
    )

    extracted = provider.extract("https://example.test/patent")

    assert extracted == markdown
    assert has_patent_substance(extracted)


def test_extract_keeps_legacy_markdown(tmp_path, monkeypatch):
    provider = _provider(tmp_path)
    markdown = "## Abstract\nlegacy response"
    monkeypatch.setattr(provider, "_call_tool", lambda *args, **kwargs: markdown)

    assert provider.extract("https://example.test/patent") == markdown


def test_extract_keeps_json_without_string_content(tmp_path, monkeypatch):
    provider = _provider(tmp_path)
    wrapped = json.dumps({"url": "https://example.test/patent", "content": None})
    monkeypatch.setattr(provider, "_call_tool", lambda *args, **kwargs: wrapped)

    assert provider.extract("https://example.test/patent") == wrapped


class _Response:
    def raise_for_status(self):
        return None

    def json(self):
        return {"result": {"content": [{"type": "text", "text": "ok"}]}}


def test_call_tool_uses_only_the_configured_proxy(tmp_path, monkeypatch):
    captured = {}

    def fake_post(*args, **kwargs):
        captured.update(kwargs)
        return _Response()

    monkeypatch.setattr("app.search.anysearch.requests.post", fake_post)
    provider = _provider(tmp_path, proxy_url="http://127.0.0.1:7897")

    assert provider._call_tool("extract", {"url": "https://example.test"}, timeout=1) == "ok"
    assert captured["proxies"] == {
        "http": "http://127.0.0.1:7897",
        "https": "http://127.0.0.1:7897",
    }


def test_call_tool_does_not_inject_proxy_when_unconfigured(tmp_path, monkeypatch):
    captured = {}

    def fake_post(*args, **kwargs):
        captured.update(kwargs)
        return _Response()

    monkeypatch.setattr("app.search.anysearch.requests.post", fake_post)
    provider = _provider(tmp_path)

    assert provider._call_tool("extract", {"url": "https://example.test"}, timeout=1) == "ok"
    assert "proxies" not in captured


def test_chinese_patent_sections_are_accepted_as_real_fulltext():
    text = (
        "## 摘要\n" + "公开摘要" * 30
        + "\n\n## 说明书\n" + "说明书正文" * 30
        + "\n\n## 权利要求书\n" + "权利要求" * 30
    )

    assert has_patent_substance(text)
    assert clean_patent_fulltext(text).startswith("## 摘要")


def test_parse_lens_record_prefers_official_chinese_title_and_abstract():
    payload = {
        "frontPageModel": {"patentViewModel": {"document": {
            "title": {"zh": [{"text": "一种安全帽安全监控方法"}]},
            "abstract": {"zh": [{"text": "本发明公开一种安全帽安全监控方法。"}]},
        }}},
    }

    assert parse_lens_patent_record(payload) == {
        "title": "一种安全帽安全监控方法",
        "abstract": "本发明公开一种安全帽安全监控方法。",
    }


def test_parse_google_patent_html_builds_chinese_markdown_fulltext():
    html = """
    <html><head><meta name="DC.title" content="一种安全帽安全监控方法"></head><body>
      <section itemprop="abstract"><div abstract>本发明公开一种安全帽安全监控方法。</div></section>
      <section itemprop="description"><div description>
        <p>本发明涉及安全防护技术领域。</p>
        <p>处理器根据压力信号判断佩戴状态，并连续记录不同检测位置的压力时序数据，结合预设阈值和持续时间输出规范佩戴判断结果。</p>
        <p>控制模块还将判断结果与身份信息关联后发送至管理终端，以便形成可追溯的安全帽佩戴记录并及时提示异常状态。</p>
        <p>当任一检测位置的压力值低于阈值时，处理器持续采集后续数据，以排除短时扰动造成的误判并提高检测稳定性。</p>
      </div></section>
      <section itemprop="claims"><div claims>
        <div claim>1. 一种安全帽安全监控方法，包括压力传感器和处理器。</div>
      </div></section>
    </body></html>
    """

    parsed = parse_google_patent_html(html)

    assert parsed["title"] == "一种安全帽安全监控方法"
    assert parsed["abstract"] == "本发明公开一种安全帽安全监控方法。"
    assert "## 说明书" in parsed["fulltext"]
    assert "处理器根据压力信号判断佩戴状态" in parsed["fulltext"]
    assert "## 权利要求书" in parsed["fulltext"]
    assert has_patent_substance(parsed["fulltext"])


def test_parse_anysearch_google_markdown_keeps_locatable_body():
    markdown = (
        "# CN106617456B - 一种安全帽安全监控方法 - Google Patents\n"
        "## Info\n公开信息\n"
        "## Abstract\n" + "本发明公开一种安全帽安全监控方法。" * 8
        + "\n## Description\n" + "处理器根据压力时序判断佩戴状态。" * 20
        + "\n## Claims (1)\n" + "1. 一种安全帽安全监控方法。" * 8
        + "\n## Similar Documents\n后续噪声"
    )

    parsed = parse_google_patent_markdown(markdown)

    assert parsed["title"] == "一种安全帽安全监控方法"
    assert parsed["abstract"].startswith("本发明公开")
    assert "## Description" in parsed["fulltext"]
    assert "后续噪声" not in parsed["fulltext"]
    assert has_patent_substance(parsed["fulltext"])


def test_parse_anysearch_google_markdown_handles_title_glued_to_pdf_link():
    markdown = (
        "# CN105266251A - 一种安全帽 - Google Patents一种安全帽"
        "[Download PDF](https://example.test/CN105266251A.pdf)\n"
        "## Abstract\n" + "本发明公开一种安全帽。" * 20
        + "\n## Description\n" + "控制器根据撞击力发出报警。" * 30
        + "\n## Claims (1)\n1. 一种安全帽，包括控制器和传感器。"
    )

    parsed = parse_google_patent_markdown(markdown)

    assert parsed["title"] == "一种安全帽"
