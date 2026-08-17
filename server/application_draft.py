"""Canonical application draft assembled from OCR evidence and request structure."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from . import ingest, intake_structure


DRAFT_SCHEMA_VERSION = "application-draft-v2"
STRUCTURE_READY = {"VALID"}
FIELD_NAMES = (
    "applicant_type",
    "applicant",
    "work_unit",
    "id_type",
    "idcard",
    "phone",
    "email",
    "postcode",
    "address",
    "content",
    "purpose",
    "get_way",
    "reply_way",
    "apply_date",
)
SENSITIVE_FIELDS = {"applicant", "idcard", "phone", "email", "address"}


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EvidenceField(_StrictModel):
    value: str = ""
    raw_value: str = ""
    status: Literal["reliable", "review", "missing"] = "missing"
    confidence: float = Field(default=0, ge=0, le=1)
    method: str = ""
    sources: list[dict[str, Any]] = Field(default_factory=list)


class DraftRequestItem(_StrictModel):
    id: str
    group_id: str = ""
    source_label: str = ""
    raw_quote: str
    normalized_request: str
    search_tags: list[str] = Field(default_factory=list)
    context_refs: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0, ge=0, le=1)
    issues: list[str] = Field(default_factory=list)
    source: dict[str, Any] = Field(default_factory=dict)


class DraftReview(_StrictModel):
    status: Literal["READY", "NEEDS_REVIEW"]
    missing_fields: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ApplicationDraft(_StrictModel):
    schema_version: str = DRAFT_SCHEMA_VERSION
    fields: dict[str, EvidenceField]
    request_items: list[DraftRequestItem]
    request_structure: dict[str, Any] | None = None
    documents: list[dict[str, Any]] = Field(default_factory=list)
    case_context: dict[str, Any] = Field(default_factory=dict)
    reply_narrative: dict[str, str] = Field(default_factory=dict)
    classification: dict[str, Any] = Field(default_factory=dict)
    review: DraftReview


def _confidence(status: str) -> float:
    return {"reliable": 0.98, "review": 0.6, "missing": 0}.get(status, 0)


def _search_tags(intent: dict[str, Any]) -> list[str]:
    fields = (
        "subjects",
        "document_numbers",
        "document_names",
        "exact_phrases",
        "agencies",
        "locations",
        "time_ranges",
    )
    return list(
        dict.fromkeys(
            str(value).strip()
            for field in fields
            for value in intent.get(field) or []
            if str(value).strip()
        )
    )[:8]


def _structured_items(structure: dict[str, Any]) -> list[dict[str, Any]]:
    items = []
    for group in structure.get("groups") or []:
        group_id = str(group.get("group_id") or "")
        source_label = str(group.get("source_label") or "")
        for item in group.get("items") or []:
            raw = str(item.get("raw_quote") or "").strip()
            if not raw:
                continue
            items.append(
                {
                    "id": str(item.get("item_id") or f"draft-item-{len(items) + 1}"),
                    "group_id": group_id,
                    "source_label": source_label,
                    "raw_quote": raw,
                    "normalized_request": str(
                        item.get("normalized_request") or raw
                    ).strip(),
                    "search_tags": _search_tags(item.get("search_intent") or {}),
                    "context_refs": [
                        str(value) for value in item.get("context_refs") or []
                        if str(value)
                    ],
                    "confidence": float(item.get("confidence") or 0),
                    "issues": [str(value) for value in item.get("ambiguity") or []],
                    "source": dict(item.get("source_span") or {}),
                }
            )
    return items


def _fallback_items(content: str, purpose: str) -> list[dict[str, Any]]:
    raw_items = ingest.split_items(content, fast=True) if content else []
    return [
        {
            "id": f"draft-item-{index}",
            "raw_quote": str(item.get("text") or "").strip(),
            "normalized_request": str(item.get("text") or "").strip(),
            "search_tags": [
                str(value).strip()
                for value in item.get("keywords") or []
                if str(value).strip()
            ][:8],
            "confidence": 0.5,
            "issues": ["事项边界由 OCR 候选生成，需人工核对"],
        }
        for index, item in enumerate(raw_items, 1)
        if str(item.get("text") or "").strip()
    ]


def build(
    *,
    fields: dict[str, Any] | None,
    field_status: dict[str, str] | None,
    structure: dict[str, Any] | None,
    structure_status: str,
    errors: list[str] | tuple[str, ...] | None = None,
    present_fields: list[str] | set[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Return the only business-facing draft shape, even for partial extraction."""
    values = {
        name: str((fields or {}).get(name) or "").strip()
        for name in FIELD_NAMES
    }
    statuses = dict(field_status or {})
    structure_ready = structure_status in STRUCTURE_READY and isinstance(structure, dict)
    structured_fields = (structure or {}).get("form_fields") or {}
    for name in FIELD_NAMES:
        value = str(structured_fields.get(name) or "").strip()
        if value:
            values[name] = value
            statuses[name] = "reliable" if structure_ready else "review"

    evidence_fields = {}
    for name in FIELD_NAMES:
        value = values[name]
        status = str(statuses.get(name) or ("review" if value else "missing"))
        if status not in ("reliable", "review", "missing"):
            status = "review" if value else "missing"
        if not value:
            status = "missing"
        evidence_fields[name] = {
            "value": value,
            "raw_value": value,
            "status": status,
            "confidence": _confidence(status),
            "method": "structure" if str(
                structured_fields.get(name) or ""
            ).strip() else "ocr",
            "sources": [],
        }

    request_items = _structured_items(structure or {}) if structure_ready else []
    if not request_items:
        request_items = _fallback_items(values["content"], values["purpose"])

    present = set(present_fields or ()) | {
        name for name, value in values.items() if value
    }
    missing = [name for name in ("applicant", "content") if name not in present]
    warnings = list(dict.fromkeys(str(error) for error in errors or [] if str(error)))
    reply_narrative = dict((structure or {}).get("reply_narrative") or {})
    classification = dict((structure or {}).get("classification") or {})
    if structure_ready and not reply_narrative.get("application_statement"):
        warnings.append("NARRATIVE_PROJECTION_MISSING")
    if structure_ready and not classification.get("label"):
        warnings.append("CLASSIFICATION_MISSING")
    review_status = "READY" if structure_ready and not missing else "NEEDS_REVIEW"
    if warnings:
        review_status = "NEEDS_REVIEW"
    draft = ApplicationDraft.model_validate(
        {
            "fields": evidence_fields,
            "request_items": request_items,
            "request_structure": structure if structure_ready else None,
            "documents": list((structure or {}).get("documents") or []),
            "case_context": dict((structure or {}).get("case_context") or {}),
            "reply_narrative": reply_narrative,
            "classification": (
                intake_structure.classification_result(classification)
                if classification else {}
            ),
            "review": {
                "status": review_status,
                "missing_fields": missing,
                "warnings": warnings,
            },
        }
    )
    return draft.model_dump(mode="json")
