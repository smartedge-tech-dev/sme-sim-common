"""Command line helpers shared by the simulators (design §7.1).

Generalised from sme-modbus-sim 085fe59 ``__main__.py`` (``--http-port`` / ``--no-browser`` / ``--templates-dir``
/ ``validate``) and sme-bac-sim v0.4.0 ``__main__.py`` (``--port``, kept as a hidden alias).
"""

from __future__ import annotations

import argparse
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

__all__ = ["LOCAL_HOSTS", "add_common_args", "browser_url", "run_web", "add_validate_args", "run_validate"]

LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")


def add_common_args(ap: argparse.ArgumentParser, *, default_http_port: int, app_name: str,
                    version: Optional[str] = None, templates: bool = True,
                    open_browser: bool = True, log_format: bool = False) -> argparse.ArgumentParser:
    """Add ``-c/--config``, ``--host`` (127.0.0.1), ``--http-port`` (hidden alias ``--port``), ``--no-browser`` /
    ``--browser``, ``--version``, ``-v/--verbose`` and (``templates=True``) ``--templates-dir``. The product passes
    its own default port (series port table in the README); ``app_name`` is the dist name (``sme-modbus-sim``).
    ``open_browser`` is the default of ``args.no_browser`` (inverted): ``False`` = only ``--browser`` opens it.
    ``log_format=True`` adds ``--log-format {text,json}`` (default ``None`` = not given, so a config file value can
    apply; pass the result to :func:`sme_sim_common.logs.setup_logging`).
    ``--token`` (default ``$SME_SIM_TOKEN``, the flag wins; ``None`` when neither is set) turns on the optional
    token authentication of :func:`run_web` (:mod:`sme_sim_common.auth`)."""
    if version is not None:
        ap.add_argument("--version", action="version", version=f"{app_name} {version}")
    ap.add_argument("-c", "--config", help="YAML / JSON config file")
    ap.add_argument("--host", default="127.0.0.1", help="web UI host (use 0.0.0.0 to expose on the LAN)")
    ap.add_argument("--http-port", dest="http_port", type=int, default=default_http_port,
                    help=f"web UI port (default {default_http_port})")
    ap.add_argument("--port", dest="http_port", type=int, default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    grp = ap.add_mutually_exclusive_group()
    grp.add_argument("--no-browser", dest="no_browser", action="store_true",
                     help="do not open the web UI in a browser" + (" (default)" if not open_browser else ""))
    grp.add_argument("--browser", dest="no_browser", action="store_false",
                     help="open the web UI in a browser" + (" (default)" if open_browser else ""))
    ap.set_defaults(no_browser=not open_browser)
    if templates:
        from .templates import env_var_for

        env = env_var_for(app_name)
        ap.add_argument("--templates-dir",
                        help=f"user template directory (default: ${env} or ~/.{app_name}/templates)")
    ap.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    from .auth import TOKEN_ENV, env_token

    ap.add_argument("--token", default=env_token(), metavar="TOKEN",
                    help=f"require this token for the web UI / HTTP API (default: ${TOKEN_ENV}; off when unset)")
    if log_format:
        from .logs import LOG_FORMATS

        ap.add_argument("--log-format", dest="log_format", choices=LOG_FORMATS, default=None,
                        help="log output: text (default) or json (one JSON object per line)")
    return ap


def browser_url(host: str, port: int) -> str:
    """URL to open locally for a bind address (a wildcard bind is opened on 127.0.0.1)."""
    h = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    if ":" in h and not h.startswith("["):
        h = f"[{h}]"
    return f"http://{h}:{port}/"


def run_web(app: Any, args: argparse.Namespace, *, name: Optional[str] = None, delay: float = 1.5) -> None:
    """Serve ``app`` with uvicorn (``log_level="warning"``) on ``args.host`` / ``args.http_port``.

    Prints the URL, warns when the host is not loopback (the UI has no authentication) and opens the browser
    unless ``--no-browser``. With ``args.token`` (``--token`` / ``$SME_SIM_TOKEN``) the app is wrapped in
    :class:`sme_sim_common.auth.TokenAuthMiddleware`, ``token=`` is masked in the uvicorn access log and the
    browser is opened on ``?token=...``. With ``args.log_format == "json"`` uvicorn keeps no handlers of its own, so its logs
    go through the root handler of :func:`sme_sim_common.logs.setup_logging` (JSON too)."""
    import uvicorn

    url = browser_url(args.host, args.http_port)
    token = getattr(args, "token", None)
    open_url = url
    if token:
        from urllib.parse import quote

        from .auth import TokenAuthMiddleware, install_access_log_filter

        app = TokenAuthMiddleware(app, token)
        install_access_log_filter()
        open_url = f"{url}?token={quote(token, safe='')}"
    print(f"{name + ' ' if name else ''}web UI: {url}" + (" (token required)" if token else ""), flush=True)
    if args.host not in LOCAL_HOSTS:
        if token:
            print(f"WARNING: the web UI listens on {args.host}, reachable from other hosts. The token protects "
                  f"only the web UI / HTTP API on this port, not the simulator's other ports.",
                  file=sys.stderr, flush=True)
        else:
            print(f"WARNING: the web UI listens on {args.host}, reachable from other hosts; it has no "
                  f"authentication. Use --host 127.0.0.1 unless you need LAN access.", file=sys.stderr, flush=True)
    if not getattr(args, "no_browser", False):
        threading.Timer(delay, lambda: webbrowser.open(open_url)).start()
    extra = {"log_config": None} if getattr(args, "log_format", None) == "json" else {}
    uvicorn.run(app, host=args.host, port=args.http_port, log_level="warning", **extra)


def add_validate_args(ap: argparse.ArgumentParser, *, templates: bool = True) -> argparse.ArgumentParser:
    """Arguments of the ``validate CONFIG`` / ``validate -c CONFIG`` subcommand (``-c`` matches ``run``)."""
    ap.add_argument("config", nargs="?", help="YAML / JSON config file to check")
    ap.add_argument("-c", "--config", dest="config_opt", metavar="CONFIG",
                    help="same as the positional CONFIG (the flag ``run`` uses)")
    if templates:
        ap.add_argument("--templates-dir", help="user template directory")
    return ap


def run_validate(argv: Sequence[str], *, prog: str, load: Callable[[Path], Any],
                 build: Optional[Callable[[Any, Path], Any]] = None,
                 before: Optional[Callable[[argparse.Namespace], None]] = None,
                 summary: Optional[Callable[[Any], str]] = None, config_model: Optional[type] = None,
                 config_errors: Optional[dict] = None) -> int:
    """``<prog> validate CONFIG``: ``load(path)`` the config, then ``build(cfg, path)`` once (e.g. construct the
    Engine to compile behaviors). Returns 0 when valid, 2 on a config error (message on stderr).
    ``before(args)`` runs first (e.g. load user templates from ``--templates-dir``).

    A YAML / JSON syntax or pydantic validation error (or a
    :class:`~sme_sim_common.config_errors.ConfigError`) is printed one line per error (#23):
    ``<file>:<line>: <path>: <message> (hint: ...)`` after ``<file>: invalid, N error(s)``. ``config_model`` (the
    root model, for "did you mean" hints) and ``config_errors`` (``locate`` / ``hints`` / ``extra`` /
    ``item_keys``) are passed to :func:`~sme_sim_common.config_errors.locate_errors`."""
    ap = add_validate_args(argparse.ArgumentParser(prog=f"{prog} validate", description="check a config file"))
    args = ap.parse_args(list(argv))
    if args.config is None and args.config_opt is None:
        ap.error("a config file is required (CONFIG or -c/--config CONFIG)")
    if args.config is not None and args.config_opt is not None and args.config != args.config_opt:
        ap.error(f"conflicting config files: {args.config!r} and -c {args.config_opt!r}")
    args.config = args.config if args.config is not None else args.config_opt
    path = Path(args.config)
    try:
        if before is not None:
            before(args)
        cfg = load(path)
        if build is not None:
            build(cfg, path)
    except Exception as e:  # file, YAML, validation or build error
        lines = _located_lines(e, path, config_model, config_errors)
        if lines is None:
            print(f"{path}: invalid\n{e}", file=sys.stderr)
        else:
            print(f"{path}: invalid, {len(lines)} error(s)", *lines, sep="\n", file=sys.stderr)
        return 2
    print(f"{path}: OK" + (f" ({summary(cfg)})" if summary else ""))
    return 0


def _located_lines(e: BaseException, path: Path, model: Optional[type],
                   hooks: Optional[dict]) -> Optional[list]:
    """``<file>:<line>: ...`` lines of a config text error, ``None`` for other errors."""
    import json

    import yaml
    from pydantic import ValidationError

    from .config_errors import ConfigError, locate_errors

    from .config import ConfigTextError
    from .config_errors import LocatedError

    if isinstance(e, ConfigError):
        return [x.text(str(path)) for x in e.errors]
    # #39: file errors as one readable line (no "[Errno ..]" or codec text)
    if isinstance(e, UnicodeDecodeError) and path.is_file():
        try:
            raw = path.read_bytes()
        except OSError:
            raw = b""
        return [LocatedError(f"not UTF-8 text (invalid byte 0x{e.object[e.start]:02x}); save the file as UTF-8",
                             line=raw[:e.start].count(b"\n") + 1).text(str(path))]
    if isinstance(e, OSError) and getattr(e, "filename", None) is not None:
        if path.is_dir():
            msg = "is a directory, not a config file"
        elif not path.exists():
            msg = "file not found"
        else:
            msg = f"cannot read the file: {e.strerror or e}"
        return [LocatedError(msg).text(str(path))]
    if not isinstance(e, (yaml.YAMLError, json.JSONDecodeError, ValidationError, ConfigTextError)):
        return None
    try:
        text: Optional[str] = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        text = None
    return [x.text(str(path)) for x in locate_errors(e, text, **{"model": model, **(hooks or {})})]
