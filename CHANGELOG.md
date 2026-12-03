# Changelog

All notable changes to sme-sim-common are documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/).

## [2.0.1rc3] - 2026-12-03

### Fixed
- `third_party_licenses` follows optional extras (#65): `--dist NAME[extra,...]` (PEP 508 style, names and
  extras PEP 503-normalized) adds the requirements of those extras to the closure, recursively with the extras
  written in each requirement; a missing dependency of a requested extra, or an extra the distribution does not
  declare, is an error. New `--all-extras`: for each `--dist`, also every extra whose requirements are all
  installed (extras with missing dependencies are skipped).
- `third_party_licenses` no longer copies a product's own summaries (#65): files named `THIRD-PARTY-NOTICES`
  (any extension) or `THIRD-PARTY-LICENSES*` in a `.dist-info` are skipped, and identical license texts are
  kept once per distribution section.
- Template `release.yml`: the commented Dockerfile snippet had its three `RUN` lines glued into one (the
  generator command became a shell comment); restored with `\` continuations and added
  `--name "{{display_name}}"` so the image's file is not titled "this distribution" (#66).
- Template `CHECKLIST.md` section 4, `release.yml` and spec comments, README: `--dist <dist_name>[extra,...]` /
  `--all-extras` for optional extras bundled in the exe.

### Product integration
- sme-ocpp-sim can replace its extra `--dist paramiko` with `--dist sme-ocpp-sim[sftp]` (or `--all-extras`),
  which also brings in bcrypt / PyNaCl / invoke from the extra's closure.

## [2.0.1rc2] - 2026-12-03

### Added
- `python -m sme_sim_common.third_party_licenses` (module `sme_sim_common/third_party_licenses.py`, from
  sme-modbus-sim's `scripts/third_party_licenses.py`): writes `THIRD-PARTY-LICENSES.txt` with the full license
  texts of what a distribution ships: `--dist` roots and / or `-r` requirements files with their requirement
  closure for the running platform (markers and extras evaluated; all installed distributions without them),
  every license-like file in each `.dist-info` including `licenses/` and `sboms/`, `--extra-dist` tools that
  embed code (the PyInstaller bootloader), `--include [TITLE=]PATH` files, and the CPython `LICENSE.txt` of the
  build interpreter (covers OpenSSL / libffi / ... of Windows CPython). Also `--prefix` (Docker builder
  `pip install --prefix`), `--exclude`, `--fallback-dir`, `--name`. Stdlib only (plus `packaging` or pip's
  vendored copy); deterministic output.

### Changed
- Templates switch from pip-licenses to the two-file model: a committed, hand-written `THIRD-PARTY-NOTICES`
  (new skeleton `templates/THIRD-PARTY-NOTICES`: per-distribution summary, dependency table, CPython,
  PyInstaller bootloader exception, Docker base image source note) plus `THIRD-PARTY-LICENSES.txt` generated
  at build time. `CHECKLIST.md` section 4, the spec (generates the file and bundles it with `LICENSE` and
  `THIRD-PARTY-NOTICES`), `release.yml` (generate step before pyinstaller; attaches `LICENSE`,
  `THIRD-PARTY-NOTICES` and `<dist_name>-<tag>-THIRD-PARTY-LICENSES-windows.txt`; Dockerfile snippet in the
  commented `docker` job) and `docs/{en,ja,zh}/license.md`.

### Product integration
- Pin `sme-sim-common==2.0.1rc2`. Products generate `THIRD-PARTY-LICENSES.txt` with
  `python -m sme_sim_common.third_party_licenses` at build time (exe: spec + `release.yml`; Docker: builder
  stage, per architecture) and ship it with `LICENSE` and `THIRD-PARTY-NOTICES` in the exe, the GitHub Release
  and `/app` of the Docker image. sme-modbus-sim can replace `scripts/third_party_licenses.py` with it
  (`-r requirements.txt --include "SME ModbusSim (MIT)=LICENSE" --include "SunSpec model definitions
  (Apache-2.0)=sme_modbus_sim/data/sunspec/LICENSE" --fallback-dir scripts/licenses --name "SME ModbusSim"`).

## [2.0.1rc1] - 2026-12-03

### Changed
- Copyright holder is `smartedge-tech.com` (#62): the shell copyright line (footer and About,
  `shell.footer.copyright`, en / ja / zh-CN) defaults to `© {year} smartedge-tech.com · {license} License ·
  v{version}` instead of `© {year} {product} contributors · ...`; `LICENSE` and `templates/LICENSE` read
  `Copyright (c) 2026 smartedge-tech.com`. `Shell.init({copyright})` still overrides the line.
- Package license metadata uses the SPDX form (`license = "MIT"`, `license-files = ["LICENSE"]`, no license
  classifier; build requires `setuptools>=77`); the wheel carries `License-Expression: MIT`. Same change in
  `templates/pyproject.toml`.

### Added
- Templates: guidance and wiring for `THIRD-PARTY-NOTICES` in product executables: `CHECKLIST.md` (generate it
  from the build venv with pip-licenses, plus the Python / PyInstaller entries), the spec bundles `LICENSE` and
  `THIRD-PARTY-NOTICES`, `release.yml` attaches `THIRD-PARTY-NOTICES` to the GitHub Release, and the
  `docs/{en,ja,zh}/license.md` pages.
- PyInstaller hook bundles sme-sim-common's own metadata (`copy_metadata`), so its LICENSE is inside the exe.

### Product integration
- Pin `sme-sim-common==2.0.1rc1`. A product that overrides `Shell.init({copyright})` only to name
  `smartedge-tech.com` can drop the override; tests asserting `contributors` in the footer need updating.

## [2.0.0] - 2026-12-02

Major version: products' released versions depend on `sme-sim-common<2`, so they never pick up this release.
Products now pin the exact common version (`==X.Y.Z`; release candidates first, `==X.Y.ZrcN`).
Release candidates 2.0.0rc1–rc4 were accepted by sme-modbus-sim, sme-bacnet-sim and sme-ocpp-sim.

### Breaking
- `POST /api/simulation`: `running` must be a JSON boolean and `time_scale` a JSON number (`"false"`, `0`, `1`,
  `"5"` are 400) (#38).
- A key given twice in YAML or JSON is an error with its line (HTTP 400, `load_file` / `validate`); merge-key
  (`<<`) overrides are still allowed (#39).
- `PUT /api/config` with an empty, blank or comment-only text is 400 and the config is kept (#38).
- An import whose extension is neither `.xlsx` nor a registered import hook is 400 "unsupported file type" (#38).
- Behavior PUT rejects unknown parameters, non-finite numbers, `sine.period <= 0` and `min > max` with 400 (#37).
- A `.json` config text that has no JSON form (non-string keys, NaN, infinity) is refused with 400 / `ValueError`
  instead of being written as YAML (#29).
- `make_behavior` (config load) rejects unknown behavior parameters, with a did-you-mean hint: a config file
  with stray behavior keys no longer loads (#48).
- `default_config_path` / `user_data_dir` raise `OSError` (was `RuntimeError`) when the home directory cannot be
  determined, as documented (#47).
- `BaseEngine.is_dirty()` no longer includes the text-edited state; `dirty` is `text_edited_dirty() or
  is_dirty()` (#43).

### Added
- Product interfaces: what common cannot decide for every product is an overridable method common calls, listed
  in README "Product interfaces". New: `BaseEngine.clock_keys_to_write(old_config, new_config)` (simulation keys
  written even when equal to the run-time value, #30) and `BaseEngine.locate_import_error(filename, error)`
  (row / column of an import apply error, #39; the `make_base_app(import_locate=...)` parameter still wins).
- `load_yaml` / `DuplicateKeyError` / `ConfigTextError` (#39); `BaseEngine.mark_clock_deliberate(keys)` (#30).
- `merge_yaml_text(..., donor=text)` and `BaseEngine.render_config_text(..., donor=text)`: a list item that is
  inserted and equals an item of a block list of the older `donor` text is copied from there as written, with its
  comment lines, instead of being dumped.
- Config edit lock (#42): `engine.config_lock` / `app.state.config_lock` (`ConfigEditLock`, task-reentrant;
  `engine_config_lock(engine)` for engines that are not a `BaseEngine`). Common holds it on every route that reads,
  changes and reloads the config.
- `BaseEngine.text_edited_dirty()` (#43), `UndoStore.peek()` (#44), `make_behavior(..., schema=)` /
  `check_behavior_values(spec, schema)`: unknown parameters are checked against the product's behavior schema (#48).
- Import error location gets this import's context (#55): an import hook may return a 4th item `locate`
  (`locate(located_error)`, asked first), and `import_locate` / `BaseEngine.locate_import_error` get
  `content={filename: bytes}` (the upload) when they accept that keyword. A locator may return
  `(row, column)`, `(sheet, row, column)` or `{sheet?, row?, column?}`; `sheet` replaces the file name in
  `error_details`. Existing hooks and locators work unchanged.
- `config_errors["locate"]` may return `{"loc": loc, "message": text}` to give the message shown at that location
  as well (#58): a product whose messages carry its own owner chain (`"D1/AV2: <reason>"`) drops it there, so the
  location is not said twice. Common still only drops a single `"<owner>: "` prefix itself. A plain `loc` works
  as before.

### Changed
- Release workflow: after the PyPI upload it waits (up to 10 min) until `pip` sees the new version before it
  creates the GitHub release, so products are told about a release only once it can be installed (#35).

### Fixed
- Undo of a device delete lost the comments of that device (#28). With nothing changed since the delete, the undo
  now restores the configuration text from before the delete byte for byte (as the import undo does); after other
  edits the device is re-inserted at its old position from its old lines (`donor`), and the other edits are kept.
  A product that overrides `render_config_text` without a `donor` parameter keeps working (it is only passed when
  accepted); its re-inserted device is then dumped as before.
- A `.json` config file stays JSON (#29): `merge_yaml_text` re-serializes a JSON base as JSON (key order, indent,
  `\uXXXX` escaping, final newline of the base); YAML put, imported or reloaded for a `.json` config is converted
  to JSON when accepted; `write_config_text` converts or refuses for a `.json` path.
- Run / pause and `time_scale` set from the UI no longer reach the config file (#30): re-rendered text keeps the
  `simulation` block as written, the run-time record is reset by user texts and deliberate config changes (also
  in `regen_text`'s merge fallback), and an import's own clock values are written. Pause and scale still survive
  device edits and undo (#17). A `dump_config` returning a `str` owns the whole text, clock included.
- A comment- or formatting-only `PUT /api/config` no longer drops the saved text; putting the original text back
  clears the unsaved-changes flag (#31).
- `merge_yaml_text` writes back a change of type alone (`1` → `1.0` / `true`, at any depth); change detection and
  the round-trip check compare types (#32).
- `merge_yaml_text` keeps comments when a list item is removed (also from scalar lists), when a list is reordered
  (items move with their comment lines), and when an item's identity key changes (paired with the old item by
  position or by similarity, also next to inserts / removes); duplicated identity keys and identical items keep
  their own text; self-referencing anchors no longer recurse endlessly (#33).
- The `?token=` redirect re-encodes its target from the raw request path: non-ASCII paths no longer give 500,
  `%3F` / `%20` no longer change or break the target (#34).
- Expression evaluation is bounded (#36): integer results ≤ 10000 bits, str / list / tuple ≤ 10000 items,
  expressions ≤ 4096 characters; `**`, `*`, `+`, `%`, `sum`, `round` are guarded. Constant cases such as
  `9**9**9` are 400 at validation; run-time cases such as `t**t**t` raise `ExpressionError` at once instead of
  hanging the process.
- Behavior PUT validates the whole spec before applying anything; a 500 can no longer leave a change applied (#37).
- Non-UTF-8 bodies of `PUT /api/config` / `PUT /api/devices/{device}/config` are 400 naming the line (#38).
- Located errors (#39): whole-config errors of a device config PUT, import apply failures (`error_details` with
  the file name, path / line, and row / column from the product), `validate` file errors (directory, missing,
  non-UTF-8), duplicate keys and a non-mapping top level (`ConfigTextError`, names the actual type). Errors of
  `PUT /api/config`, `validate` and import are sorted by line (no line last; Excel errors stay in row order), and a
  leading `<owner>: ` is dropped when the path or the Excel row already names that owner
  (`devices[zz]: unknown template`).
- `read_sheet` skips the help row only when every cell except the first equals that column's help text (dynamic
  columns included); the first cell no longer matters, so a cleared / rewritten first cell no longer imports the
  help row as data (#41).
- `merge_yaml_text` keeps YAML anchors and aliases: a changed shared anchor is edited in place (or only the alias
  that diverges is written out), merge keys (`<<: *base`) are kept, and alias list items (`- *name`) move, go and
  stay with their comments, instead of the whole document or list being rewritten (#40).
- Concurrent config edits (device create / duplicate / delete / config PUT, `PUT /api/config`, save, import,
  `/api/simulation`, undo, behavior PUT) no longer overwrite each other (#42).
- A comment-only `PUT /api/config` is dirty again in products that override `is_dirty()` (#43).
- `POST /api/undo/{token}` uses up the token only on success or conflict (409); other failures keep it for a
  retry (#44).
- An error of `behavior_targets_hook` is 404 (`KeyError`) or 400 (others) instead of 500 (#45).
- `TokenAuthMiddleware` accepts non-ASCII Bearer tokens (raw header bytes compared, like cookie / query) (#46).
- Unknown behavior / template parameter errors carry a did-you-mean hint (#48).
- `merge_yaml_text` edits flow mappings / flow sequences entry by entry (delete, insert, change, reorder),
  keeping brackets, spacing, quoting, comments and anchors (also `<<:`, `? key`, alias keys), instead of re-dumping
  the whole flow node (#50).
- Undoing a device delete after other edits restores the device exactly as written, with its comments and the
  blank lines above it, even when the product model coerces values or fills in defaults: the raw item of the
  pre-delete text is re-inserted and `donor` matching compares through `yaml_normalize`; .json configs keep each
  list item's own key order when items are deleted or restored (#52).
- `PUT /api/config`: errors raised by the product's reload (build / bind errors, ValidationErrors) return located
  `error_details` (path / line) like device config PUT and import; errors that cannot be located are unchanged
  (#53).
- .json configs: a list item restored from `donor` (undo of a delete after other edits) keeps the donor's key
  order instead of the product data's field order; keys not in the donor item come last (#57).

### Product integration
- Pin `sme-sim-common==2.0.0`.
- `.json` config files (#29): save through `write_config_text` (it converts YAML to JSON for a `.json` path and
  refuses text with no JSON form). A product with its own save path (sme-ocpp-sim `write_back_checked`) must call
  it or do the same check.
- Run-time clock (#30): if the product changes `simulation.running` / `time_scale` itself, or its import hooks
  rebuild the simulation block, override `BaseEngine.clock_keys_to_write` (return only your own keys).
- Comment-only edits (#31, #43): `PUT /api/config` calls `BaseEngine.mark_text_edited()`; common decides the
  text-edited part of `dirty`. An `is_dirty` override only adds product reasons (e.g. masked secrets) and need not
  check `_text_edited`.
- Config edit lock (#42): wrap every own route that reads, changes and reloads the config (including product
  replacements of common routes) in `async with engine.config_lock:`. sme-ocpp-sim: `behavior_apply` uses it
  instead of `_behavior_lock`.
- `behavior_targets_hook` (#45): raise `KeyError` for a device unknown to the product (404).
- Behavior schema (#48): a product that extends `BEHAVIOR_SCHEMA` passes the same list to `make_behavior(...,
  schema=)` as to `create_app(behavior_schema=)`.
- Excel import errors (#39): implement `BaseEngine.locate_import_error` (or pass `import_locate=`) to get row /
  column of apply errors.
- Strict inputs (#37, #38, #39): tests that relied on lenient `running` / `time_scale`, unknown behavior
  parameters, duplicate keys, empty config PUT or unknown import extensions need updating (see Breaking).
- sme-bacnet-sim overrides `render_config_text`: accept `donor=` and pass it to `merge_yaml_text` so undo of a
  device delete keeps its lines after other edits (#28, sme-bacnet-sim#42).
- Undo of a device delete (#52): a product whose model coerces values needs `yaml_normalize` (already required
  for coercing models).
- BACnet (sme-bacnet-sim#44): return `locate` from the Excel / EDE import hooks, mapping config paths to the
  sheet / row / column (EDE: row) the parser read them from.
- BACnet (sme-bacnet-sim#45): return `{"loc": ..., "message": <reason without "D1/AV2: ">}` from the
  `config_errors["locate"]` hook (for a location that only reaches the device, keep `"AV2: <reason>"`).

## [1.5.1] - 2026-12-02

### Added
- `merge_yaml_text(..., normalize=callable)` and the `BaseEngine.yaml_normalize` hook (a method, or a
  `staticmethod`, taking the config data): what counts as changed is decided on `normalize(old)` vs
  `normalize(new)`, e.g. `Config.model_validate(d).model_dump(mode="json", exclude_defaults=True)`. A path whose
  normalized value is unchanged keeps the text as written even when the raw data differs, so a validator coercing
  `HeartbeatInterval: 60` to `"60"` no longer rewrites the line as `'60'`, and a config rebuilt with a full
  `model_dump()` (every field set) no longer adds its defaults to the file. Paths that really changed take the raw
  value of the new data. The web layer passes `engine.yaml_normalize` for engines without `render_config_text`.
  A failing `normalize` is ignored (raw comparison, as in 1.5.0). Requested by sme-ocpp-sim.
- `write_config_text(path, text)` (`sme_sim_common.config`): atomic write that keeps the CRLF line ends and the
  UTF-8 BOM of the file it replaces.

### Fixed
- Saving a CRLF config file (`BaseEngine.save_config`, `POST /api/config/save`) no longer turns it into LF, which
  showed the whole file as changed in git and broke the byte-for-byte promise of 1.5.0 (#21): config texts are LF
  in memory (universal newlines), the save now writes them with the file's line ends and BOM. Reported by
  sme-modbus-sim.

## [1.5.0] - 2026-12-02

### Added
- Layout-preserving YAML write-back (#21). `sme_sim_common.yaml_merge.merge_yaml_text(base_text, new_data,
  keys=None, *, mask=None)` returns YAML for `new_data` in which only the nodes whose value changed are rewritten:
  comments, key order, quoting, flow / block style and indentation of everything else stay byte for byte.
  - The base is the product's current `config_text` (what was loaded, PUT or imported), not the file on disk.
  - Semantic diff and positions both come from PyYAML (YAML 1.1: unquoted `on` / `off` are bools, `8:30` is 510,
    dates are dates). The result is verified with `yaml.safe_load(result) == new_data`; when that fails, or the
    base is empty / JSON / not a mapping / unparsable, the plain `dump_yaml` output is returned (comments lost).
    No new dependency (ruamel.yaml is not used).
  - Removed keys / list items go together with the comment lines right above them; new ones are inserted after
    their predecessor, written with only the fields given and with the file's indentation (and as one-line flow
    items when the siblings are). A changed quoted string keeps its quote style; flow collections stay flow.
  - List items are aligned by identity: `keys` maps a list path to a key or a tuple of keys (composite),
    e.g. `{"devices": "device_id", "devices[].objects": "name", "chargers[].variables": ("component", ...)}`;
    unregistered lists use `name`, then `id`, when every item has a unique one, else the index when the lengths
    match, else the list is replaced. A reordered list is rewritten as a whole.
  - `mask` (e.g. `"********"`): a value equal to it means "unchanged" (the base value is kept, or the key left out),
    so the placeholder never reaches the text. Byte order mark and CRLF of the base are kept.
- `sme_sim_common.yaml_merge.config_data(model)`: the data to merge, i.e. the fields that were set
  (`exclude_unset`, `exclude_none`) with YAML-native types kept (dates stay dates, enums become their value); a
  nested model edited in place (`cfg.simulation.running = False`) is included (#17) unless it equals the default.
- `BaseEngine.yaml_identity_keys` (class attribute, list path -> key / tuple of keys) and `BaseEngine.yaml_mask`;
  `BaseEngine.render_config_text(config, base=None)`.

- Behavior editor limits per point (#20): `behavior_targets_hook` may return dicts next to plain point names.
  `{"point": "coil1", "behavior_kinds": ["pulse", "expr", "follow"]}` limits the types
  `PUT /api/devices/{device}/points/{point}/behavior` accepts (removing the behavior / `none` is always allowed;
  other types are 400 naming the allowed ones) and the types `Shell.behaviorEditor` offers for that point.
  `{"point": "ir1", "editable": false, "reason": "..."}` lists a point that exists but cannot take a behavior:
  PUT answers 409 with the reason as `detail` (404 stays for unknown points), and the editor shows the reason as
  an error toast instead of opening. With any dict item, `GET /api/devices/{device}/behavior-targets` also
  answers `"targets": [{point, editable, behavior_kinds?, reason?}, ...]`. `Shell.behaviorEditor({..., kinds})`
  limits the type list from the front end only. Opt-in: return dict items from `behavior_targets_hook`; hooks
  returning plain names behave as before.

- `sme_sim_common.config_errors`: located config text errors, one line per error
  (`[<source>:]<line>: <path>: <message> (hint: ...)`) — `locate_errors`, `format_errors`, `ConfigError`,
  `LocatedError` (`.text()`, `.to_row_error()`), `load_file_checked`, `config_put_error`, `error_hint`. List items
  in paths are named by `name` / `id`, YAML / JSON line numbers, YAML / JSON syntax error line and column,
  "did you mean" for unknown keys, a hint for unquoted ON / OFF read as booleans. Product-specific locating /
  hints / extra checks come in through plain function parameters (`locate=`, `hints=`, `extra=`); `str(ConfigError)`
  has no source prefix, `.text(source)` adds it (#23).
- `make_base_app(config_errors={...})` and `run_validate(config_model=..., config_errors={...})` pass those hooks
  through. `RowError.text()` is the single text rendering of a structured error (#23).

### Changed
- Everywhere `config_text` is regenerated it is now merged into the current text instead of re-dumped:
  `BaseEngine.config_changed()`, `BaseEngine.reload(cfg)` without text, the device routes of `make_base_app`
  (add / delete / duplicate / config edit and their undo) and imports without a text (Excel). Engines without
  `render_config_text` (sme-bacnet-sim) get the same in the web routes through `merge_yaml_text(engine.config_text,
  config_data(cfg), engine.yaml_identity_keys, mask=engine.yaml_mask)` (attributes optional).
- `BaseEngine` without a text dumps only the fields that were set (first save included), not every default.
- `BaseEngine.dump_config` may return a `dict` (merged into the current text) or, as before, a `str` (used as is,
  no merge). Not overridden, the set fields of the config are merged.
- `PUT /api/config` with a text that contains `engine.yaml_mask` reloads the parsed config without that text
  (`reload(cfg, None)`): the masked text never becomes `config_text`. Any other PUT text is still kept and saved as
  sent.
- `PUT /api/config` and `PUT /api/devices/{device}/config`: a body that does not parse / validate answers 400 with
  `detail` / `error` (still one string: the located lines joined with `"; "`) plus `errors` and `error_details`
  (`{sheet: "config", message, path, line}`), so `Shell.importResult` can show them. A YAML syntax error of the
  device config PUT now reads `line N: YAML syntax error: ...` instead of `invalid YAML: ...` (#23).
- `<prog> validate` prints `<file>: invalid, N error(s)` followed by one `<file>:<line>: ...` line per config
  error (exit code still 2) (#23).
- `pydantic_errors(..., model=None, hints=None)` appends ` (hint: ...)` when a hint applies; Excel message texts
  are otherwise unchanged (#23).

### Fixed
- `Shell.importResult`: "Copy all" now writes the section titles and a tab-separated Sheet / Row / Column / Message
  table in the UI language instead of the English backend row labels; backend messages are copied verbatim (#19).
- The token form (401 HTML page shown when `--token` / `SME_SIM_TOKEN` is set) is now localized: en / ja / zh,
  chosen by `Accept-Language` (default en) (#19).
- `Shell.logFilter`: the exported CSV file name time stamp (`<name>-yyyyMMddHHmmss.csv`) now uses local time instead
  of UTC. The `time` column inside the CSV is unchanged and stays UTC ISO 8601 (`...Z`) (#19).

### Product integration
- BaseEngine products (Modbus, OCPP, SerialHub): nothing is required. Register identity keys for lists whose items
  have no unique `name` / `id` (`yaml_identity_keys = {...}`) and the mask placeholder (`yaml_mask = "********"`).
  A `dump_config` override that returns a `str` keeps the old full re-dump: return the dict instead to get the merge
  (OCPP: the dict of its `model_serializer`). A product that writes the file itself can call `merge_yaml_text`.
- Own engines (sme-bacnet-sim): call `merge_yaml_text(self.config_text, data, keys)` where `config_text` is
  regenerated (`config_changed`, `reload(cfg)` without text) and set `yaml_identity_keys` on the engine for the
  common web routes.
- Tests that asserted the old re-dump (defaults spelled out, comments dropped) need updating.
- Config errors (#23): sme-modbus-sim drops the generic part of its `config_errors.py` and the `PUT /api/config`
  route workaround, passing its message locator / protocol hints / partial checks as
  `config_errors={"locate": ..., "hints": ..., "extra": ...}` to `make_base_app` and `run_validate`. sme-ocpp-sim
  gets located lines and `error_details` for `PUT /api/config` as is (it has no config `validate` command; its
  start-up config errors are its own, #49). sme-bacnet-sim: `run_validate` output becomes one located line per error, its
  duplicate `_bad()` can go and `pydantic_errors(..., model=...)` replaces its `_pydantic_errors`.

## [1.4.1] - 2026-12-02

### Fixed
- Device add / delete / duplicate / config edit and their undo no longer reset a paused simulation or a changed
  `time_scale` to the defaults (running, x1) when the config file has no `simulation:` block (#17). `set_running`
  edits `config.simulation` in place, so `apply_devices`' `model_dump(exclude_unset=True)` dropped the block; it is
  now dumped from `config.simulation` itself. Affects every product with a `simulation` config section (BaseEngine
  products and sme-bacnet-sim); present since 1.3.
- Undoing an import keeps the current run / pause state and `time_scale` (the restored text itself is unchanged).

## [1.4.0] - 2026-12-02

### Added
- `sme_sim_common.config`: `user_data_dir(app_name)` (`~/.<app_name>`) and `default_config_path(app_name,
  bundled)` (`~/.<app_name>/config.yaml`; on the first run the directory is created and the bundled demo config
  is copied there, an existing file is never overwritten, nothing is copied when `bundled` is missing). No
  migration from older locations.
- `shell.css`: `--bg` token (`var(--surface)`) in the light, dark and `prefers-color-scheme: dark` blocks.
- Unsaved-changes tracking (backend): `BaseEngine.saved_text` / `dirty` (hook `is_dirty()`, default compares the parsed
  YAML normalised through the config model, so a re-dump that only changes formatting or spells out defaults is
  not dirty; a comment-only `PUT /api/config` calls `mark_dirty()`) / `mark_saved()` / `mark_dirty()` / `config_changed()` / `save_config(path=None)`; `reload()`
  recomputes it and every change is pushed as `{"type": "dirty", "dirty": bool}`. `make_base_app` adds `dirty` /
  `has_file` to the snapshot and installs `SaveTracker` (a 2xx `POST /api/config/save`, product route or not,
  calls `engine.mark_saved()`).
- Shell: `Shell.init({features: {...}})` switches for shell UI features (`dirty`, `undo`, `importResult`,
  `logFilter`, `behaviorEditor`; all on by default, unknown keys ignored with a console warning) and
  `Shell.feature(name)`. A feature only appears when the backend declares the capability.
- Shell: unsaved-changes marker (`features.dirty`). When `/api/state` reports `dirty` / `has_file`, a
  "Unsaved" button (`#sh-dirty`) follows the header status area; clicking it runs `POST /api/config/save`
  ("Not saved to file" + a hint when there is no config file). `beforeunload` asks while dirty. The shell opens
  no WebSocket: it reads `/api/state` on init and after its own save; products may forward `/ws` messages with
  `Shell.onMessage(msg)` (snapshot + `{"type":"dirty"}`) or call `Shell.refreshDirty()` after their own
  save / import / PUT. `Shell.dirty` and the `shell:dirtychange` window event expose the state. Strings in
  en / ja / zh. Backends without `dirty` see no change.
- Structured import errors: `sme_sim_common.xlsx.RowError` (`sheet`, `row?`, `column?`, `message`, `path?`,
  `line?`), `RowMessage` (a `str` that also carries its `RowError` in `.detail`), `parse_row_error(msg)` and
  `error_details(msgs)`. Plain product strings are parsed from `"<sheet> row N, column 'x': msg"` (column
  optional) or `"line N: msg"`; anything else becomes `message`. `pydantic_errors()` keeps its text and adds
  the sheet / row / column / pydantic `path`.
- `POST /api/config/import`: `errors` / `warnings` stay `[str]` with unchanged text; failures also carry
  `error_details` (top level and in `detail`), a success with warnings also carries `warning_details`. An
  import hook that raises (EDE / YAML / JSON parse errors) now also reports `errors` / `error_details` (pydantic
  `path`, YAML `line`); its `detail` stays the plain message text. `bad(..., errors=...)` adds `error_details`.
- Shell: `Shell.importResult(result, {file, summary})` (`features.importResult`) shows an import result dialog
  (`#sh-import-result`): summary, Sheet / Row / Column / Message table of every error and every warning, and
  "Copy all". It reads `error_details` / `warning_details` and falls back to parsing the strings for older
  backends. It only opens when the product calls it; the shell has no import entry of its own and does not
  watch requests. Strings in en / ja / zh.
- Undo for device deletes and imports (`undo` feature, on by default; `features={"undo": False}` turns it
  off). `sme_sim_common.undo.UndoStore` keeps entries 120 s, at most 20, each token works once;
  `POST /api/undo/{token}` answers `{"ok": true, "runtime_restored": bool}`, 404 for an unknown / used / expired
  token, 409 when the entry no longer applies. `DELETE /api/devices/{name}` now answers `{"ok": true, "undo"}`
  and its undo puts the device back at its old list position (409 when the key is taken again); optional
  `device_capture_hook(engine, key)` / `device_restore_hook(engine, key, state)` carry run-time values across
  the reload (`runtime_restored: true`). A successful `POST /api/config/import` adds `undo`: it restores the
  unmasked configuration text from before the import (comments kept) and is 409 once `config_text` changed
  (run / pause and the time scale do not count). Responses never carry device or configuration content.
  `make_base_app(undo_store=...)` / `app.state.undo` let products register their own entries.
- Shell: `Shell.undoBar(msg, onUndo, seconds)` (`#sh-undo-bar` in the toast stack, `features.undo`; `onUndo`
  may be a token string, then the shell POSTs `/api/undo/{token}` and reports "Restored" or "Configuration
  restored; runtime state was reset") and `Shell.undo(token)`. Strings in en / ja / zh. The shell never shows
  the bar by itself.
- Event log filter + CSV (1.4 E). The shell has no log pane, so nothing is injected into a product's own log
  panel: `Shell.logFilter(host, opts)` returns a mountable toolbar (`features.logFilter`; `null` when off) with a
  kind multi-select (`kind`, else `level`; kinds that appear later are shown by default) and Export CSV, plus
  `ctl.update(events)` / `ctl.shows(ev)` / `ctl.filter(events)` / `ctl.exportCsv()`. `Shell.eventKind(ev)`.
  `Shell.downloadCsv(name, header, rows)` writes UTF-8 BOM + CRLF + RFC 4180 quoting and prefixes text cells
  starting with one of `xlsx.FORMULA_PREFIXES` with `'`. Strings in en / ja / zh.
- `GET /api/state` and the first `/ws` snapshot add `events` from `engine.event_history()` when the engine's
  `snapshot()` has none (e.g. engines overriding `snapshot()`); events a snapshot already has are kept as is.
- Behavior parameter schema: `sme_sim_common.behaviors.BEHAVIOR_SCHEMA` (`[{type, params: [{name, kind, default,
  required, min, max, choices, path}]}]`, kinds `number` / `expr` / `text` / `bool` / `choice`; read off every
  `BEHAVIORS` class) and `validate_behavior(spec, schema=None)` (type, required, kind, min / max, choices; expression
  strings compiled; unknown keys kept; `ValueError` with `.errors`).
- `GET /api/behaviors` answers `{"types": schema, "editable": bool}`. `make_base_app(behavior_schema=,
  behavior_apply_hook=, behavior_validate_hook=, behavior_targets_hook=)`: with an apply hook,
  `PUT /api/devices/{device}/points/{point}/behavior` (`{"behavior": spec | null}` or `{"yaml": text}`) validates
  against the schema, then the product's validate hook, then calls `behavior_apply_hook(engine, key, point, spec)`;
  `editable` is true only then. `behavior_targets_hook(engine, key)` limits the points (others 404) and adds
  `GET /api/devices/{device}/behavior-targets`. A product route with the same method and path wins (sme-bacnet-sim
  0.6.0 keeps its own `GET /api/behaviors` and `PUT .../objects/{key}/behavior`).
- Shell: `Shell.behaviorEditor({device, point, spec, title, yaml, onApplied})` (`features.behaviorEditor`,
  `#sh-behavior`): form built from the schema + "Advanced: YAML" mode (opens in YAML when the spec has keys the
  schema lacks); PUTs the route above. It only opens when the backend says `editable: true`;
  `Shell.behaviorsEditable()` tells the product whether to show its entry, `Shell.behaviorYaml(spec)` renders a
  spec. The shell adds no entry of its own. Strings in en / ja / zh.
- Optional token auth (`sme_sim_common.auth`): `add_common_args` adds `--token` (default `$SME_SIM_TOKEN`);
  `run_web` then wraps the app in `TokenAuthMiddleware` (pure ASGI, HTTP + WebSocket, `GET /healthz` open).
  `Authorization: Bearer`, or `/?token=` once → HttpOnly SameSite=Strict cookie (`sme_sim_token_<port>`) + 302
  without the token. 401 in the common JSON error shape, a minimal token form for browsers, WebSocket close 1008
  (also for a cross-origin `Origin`, checked only with a token). `token=` masked in the uvicorn access log; the
  auto-opened browser URL carries `?token=`; the non-loopback warning says the token covers only the web UI /
  HTTP API port. No token = no change.

## [1.3.0] - 2026-11-28

### Added
- `sme_sim_common.mcp_server` (optional extra `sme-sim-common[mcp]`, official `mcp` SDK `>=2.3,<3`): an MCP
  server skeleton. `McpRegistry(name, version).register_tool(name, description, input_schema, handler)`
  (JSON schema dict or pydantic model; sync or async handler; `ToolError` / `bad()` / `ValueError` ... become
  MCP tool errors), `@registry.tool(...)`, `register_http_tool(name, description, method, path, ...)` (wraps
  one of the product's own routes, called in-process), `register_base_tools(registry, app)` (`get_version`,
  `get_state`, `export_config`, `set_simulation`), `mount(app, "/mcp", host=...)` (streamable HTTP on the
  product's own port, stateless, DNS-rebinding protection on loopback) and `run_stdio(app)`.
- `make_base_app`: `GET /healthz` (`{"status": "ok", "name", "version", "common_version"}`).
- `sme_sim_common.logs`: `setup_logging(verbose=, log_format="text"|"json")` and `JsonFormatter` (one JSON
  object per line). `add_common_args(..., log_format=True)` adds `--log-format {text,json}`; `run_web` passes
  uvicorn `log_config=None` for `json` so its logs use the same handler.
- PyInstaller hook: bundles `mcp` / `mcp_types` when the build environment has them.

## [1.2.1] - 2026-11-28

### Added
- README: "What belongs in common" (product first, promote later; hooks, not protocols).
- `make_base_app(..., max_import_bytes=MAX_IMPORT_BYTES)` (default 10 MiB): `POST /api/config/import` refuses a
  larger request body with 413 before parsing it (Content-Length checked first, the body stream is capped too).
- `XlsxSchema(..., max_rows=MAX_ROWS)` (default 50 000) and `Sheet(..., max_rows=None)` (per-sheet override):
  `read_sheet` stops at the cap and the import fails with `"<sheet>: more than N rows (row limit), import
  refused"`, so a crafted workbook cannot exhaust memory in read-only mode.

### Fixed
- `XlsxSchema.write` writes a text starting with `=`, `+`, `-`, `@`, `＠`, tab or CR (`FORMULA_PREFIXES`) as a
  literal string with a quote prefix. openpyxl stored `=...` as a formula, so such a value did not round-trip.
- `BaseEngine._run` waits with `asyncio.timeout` instead of `asyncio.wait_for`, which on Python 3.11 swallowed a
  cancel arriving together with a wake-up and kept the engine task running.

## [1.2.0] - 2026-11-26

### Added
- `config.replace_yaml_list_item(text, key, match_field, match_value, new_item)`: comment-preserving write-back
  of one item of a top-level YAML list. The item whose `match_field` equals `match_value` (compared as `str`)
  is replaced, appended when missing, or deleted with `new_item=None`; the other items keep their lines and
  comments. The result is read back and the whole block is rewritten when the layout is unusual (flow style,
  empty list, ...).
- README: SME OCPPSim registered in the port table (8082) and the accent table (amber).

## [1.1.0] - 2026-11-25

### Added
- `cli.add_validate_args` / `run_validate`: `validate` also accepts `-c/--config CONFIG` (the flag `run` uses).
  The positional `CONFIG` stays; giving neither, or both with different paths, is a usage error (exit 2).

### Fixed
- `behaviors.compile_expr` rejects a function used as a value (`pv > 3`, `max + 1`) and a value called as a
  function (`t(1)`, `pi(2)`) at compile time. These expressions passed `validate` before but raised on every tick.

## [1.0.0] - 2026-11-25

First release. The API below is the 1.x compatibility promise.

### Added
- Static assets (served under `/sme-sim-common`): web shell (`shell.js` / `shell.css`: header, menu bar,
  status area, footer, About dialog with the common library version, toasts, system / light / dark theme,
  i18n helper), `brand/` assets, `vendor/` (`vendor.js`: preset `Shell.vendors.smartEdge`, `vendor.*` strings,
  `--vendor-accent` token) and `common.js` (`common.*` strings in en / ja / zh).
- `config`: YAML / JSON config loading (`parse_text`) and atomic writing (`atomic_write_text`).
- `web`: `mount_common`, `mount_product_static`, `bad` (HTTP errors, pydantic `ValidationError` flattened) and
  `make_base_app` returning a `fastapi.FastAPI` with the standard routes (`/api/version`, `/api/state`,
  `/api/config*`, `/ws`, and the optional xlsx / templates / devices / simulation groups); product routes are
  passed as `APIRouter`, Starlette `Router` or route lists via `product_routers`.
- `engine`: `EngineProtocol` and `BaseEngine` (event log with `event_history(limit)`, subscribe / publish
  fan-out, simulation clock).
- `web.make_base_app` extension points: `key_type` (device key type, inferred from the `device_key` field;
  path parameters are converted), `create_hook(engine, body)`, `duplicate_hook` called before the
  "already exists" check and allowed to change the key (default new key: `{key}_copy` for `str`, largest + 1
  for `int`), `simulation_hook(engine, rest)` for extra `POST /api/simulation` fields (result merged into the
  response), `import_hooks` (`POST /api/config/import` dispatched by file extension; `.xlsx` stays on the
  `XlsxSchema`; the event log records the warning count and the first 5 warnings).
- `web`: FastAPI `APIRouter` routes in `product_routers` are flattened into `app.routes` (still `APIRoute`, no
  `include_router` wrapper); error bodies with row errors also carry a top-level `errors` (`detail.errors` kept).
- `engine`: `BaseEngine.wake()` (thread-safe immediate `_on_tick` without advancing simulated time),
  `BaseEngine.logger_name` / `self.logger` for all engine logging, `EngineProtocol.config_path` typed
  `Union[str, Path, None]`.
- `cli`: `add_common_args(..., open_browser=True)` and `--browser` next to `--no-browser`.
- `web`: `duplicate_hook` gets the source device's key as `src_key` when it accepts that keyword (or `**kwargs`);
  404 `unknown device <key>` shows the converted key (`int` keys unquoted).
- `xlsx`: `open_columns` sheets export the scalar fields without a column as dynamic columns (`XlsxSchema.row`,
  collected by `XlsxSchema.extra_columns`); `export_rows` may return `(rows, extra_columns)` or
  `(rows, extra_columns, warnings)` (product warnings are reported before the shared ones);
  `Sheet.required_headers` (header must exist, cells may be empty) and `Sheet.skip_blank` (rows with an empty
  cell in these columns are skipped silently).
- `common.js`: `common.config.export_xlsx` (en / ja / zh).
- `behaviors`: behavior definitions and compilation.
- `templates`: `TemplateRegistry` (built-in and user device templates, `--templates-dir`).
- `xlsx`: `XlsxSchema` (Excel export / import / blank template; extra `[xlsx]`).
- `cli`: `add_common_args`, `run_web`, `add_validate_args`, `run_validate`.
- `testing`: pytest plugin (asyncio timeout + hang dump) and `check_i18n_keys` for the reserved
  `shell.*` / `vendor.*` / `common.*` prefixes.
- PyInstaller hook that collects the common static files and the uvicorn hidden imports.
- `templates/`: CI, docs, release (Windows exe, PyPI trusted publishing, optional Docker), PyInstaller spec,
  mkdocs, pyproject, page / style / i18n skeletons, LICENSE, CHANGELOG, README and the adoption checklist.
- `templates`: `TemplateRegistry(extra_keys=(...))` allows extra top-level keys in user templates (e.g. a scanned
  `identification`); `expand_extras` / `expand_device_extras` merge them with the device's own fields (non-empty
  device value wins, dicts merged shallowly) and `device_as_template` exports them.
