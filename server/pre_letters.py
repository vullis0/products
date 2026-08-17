"""Process-document compatibility for external-feedback workflow fields."""

DOCUMENT_TYPE_TO_PRE_LETTER = {
    "第三方征求意见": "thirdparty",
    "协助查询函": "assist",
}


def from_document_type(document_type: str | None) -> str | None:
    return DOCUMENT_TYPE_TO_PRE_LETTER.get((document_type or "").strip())


def normalize(pre_letter: str | None, document_type: str | None) -> str | None:
    return (pre_letter or "").strip() or from_document_type(document_type)


def clear_unconfirmed_assist_suggestion(
    conn, case_id: str, item_no: int
) -> str | None:
    """清理旧版 AI 自动建议；保留人工选择、已发出和已有回函的协助函。"""
    conn.execute(
        "UPDATE case_items SET pre_letter=NULL "
        "WHERE case_id=? AND no=? AND pre_letter='assist' "
        "AND pre_letter_ok IS NULL AND COALESCE(pre_letter_sent,0)=0 "
        "AND COALESCE(pre_letter_reply,'')=''",
        (case_id, item_no),
    )
    row = conn.execute(
        "SELECT pre_letter FROM case_items WHERE case_id=? AND no=?",
        (case_id, item_no),
    ).fetchone()
    return row["pre_letter"] if row else None


def backfill(conn, case_id: str | None = None) -> int:
    """Persist missing compatibility projections; caller owns the transaction."""
    updated = 0
    for document_type, pre_letter in DOCUMENT_TYPE_TO_PRE_LETTER.items():
        sql = (
            "UPDATE case_items SET pre_letter=? "
            "WHERE type=? AND (pre_letter IS NULL OR pre_letter='')"
        )
        params: tuple = (pre_letter, document_type)
        if case_id is not None:
            sql += " AND case_id=?"
            params += (case_id,)
        updated += conn.execute(sql, params).rowcount
    sql = (
        "UPDATE case_items SET pre_letter_ok=1 "
        "WHERE pre_letter='thirdparty' AND type='第三方征求意见' "
        "AND COALESCE(pre_letter_ok,-1)<>1 "
        "AND COALESCE(pre_letter_sent,0)=0 AND COALESCE(pre_letter_reply,'')=''"
    )
    params = ()
    if case_id is not None:
        sql += " AND case_id=?"
        params = (case_id,)
    updated += conn.execute(sql, params).rowcount
    return updated
