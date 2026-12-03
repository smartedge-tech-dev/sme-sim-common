<h1 align="center">sme-sim-common</h1>

<p align="center"><strong>The shared runtime behind the smart-edge simulators.</strong> Web shell, config I/O, behaviors and test helpers<br>for SME BACnetSim, SME ModbusSim, SME OCPPSim and SME SerialHub.</p>

<p align="center"><a href="https://pypi.org/project/sme-sim-common/"><b>PyPI</b></a> · <a href="CHANGELOG.md"><b>Changelog</b></a> · <a href="templates/CHECKLIST.md"><b>Product checklist</b></a></p>

<p align="center"><a href="https://github.com/smartedge-tech-dev/sme-sim-common/actions/workflows/ci.yml"><img src="https://github.com/smartedge-tech-dev/sme-sim-common/actions/workflows/ci.yml/badge.svg" alt="CI"></a> <a href="https://pypi.org/project/sme-sim-common/"><img src="https://img.shields.io/pypi/v/sme-sim-common" alt="PyPI"></a> <a href="https://github.com/smartedge-tech-dev/sme-sim-common/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-5b5bd6" alt="license MIT"></a> <img src="https://img.shields.io/badge/python-3.11%2B-3776ab" alt="python 3.11+"></p>

<p align="center"><strong>English</strong> | <a href="README.ja.md">日本語</a> | <a href="README.zh-CN.md">简体中文</a></p>

A Python library (FastAPI) with the protocol-independent part of every simulator in the series: the web shell
(header, menus, theme, languages, About), vendor texts, the `common.*` UI strings, and the Python layer (web
helpers, config I/O, behaviors, device templates, test helpers, PyInstaller hook). The `templates/` directory
holds the build-time skeleton (CI, release, packaging, docs, page) that products copy by hand; it is not part of
the wheel.

sme-sim-common is free and MIT-licensed, developed by [smart-edge (智届科技)](https://smartedge-tech.com).

## Features

- **Web shell** — header, menus, light / dark theme, language switch, help and About from one `Shell.init(...)` call; products add only their own pages and accent color ([details](#page-skeleton)).
- **Three UI languages** — English, Japanese and Simplified Chinese; `shell.*`, `common.*` and `vendor.*` strings ship with common, products add their own prefix ([details](#i18n-prefixes)).
- **Base app and engine** — `make_base_app` and `BaseEngine` give the standard device, config, simulation, event-log and WebSocket routes; products plug in hooks instead of re-implementing them ([details](#extension-points)).
- **Layout-preserving config save** — only changed YAML nodes are rewritten, comments, list items and anchors stay; atomic writes and server-side undo for destructive web actions ([details](#config-write-back)).
- **Located config errors** — YAML / JSON syntax and validation errors as `<source>:<line>: <path>: <message>` with hints such as "did you mean 'datatype:'?" ([details](#config-text-errors)).
- **Behaviors** — sine, random, random walk, sandboxed expressions, follow, ramp, counter, pulse and CSV replay, with a shared behavior editor in the UI ([details](#extension-points)).
- **Device templates** — `TemplateRegistry` for built-in and user-local templates, plus "save device as template" ([details](#extension-points)).
- **Excel import / export** — the `[xlsx]` extra round-trips a config through `.xlsx` with an `XlsxSchema` and row-level error details ([details](#extension-points)).
- **MCP skeleton** — the `[mcp]` extra serves product tools at `/mcp` on the product's own web port (streamable HTTP) or over stdio ([details](#mcp-endpoint-healthz-json-logs)).
- **Operations basics** — `GET /healthz`, JSON logs and optional token auth covering the UI, HTTP API, `/ws` and `/mcp` ([details](#optional-token-auth)).
- **Tests and packaging** — a pytest plugin (asyncio timeout and hang dump) and a PyInstaller hook that collects the common static files ([details](#tests-and-packaging)).
- **Product templates** — `templates/` holds the CI, release, packaging, docs and page skeleton with an adoption checklist ([details](#templates)).

## Install

```bash
pip install "sme-sim-common==2.0.0"           # in a product's pyproject.toml dependencies (exact pin)
pip install "sme-sim-common[xlsx]==2.0.0"     # with the .xlsx import / export helpers (openpyxl)
pip install "sme-sim-common[mcp]==2.0.0"      # with the MCP server skeleton (official mcp SDK)
pip install -e ../sme-sim-common              # local development against a checkout
```

Python 3.11 or newer.

## Using it in a product

### Mount the common static files

```python
from fastapi import FastAPI
from sme_sim_common.web import mount_common, mount_product_static

app = FastAPI()
mount_common(app)                          # serves /sme-sim-common/{shell,vendor,i18n,brand}/...
mount_product_static(app, STATIC_DIR)      # the product's own /static (skipped if the directory is missing)
```

The common files live under their own prefix `/sme-sim-common`, never under `/static`: Starlette matches
mounts in registration order, so a nested path would be swallowed by the product's `/static` mount.

### Minimal app

```python
import argparse
from pathlib import Path

from sme_sim_common.cli import add_common_args, run_web
from sme_sim_common.web import make_base_app

ap = add_common_args(argparse.ArgumentParser(), default_http_port=8080, app_name="sme-my-sim")
args = ap.parse_args()
engine = MyEngine(...)                     # follows sme_sim_common.engine.EngineProtocol (or subclass BaseEngine)
app = make_base_app(engine, config_path=args.config, static_dir=Path(__file__).parent / "static")
run_web(app, args)                         # uvicorn on args.host / args.http_port, opens the browser
```

### Page skeleton

Start from `templates/static/index.html`. The load order is fixed:

1. `/sme-sim-common/shell/shell.css` then the product `/static/style.css`
2. `/sme-sim-common/shell/shell.js` in `<head>` with `data-storage="<dist name>"` (localStorage prefix;
   the stored theme is applied before first paint)
3. `/sme-sim-common/vendor/vendor.js`, then `/sme-sim-common/i18n/common.js`
4. the product dictionaries `/static/i18n/en.js`, `ja.js`, `zh.js`, then `/static/app.js`

The common assets carry a `?v=` version query so browsers do not keep stale shell files after an upgrade;
`Shell.version` reports the sme-sim-common version and the About dialog shows it.

### Vendor

`vendor/vendor.js` registers the company preset `Shell.vendors.smartEdge` and the `vendor.*` strings.
Products pass it explicitly:

```js
Shell.init({ ...PRODUCT, vendor: Shell.vendors.smartEdge });
```

Company texts are maintained only here, so a change reaches every product with the next common release.

### i18n prefixes

| Prefix | Owner |
|---|---|
| `shell.*` | sme-sim-common: UI framework (menus, theme, language, help, About) — `shell.js` |
| `vendor.*` | sme-sim-common: company texts — `vendor/vendor.js` |
| `common.*` | sme-sim-common: features provided by the common layer — `i18n/common.js` |
| anything else | the product — `static/i18n/{en,ja,zh}.js` |

Products must not define the three reserved prefixes. Guard it in the product tests:

```python
from sme_sim_common.testing import check_i18n_keys

def test_no_reserved_i18n_keys():
    check_i18n_keys(STATIC_DIR)
```

`common.*` keys are named after the feature, not the menu position, and must be unambiguous in every
product of the series (e.g. `common.backend.connected`, not `ws.on`).

### Accent color

Each product has its own accent color. `shell.css` defaults to the brand blue `#087def`; a product
overrides `--accent`, `--accent-ink` and `--accent-weak` in three blocks of its `style.css`
(`:root`, `:root[data-theme="dark"]` and the `prefers-color-scheme: dark` block) — see
`templates/static/style.css`. The vendor area uses `--vendor-accent` (always brand blue) and must not be
overridden.

### Extension points

All optional; products pass them instead of re-implementing the standard routes.

- Device keys: `key_type` (default: the type of the `device_key` field, `int` or `str`) converts the path
  parameter — `make_base_app(engine, device_key="device_id")` reads `/api/devices/1001/config` as `1001`.
- `create_hook(engine, body) -> dict` completes a new device before validation:
  `create_hook=lambda e, b: {**b, "device_id": b.get("device_id") or free_id(e)}`.
- `duplicate_hook(engine, dev, new_key, body) -> dict` runs before the "already exists" check and may change the
  key: `duplicate_hook=lambda e, d, k, b: {**d, "unit": free_unit(e)}`. Without a hook the copy is keyed
  `{key}_copy` (`str` keys) or largest key + 1 (`int` keys).
- `simulation_hook(engine, rest) -> dict | None` gets the `POST /api/simulation` fields other than `running` /
  `time_scale`; a dict result is merged into the response: `simulation_hook=lambda e, rest: e.apply_set_time(rest)`.
- `TemplateRegistry(..., extra_keys=("identification",))` allows extra top-level keys in user templates;
  `registry.expand_device_extras(dev)` returns them merged with the device's own fields (non-empty device value
  wins, dicts merged shallowly) and `device_as_template` exports them.
- `import_hooks={".csv": import_ede, ".zip": import_ede, ".yaml": import_text}` for `POST /api/config/import`:
  `hook(engine, files: dict[name, bytes]) -> (config | None, messages[, config_text])`; `.xlsx` (and any other
  extension) still goes to the `XlsxSchema`. The event log records the warning count and the first 5 warnings.
- `add_common_args(ap, ..., open_browser=False)`: do not open the browser by default (`--browser` opens it,
  `--no-browser` is kept).
- `engine.wake()`: run one `_on_tick` (scan / push) now, without advancing simulated time or shifting the tick
  schedule; thread-safe: `stack.on_write = lambda *a: engine.wake()`.
- `logger_name = "sme_my_sim.engine"` on a `BaseEngine` subclass names `self.logger`, used for all engine logging.
- `duplicate_hook` with a `src_key` keyword (or `**kwargs`) also gets the source device's key, e.g. "first free
  key after the source": `def dup(engine, dev, new_key, body, *, src_key)`. Hooks without it are called as before;
  `dev` is a fresh copy (source dump + new key), the source device is never passed.
- 404 for an unknown device shows the converted key: `unknown device 1008` (`int` keys unquoted).
- `Sheet(..., open_columns=True)`: on export the scalar fields without a column become dynamic columns (after the
  known ones, in order), so `text_1` ... `text_12` round-trip; `export_rows` may also return
  `(rows, {sheet: [(header, help), ...]})` to name extra columns explicitly (they come first).
- `export_rows` may return `(rows, extra_columns, warnings)` (`extra_columns` may be `None`): the product's own
  export warnings (e.g. a dangling reference) come back from `export_xlsx` before the shared ones (cell limit).
- `Sheet(..., required_headers=("value",))`: the column must exist but cells may be empty (`required` keeps
  "present and non-empty"); `skip_blank=("value",)` silently skips rows whose `value` is empty (key / value
  sheets such as `Network`).
- Behavior editor limits per point: `behavior_targets_hook(engine, key)` may return dicts next to plain point
  names: `{"point": "coil1", "behavior_kinds": ["pulse", "expr", "follow"]}` limits the types `PUT
  /api/devices/{device}/points/{point}/behavior` accepts (removal / `none` always allowed; other types are 400
  naming the allowed ones) and the types `Shell.behaviorEditor` offers; `{"point": "ir1", "editable": False,
  "reason": "read-only input register"}` lists a point that exists but cannot take a behavior (PUT is 409 with
  the reason as `detail`, the editor shows it as an error toast instead of opening). `GET
  .../behavior-targets` then also answers `"targets": [{point, editable, behavior_kinds?, reason?}, ...]`; plain
  name lists answer `{"points": [...]}` as before. `Shell.behaviorEditor({..., kinds: [...]})` limits the type
  list from the front end only (the backend list still decides on PUT).

### Product interfaces

What common cannot decide generically is a method common calls and the product overrides on its `BaseEngine`
subclass, or a hook passed to `make_base_app`. Implement one only when the case applies; the defaults are generic.

- `BaseEngine.dump_config(config)`: return a `dict` to control what a re-render writes (merged keeping the
  layout) or a `str` to own the whole text (then keeping the run-time clock out of it is yours).
- `BaseEngine.render_config_text(config, base=None, donor=None)`: override only when the text is not YAML /
  JSON merged from config data; called for every re-render (`config_changed`, `reload` without text, device
  edits, imports).
- `BaseEngine.yaml_identity_keys`: list path -> identity key(s) when list items are keyed by something other
  than `name` / `id`.
- `BaseEngine.yaml_mask`: placeholder of masked secrets, so a masked value is never written back.
- `BaseEngine.yaml_normalize(data)`: when coerced values or spelled-out defaults must not count as changes.
- `BaseEngine.clock_keys_to_write(old_config, new_config) -> set`: when your product changes
  `simulation.running` / `time_scale` itself or your import hooks rebuild the simulation block: return the keys
  set on purpose (marks from `mark_clock_deliberate` and an import's own clock are added by common), so they are written even when equal to the run-time value (#30).
  `mark_clock_deliberate(keys)` before the re-render still works as a call-site alternative.
- Import error location (#39, #55): when your importer knows which sheet / row / column of the uploaded file
  produced a config path, give common a locator; its result fills `sheet` / `row` / `column` of the
  `error_details` item of an apply error (`(row, column)`, `(sheet, row, column)` or `{sheet?, row?, column?}`;
  `sheet` replaces the file name; `None` = not found). Preferred: the import hook returns it as its 4th item,
  `(config, messages, config_text | None, locate)` with `locate(located_error)`, built from this import's own
  parse, so concurrent imports never share a mapping. Otherwise
  `BaseEngine.locate_import_error(filename, located_error, content=None)` (or `make_base_app(import_locate=...)`,
  which takes precedence); `content` is this upload as `{filename: bytes}` and is passed only when the locator
  accepts that keyword. Never cache "the last import" in the product.
- `engine.config_lock` (also `app.state.config_lock`; a reentrant `ConfigEditLock`, created by common for
  every engine): not overridden but used. Common's read-modify-write routes (config PUT / import / save, device
  edits, undo, behavior PUT) hold it; a product route that reads `engine.config` / `config_text`, changes it and
  reloads must run under `async with engine.config_lock:` too, or concurrent edits overwrite each other (#42).
- `BaseEngine.is_dirty()`: when "the configuration differs from the saved file" needs another comparison
  (e.g. masked secrets). It only adds to `dirty`: common decides comment / formatting-only edits itself
  (`dirty = text_edited_dirty() or is_dirty()`), so an override never needs to check `_text_edited` (#43).
- `make_base_app(behavior_targets_hook=...)`: which points of a device take a behavior, and which types (see
  Extension points). Raise `KeyError` when the device is unknown to the product (404); any other error is 400,
  never 500 (#45).
- `make_behavior(spec, ..., schema=...)`: when your product extends `BEHAVIOR_SCHEMA` (extra parameters or
  types), pass the same list you give `make_base_app(behavior_schema=...)`; config-file behaviors are checked
  for unknown parameters against it. A type the schema does not list is not checked (#48).
- `make_base_app(config_errors={"locate", "hints", "extra"})`: model-level errors without a `loc`, product
  hints, and further checks of config data (see Config text errors).
- `make_base_app(device_capture_hook=..., device_restore_hook=...)`: run-time state of a device (simulated
  values ...) to carry over a delete / undo, since the reload resets it.
- `make_base_app(import_hooks=..., create_hook=..., duplicate_hook=..., simulation_hook=...)`: non-Excel
  importers, completing new / duplicated devices, extra `POST /api/simulation` fields (see Extension points).

### Config write-back

Write the result of these with `atomic_write_text`; both keep the comments outside the part they change and
fall back to rewriting more when the layout is unusual.

- `replace_yaml_block(text, "network", value)` replaces one top-level block.
- `replace_yaml_list_item(text, "chargers", "id", "0123", item)` replaces only the list item whose `id`
  equals `"0123"` (compared as `str`), appends `item` when there is none, or deletes it with `item=None`;
  the other items keep their lines and comments.
- `merge_yaml_text(engine.config_text, data, keys={"devices": "device_id"}, mask="********")` returns the text of
  `data` keeping the layout of the current text: only changed nodes are rewritten, list items are aligned by the
  registered key (else `name` / `id`), masked values count as unchanged, and `yaml.safe_load(result) == data` is
  guaranteed (plain dump as fallback, only for a base that is empty / not a YAML mapping / unparsable or an edit that cannot be verified). Anchors / aliases are kept: a change of a shared anchor edits the anchor when all uses changed alike, otherwise only the diverging alias is written out as its value. `BaseEngine` uses it wherever `config_text` is regenerated; set
  `yaml_identity_keys` / `yaml_mask` on the engine. `config_data(model)` gives the set fields of a config.
- `default_config_path("sme-foo-sim", BUNDLED_DEMO)` returns `~/.sme-foo-sim/config.yaml` (the file used
  without `-c`), copying the bundled demo there on the first run; `user_data_dir("sme-foo-sim")` is
  `~/.sme-foo-sim`.

#### Config text errors

`sme_sim_common.config_errors` turns a YAML / JSON syntax error or a pydantic `ValidationError` of a config text
into one line per error: `[<source>:]<line>: <path>: <message> (hint: ...)`. List items in the path are named by
their `name` / `id` (`devices[PCS-1].points[p_setpoint].datatype`), the line comes from the text, and generic
hints cover unknown keys ("did you mean 'datatype:'?") and unquoted `ON` / `OFF` read as booleans.

- `locate_errors(exc, text, *, model=None, item_keys=("name", "id"), locate=None, hints=None, extra=None)` ->
  `[LocatedError]`; `format_errors(exc, text, source=None, **kw)` -> `[str]`.
- `LocatedError(message, path, loc_path, line, column, hint)`: `.text(source=None)`, `.to_row_error(sheet="config")`
  (the `error_details` item shape of the Excel import).
- `ConfigError(errors)`: `str()` is one line per error without a source; `.text(source)` prefixes `<source>:`.
  `load_file_checked(path, model_cls, **kw)` is `load_file` raising it.
- Product hooks are plain functions: `locate(message, data) -> loc` for model-level errors without a `loc`
  (or `{"loc": loc, "message": text}` to also give the message shown there, e.g. without your own
  `"D1/AV2: "` owner prefix that the path already says, #58; common only drops a single `"<owner>: "` itself),
  `hints(err, loc, message) -> str | None` (tried first), `extra(data) -> [message]` for further problems.
  Pass them as `make_base_app(..., config_errors={"locate": ..., "hints": ...})` and
  `run_validate(..., config_model=Model, config_errors={...})`.
- `PUT /api/config` and `PUT /api/devices/{device}/config` answer 400 with `detail` / `error` (the lines joined
  with `"; "`), `errors` (one line each) and `error_details` (`{sheet: "config", message, path, line}`).
  `<prog> validate` prints `<file>: invalid, N error(s)` and then `<file>:<line>: ...` lines (exit code 2).
- Excel import messages keep their text; `pydantic_errors(..., model=Model)` adds the same hints, and
  `RowError.text()` is the single text rendering of a structured error.

### MCP endpoint, `/healthz`, JSON logs

`pip install "sme-sim-common[mcp]"` adds the official `mcp` SDK (2.x). The product registers tools, usually
one per existing HTTP API operation, and serves them on its own web port at `/mcp` (MCP streamable HTTP,
stateless, JSON responses); there is no extra port.

```python
from sme_sim_common.logs import setup_logging
from sme_sim_common.mcp_server import McpRegistry, ToolError, register_base_tools

setup_logging(verbose=args.verbose, log_format=args.log_format)   # add_common_args(..., log_format=True)
app = make_base_app(engine, ...)

mcp = McpRegistry("sme-ocpp-sim", version=__version__)
register_base_tools(mcp, app)        # get_version, get_state, export_config, set_simulation
mcp.register_http_tool("list_chargers", "List the simulated charge points.", "GET", "/api/chargers")
mcp.register_http_tool("plug_in", "Plug a vehicle into a connector.", "POST",
                       "/api/chargers/{id}/plug", PlugArgs)    # pydantic model -> inputSchema

@mcp.tool(input_schema={"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]})
async def charger_meter(args):
    """Current meter value of one charge point (Wh)."""
    cp = engine.find(args["id"])
    if cp is None:
        raise ToolError(f"unknown charge point {args['id']}")
    return {"id": cp.id, "wh": cp.meter_wh}

mcp.mount(app, host=args.host)       # before run_web(app, args)
```

```bash
claude mcp add --transport http sme-ocpp-sim http://127.0.0.1:8082/mcp
```

- `register_tool(name, description, input_schema=None, handler=None, *, read_only=None, destructive=None)`;
  `input_schema` is a JSON schema dict (`type: object`), a pydantic model class (the handler then receives a
  validated instance) or `None`. Handlers may be async. A `str` result is text, a `dict` is JSON text plus
  `structuredContent`.
- Errors: `ToolError`, `bad(...)` / `HTTPException`, `ValueError`, `TypeError`, `LookupError` and argument
  validation errors (pydantic model or JSON schema dict) become MCP tool errors (`isError: true`) with the message; other exceptions are logged
  and returned as tool errors too. An unknown tool name is a JSON-RPC error (`-32602`).
- `register_http_tool(name, description, method, path, input_schema=None, *, body="json")` calls the
  product's own route in-process (same validation and hooks as the web UI). `{param}` in `path` comes from the
  argument of that name; the rest is the JSON body (`body="text"`: the `body` argument as text; `GET`: query
  parameters). A status >= 400 is a tool error.
- `mount(app, path="/mcp", *, host=None)`: on a loopback `host` (the default) requests with a non-loopback
  `Host` / `Origin` header are refused (DNS-rebinding protection of `/mcp` only; the `/api/*` routes are
  unchanged). Pass `args.host`, so `--host 0.0.0.0` (Docker) accepts the LAN host name. Like the web UI, the
  endpoint has no authentication.
- stdio: `await mcp.run_stdio(app)` runs the app lifespan (engine) and serves MCP on stdin/stdout, for
  clients that launch the simulator themselves. Root log handlers on stdout are moved to stderr; the product
  must not `print` to stdout in that mode. Claude Desktop can also reach the
  HTTP endpoint through a stdio bridge such as `npx mcp-remote http://127.0.0.1:8082/mcp`.
- `make_base_app` always serves `GET /healthz` (`{"status": "ok", ...}`, for Docker / k8s probes).
- `logs.setup_logging(verbose=, log_format="text"|"json")` replaces `logging.basicConfig`; `json` writes one
  object per line (`ts`, `level`, `logger`, `message`, `extra` fields, `exc`). `add_common_args(...,
  log_format=True)` adds `--log-format`, and `run_web` then routes uvicorn's logs through the same handler. A
  product that keeps `log_format: json` in its config passes that value to `setup_logging` and sets
  `args.log_format` to it before `run_web`.

### Optional token auth

Off by default; with no token nothing changes. `add_common_args` adds `--token` (default `$SME_SIM_TOKEN`, the
flag wins), and `run_web` then wraps the app in `sme_sim_common.auth.TokenAuthMiddleware` (pure ASGI, HTTP and
WebSocket, so the UI, the HTTP API, `/ws` and `/mcp` are all covered; `GET /healthz` stays open):

```bash
sme-x-sim --host 0.0.0.0 --token "$(openssl rand -hex 16)"
docker run -p 8090:8090 -e SME_SIM_TOKEN=change-me <image>
```

- Scripts / MCP clients send `Authorization: Bearer <token>`.
- A browser opens `http://host:port/?token=<token>` once: the token is checked, stored in an HttpOnly,
  SameSite=Strict cookie (`sme_sim_token_<port>`) and the browser is redirected to the same URL without it.
  Without the cookie a browser gets a small token form (en / ja / zh by `Accept-Language`);
  other clients get `401` (`{"detail", "error"}`).
  The auto-opened browser URL already carries `?token=`.
- WebSocket: no / wrong token, or an `Origin` that is not the same host, closes with `1008` (the Origin check only
  applies when a token is set).
- `token=` is masked as `token=***` in the uvicorn access log.
- The token protects only the web UI / HTTP API port, not a product's other ports (Modbus TCP, BACnet/IP, the
  OCPP Mini CSMS, ...). Products serving their app without `run_web` wrap it themselves:
  `app = TokenAuthMiddleware(app, token)`.

### Migration notes

- `state` is an instance attribute of `BaseEngine` (the result of `_build`); a subclass must not define a
  `state()` method.
- `BaseEngine.event_history(limit)` is the common event log; it does not clash with a product's own history
  (e.g. a per-point `history(device_id, key)` API).
- The routes of a FastAPI `APIRouter` passed in `product_routers` are flattened into `app.routes` (no
  `include_router` wrapper); they remain `APIRoute`s, dependency injection works as usual.

### Tests and packaging

- The pytest plugin (asyncio timeout + hang dump) is activated automatically through the `pytest11`
  entry point.
- The PyInstaller hook (`pyinstaller40` entry point) collects the common static files and the uvicorn
  hidden imports, so product spec files list only their own files.
- `python -m sme_sim_common.third_party_licenses --dist <dist_name> --extra-dist pyinstaller -o
  build/third-party/THIRD-PARTY-LICENSES.txt` writes the full license texts of what a distribution ships: the
  product and its requirement closure in the build environment (every license file in the `.dist-info`,
  including `licenses/` and `sboms/`), build tools that embed code (the PyInstaller bootloader) and the CPython
  `LICENSE.txt` of the build interpreter. Stdlib only (plus `packaging` or pip's vendored copy). Products run it
  at build time (spec, `release.yml`, Docker builder stage) and ship the result with `LICENSE` and the
  hand-written `THIRD-PARTY-NOTICES`; see `templates/CHECKLIST.md` section 4 for `--dist <dist_name>[extra,...]`,
  `--all-extras`, `-r`, `--prefix`, `--include`, `--exclude` and `--fallback-dir`.

## Series port table

Default web UI ports, so that sibling products can run side by side. New products register here first.

| Product | Default HTTP port |
|---|---|
| SME BACnetSim | 8080 |
| SME ModbusSim | 8081 |
| SME OCPPSim | 8082 |
| SME SerialHub | TBD |

## Series accent table

| Product | `--accent` | `--accent-ink` | `--accent-weak` | Dark theme |
|---|---|---|---|---|
| SME BACnetSim | `#087def` (brand blue, shell default) | `#fff` | `#e7f2fe` | shell default (`#3d9bff` / `#fff` / `#11304f`) |
| SME ModbusSim | `#0f766e` (teal) | `#ffffff` | `#ccfbf1` | `#2dd4bf` / `#042f2e` / `#134e4a` |
| SME OCPPSim | `#b45309` (amber) | `#ffffff` | `#fef3c7` | `#fbbf24` / `#451a03` / `#78350f` |
| SME SerialHub | TBD | TBD | TBD | TBD |

## What belongs in common

Product work never waits for a common release.

- **Product first, promote later.** A new helper starts in the product's own module. It moves into common
  only when a second product needs it; the first product then switches to the common version.
- **Hooks, not protocols.** Common may gain an extension point (a hook, an optional parameter) that a
  product needs. Protocol-specific behavior (BACnet, Modbus, OCPP, ...) stays in the product.
- **Registry changes are docs only.** Adding a row to the port or accent table needs a pull request but no
  release.
- **Core shape changes are a design discussion.** If a product needs a different shape of
  `make_base_app` or `BaseEngine` rather than a new hook, open an issue first instead of patching it in.

## Versioning

- Semantic Versioning. Within a major version only backward-compatible additions (new keys, new optional
  parameters, new modules) and fixes; breaking changes go to the next major version (2.0.0, see CHANGELOG).
- Products pin the exact common version (`sme-sim-common==X.Y.Z`) and move to a new version deliberately,
  after running their own tests against it.
- The single version source is `sme_sim_common.__version__`; `Shell.version` carries the same value.

## Templates

See [`templates/CHECKLIST.md`](templates/CHECKLIST.md) for adopting the templates in a new or migrated
product (placeholders, port / accent registration, i18n rules, PyInstaller, PyPI trusted publishing).

## Releasing sme-sim-common

1. Release candidate first: set `__version__` to `x.y.zrcN`, add the CHANGELOG section, merge the release
   pull request and push the tag `vx.y.zrcN`. Each product pins `==x.y.zrcN`, runs its tests and reports.
2. When every product reports OK on the latest rc, merge the rc sections into `## [x.y.z] - YYYY-MM-DD`, set
   `__version__ = "x.y.z"` and push the tag `vx.y.z` the same way. Products then pin `==x.y.z`.
3. A tag push `.github/workflows/release.yml` builds the sdist and wheel, checks them with
   `twine`, publishes to PyPI with trusted publishing (environment `pypi`) and creates the GitHub Release
   with the CHANGELOG section as notes. The workflow file name `release.yml` and the environment name
   `pypi` are registered on PyPI; do not rename them.

## License

MIT — see [LICENSE](LICENSE).
