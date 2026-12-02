"""Web helpers shared by the simulators: mounting the common static assets and the product's own static
directory, turning exceptions into HTTP errors, and the standard app (:func:`make_base_app`, design §7.2 / §8.2.1).

``make_base_app`` generalises sme-modbus-sim 085fe59 ``web.py`` (``create_app``: config / xlsx / templates /
device CRUD routes, ``/ws`` snapshot + seq dedup) and sme-bac-sim v0.4.0 ``web.py`` (missing-static fallback).
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any, List, Optional, Union

from pydantic import BaseModel, ValidationError
from starlette.exceptions import HTTPException
from starlette.staticfiles import StaticFiles

__all__ = ["SaveTracker", "COMMON_PREFIX", "STATIC_DIR", "VERSION_TOKEN", "FEATURES", "MAX_IMPORT_BYTES", "mount_common", "mount_product_static",
           "bad", "error_response", "make_base_app"]

#: URL prefix of the shared assets. Deliberately not nested under the product's ``/static`` (Starlette matches
#: mounts in registration order, so a nested path would be swallowed by the product mount).
COMMON_PREFIX = "/sme-sim-common"
#: On-disk location of the shared assets (shell/, brand/, vendor/, i18n/).
STATIC_DIR = Path(__file__).resolve().parent / "static"
#: Literal token in the product's ``index.html`` replaced by the sme-sim-common version when ``GET /`` is served
#: (``?v=`` cache busting of the shared assets and shell.js ``data-common-version``).
VERSION_TOKEN = "__SME_SIM_COMMON_VERSION__"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
#: Optional standard route groups of :func:`make_base_app`.
FEATURES = ("xlsx", "templates", "devices", "simulation", "undo")
#: Default cap on the request body of ``POST /api/config/import`` (all parts together), in bytes.
MAX_IMPORT_BYTES = 10 * 1024 * 1024


def mount_common(app, prefix: str = COMMON_PREFIX) -> None:
    """Serve the package's ``static/`` (shell, brand, vendor, common i18n) under ``prefix``."""
    app.mount(prefix, StaticFiles(packages=[("sme_sim_common", "static")]), name="sme-sim-common")


def mount_product_static(app, static_dir: Union[str, Path], path: str = "/static", name: str = "static") -> bool:
    """Mount the product's static directory if it exists (a source checkout without a built UI still serves the
    API). Returns whether it was mounted."""
    d = Path(static_dir)
    if not d.is_dir():
        return False
    app.mount(path, StaticFiles(directory=d), name=name)
    return True


def bad(status: int, msg: Union[str, BaseException], *, errors: Optional[List[Any]] = None) -> HTTPException:
    """Build an ``HTTPException`` (``raise bad(400, e)``). A pydantic ``ValidationError`` becomes a compact
    ``"loc: message; ..."`` text without the ``Value error, `` prefix; other exceptions use ``str(e)``.
    With ``errors`` the detail is ``{"message": ..., "errors": [str, ...], "error_details": [{sheet, row?,
    column?, message, path?, line?}, ...]}`` (import row errors; see :func:`sme_sim_common.xlsx.error_details`)."""
    if errors is not None:
        from .xlsx import error_details

        return HTTPException(status_code=status, detail={"message": str(msg), "errors": [str(m) for m in errors],
                                                         "error_details": error_details(errors)})
    if isinstance(msg, ValidationError):
        parts = []
        for err in msg.errors():
            loc, text = ".".join(str(x) for x in err["loc"]), str(err["msg"]).removeprefix("Value error, ")
            parts.append(f"{loc}: {text}" if loc else text)
        detail = "; ".join(parts)
    else:
        detail = str(msg)
    return HTTPException(status_code=status, detail=detail)


def error_response(request, exc: HTTPException):
    """JSON body for an ``HTTPException``: ``{"detail": ..., "error": message}``. ``detail`` keeps the FastAPI
    shape the existing UIs read; ``error`` is the design §7.2 field. When the detail carries ``errors``
    (``bad(..., errors=[...])``) they and ``error_details`` are also put at the top level (``{"errors": [...],
    "error_details": [...]}``). An exception carrying ``import_errors`` (a failing import hook) keeps its string
    ``detail`` and gets the same two top-level fields."""
    from starlette.responses import JSONResponse, Response

    if exc.status_code in (204, 304):
        return Response(status_code=exc.status_code, headers=exc.headers)
    detail = exc.detail
    msg = detail.get("message", "") if isinstance(detail, dict) else str(detail)
    body = {"detail": detail, "error": msg}
    if isinstance(detail, dict) and "errors" in detail:
        body["errors"] = detail["errors"]
        if "error_details" in detail:
            body["error_details"] = detail["error_details"]
    extra = getattr(exc, "import_errors", None)
    if extra is not None and "errors" not in body:
        from .xlsx import error_details

        body["errors"] = [str(m) for m in extra]
        body["error_details"] = error_details(extra)
    return JSONResponse(body, status_code=exc.status_code, headers=exc.headers)


class SaveTracker:
    """Pure ASGI middleware: a 2xx ``POST /api/config/save`` calls ``engine.mark_saved()``, whoever implements
    the route (the common one or a product's replacement), so the unsaved-changes flag always clears. Skipped
    when ``config_text`` changed while the save ran (the written text is no longer the running one) or the
    engine has no ``mark_saved``. ``make_base_app`` installs it; ``mark_saved`` must be idempotent."""

    path = "/api/config/save"

    def __init__(self, app: Any, engine: Any) -> None:
        self.app = app
        self.engine = engine

    async def __call__(self, scope, receive, send) -> None:
        mark = getattr(self.engine, "mark_saved", None)
        if (mark is None or scope["type"] != "http" or scope.get("method") != "POST"
                or scope.get("path") != self.path):
            await self.app(scope, receive, send)
            return
        text = getattr(self.engine, "config_text", None)  # the text the route is about to write
        status: dict = {}

        async def send_status(msg) -> None:
            if msg["type"] == "http.response.start":
                status["code"] = msg["status"]
            await send(msg)

        await self.app(scope, receive, send_status)
        if 200 <= status.get("code", 0) < 300 and getattr(self.engine, "config_text", None) == text:
            mark()


def _same_yaml(a: str, b: str) -> bool:
    """Both texts parse to the same YAML data (False when either does not parse)."""
    import yaml
    try:
        return yaml.safe_load(a) == yaml.safe_load(b)
    except yaml.YAMLError:
        return False


def _list_item_model(model_cls, attr: str):
    """The pydantic item model of ``model_cls.<attr>: List[Item]`` (``Optional`` unwrapped), or ``None``."""
    from typing import get_args

    from pydantic import BaseModel

    f = getattr(model_cls, "model_fields", {}).get(attr)
    stack = [f.annotation] if f is not None else []
    while stack:
        t = stack.pop()
        if isinstance(t, type) and issubclass(t, BaseModel):
            return t
        stack.extend(get_args(t))
    return None


def _key_type(item_model, attr: str) -> type:
    """``int`` or ``str``: the type of the device key field ``attr`` of ``item_model`` (``Optional`` unwrapped;
    ``str`` when unknown)."""
    from typing import get_args

    f = getattr(item_model, "model_fields", {}).get(attr) if item_model is not None else None
    stack = [f.annotation] if f is not None else []
    while stack:
        t = stack.pop()
        if t is int or t is str:
            return t
        stack.extend(get_args(t))
    return str


def _no_data(text: str) -> bool:
    """``True`` for a config text without data: empty, blanks or comments only (YAML ``null``). A syntax error is
    left to the parser, which reports it with its line."""
    import yaml
    if not text.strip():
        return True
    try:
        return yaml.safe_load(text) is None
    except yaml.YAMLError:
        return False


def _import_location(detail: Any, found: Any) -> None:
    """Put a product's location of an import error (#39, #55) into the :class:`~sme_sim_common.xlsx.RowError`
    ``detail``. Accepted: ``None`` / falsy (nothing found), ``(row, column)``, ``(sheet, row, column)`` or a dict
    with any of ``sheet`` / ``row`` / ``column`` (``col`` is taken for ``column``); ``None`` values are left out.
    ``sheet`` replaces the uploaded file name (e.g. the Excel sheet the row is on); anything else is ignored."""
    if not found:
        return
    if isinstance(found, dict):
        loc = {"sheet": found.get("sheet"), "row": found.get("row"),
               "column": found.get("column", found.get("col"))}
    elif isinstance(found, (tuple, list)) and len(found) in (2, 3):
        loc = dict(zip(("sheet", "row", "column")[3 - len(found):], found))
    else:
        return
    if loc.get("sheet") is not None:
        detail.sheet = str(loc["sheet"])
    if loc.get("row") is not None:
        detail.row = loc["row"]
    if loc.get("column") is not None:
        detail.column = loc["column"]


def _accepts_kw(fn, name: str) -> bool:
    """Whether ``fn`` takes the keyword argument ``name`` (by name or through ``**kwargs``)."""
    import inspect

    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):  # builtins / C callables without a signature
        return False
    return any(p.kind is p.VAR_KEYWORD or (p.name == name and p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY))
               for p in params)


async def _call(fn, *args, **kwargs):
    """Call a product hook; sync or async."""
    import inspect

    res = fn(*args, **kwargs)
    if inspect.isawaitable(res):
        res = await res
    return res


def make_base_app(engine, *, config_path: Optional[Union[str, Path]] = None,
                  static_dir: Optional[Union[str, Path]] = None, product_routers=(),
                  features: Optional[dict] = None, title: str = "SME Sim", version: Optional[str] = None,
                  config_model: Optional[type] = None, xlsx=None, templates=None,
                  devices_attr: str = "devices", device_key: str = "name", device_model: Optional[type] = None,
                  duplicate_hook=None, manage_engine: bool = True, key_type: Optional[type] = None,
                  create_hook=None, simulation_hook=None, import_hooks: Optional[dict] = None, import_locate=None,
                  max_import_bytes: int = MAX_IMPORT_BYTES, device_capture_hook=None, device_restore_hook=None,
                  undo_store=None, behavior_schema: Optional[list] = None, behavior_targets_hook=None,
                  behavior_apply_hook=None, behavior_validate_hook=None, config_errors: Optional[dict] = None):
    """FastAPI app with the standard routes; the product adds its protocol routes through ``product_routers``
    (FastAPI ``APIRouter`` objects, Starlette ``Router`` objects, or plain route objects; matched before the mounts).
    Their routes are flattened into ``app.routes`` (FastAPI ``APIRoute`` objects, dependency injection intact).

    ``engine`` follows :class:`sme_sim_common.engine.EngineProtocol`. Always present: ``GET /``, ``/static``
    (when ``static_dir`` exists), ``/sme-sim-common``, ``GET /healthz`` (liveness probe, ``{"status": "ok"}``),
    ``GET /api/version``, ``GET /api/state``,
    ``GET|PUT /api/config`` (YAML text), ``POST /api/config/save`` (``engine.config_text`` written atomically),
    ``WS /ws``. Per feature:

    * ``xlsx`` (needs ``xlsx=XlsxSchema``): ``GET /api/config/xlsx``, ``GET /api/config/xlsx-template``,
      ``POST /api/config/import`` (multipart field ``file``). ``import_hooks`` maps file extensions
      (``".csv"``, ``".yaml"`` ...) to ``hook(engine, files: dict[filename, bytes]) -> (config | None, messages)``
      or ``(config, messages, config_text)`` or ``(config, messages, config_text | None, locate)`` (sync or async;
      ``locate(located_error)`` locates an apply error of THIS import, #55, see below); the extension of the first ``file`` part picks the
      hook and every ``file`` part is passed. ``config`` ``None`` = ``messages`` are errors (400).
      Responses: success ``{"ok": true, "warnings": [str], "warning_details"?: [...]}`` (details only when
      there are warnings); failure 400 with ``errors: [str]`` and ``error_details: [{sheet, row?, column?,
      message, path?, line?}]`` (also when a hook raises; then ``detail`` stays the plain message text). Other files go
      to ``xlsx``. ``import_locate(filename, located_error)`` (optional) maps an error of an imported
      configuration that cannot be applied (a :class:`~sme_sim_common.config_errors.LocatedError` with ``path`` /
      ``line``) to ``(row, column)`` / ``(sheet, row, column)`` / ``{sheet?, row?, column?}`` of the uploaded
      file, or ``None``; it fills those fields of that ``error_details`` item (``sheet`` replaces the file name);
      without it the engine's ``locate_import_error`` method is used when it has one
      (:meth:`~sme_sim_common.engine.BaseEngine.locate_import_error`). Either gets ``content={filename: bytes}``
      (this upload) when it accepts that keyword (#55). A ``locate`` returned by the import hook (4th item) is
      asked first: it belongs to one request, so concurrent imports never share a mapping. ``POST /api/config/import`` exists when ``xlsx`` is on or ``import_hooks`` is given. A request
      body larger than ``max_import_bytes`` (default :data:`MAX_IMPORT_BYTES`) is refused with 413 before it is
      parsed.
    * ``templates`` (needs ``templates=TemplateRegistry``): ``GET /api/templates``, ``POST /api/templates/reload``,
      ``POST /api/templates/from-device/{device}``
    * ``devices`` (a device = one item of the config's top-level list ``devices_attr``, identified by
      ``device_key``): ``POST /api/devices``, ``POST /api/devices/{name}/duplicate``, ``DELETE /api/devices/{name}``,
      ``GET|PUT /api/devices/{name}/config``. Edits re-dump the config (``exclude_unset``; comments are lost) and
      reload it. The ``{name}`` path parameter is converted to ``key_type`` (default: the type of the
      ``device_key`` field of the device model, ``int`` or ``str``). ``create_hook(engine, body: dict) -> dict``
      completes a new device before validation (e.g. a free key). ``duplicate_hook(engine, dev: dict, new_key,
      body: dict) -> dict`` adjusts the copy (e.g. a free Modbus unit id) and may change its key; it runs before
      the "key already exists" check. Without a hook the copy's key is ``body["name"]`` (or ``body[device_key]``)
      or, for ``str`` keys, ``{key}_copy`` / ``{key}_copy2`` ..., for ``int`` keys the largest key + 1. A hook that
      accepts a ``src_key`` keyword (or ``**kwargs``) also gets the source device's key: ``duplicate_hook(engine,
      dev, new_key, body, *, src_key)``; ``dev`` is a fresh copy (the source's dump with the new key), the source
      device itself is never passed. Unknown devices are 404 ``unknown device <key>`` (``int`` keys unquoted).
      Responses carry the key as ``name``.
    * ``simulation`` (engine has ``set_running``): ``POST /api/simulation`` ``{"running", "time_scale"}``.
      ``simulation_hook(engine, rest: dict) -> dict | None`` (sync or async) receives the other fields after
      ``running`` / ``time_scale`` were applied (``set_running`` is then skipped when neither is given); a dict
      result is merged into the response.
    * ``undo`` (always available, see :mod:`sme_sim_common.undo`): ``POST /api/undo/{token}`` runs a stored
      entry: 200 ``{"ok": true, "runtime_restored": bool}``, 404 unknown / used / expired token, 409 the entry no
      longer applies (the token is spent). Any other failure (e.g. 400, the restored config does not apply) keeps
      the token, so the undo can be retried after fixing the cause (#44). ``DELETE /api/devices/{name}`` answers ``{"ok": true, "undo": token}``; the undo
      puts the device back at its old list position (409 when its key is taken again). A successful import
      answers ``undo`` too; its undo restores the configuration text from before the import (unmasked, comments
      kept) and reloads it; it is 409 once ``engine.config_text`` changed after the import (run / pause and the
      time scale do not count). A reload resets run-time state: ``device_capture_hook(engine, key) -> state``
      (called before a device is deleted) and ``device_restore_hook(engine, key, state)`` (called after the undo
      reload; sync or async) let the product put it back, then ``runtime_restored`` is true. Responses never carry
      the device or configuration content. ``undo_store`` (an :class:`~sme_sim_common.undo.UndoStore`) lets the
      product share the store and register its own entries; it is ``app.state.undo`` (``None`` when off).
      When a ``product_routers`` route is already ``POST /api/undo/{token}`` the product owns undo: common's undo
      is off as with ``features={"undo": False}`` (no route, no ``undo`` field in DELETE / import answers,
      ``app.state.undo`` is ``None``, ``app.state.features["undo"]`` is false).
    * behaviors (always): ``GET /api/behaviors`` answers ``{"types": schema, "editable": bool}``; ``schema`` is
      ``behavior_schema`` (default :data:`sme_sim_common.behaviors.BEHAVIOR_SCHEMA`: ``[{type, params: [{name,
      kind, default, required, min, max, choices, path}]}]``), ``editable`` is true when the product gave
      ``behavior_apply_hook`` (the shell behavior editor only works then). With ``behavior_apply_hook``:
      ``PUT /api/devices/{device}/points/{point}/behavior`` with ``{"behavior": spec | null}`` or ``{"yaml": text}``
      (null / ``{}`` / type ``none`` = remove the behavior). The spec is checked by
      :func:`~sme_sim_common.behaviors.validate_behavior` against the schema, then by
      ``behavior_validate_hook(engine, key, point, spec) -> spec | None`` (optional; raise ``ValueError`` to
      reject, return a replacement spec or ``None`` to keep it), then ``behavior_apply_hook(engine, key, point,
      spec) -> dict | None`` writes it (product's lock, config, log; ``KeyError`` = 404, other errors = 400) and
      a dict result is merged into ``{"ok": true, "behavior": spec}``. ``key`` is the device key (typed as for
      the device routes, 404 when unknown). ``behavior_targets_hook(engine, key) -> [point, ...]`` (optional)
      names the points that take a behavior: other points are 404 and ``GET /api/devices/{device}/behavior-targets``
      answers ``{"points": [...]}``. An item may also be a dict ``{"point": name, "behavior_kinds": [type, ...],
      "editable": bool, "reason": str}`` (all keys but ``point`` optional): ``behavior_kinds`` limits the types the
      PUT accepts for that point (``none`` / removal is always allowed; other types are 400 naming the allowed
      ones), ``"editable": false`` lists a point that exists but cannot take a behavior (PUT is 409 with
      ``reason`` as ``detail``; it is left out of ``points``). When any item is a dict the GET answer also has
      ``"targets": [{"point", "editable", "behavior_kinds"?, "reason"?}, ...]`` for every listed point (the shell
      behavior editor reads it); plain string lists answer as before. Like the apply hook, a targets hook raising
      ``KeyError`` (the device is gone, e.g. deleted meanwhile) answers 404 and any other error 400, on both the
      GET and the PUT (#45). A ``product_routers`` route with the same method and path as one of these
      (sme-bacnet-sim 0.6.0 has its own ``GET /api/behaviors``) wins: common's is then not registered.

    ``features`` maps a feature name to ``False`` to switch it off (default: on when its dependency is given).
    ``config_model`` defaults to ``type(engine.config)``, ``config_path`` to ``engine.config_path``.
    ``GET /`` serves ``static_dir/index.html`` with :data:`VERSION_TOKEN` replaced by the common version.
    Config edit lock (#42): ``PUT /api/config``, ``POST /api/config/save`` / ``/api/config/import`` /
    ``/api/simulation``, the device create / duplicate / delete / config PUT routes, ``POST /api/undo/{token}`` and
    the behavior PUT run under ``engine.config_lock`` (:class:`~sme_sim_common.engine.ConfigEditLock`, also
    ``app.state.config_lock``; engines that are not a ``BaseEngine`` get one), so concurrent edits are serialized.
    A product route that reads the config, changes it and reloads holds the same lock (``async with
    engine.config_lock:``); it is reentrant within a task, so hooks and undo entries called under it may take it.

    Errors are ``bad()`` exceptions rendered by :func:`error_response`. A ``PUT /api/config`` /
    ``PUT /api/devices/{device}/config`` body that does not parse or validate answers 400 with located errors
    (:func:`sme_sim_common.config_errors.config_put_error`: ``detail`` / ``error`` one string, plus ``errors`` and
    ``error_details`` with ``path`` / ``line``); ``config_errors`` (``{"locate": fn, "hints": fn, "extra": fn,
    "item_keys": (...)}``, optional) is passed to :func:`~sme_sim_common.config_errors.locate_errors`. An error
    raised by ``engine.reload`` for a ``PUT /api/config`` text is located the same way when it can be (#53).
    """
    import asyncio
    import json
    from contextlib import asynccontextmanager

    import yaml
    from fastapi import FastAPI
    from starlette.datastructures import UploadFile
    from starlette.requests import Request
    from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
    from starlette.routing import Route, WebSocketRoute
    from starlette.websockets import WebSocket, WebSocketDisconnect

    from . import __version__ as common_version
    from .config import atomic_write_text, parse_text, write_config_text
    from .config import ConfigTextError, load_yaml
    from .config_errors import config_put_error, locate_errors
    from .engine import engine_config_lock
    from .undo import UndoConflict, UndoStore
    from .xlsx import RowError, RowMessage, XlsxUnavailable, error_details, pydantic_errors
    from .config import _as_json_text
    from .engine import clock_as_written, deliberate_clock_keys
    from .yaml_merge import config_data, merge_yaml_text

    def hook_errors(e: BaseException, filename: str) -> list:
        """Structured ``errors`` for an exception raised by an import hook (YAML / JSON / EDE parse errors)."""
        if isinstance(e, ValidationError):
            return pydantic_errors(e, filename)
        mark = getattr(e, "problem_mark", None)
        if isinstance(e, yaml.YAMLError) and mark is not None:
            return [RowMessage(str(e), RowError(sheet=filename, line=mark.line + 1,
                                                message=str(getattr(e, "problem", None) or e)))]
        return [RowMessage(str(e), RowError(sheet=filename, message=str(e)))]

    model_cls = config_model or type(engine.config)
    error_hooks = dict(config_errors or {})

    def text_error(e: BaseException, text: str, model: Optional[type]) -> HTTPException:
        """400 with located errors (#23) for a YAML syntax / validation error of a config text."""
        if isinstance(e, (yaml.YAMLError, ValidationError, ConfigTextError)):
            return config_put_error(e, text, **{"model": model, **error_hooks})
        return bad(400, e)

    def apply_errors(e: BaseException, filename: str, text: Optional[str], cfg: Any,
                     hook_locate: Any = None, uploads: Optional[dict] = None) -> list:
        """Structured errors of an imported configuration that cannot be applied (#39): located in the imported
        text (lines only when the importer returned the text), ``sheet`` = the uploaded file name, ``sheet`` /
        ``row`` / ``column`` from the product when it finds them (#55): first the ``locate`` the import hook
        returned for this import (``hook_locate(located_error)``), else ``import_locate(filename, located_error)``
        / ``engine.locate_import_error``, which also get ``content=`` (``{filename: bytes}`` of this upload) when
        they accept it. See :func:`_import_location` for the accepted results."""
        try:
            src = text if text is not None else regen_text(cfg)
        except Exception:  # noqa: BLE001 - best effort: no text, paths from the data only
            src = None
        located = locate_errors(e, src, **{"model": model_cls, **error_hooks})
        out = []
        for x in located:
            if text is None:
                x.line = x.column = None  # a regenerated text: its lines are not lines of the upload
            detail = x.to_row_error(filename)
            found = None
            try:  # a failing hook must not hide the error itself
                if callable(hook_locate):
                    found = hook_locate(x)
                if not found and locate_import is not None:
                    kw = {"content": dict(uploads or {})} if _accepts_kw(locate_import, "content") else {}
                    found = locate_import(filename, x, **kw)
            except Exception:  # noqa: BLE001
                found = None
            _import_location(detail, found)
            out.append(RowMessage(f"{filename}: {x.text()}", detail))
        return out

    # #39: the import_locate parameter, else the engine's own locate_import_error (BaseEngine product interface)
    locate_import = import_locate if import_locate is not None else getattr(engine, "locate_import_error", None)
    if not callable(locate_import):
        locate_import = None

    def save_target():  # read per request: save_config(path) may have moved the engine to a new file
        return config_path if config_path is not None else getattr(engine, "config_path", None)

    def state_snapshot() -> Any:
        """``engine.snapshot()`` plus ``dirty`` / ``has_file`` for engines that track unsaved changes."""
        data = engine.snapshot()
        if isinstance(data, dict) and hasattr(engine, "dirty"):
            data = dict(data)
            data.setdefault("dirty", bool(engine.dirty))
            data.setdefault("has_file", save_target() is not None)
        return data
    static = Path(static_dir) if static_dir is not None else None
    item_model = device_model or _list_item_model(model_cls, devices_attr)
    unknown = set(features or {}) - set(FEATURES)
    if unknown:
        raise ValueError(f"unknown feature(s) {sorted(unknown)}; known: {list(FEATURES)}")
    available = {"xlsx": xlsx is not None, "templates": templates is not None, "devices": item_model is not None,
                 "simulation": hasattr(engine, "set_running"), "undo": True}
    on = {k: bool((features or {}).get(k, available[k])) for k in FEATURES}
    for k in FEATURES:
        if on[k] and not available[k]:
            raise ValueError(f"feature {k!r} is enabled but its dependency is missing")

    product_routers = list(product_routers or ())
    product_routes = [rt for r in product_routers for rt in (getattr(r, "routes", None) or [r])]

    def product_has(method: str, path: str) -> bool:
        # True when a product_routers route already serves METHOD PATH: common then registers nothing for it.
        return any(getattr(rt, "path", None) == path and method in (getattr(rt, "methods", None) or ())
                   for rt in product_routes)

    # A product that registers its own POST /api/undo/{token} (sme-bacnet-sim 0.6.0) keeps its undo: common's is
    # then switched off exactly like features={"undo": False} (no route, no ``undo`` field, app.state.undo None).
    if product_has("POST", "/api/undo/{token}"):
        on["undo"] = False
    store = (undo_store if undo_store is not None else UndoStore()) if on["undo"] else None

    def yaml_response(text: str) -> PlainTextResponse:
        return PlainTextResponse(text, media_type="application/x-yaml")

    async def json_object(request: Request, what: str = "a JSON object") -> dict:
        body = await request.body()
        try:
            data = json.loads(body or b"{}")
        except ValueError as e:
            raise bad(400, f"invalid JSON: {e}") from None
        if not isinstance(data, dict):
            raise bad(400, f"expected {what}")
        return data

    def regen_text(cfg, donor: Optional[str] = None, deliberate: Any = ()) -> str:
        """config_text for ``cfg`` keeping the layout of the current text (#21): the engine's own
        ``render_config_text`` when it has one (BaseEngine), else the set fields merged with the engine's
        ``yaml_identity_keys`` / ``yaml_mask``. ``donor``: older text whose list items are copied as written when
        they come back (#28, see :func:`~sme_sim_common.yaml_merge.merge_yaml_text`)."""
        render = getattr(engine, "render_config_text", None)
        if callable(render):
            return render(cfg, donor=donor) if donor is not None and _accepts_kw(render, "donor") else render(cfg)
        # #30: an engine mirroring its run-time clock into config.simulation must not write it into the text: the
        # keys it records as changed by set_running (``_clock_keys``), else both clock keys of an engine with
        # set_running, are put back to the current text's values while they still equal the run-time ones
        keys = getattr(engine, "_clock_keys", None)
        if keys is None and hasattr(engine, "set_running"):
            keys = ("running", "time_scale")
        # keys set on purpose are written: ``deliberate`` (an import's own clock, see deliberate_clock_keys) and
        # the engine's clock_keys_to_write(old, new) when it has one (product interface)
        choose = getattr(engine, "clock_keys_to_write", None)
        written = set(deliberate) | set((choose(engine.config, cfg) if callable(choose) else None) or ())
        runtime = {k: getattr(engine, k) for k in (keys or ()) if hasattr(engine, k) and k not in written}
        data = clock_as_written(config_data(cfg), engine.config_text, runtime)
        return merge_yaml_text(engine.config_text, data, getattr(engine, "yaml_identity_keys", None),
                               mask=getattr(engine, "yaml_mask", None),
                               normalize=getattr(engine, "yaml_normalize", None), donor=donor)

    def json_text(text: Optional[str]) -> Optional[str]:
        # #29: a .json config file is read back as JSON, so a YAML text given for it (PUT /api/config, an import)
        # becomes JSON when accepted, not only on save: config_text never holds YAML for a .json file
        target = save_target()
        if text is None or target is None or Path(target).suffix.lower() != ".json":
            return text
        try:
            out = _as_json_text(text)
        except ValueError as e:
            raise bad(400, f"{Path(target).name} is a JSON file and this text cannot be written as JSON: {e}") from None
        if out is text:  # JSON already: kept as written
            return text
        try:  # laid out like the current JSON text (key order, indent; unchanged data = that text)
            json.loads(engine.config_text.lstrip(chr(0xFEFF)))
            return merge_yaml_text(engine.config_text, json.loads(out))
        except ValueError:
            return out

    async def text_body(request: Request) -> str:
        """The request body as UTF-8 text; 400 (not 500) when it is not UTF-8 (#38)."""
        raw = await request.body()
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as e:
            line = raw[:e.start].count(b"\n") + 1
            raise bad(400, f"the request body is not UTF-8 text (invalid byte 0x{raw[e.start]:02x} at line {line}, "
                           f"byte {e.start}); send the configuration encoded as UTF-8") from None

    # #42: one config edit lock per engine (engine.config_lock, app.state.config_lock), held across every
    # read-modify-write route below so concurrent edits never reload a stale snapshot over each other
    edit_lock = engine_config_lock(engine)

    def locked(fn):
        async def run(request: Request):
            async with edit_lock:
                return await fn(request)
        run.__name__, run.__doc__ = fn.__name__, fn.__doc__
        return run

    def reload_error(e: BaseException, source: Optional[str]) -> HTTPException:
        """400 for an error raised by ``engine.reload`` of a whole config text (#53): located like a parse /
        validation error of that text (``error_details`` with ``path`` / ``line``, see :func:`text_error`) when
        the error can be located there (a pydantic ``loc``, the ``config_errors`` ``locate`` hook, an exception
        carrying ``line``); otherwise the plain ``bad(400, e)`` as before."""
        if source is not None:
            try:
                http = config_put_error(e, source, **{"model": model_cls, **error_hooks})
            except Exception:  # noqa: BLE001 - best effort: locating must never hide the error itself
                http = None
            if http is not None and any(m.detail.path or m.detail.line for m in http.import_errors):
                return http
        return bad(400, e)

    async def apply(cfg, text: Optional[str] = None, source: Optional[str] = None) -> None:
        """``engine.reload(cfg, text)``; a failure is a 400 and the old config keeps running. ``source``: the
        config text the user sent, to locate the failure in (#53)."""
        try:
            await engine.reload(cfg, text)
        except HTTPException:
            raise
        except Exception as e:  # validation, behavior compile, bind errors: the old config keeps running
            raise reload_error(e, source) from None

    # ---- core

    async def api_version(request: Request):
        return JSONResponse({"name": title, "version": version, "common_version": common_version})

    async def healthz(request: Request):
        return JSONResponse({"status": "ok", "name": title, "version": version, "common_version": common_version},
                            headers={"Cache-Control": "no-store"})

    def state() -> dict:
        # Snapshot + event history: engines whose snapshot() carries no ``events`` (e.g. one overriding it) get
        # ``engine.event_history()`` added; events a product already put in its snapshot are never replaced.
        data = state_snapshot()
        history = getattr(engine, "event_history", None)
        if isinstance(data, dict) and "events" not in data and callable(history):
            data = dict(data)
            data.setdefault("events", history())
        return data

    async def api_state(request: Request):
        return JSONResponse(state())

    async def config_get(request: Request):
        return yaml_response(engine.config_text)

    async def config_put(request: Request):
        text = await text_body(request)
        try:
            if _no_data(text):  # #38: an empty / comment-only text never replaces the configuration
                raise bad(400, "the configuration text is empty (only blanks or comments): nothing was changed")
            cfg = parse_text(text, model_cls)
        except (yaml.YAMLError, ValueError) as e:  # pydantic ValidationError is a ValueError
            raise text_error(e, text, model_cls) from None
        sent = text  # #53: reload errors are located in the text as sent (before json_text)
        text = json_text(text)
        before = engine.config_text
        mask = getattr(engine, "yaml_mask", None)
        if isinstance(mask, str) and mask and mask in text:
            # #21: a text carrying masked secrets never becomes config_text; the product unmasks the model and the
            # text is re-rendered from it (layout of the current text kept)
            await apply(cfg, None, source=sent)
            return JSONResponse({"ok": True})
        await apply(cfg, text, source=sent)
        if text != before and _same_yaml(text, before):
            # comment / formatting-only edit: invisible to the parsed comparison. mark_text_edited keeps saved_text,
            # so putting the saved text back is clean again (#31); engines without it fall back to mark_dirty
            mark = getattr(engine, "mark_text_edited", None)
            if mark is not None:
                mark()
            elif text != getattr(engine, "saved_text", None):
                mark = getattr(engine, "mark_dirty", None)
                if mark is not None:
                    mark()
        return JSONResponse({"ok": True})

    async def config_save(request: Request):  # SaveTracker calls engine.mark_saved() on success
        save_path = save_target()
        if not save_path:
            raise bad(400, "no config file (started without -c); nothing to save to")
        try:
            write_config_text(save_path, engine.config_text)
        except OSError as e:
            raise bad(400, f"cannot write {save_path}: {e.strerror or e}") from None
        except ValueError as e:  # #29: a .json file whose text cannot be written as JSON
            raise bad(400, f"cannot save {save_path}: {e}") from None
        engine.log_event("config", f"configuration saved to {save_path}")
        return JSONResponse({"ok": True, "path": str(save_path)})

    routes: list = [Route("/healthz", healthz),
                    Route("/api/version", api_version), Route("/api/state", api_state),
                    Route("/api/config", config_get, methods=["GET"]),
                    Route("/api/config", locked(config_put), methods=["PUT"]),
                    Route("/api/config/save", locked(config_save), methods=["POST"])]

    # ---- simulation

    if on["simulation"]:
        async def simulation(request: Request):
            body = await json_object(request)
            std = ("running", "time_scale")
            rest = {k: v for k, v in body.items() if k not in std}
            extra = None
            # #38: strict types, no bool() / float() coercion ("false" is not false, true is not 1.0)
            if body.get("running") is not None and not isinstance(body["running"], bool):
                raise bad(400, f"running must be true or false (a JSON boolean), got {body['running']!r}")
            ts = body.get("time_scale")
            if ts is not None and (isinstance(ts, bool) or not isinstance(ts, (int, float))):
                raise bad(400, f"time_scale must be a number, got {ts!r}")
            try:
                if simulation_hook is None or any(k in body for k in std):
                    engine.set_running(body.get("running"), body.get("time_scale"))
                if simulation_hook is not None:
                    extra = await _call(simulation_hook, engine, rest)
            except (TypeError, ValueError) as e:
                raise bad(400, e) from None
            resp = {"running": getattr(engine, "running", None), "time_scale": getattr(engine, "time_scale", None)}
            if isinstance(extra, dict):
                resp.update(extra)
            return JSONResponse(resp)

        routes.append(Route("/api/simulation", locked(simulation), methods=["POST"]))

    # ---- xlsx

    if on["xlsx"]:
        def attachment(data: bytes, name: str) -> Response:
            return Response(data, media_type=XLSX_TYPE,
                            headers={"Content-Disposition": f'attachment; filename="{name}"'})

        async def config_xlsx(request: Request):
            try:
                data, warnings = xlsx.export_xlsx(engine.config)
            except XlsxUnavailable as e:
                raise bad(501, e) from None
            except ValueError as e:
                raise bad(400, e) from None
            resp = attachment(data, xlsx.export_file)
            if warnings:
                resp.headers["X-Warnings"] = json.dumps(warnings, ensure_ascii=True)
            return resp

        async def config_xlsx_template(request: Request):
            try:
                return attachment(xlsx.blank_template(), xlsx.template_file)
            except XlsxUnavailable as e:
                raise bad(501, e) from None

        routes += [Route("/api/config/xlsx", config_xlsx),
                   Route("/api/config/xlsx-template", config_xlsx_template)]

    # ---- import (xlsx and / or the product's import_hooks, chosen by file extension)

    hooks = {(k if k.startswith(".") else f".{k}").lower(): v for k, v in (import_hooks or {}).items()}
    if on["xlsx"] or hooks:
        async def capped_body(request: Request) -> None:
            too_big = bad(413, f"the upload is larger than {max_import_bytes} bytes (import size limit)")
            with contextlib.suppress(ValueError):
                if int(request.headers.get("content-length", "")) > max_import_bytes:
                    raise too_big
            body = bytearray()
            async for chunk in request.stream():
                body += chunk
                if len(body) > max_import_bytes:
                    raise too_big
            request._body = bytes(body)  # request.form() parses the cached body

        async def config_import(request: Request):
            await capped_body(request)
            form = await request.form()
            files = [f for f in form.getlist("file") if isinstance(f, UploadFile)]
            if not files:
                raise bad(400, "multipart field 'file' (the file to import) is required")
            first = files[0]
            ext = Path(first.filename or "").suffix.lower()
            text = hook_locate = None
            uploads: dict = {}
            if ext in hooks:
                uploads = {(f.filename or f"upload-{i}"): await f.read() for i, f in enumerate(files)}
                try:
                    res = tuple(await _call(hooks[ext], engine, uploads))
                except HTTPException:
                    raise
                except Exception as e:  # parse / decode / zip errors of the product's importer
                    exc = bad(400, e)
                    exc.import_errors = hook_errors(e, first.filename or "")
                    raise exc from None
                cfg, msgs = res[0], res[1]
                text = res[2] if len(res) > 2 else None
                hook_locate = res[3] if len(res) > 3 else None  # #55: this import's own error locator
                what = f"configuration imported from {', '.join(uploads)}"
            elif on["xlsx"] and ext == ".xlsx":
                uploads = {first.filename or "upload-0": await first.read()}
                cfg, msgs = xlsx.import_xlsx(uploads[first.filename or "upload-0"], engine.config)
                what = f"Excel workbook imported ({first.filename})"
            else:  # #38: never parse an unknown file type as a workbook
                supported = sorted({*hooks, *((".xlsx",) if on["xlsx"] else ())})
                raise bad(400, f"unsupported file type {ext or '(no extension)'} ({first.filename or 'the file'}): "
                               f"supported {', '.join(supported)}")
            raw = list(msgs or [])
            msgs = [str(m) for m in raw]
            if cfg is None:
                raise bad(400, f"{len(msgs)} error(s) in {first.filename or 'the workbook'}", errors=raw)
            text = json_text(text)
            before = engine.config_text  # unmasked original text (comments kept) for the undo
            marked = deliberate_clock_keys(cfg, engine.config) if text is None else set()
            mark = getattr(engine, "mark_clock_deliberate", None)
            if marked and callable(mark):
                mark(marked)  # #30: read by engine.clock_keys_to_write: the import's own clock is written
            try:
                await engine.reload(cfg, text if text is not None else regen_text(cfg, deliberate=marked))
            except Exception as e:
                for k in ("_clock_marked", "_clock_written"):  # a failed import leaves no pending clock decision
                    getattr(engine, "__dict__", {}).pop(k, None)
                raise bad(400, "the imported configuration cannot be applied",
                          errors=apply_errors(e, first.filename or "", text, cfg, hook_locate,
                                             uploads)) from None
            if msgs:
                what += f", {len(msgs)} warning(s): " + "; ".join(msgs[:5]) + (" ..." if len(msgs) > 5 else "")
            engine.log_event("config", what)
            out = {"ok": True, "warnings": msgs}
            if msgs:  # structured twin of ``warnings`` (left out when empty)
                out["warning_details"] = error_details(raw)
            if store is not None:
                after = engine.config_text

                async def undo_import() -> dict:
                    # Q4: compare the text, not the config object (set_running edits config.simulation)
                    if engine.config_text != after:
                        raise UndoConflict("the configuration changed after the import")
                    try:
                        restored = parse_text(before, model_cls)
                    except Exception as e:  # noqa: BLE001
                        raise bad(400, f"the previous configuration cannot be parsed: {e}") from None
                    clock = (engine.running, engine.time_scale) if hasattr(engine, "set_running") else None
                    await apply(restored, before)
                    if clock is not None and (engine.running, engine.time_scale) != clock:
                        # #17: the restored text sets the clock back to its file values; keep run / pause / scale
                        engine.set_running(*clock)
                    engine.log_event("config", "import undone")
                    return {"runtime_restored": False}

                out["undo"] = store.put(undo_import, what)
            return JSONResponse(out)

        routes.append(Route("/api/config/import", locked(config_import), methods=["POST"]))

    # ---- devices (= items of the top-level list ``devices_attr``)

    def device_items() -> list:
        return list(getattr(engine.config, devices_attr, None) or [])

    def device_key_of(d) -> Any:
        return d.get(device_key) if isinstance(d, dict) else getattr(d, device_key, None)

    ktype = key_type or _key_type(item_model, device_key)

    def device_or_404(name: str):
        if ktype is str:
            match = lambda k: str(k) == name  # noqa: E731
        else:
            try:
                key = ktype(name)
            except (TypeError, ValueError):
                raise bad(404, f"unknown device {name!r}") from None
            match = lambda k: k == key  # noqa: E731
        for i, d in enumerate(device_items()):
            if match(device_key_of(d)):
                return i, d
        raise bad(404, f"unknown device {name!r}" if ktype is str else f"unknown device {key!r}")

    def dump_item(d) -> dict:
        return d.model_dump(mode="json", exclude_unset=True, exclude_none=True)

    if on["templates"]:
        async def templates_list(request: Request):
            return JSONResponse(templates.catalog())

        async def templates_reload(request: Request):
            errors = templates.load_user_templates()
            tdir = templates.templates_dir()
            engine.log_event("config", f"user templates reloaded from {tdir} "
                                       f"({len(templates.user_templates)} loaded, {len(errors)} with errors)")
            return JSONResponse({"dir": str(tdir), "loaded": sorted(templates.user_templates), "errors": errors,
                                 "templates": templates.catalog()})

        async def template_from_device(request: Request):
            device = request.path_params["device"]
            _, dev = device_or_404(device)
            body = await json_object(request)
            name = body.get("name")
            if not isinstance(name, str) or not name:
                raise bad(400, "name: required")
            try:
                text = templates.device_as_template(dev, name, body.get("title"), body.get("description"))
            except ValueError as e:
                raise bad(400, e) from None
            path = templates.templates_dir() / f"{name}.yaml"
            if path.exists() and not body.get("overwrite"):
                raise bad(409, f"{path} already exists (set overwrite to replace it)")
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write_text(path, text)
            except OSError as e:
                raise bad(400, f"cannot write {path}: {e.strerror or e}") from None
            mine = [e for e in templates.load_user_templates() if Path(e["path"]) == path]
            if mine:
                raise bad(400, f"saved {path} but it does not load: {mine[0]['error']}")
            engine.log_event("config", f"device {device} saved as user template {name!r} ({path})")
            return JSONResponse({"ok": True, "name": name, "path": str(path)})

        routes += [Route("/api/templates", templates_list),
                   Route("/api/templates/reload", templates_reload, methods=["POST"]),
                   Route("/api/templates/from-device/{device}", template_from_device, methods=["POST"])]

    if on["devices"]:
        def name_free(name: Any, skip_index: Optional[int] = None) -> None:
            if any(device_key_of(d) == name and j != skip_index for j, d in enumerate(device_items())):
                raise bad(409, f"device {name!r} already exists")

        def coerce_key(value: Any) -> Any:
            if ktype is str or isinstance(value, ktype):
                return value
            try:
                return ktype(value)
            except (TypeError, ValueError):
                raise bad(400, f"{device_key}: {value!r} is not a valid {ktype.__name__}") from None

        async def run_hook(fn, *args, **kwargs):
            try:
                return await _call(fn, *args, **kwargs)
            except (TypeError, ValueError, KeyError) as e:
                raise bad(400, e) from None

        def parse_device(data: Any, text: Optional[str] = None) -> dict:
            if not isinstance(data, dict):
                raise bad(400, "a device is a JSON / YAML object")
            try:
                return dump_item(item_model.model_validate(data))
            except ValueError as e:
                if text is not None:  # PUT /api/devices/{x}/config: located errors (#23)
                    raise text_error(e, text, item_model) from None
                raise bad(400, e) from None

        async def apply_devices(items: list, donor: Optional[str] = None,
                                item: Optional[tuple] = None) -> None:
            # set fields only; config_data keeps nested models edited in place (#17: set_running changes
            # config.simulation without marking the parent's field as set, pause / time_scale must survive)
            data = dict(config_data(engine.config))
            data[devices_attr] = items

            def failed(e: BaseException) -> HTTPException:
                # #39: errors of the whole config caused by one edited device (unit conflicts, unknown template,
                # ...) are located like PUT /api/config ones, with lines of the device text when inside it
                if item is None:
                    return bad(400, e)
                return config_put_error(e, None, data=data, item=item, **{"model": model_cls, **error_hooks})

            try:
                cfg = model_cls.model_validate(data)
            except ValueError as e:
                raise failed(e) from None
            try:
                await engine.reload(cfg, regen_text(cfg, donor))
            except HTTPException:
                raise
            except Exception as e:  # validation, behavior compile, bind errors: the old config keeps running
                raise failed(e) from None

        async def device_create(request: Request):
            body = await json_object(request, "a device object")
            if create_hook is not None:
                body = await run_hook(create_hook, engine, body)
            dev = parse_device(body)
            key = dev.get(device_key)
            name_free(key)
            await apply_devices([dump_item(d) for d in device_items()] + [dev])
            engine.log_event("config", f"device {key} added")
            return JSONResponse({"ok": True, "name": key, "device": dev})

        async def device_duplicate(request: Request):
            device = request.path_params["device"]
            _, src = device_or_404(device)
            body = await json_object(request)
            keys = [device_key_of(d) for d in device_items()]
            requested = body.get(device_key)
            if requested in (None, "") and ktype is str:
                requested = body.get("name")
            if requested not in (None, ""):
                name = coerce_key(requested)
            elif ktype is str:
                base, names = str(device_key_of(src)), {str(k) for k in keys}
                name = next(n for n in (f"{base}_copy", *(f"{base}_copy{i}" for i in range(2, 10000)))
                            if n not in names)
            else:
                name = max((k for k in keys if isinstance(k, ktype)), default=0) + 1
            dev = {**dump_item(src), device_key: name}
            if duplicate_hook is not None:
                kw = {"src_key": device_key_of(src)} if _accepts_kw(duplicate_hook, "src_key") else {}
                res = await run_hook(duplicate_hook, engine, dev, name, body, **kw)
                if res is not None:
                    dev = res
            if not isinstance(dev, dict):
                raise bad(400, "duplicate_hook must return a device object")
            name = dev.get(device_key, name)
            name_free(name)
            dev = parse_device(dev)
            name = dev.get(device_key)
            await apply_devices([dump_item(d) for d in device_items()] + [dev])
            engine.log_event("config", f"device {device} duplicated as {name}")
            return JSONResponse({"ok": True, "name": name, "device": dev})

        def written_device(text: Optional[str], i: int, gone: dict) -> Optional[dict]:
            """The item of device ``gone`` (data of item ``i``) as written in config ``text`` (#52), or None when the
            text does not hold it as is (not parsable, a text format the product owns, ...)."""
            if not text or not text.strip():
                return None
            try:
                field = (model_cls.model_fields.get(devices_attr) if isinstance(model_cls, type) else None)
                names = [devices_attr] + ([field.alias] if field is not None and field.alias else [])
                body = text.lstrip("\ufeff")
                data = json.loads(body) if body.lstrip().startswith(("{", "[")) else load_yaml(body)
                listed = next((data[n] for n in names
                               if isinstance(data, dict) and isinstance(data.get(n), list)), None)
                if listed is None:
                    return None
                # its old position first, then any other item: whichever validates to the device's data
                for raw in ([listed[i]] if i < len(listed) else []) + listed:
                    if isinstance(raw, dict):
                        try:
                            if dump_item(item_model.model_validate(raw)) == gone:
                                return raw
                        except ValueError:
                            continue
            except Exception:  # noqa: BLE001 - not this text's format: the validated data is re-inserted
                return None
            return None

        async def device_delete(request: Request):
            device = request.path_params["device"]
            i, old = device_or_404(device)
            items = [dump_item(d) for d in device_items()]
            gone, key = items[i], device_key_of(old)
            state = None
            if store is not None and device_capture_hook is not None:
                state = await _call(device_capture_hook, engine, key)
            before = engine.config_text  # #28: the device as written (comments) for the undo
            del items[i]
            await apply_devices(items)
            engine.log_event("config", f"device {device} deleted")
            out = {"ok": True}
            if store is not None:
                after = engine.config_text

                async def undo_delete() -> dict:
                    if any(device_key_of(d) == key for d in device_items()):
                        raise UndoConflict(f"device {key!r} already exists")
                    restored = None
                    if engine.config_text == after:  # nothing else changed: the text from before the delete
                        try:
                            restored = parse_text(before, model_cls)
                        except Exception:  # noqa: BLE001 - fall back to re-inserting the device
                            restored = None
                    if restored is not None:
                        clock = (engine.running, engine.time_scale) if hasattr(engine, "set_running") else None
                        await apply(restored, before)
                        if clock is not None and (engine.running, engine.time_scale) != clock:
                            engine.set_running(*clock)  # #17: keep run / pause / scale
                    else:  # other edits since: re-insert it, copying its old lines when the data is unchanged
                        now = [dump_item(d) for d in device_items()]
                        # #52: the device as written in the text, not the validated data, so that it equals the
                        # donor's item (coerced values, defaults filled in by the model would not)
                        raw = written_device(before, i, gone)
                        now.insert(min(i, len(now)), gone if raw is None else raw)  # back at its old list position
                        await apply_devices(now, donor=before)
                    engine.log_event("config", f"device {device} restored")
                    if device_restore_hook is None:
                        return {"runtime_restored": False}
                    try:
                        await _call(device_restore_hook, engine, key, state)
                    except Exception as e:  # noqa: BLE001 - the config is back; only the run-time values are lost
                        engine.log_event("info", f"device {device}: run-time values not restored ({e})")
                        return {"runtime_restored": False}
                    return {"runtime_restored": True}

                out["undo"] = store.put(undo_delete, f"device {device} deleted")
            return JSONResponse(out)

        async def device_config_get(request: Request):
            _, d = device_or_404(request.path_params["device"])
            return yaml_response(yaml.safe_dump(dump_item(d), allow_unicode=True, sort_keys=False))

        async def device_config_put(request: Request):
            device = request.path_params["device"]
            i, old = device_or_404(device)
            text = await text_body(request)
            try:
                data = load_yaml(text)  # #39: a key given twice is an error, not "the last one wins"
            except yaml.YAMLError as e:
                raise text_error(e, text, item_model) from None
            dev = parse_device(data, text)
            new = dev.get(device_key)
            name_free(new, skip_index=i)
            items = [dump_item(d) for d in device_items()]
            items[i] = dev
            await apply_devices(items, item=((devices_attr, i), text))
            engine.log_event("config", f"device {device} updated"
                                       + (f" (renamed to {new})" if new != device_key_of(old) else ""))
            return JSONResponse({"ok": True, "name": new})

        routes += [Route("/api/devices", locked(device_create), methods=["POST"]),
                   Route("/api/devices/{device}/duplicate", locked(device_duplicate), methods=["POST"]),
                   Route("/api/devices/{device}", locked(device_delete), methods=["DELETE"]),
                   Route("/api/devices/{device}/config", device_config_get, methods=["GET"]),
                   Route("/api/devices/{device}/config", locked(device_config_put), methods=["PUT"])]

    # ---- undo (entries put by the delete / import routes above or by the product through app.state.undo)

    if store is not None:
        async def undo_route(request: Request):
            token = request.path_params["token"]
            entry = store.peek(token)  # #44: spent only on success or conflict, not on a retryable failure
            if entry is None:
                raise bad(404, "unknown or expired undo token")
            try:
                res = await _call(entry[1])
            except UndoConflict as e:
                store.discard(token)
                raise bad(409, f"cannot undo: {e}") from None
            store.discard(token)
            out = {"ok": True, "runtime_restored": False}
            if isinstance(res, dict):
                out.update(res)
            return JSONResponse(out)

        routes.append(Route("/api/undo/{token}", locked(undo_route), methods=["POST"]))

    # ---- behaviors: parameter schema for every product, editing only with the product's apply hook

    from .behaviors import BEHAVIOR_SCHEMA, validate_behavior

    beh_schema = list(behavior_schema if behavior_schema is not None else BEHAVIOR_SCHEMA)
    beh_editable = behavior_apply_hook is not None

    if not product_has("GET", "/api/behaviors"):
        async def behaviors_get(request: Request):
            return JSONResponse({"types": beh_schema, "editable": beh_editable})

        routes.append(Route("/api/behaviors", behaviors_get, methods=["GET"]))

    def behavior_target(item) -> dict:
        # A hook item is a point name (editable, any type) or a dict with per-point limits (#20).
        if not isinstance(item, dict):
            return {"point": str(item), "editable": True}
        if item.get("point") is None:
            raise ValueError(f"behavior_targets_hook: item without 'point': {item!r}")
        t = {"point": str(item["point"]), "editable": item.get("editable", True) is not False}
        if item.get("behavior_kinds") is not None:
            t["behavior_kinds"] = [str(k) for k in item["behavior_kinds"]]
        if item.get("reason") is not None:
            t["reason"] = str(item["reason"])
        return t

    async def behavior_targets(key) -> Optional[tuple]:
        # (targets, detailed): detailed is true when the hook used the dict form for any item.
        if behavior_targets_hook is None:
            return None
        # #45: the hook's errors map like behavior_apply_hook's (KeyError 404, others 400), never a 500
        try:
            items = list(await _call(behavior_targets_hook, engine, key) or ())
            return [behavior_target(x) for x in items], any(isinstance(x, dict) for x in items)
        except HTTPException:
            raise
        except KeyError as e:
            raise bad(404, str(e.args[0]) if e.args else f"unknown device {key!r}") from None
        except Exception as e:  # noqa: BLE001 - a broken hook / item is the request's 400, not a server crash
            raise bad(400, e) from None

    if behavior_targets_hook is not None and not product_has("GET", "/api/devices/{device}/behavior-targets"):
        async def behavior_targets_get(request: Request):
            _, d = device_or_404(request.path_params["device"])
            targets, detailed = await behavior_targets(device_key_of(d))
            resp = {"points": [t["point"] for t in targets if t["editable"]]}
            if detailed:
                resp["targets"] = targets
            return JSONResponse(resp)

        routes.append(Route("/api/devices/{device}/behavior-targets", behavior_targets_get, methods=["GET"]))

    if beh_editable and not product_has("PUT", "/api/devices/{device}/points/{point}/behavior"):
        async def behavior_put(request: Request):
            _, d = device_or_404(request.path_params["device"])
            key, point = device_key_of(d), request.path_params["point"]
            found = await behavior_targets(key)
            target = None
            if found is not None:
                target = next((t for t in found[0] if t["point"] == point), None)
                if target is None:
                    raise bad(404, f"device {key!r}: no point {point!r} that takes a behavior")
                if not target["editable"]:
                    raise bad(409, target.get("reason") or f"device {key!r}: point {point!r} does not take a behavior")
            body = await json_object(request)
            if "yaml" in body:
                text = body["yaml"]
                if not isinstance(text, str):
                    raise bad(400, "'yaml' must be a string")
                try:
                    spec = yaml.safe_load(text) if text.strip() else None
                except yaml.YAMLError as e:
                    raise bad(400, f"YAML: {e}") from None
            elif "behavior" in body:
                spec = body["behavior"]
            else:
                raise bad(400, "expected {\"behavior\": {...} | null} or {\"yaml\": \"...\"}")
            try:
                spec = validate_behavior(spec, beh_schema)
                kinds = target.get("behavior_kinds") if target else None
                if kinds is not None and spec and spec.get("type") not in kinds:
                    raise ValueError(f"point {point!r} does not take behavior type {spec.get('type')!r}"
                                     f" (allowed: {', '.join(kinds) or 'none'})")
                if behavior_validate_hook is not None:
                    res = await _call(behavior_validate_hook, engine, key, point, spec)
                    if res is not None:
                        spec = res
                # Everything is checked before the apply hook runs: a spec the response cannot carry (inf / nan
                # from a validate hook's replacement) must not be applied and then answered with a 500.
                try:
                    json.dumps(spec, allow_nan=False)
                except (TypeError, ValueError) as e:
                    raise ValueError(f"behavior is not JSON-serializable: {e}") from None
                out = await _call(behavior_apply_hook, engine, key, point, spec)
            except HTTPException:
                raise
            except KeyError as e:
                raise bad(404, str(e.args[0]) if e.args else f"unknown point {point!r}") from None
            except Exception as e:  # schema / validate hook / behavior compile errors
                raise bad(400, e) from None
            resp = {"ok": True, "behavior": spec}
            if isinstance(out, dict):
                resp.update(out)
            try:
                return JSONResponse(resp)
            except (TypeError, ValueError):  # the behavior is applied: never answer that with a 500
                return JSONResponse({"ok": True, "behavior": spec})

        routes.append(Route("/api/devices/{device}/points/{point}/behavior", locked(behavior_put), methods=["PUT"]))

    # ---- live updates: first a snapshot, then the engine's messages ("reload" -> a fresh snapshot)

    async def ws_endpoint(sock: WebSocket):
        await sock.accept()
        q = engine.subscribe()
        seen = 0

        def snap() -> dict:
            nonlocal seen
            data = state()
            seen = max((e.get("seq", 0) for e in data.get("events", []) if isinstance(e, dict)), default=seen)
            return {"type": "snapshot", "data": data}

        async def pump() -> None:
            await sock.send_json(snap())
            while True:
                msg = await q.get()
                if msg.get("type") == "reload":
                    msg = snap()
                elif msg.get("type") == "log" and msg.get("event", {}).get("seq", 0) <= seen:
                    continue  # already contained in a snapshot sent after it was logged
                await sock.send_json(msg)

        sender = asyncio.create_task(pump())
        try:
            while True:
                m = await sock.receive()
                if m["type"] == "websocket.disconnect":
                    break
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            sender.cancel()
            with contextlib.suppress(BaseException):
                await sender
            engine.unsubscribe(q)

    routes.append(WebSocketRoute("/ws", ws_endpoint))

    # ---- page

    async def index(request: Request):
        page = static / "index.html" if static is not None else None
        if page is not None and page.is_file():
            html = page.read_text(encoding="utf-8").replace(VERSION_TOKEN, common_version)
            return HTMLResponse(html, headers={"Cache-Control": "no-cache"})
        name = f"{title} {version}" if version else title
        return PlainTextResponse(f"{name}: web UI not built; the REST API is at /api/state")

    routes.append(Route("/", index))

    # APIRouter / Router routes are flattened into app.routes (no include_router wrapper): FastAPI APIRoute
    # objects keep their prefix, dependencies and validation.
    routes.extend(product_routes)

    @asynccontextmanager
    async def lifespan(_app):
        if manage_engine:
            await engine.start()
        try:
            yield
        finally:
            if manage_engine:
                await engine.stop()

    app = FastAPI(title=title, version=version or "0", routes=routes, lifespan=lifespan,
                  exception_handlers={HTTPException: error_response})
    app.state.engine = engine
    app.state.features = on
    app.add_middleware(SaveTracker, engine=engine)
    app.state.undo = store
    app.state.config_lock = edit_lock
    mount_common(app)
    if static is not None:
        mount_product_static(app, static)
    return app
