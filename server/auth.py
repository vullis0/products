"""账号鉴权：密码哈希 + 服务端会话。
零外部依赖（贴 db.py 风格）：密码用 stdlib pbkdf2_hmac 加盐；会话用不透明 token 存 sessions 表，
可服务端强制下线、可审计。信创环境二期可把 pbkdf2 换 SM3、把 sessions 迁国产库，接口不变。
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta

_ITER = 200_000            # pbkdf2 迭代次数
_FMT = "%Y-%m-%d %H:%M:%S"  # 与 sqlite datetime('now','localtime') 一致，字符串比较即时序比较


def hash_password(pw: str, salt: str | None = None) -> tuple[str, str]:
    """返回 (hash_hex, salt)。salt 缺省随机生成，每账号独立。"""
    if salt is None:
        salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt.encode("utf-8"), _ITER).hex()
    return h, salt


def verify_password(pw: str, salt: str | None, expected_hash: str | None) -> bool:
    if not salt or not expected_hash:
        return False
    h, _ = hash_password(pw, salt)
    return secrets.compare_digest(h, expected_hash)


# ---------------- 会话 ----------------
def create_session(conn, user: dict, ttl_hours: int = 12, ua: str = "") -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    expires = (datetime.now() + timedelta(hours=ttl_hours)).strftime(_FMT)
    conn.execute(
        "INSERT INTO sessions(token,username,name,role,org,expires_at,ua) VALUES(?,?,?,?,?,?,?)",
        (token, user.get("username"), user.get("name"), user.get("role"), user.get("org"), expires, ua))
    conn.commit()
    return token, expires


def get_session(conn, token: str | None) -> dict | None:
    """返回会话 dict；无效/过期返回 None（过期会顺手清理）。"""
    if not token:
        return None
    r = conn.execute("SELECT * FROM sessions WHERE token=?", (token,)).fetchone()
    if not r:
        return None
    if r["expires_at"] and r["expires_at"] < datetime.now().strftime(_FMT):
        conn.execute("DELETE FROM sessions WHERE token=?", (token,))
        conn.commit()
        return None
    return dict(r)


def delete_session(conn, token: str | None) -> None:
    if token:
        conn.execute("DELETE FROM sessions WHERE token=?", (token,))
        conn.commit()


def token_from_request(request) -> str | None:
    """Cookie ts_session 优先，其次 Authorization: Bearer。"""
    tok = request.cookies.get("ts_session")
    if tok:
        return tok
    authz = request.headers.get("authorization") or ""
    if authz.lower().startswith("bearer "):
        return authz[7:].strip()
    return None
