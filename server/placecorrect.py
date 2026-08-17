"""OCR 后处理：本县地名/专名确定性纠错。

背景：RapidOCR 用的 mobile 识别模型对「戬」这类笔画繁复、低频的字判别力弱，
会把「戬州村」误识别成形近字（戬→戢/戡/晋）或漏识别。字典能表达该字 ≠ 模型能认准。
本模块用**本县地名词典**（place_names，权威封闭集）对识别结果做确定性校正——
以识别模型输出为主、词典为辅，透明可见、可人工改回，绝不造假、绝不动非地名正文。

策略（极保守，宁漏勿误纠）：
- 出现词典中明确的「父级乡镇 + 下属地名」时，先按完整行政层级匹配；仅当父级
  完全一致、下属地名与词典唯一相差一次单字增删改时才校正；
- 只在「XX村 / XX社区 / XX乡 / XX镇」这类地名模式上做校正，其余原文一字不改；
- 以后缀（村/社区/乡/镇）为锚，按词典里该后缀的**已知字数**回取候选串：
  · 候选恰好等于某词典项 → 识别正确，不动；
  · 候选不在词典、但存在**唯一**一个「同后缀、同字数、仅一个字不同」的词典项 → 校正
    （歧义——多个并列——则保守不动，避免猜错）；
- 匹配用汉明距离==1（同长度恰错一字），最贴合「OCR 单字误识别」，不引入拼音依赖；
- 普通地名校正仍要求等长；层级匹配允许补回 OCR 漏字，并同步调整版面字符区间。
"""
from __future__ import annotations

import copy
import re
import threading

from . import db

_SUFFIX_RE = re.compile(r"社区|村|乡|镇")

_CACHE: dict | None = None
_LOCK = threading.Lock()


def _suffix(name: str) -> str:
    return "社区" if name.endswith("社区") else name[-1]


def _load(conn=None) -> dict:
    """加载本县地名词典到内存（缓存）。地名基本不变，进程内缓存一次即可。
    返回 {names:set, town:{name:town}, bucket:{(suffix,len):[name]}, lens:{suffix:[len降序]}}。"""
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    with _LOCK:
        if _CACHE is not None:
            return _CACHE
        names, town, bucket = set(), {}, {}
        try:
            c = conn or db.get_conn()
            for r in c.execute("SELECT name, town FROM place_names").fetchall():
                nm = r["name"]
                if not nm:
                    continue
                names.add(nm)
                town[nm] = r["town"] or ""
                bucket.setdefault((_suffix(nm), len(nm)), []).append(nm)
        except Exception as e:
            print(f"[placecorrect] 词典加载失败（跳过纠错）: {e}")
        lens: dict = {}
        for (suf, ln) in bucket:
            lens.setdefault(suf, []).append(ln)
        for suf in lens:
            lens[suf].sort(reverse=True)   # 长度优先长的，避免短候选先命中截断
        _CACHE = {"names": names, "town": town, "bucket": bucket, "lens": lens}
        return _CACHE


def reload():
    """词典增补后调用，下次 correct 重新加载。"""
    global _CACHE
    _CACHE = None


def _hamming1(a: str, b: str) -> bool:
    """同长度且恰好一个字符不同（汉明距离==1）。"""
    if len(a) != len(b):
        return False
    diff = sum(1 for x, y in zip(a, b) if x != y)
    return diff == 1


def _one_edit_apart(a: str, b: str) -> bool:
    """Return whether two strings differ by exactly one insertion, deletion or substitution."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return _hamming1(a, b)
    short, long = (a, b) if len(a) < len(b) else (b, a)
    i = j = edits = 0
    while i < len(short) and j < len(long):
        if short[i] == long[j]:
            i += 1
            j += 1
            continue
        edits += 1
        if edits > 1:
            return False
        j += 1
    return edits + (len(long) - j) == 1


def _hierarchy_hit(
    text: str,
    *,
    suffix: str,
    end: int,
    names: set[str],
    town: dict[str, str],
) -> tuple[int, int, str, str, str] | None:
    """Find one unambiguous parent-town + child-place correction ending at ``end``."""
    hits: set[tuple[int, int, str, str, str]] = set()
    for fixed_name in names:
        parent = town.get(fixed_name, "")
        if not parent or not fixed_name.endswith(suffix):
            continue
        for observed_len in (len(fixed_name) - 1, len(fixed_name), len(fixed_name) + 1):
            if observed_len <= 0:
                continue
            start = end - len(parent) - observed_len
            if start < 0:
                continue
            candidate = text[start:end]
            if not candidate.startswith(parent):
                continue
            observed_name = candidate[len(parent):]
            if observed_name == fixed_name:
                return None
            if _one_edit_apart(observed_name, fixed_name):
                hits.add((start, end, candidate, parent + fixed_name, parent))
    return next(iter(hits)) if len(hits) == 1 else None


def _replace_edits(text: str, edits: list[tuple[int, int, str]]) -> str:
    corrected = text
    for start, end, replacement in sorted(edits, reverse=True):
        corrected = corrected[:start] + replacement + corrected[end:]
    return corrected


def _map_offset(offset: int, edits: list[tuple[int, int, str]]) -> int:
    shift = 0
    for start, end, replacement in sorted(edits):
        if offset <= start:
            break
        if offset >= end:
            shift += len(replacement) - (end - start)
            continue
        return start + shift + min(offset - start, len(replacement))
    return offset + shift


def correct(text: str, conn=None) -> dict:
    """对 OCR 文本做本县地名确定性纠错。返回 {text, corrections}。
    corrections: [{before, after, town, source}]。容错——任何异常都原样返回原文。"""
    if not text:
        return {"text": text, "corrections": []}
    try:
        dic = _load(conn)
        names, bucket, town, lens = dic["names"], dic["bucket"], dic["town"], dic["lens"]
        if not names:
            return {"text": text, "corrections": []}
        edits: list[tuple[int, int, str]] = []
        corrections: list[dict] = []
        used = [False] * len(text)     # 已被某次校正覆盖的位置，不再参与后续候选

        for m in _SUFFIX_RE.finditer(text):
            suf, e = m.group(0), m.end()        # e=后缀结束(不含)
            hierarchy = _hierarchy_hit(
                text, suffix=suf, end=e, names=names, town=town,
            )
            if hierarchy is not None:
                s0, e0, before, fixed, parent = hierarchy
                if not any(used[s0:e0]):
                    edits.append((s0, e0, fixed))
                    for j in range(s0, e0):
                        used[j] = True
                    corrections.append({
                        "before": before,
                        "after": fixed,
                        "town": parent,
                        "source": "本县区划校正",
                        "start": s0,
                        "end": e0,
                    })
                    continue
            # 按该后缀的已知字数回取候选：先看是否已是正确词典项
            exact = False
            for L in lens.get(suf, []):
                if L > e:
                    continue
                cand = text[e - L:e]
                if cand in names:
                    exact = True
                    break
            if exact:
                continue
            # 非词典项 → 尝试唯一「同后缀同字数汉明距离1」校正
            for L in lens.get(suf, []):
                s0 = e - L
                if s0 < 0 or any(used[s0:e]):
                    continue
                cand = text[s0:e]
                hits = [nm for nm in bucket.get((suf, L), []) if _hamming1(cand, nm)]
                if len(hits) == 1:
                    fixed = hits[0]
                    edits.append((s0, e, fixed))
                    for j in range(s0, e):
                        used[j] = True
                    corrections.append({"before": cand, "after": fixed,
                                        "town": town.get(fixed, ""), "source": "本县区划校正",
                                        "start": s0, "end": e})
                    break
        return {"text": _replace_edits(text, edits), "corrections": corrections}
    except Exception as e:
        print(f"[placecorrect] 纠错异常（原文透传）: {e}")
        return {"text": text, "corrections": []}


def correct_layout(layout: dict, conn=None) -> dict:
    """Correct text while preserving boxes and global character spans."""
    source = str((layout or {}).get("text") or "")
    result = correct(source, conn=conn)
    corrected = result["text"]
    if not result["corrections"]:
        return {"text": source, "layout": layout, "corrections": []}
    updated = copy.deepcopy(layout)
    updated["text"] = corrected
    edits = [
        (int(item["start"]), int(item["end"]), str(item["after"]))
        for item in result["corrections"]
    ]
    for page in updated.get("pages") or []:
        source_page_start = int(page.get("start", 0))
        source_page_end = int(page.get("end", source_page_start))
        page_start = _map_offset(source_page_start, edits)
        page_end = _map_offset(source_page_end, edits)
        page["start"] = page_start
        page["end"] = page_end
        page["text"] = corrected[page_start:page_end]
        for line in page.get("lines") or []:
            source_line_start = int(line.get("start", 0))
            source_line_end = int(line.get("end", source_line_start))
            start = _map_offset(source_line_start, edits)
            end = _map_offset(source_line_end, edits)
            line["start"] = start
            line["end"] = end
            line["text"] = corrected[start:end]
    return {
        "text": corrected,
        "layout": updated,
        "corrections": result["corrections"],
    }
