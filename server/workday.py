"""工作日历：法定节假日 + 调休上班日驱动的工作日计算。

用于依申请公开答复时限（《政府信息公开条例》第三十三条：自收到申请之日起 20 个
工作日内答复；剔除周末与法定节假日，含调休上班的周末计为工作日）。

【数据依据】国务院办公厅关于 2026 年部分节假日安排的通知（国办发明电〔2025〕7 号）。
【维护纪律】政务时限是刚性合规，节假日数据不准 = 事故。国务院办公厅每年 11 月前后
  发布次年放假安排，**每年须更新** HOLIDAYS / MAKEUP_WORKDAYS 加一年数据。
  未覆盖年份 covered_year() 返回 False，算法退化为「仅剔周末」并应由上层提示更新。

口径说明：`add_workdays` 自起始日的**次日**起算（收件当日不计入），符合行政期间
  「期间开始的当日不计入，自次日起算」的通行口径。若需改为含当日，改 add_workdays 起点即可。
"""
from datetime import date, datetime, timedelta

# 法定节假日（放假日，不计工作日）。逐年维护，来源见文件头通知。
HOLIDAYS = {
    # ===== 2026 —— 国办发明电〔2025〕7号 =====
    "2026-01-01", "2026-01-02", "2026-01-03",                              # 元旦
    "2026-02-15", "2026-02-16", "2026-02-17", "2026-02-18", "2026-02-19",  # 春节（腊月廿八—正月初七）
    "2026-02-20", "2026-02-21", "2026-02-22", "2026-02-23",
    "2026-04-04", "2026-04-05", "2026-04-06",                              # 清明
    "2026-05-01", "2026-05-02", "2026-05-03", "2026-05-04", "2026-05-05",  # 劳动节
    "2026-06-19", "2026-06-20", "2026-06-21",                              # 端午
    "2026-09-25", "2026-09-26", "2026-09-27",                              # 中秋
    "2026-10-01", "2026-10-02", "2026-10-03", "2026-10-04",                # 国庆
    "2026-10-05", "2026-10-06", "2026-10-07",
}

# 调休上班日（本是周末但需上班，计为工作日）。逐年维护。
MAKEUP_WORKDAYS = {
    # ===== 2026 —— 国办发明电〔2025〕7号 =====
    "2026-01-04", "2026-02-14", "2026-02-28", "2026-05-09", "2026-09-20", "2026-10-10",
}


def _to_date(d) -> date:
    """接受 date/datetime/'YYYY-MM-DD'（或带时分秒）→ date。"""
    if isinstance(d, datetime):
        return d.date()
    if isinstance(d, date):
        return d
    s = str(d).strip()[:10]
    return datetime.strptime(s, "%Y-%m-%d").date()


def is_workday(d) -> bool:
    """是否工作日：调休上班日优先计工作日；法定节假日不算；其余按周一~周五。"""
    d = _to_date(d)
    s = d.isoformat()
    if s in MAKEUP_WORKDAYS:
        return True
    if s in HOLIDAYS:
        return False
    return d.weekday() < 5


def covered_year(d) -> bool:
    """该日期所属年份是否已在节假日表覆盖（未覆盖→算法仅剔周末，须更新数据）。"""
    y = str(_to_date(d).year)
    return any(h.startswith(y) for h in HOLIDAYS) or any(m.startswith(y) for m in MAKEUP_WORKDAYS)


def add_workdays(start, n: int) -> date:
    """自 start 的次日起数 n 个工作日，返回第 n 个工作日的日期（收件当日不计入）。"""
    d = _to_date(start)
    cnt = 0
    while cnt < n:
        d += timedelta(days=1)
        if is_workday(d):
            cnt += 1
    return d


def workdays_between(start, end) -> int:
    """start(不含) → end(含) 之间的工作日数。
    end 晚于 start 返回正数（剩余工作日）；早于返回负数（已超期的工作日数）；相等返回 0。"""
    s, e = _to_date(start), _to_date(end)
    if s == e:
        return 0
    step = 1 if e > s else -1
    d, cnt = s, 0
    while d != e:
        d += timedelta(days=step)
        if is_workday(d):
            cnt += step
    return cnt
