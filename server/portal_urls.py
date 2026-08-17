"""Government portal URL normalization shared by directory ingestion paths."""

from urllib.parse import urljoin


PORTAL_BASE_URL = "https://www.ts.gov.cn/"


def absolute_portal_url(value: str | None) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    try:
        return urljoin(PORTAL_BASE_URL, raw)
    except ValueError:
        return raw
