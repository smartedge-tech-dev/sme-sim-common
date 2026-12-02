"""Optional token authentication for the web UI / HTTP API / ``/ws`` / ``/mcp`` (1.4.0, item I).

Off unless a token is given (``--token`` or ``$SME_SIM_TOKEN``, see :func:`sme_sim_common.cli.add_common_args`);
:func:`sme_sim_common.cli.run_web` then wraps the app in :class:`TokenAuthMiddleware`. A product that serves its
app some other way can wrap it itself::

    app = TokenAuthMiddleware(app, token)

Accepted credentials: ``Authorization: Bearer <token>``, or the cookie set after a browser first opens
``/?token=<token>`` (validated, ``Set-Cookie`` HttpOnly / SameSite=Strict / Path=/, then a 302 to the same URL
without ``token``). ``GET /healthz`` stays open. HTTP failures are 401 (common JSON error shape; a browser
``GET`` asking for HTML gets a minimal token form instead, in en / ja / zh by
``Accept-Language``); WebSocket failures close with 1008. With a token set,
a WebSocket handshake whose ``Origin`` is not the same host as ``Host`` is refused (1008) too.
"""

from __future__ import annotations

import hmac
import html
import logging
import os
import re
from http.cookies import SimpleCookie
from typing import Any, Iterable, List, Optional, Tuple
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit

__all__ = ["TOKEN_ENV", "TokenAuthMiddleware", "TokenMaskFilter", "env_token", "install_access_log_filter",
           "mask_token"]

TOKEN_ENV = "SME_SIM_TOKEN"
PUBLIC_PATHS = ("/healthz",)

_TOKEN_RE = re.compile(r"((?:^|[?&;\s])token=)[^&\s\"']*")


def env_token() -> Optional[str]:
    """``$SME_SIM_TOKEN`` (``None`` when unset or empty)."""
    return os.environ.get(TOKEN_ENV) or None


def mask_token(text: str) -> str:
    """Replace the value of every ``token=`` query parameter in ``text`` with ``***``."""
    return _TOKEN_RE.sub(r"\1***", text)


class TokenMaskFilter(logging.Filter):
    """Logging filter masking ``token=...`` in the message and its args (uvicorn's access log line carries the
    full path with the query string as an arg)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str) and "token=" in record.msg:
            record.msg = mask_token(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(mask_token(a) if isinstance(a, str) and "token=" in a else a for a in record.args)
        return True


def install_access_log_filter(logger_name: str = "uvicorn.access") -> None:
    """Attach :class:`TokenMaskFilter` to ``logger_name`` (idempotent)."""
    logger = logging.getLogger(logger_name)
    if not any(isinstance(f, TokenMaskFilter) for f in logger.filters):
        logger.addFilter(TokenMaskFilter())


def _headers(scope) -> dict:
    out: dict = {}
    for k, v in scope.get("headers") or ():
        out.setdefault(k.decode("latin-1").lower(), v.decode("latin-1"))
    return out


_LOGIN_PAGE = """<!doctype html>
<html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>body{{font-family:system-ui,sans-serif;max-width:24rem;margin:15vh auto;padding:0 1rem;color:#222}}
input,button{{font:inherit;padding:.4rem .6rem}}input{{width:100%;box-sizing:border-box;margin:.5rem 0}}
.err{{color:#b00020}}</style></head>
<body><h1>{title}</h1>
<p>{intro}</p>
{error}<form method="get" action="{action}"><label for="token">{label}</label>
<input id="token" name="token" type="password" autocomplete="current-password" autofocus required>
<button type="submit">{submit}</button></form></body></html>
"""

# Token form strings, chosen by Accept-Language (same languages as the web shell: en / ja / zh).
LOGIN_STRINGS = {
    "en": {"title": "Token required",
           "intro": "This simulator was started with an access token (<code>--token</code> / <code>SME_SIM_TOKEN</code>).",
           "label": "Token", "submit": "Open", "invalid": "Invalid token."},
    "ja": {"title": "トークンが必要です",
           "intro": "このシミュレーターはアクセストークン付きで起動されています（<code>--token</code> / <code>SME_SIM_TOKEN</code>）。",
           "label": "トークン", "submit": "開く", "invalid": "トークンが正しくありません。"},
    "zh": {"title": "需要访问令牌",
           "intro": "此模拟器启动时设置了访问令牌（<code>--token</code> / <code>SME_SIM_TOKEN</code>）。",
           "label": "令牌", "submit": "打开", "invalid": "令牌无效。"},
}
_HTML_LANG = {"en": "en", "ja": "ja", "zh": "zh-CN"}


def login_lang(accept_language: str) -> str:
    """Pick ``en`` / ``ja`` / ``zh`` from an ``Accept-Language`` header (highest q first, ``en`` by default)."""
    ranked: List[Tuple[float, int, str]] = []
    for i, part in enumerate((accept_language or "").split(",")):
        tag, _, params = part.strip().partition(";")
        q = 1.0
        for param in params.split(";"):
            k, _, v = param.strip().partition("=")
            if k.strip().lower() == "q":
                try:
                    q = float(v)
                except ValueError:
                    q = 0.0
        primary = tag.strip().lower().split("-")[0]
        if primary in LOGIN_STRINGS and q > 0:
            ranked.append((-q, i, primary))
    return min(ranked)[2] if ranked else "en"


def login_page(accept_language: str, action: str, invalid: bool = False) -> str:
    """The 401 token form in the language picked by :func:`login_lang`."""
    lang = login_lang(accept_language)
    s = LOGIN_STRINGS[lang]
    error = f'<p class="err">{s["invalid"]}</p>\n' if invalid else ""
    return _LOGIN_PAGE.format(lang=_HTML_LANG[lang], title=s["title"], intro=s["intro"], label=s["label"],
                              submit=s["submit"], error=error, action=html.escape(action or "/", quote=True))


def _redirect_path(scope, path: str) -> str:
    """Percent-encoded redirect path: the raw (still encoded) request path when the server provides it, else the
    decoded ``path`` re-quoted (keeping ``/`` and ``%``-escapes that are already valid). Never emits non-ASCII."""
    raw = scope.get("raw_path")
    if raw:
        encoded = raw.decode("latin-1").split("?", 1)[0]
    else:
        encoded = quote(path, safe="/%:@!$&'()*+,;=-._~")
    return quote(scope.get("root_path", ""), safe="/%:@!$&'()*+,;=-._~") + encoded


class TokenAuthMiddleware:
    """Pure ASGI middleware requiring ``token`` on every ``http`` / ``websocket`` request except ``GET /healthz``
    (``lifespan`` passes through). ``cookie_name`` defaults to ``sme_sim_token_<port>`` (browsers share cookies
    across ports, so simulators on one host would otherwise overwrite each other's cookie)."""

    def __init__(self, app: Any, token: str, *, cookie_name: Optional[str] = None,
                 public_paths: Iterable[str] = PUBLIC_PATHS):
        if not token:
            raise ValueError("token must not be empty")
        self.app = app
        self._token = token.encode("utf-8")
        self._cookie_name = cookie_name
        self._public = tuple(public_paths)

    # -- helpers --------------------------------------------------------------------------------------------------

    def _ok(self, value: Optional[str]) -> bool:
        return value is not None and hmac.compare_digest(value.encode("utf-8"), self._token)

    def _ok_bytes(self, value: bytes) -> bool:
        return hmac.compare_digest(value, self._token)

    def cookie_name(self, scope) -> str:
        if self._cookie_name:
            return self._cookie_name
        server = scope.get("server") or (None, None)
        return f"sme_sim_token_{server[1]}" if server and server[1] else "sme_sim_token"

    def _authorized(self, scope, headers: dict) -> bool:
        auth = headers.get("authorization", "")
        if auth[:7].lower() == "bearer ":
            # _headers decodes as latin-1 (a lossless byte mapping); recover the raw bytes so a UTF-8 token matches
            try:
                raw = auth[7:].strip().encode("latin-1")
            except UnicodeEncodeError:
                raw = b""
            if raw and self._ok_bytes(raw):
                return True
        if "cookie" in headers:
            jar: SimpleCookie = SimpleCookie()
            try:
                jar.load(headers["cookie"])
            except Exception:  # malformed cookie header: treat as absent
                return False
            morsel = jar.get(self.cookie_name(scope))
            if morsel is not None and self._ok(unquote(morsel.value)):
                return True
        return False

    @staticmethod
    def _same_origin(headers: dict) -> bool:
        origin = headers.get("origin")
        if origin is None:  # non-browser client (no Origin header)
            return True
        try:
            netloc = urlsplit(origin).netloc
        except ValueError:
            return False
        return bool(netloc) and netloc.lower() == headers.get("host", "").lower()

    # -- ASGI -----------------------------------------------------------------------------------------------------

    async def __call__(self, scope, receive, send) -> None:
        kind = scope["type"]
        if kind == "http":
            await self._http(scope, receive, send)
        elif kind == "websocket":
            headers = _headers(scope)
            if self._same_origin(headers) and self._authorized(scope, headers):
                await self.app(scope, receive, send)
                return
            msg = await receive()  # websocket.connect
            if msg.get("type") == "websocket.connect":
                await send({"type": "websocket.close", "code": 1008, "reason": "authentication required"})
        else:
            await self.app(scope, receive, send)

    async def _http(self, scope, receive, send) -> None:
        method, path = scope.get("method", "GET"), scope.get("path", "")
        if path in self._public and method in ("GET", "HEAD"):
            await self.app(scope, receive, send)
            return
        headers = _headers(scope)
        query = scope.get("query_string", b"").decode("latin-1")
        pairs: List[Tuple[str, str]] = parse_qsl(query, keep_blank_values=True) if query else []
        given = [v for k, v in pairs if k == "token"]
        bad_query = False
        if given and method in ("GET", "HEAD"):
            if self._ok(given[-1]):
                rest = urlencode([(k, v) for k, v in pairs if k != "token"])
                location = _redirect_path(scope, path) + (f"?{rest}" if rest else "")
                cookie = f"{self.cookie_name(scope)}={quote(given[-1], safe='')}; HttpOnly; SameSite=Strict; Path=/"
                await self._send(send, 302, b"", "text/plain; charset=utf-8",
                                 [(b"location", location.encode("latin-1")), (b"set-cookie", cookie.encode("utf-8")),
                                  (b"cache-control", b"no-store")])
                return
            bad_query = True
        if self._authorized(scope, headers):
            await self.app(scope, receive, send)
            return
        if method == "GET" and "text/html" in headers.get("accept", ""):
            body = login_page(headers.get("accept-language", ""), path, bad_query).encode("utf-8")
            await self._send(send, 401, body, "text/html; charset=utf-8", [(b"cache-control", b"no-store")])
            return
        from .web import bad, error_response

        exc = bad(401, "invalid token" if bad_query else "authentication required (token)")
        exc.headers = {"WWW-Authenticate": "Bearer"}
        await error_response(None, exc)(scope, receive, send)

    @staticmethod
    async def _send(send, status: int, body: bytes, ctype: str, extra: List[Tuple[bytes, bytes]]) -> None:
        hdrs = [(b"content-type", ctype.encode("latin-1")), (b"content-length", str(len(body)).encode())] + extra
        await send({"type": "http.response.start", "status": status, "headers": hdrs})
        await send({"type": "http.response.body", "body": body})
