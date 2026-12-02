"""Engine contract shared by the simulators.

``EngineProtocol`` is what :func:`sme_sim_common.web.make_base_app` depends on (structural typing, no inheritance
needed: BACnetSim keeps its own engine and only aligns the signatures, design §2.1 / §7.1). ``BaseEngine`` is an
optional base class for new engines (Modbus / OCPP / SerialHub): subscribe / publish fan-out, event log, the
"validate -> build -> swap -> roll back on failure -> broadcast reload" flow with an ``_apply_diff`` hook for
incremental reloads, and the tick loop with run / pause and time scale.

Generalised from sme-modbus-sim 085fe59 ``engine.py`` (``Engine.reload`` / ``subscribe`` / ``publish`` /
``log_event`` / ``set_running`` / ``_run``) and sme-bac-sim v0.4.0 ``engine.py`` (``subscribe`` / ``publish`` :813,
``reload`` :1068 restore-on-failure).
"""

from __future__ import annotations

import abc
import asyncio
import contextlib
import json
import logging
import time
from collections import deque
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Protocol, Union, runtime_checkable

import yaml

from .config import dump_yaml, write_config_text
from .yaml_merge import config_data, merge_yaml_text

__all__ = ["EngineProtocol", "BaseEngine", "ConfigEditLock", "engine_config_lock", "clock_as_written",
           "deliberate_clock_keys"]


class ConfigEditLock:
    """The engine's config edit lock (sme-sim-common#42): hold it across a whole "read ``engine.config`` /
    ``config_text`` -> change -> ``reload``" so concurrent edits never work on a stale snapshot. Every
    read-modify-write route of :func:`~sme_sim_common.web.make_base_app` holds it; a product route doing the same
    uses ``async with engine.config_lock:``. Reentrant within one asyncio task, so a hook or undo entry called
    while a common route holds it may take it again."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._owner: Optional[asyncio.Task] = None
        self._depth = 0

    def locked(self) -> bool:
        return self._lock.locked()

    async def acquire(self) -> bool:
        task = asyncio.current_task()
        if task is not None and self._owner is task:
            self._depth += 1
            return True
        await self._lock.acquire()
        self._owner, self._depth = task, 1
        return True

    def release(self) -> None:
        if self._depth == 0 or self._owner is not asyncio.current_task():
            raise RuntimeError("config edit lock released by a task that does not hold it")
        self._depth -= 1
        if self._depth == 0:
            self._owner = None
            self._lock.release()

    async def __aenter__(self) -> "ConfigEditLock":
        await self.acquire()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        self.release()


_PLAIN_LOCKS: Dict[int, Any] = {}  # id -> (engine, lock) for engines that take no attributes


def engine_config_lock(engine: Any) -> Any:
    """The config edit lock of ``engine``: its ``config_lock`` (:attr:`BaseEngine.config_lock`, or one the product
    set itself), else a :class:`ConfigEditLock` created now and stored as ``engine.config_lock``."""
    lock = getattr(engine, "config_lock", None)
    if lock is not None and hasattr(lock, "__aenter__"):
        return lock
    lock = ConfigEditLock()
    try:
        engine.config_lock = lock
    except (AttributeError, TypeError):  # __slots__ / read-only engines: keep it here (engine held, id stays unique)
        return _PLAIN_LOCKS.setdefault(id(engine), (engine, lock))[1]
    return lock

log = logging.getLogger("sme_sim_common.engine")

_UNPARSABLE = object()


def clock_as_written(data: Any, base: str, runtime: Dict[str, Any]) -> Any:
    """``data`` (config data about to be merged into ``base``) with the run-time clock kept out
    (sme-sim-common#30): each ``simulation`` key of ``runtime`` (``{"running": False, "time_scale": 5.0}``, the
    values the engine runs with) whose value in ``data`` equals the run-time value is put back to what ``base``
    says, or left out when ``base`` has none. A value different from the run-time one was set through the config
    on purpose and is kept. Used by :meth:`BaseEngine.render_config_text` and by the web layer's re-render of
    engines without it."""
    if not runtime or not isinstance(data, dict) or not isinstance(data.get("simulation"), dict):
        return data
    try:
        old = yaml.safe_load(base) if base and base.strip() else None
    except yaml.YAMLError:
        old = None
    old = old if isinstance(old, dict) else {}
    old_sim = old.get("simulation") if isinstance(old.get("simulation"), dict) else {}
    sim = dict(data["simulation"])
    for k, v in runtime.items():
        if k not in sim or sim[k] != v:
            continue
        if k in old_sim:
            sim[k] = old_sim[k]
        else:
            del sim[k]
    data = dict(data)
    if sim or "simulation" in old:
        data["simulation"] = sim
    else:
        del data["simulation"]
    return data

def deliberate_clock_keys(config: Any, current: Any) -> set:
    """The ``simulation.running`` / ``time_scale`` keys a config built from user data (an import without text)
    sets itself (sme-sim-common#30): those in the ``model_fields_set`` of its own ``simulation`` object. A config
    sharing the engine's ``simulation`` object (device edits, undo) carries none: that object holds the run-time
    mirror."""
    sim = getattr(config, "simulation", None)
    if sim is None or sim is getattr(current, "simulation", None):
        return set()
    fields = getattr(sim, "model_fields_set", None) or ()
    return {k for k in ("running", "time_scale") if k in fields}


@runtime_checkable
class EngineProtocol(Protocol):
    """What the common web layer needs from an engine.

    ``publish`` messages are dicts with a ``type``: ``reload`` (the web layer answers with a fresh snapshot),
    ``log`` (``{"event": ev}``), ``simulation``, ``stats``; products add their own (``values``, ``faults`` ...).
    """

    config: Any
    config_text: str
    config_path: Union[str, Path, None]

    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def reload(self, config: Any, text: Optional[str] = None) -> None:
        """Replace the configuration; on failure raise and keep the old one running."""

    def subscribe(self) -> asyncio.Queue: ...

    def unsubscribe(self, q: asyncio.Queue) -> None: ...

    def publish(self, msg: Dict[str, Any]) -> None: ...

    def log_event(self, level: str, message: str, **fields: Any) -> Dict[str, Any]: ...

    def snapshot(self) -> Dict[str, Any]: ...


class BaseEngine(abc.ABC):
    """Optional base class implementing :class:`EngineProtocol`.

    Subclass hooks:

    * ``_build(config) -> state`` (required): build the runtime objects for a config **without** touching the
      running ones; raise to reject the config. The default :meth:`_install` stores the result in ``self.state``.
    * ``validate_config(config)``: extra checks before building (default: none).
    * ``async _apply_diff(old_config, new_config, new_state)``: make ``new_state`` live. Default: whole
      replacement through :meth:`_install`. Override for incremental reloads (OCPP per charger) or to rebind
      servers; raise to fail the reload.
    * ``async _rollback(old_config, old_state, error)``: undo a failed ``_apply_diff`` (default: reinstall the
      old state).
    * ``_step(dt)``: advance the simulation by ``dt`` simulated seconds (default: nothing).
    * ``_on_tick()``: called every tick, running or paused (e.g. scan for value changes), and once more on
      :meth:`wake`.
    * ``stats_snapshot() -> dict | None``: per-interface counters pushed as ``{"type": "stats"}`` every
      ``stats_interval`` seconds while someone is subscribed (``None`` = no stats).
    * ``snapshot() -> dict`` (required): the full state for ``GET /api/state`` and ``/ws``.
    * ``is_dirty() -> bool``: whether the running *configuration* differs from the saved file (default: compares
      ``config_text`` with ``saved_text`` as parsed, model-normalised data; ``saved_text is None`` = never saved /
      no file = dirty). Override to compare parsed models instead (e.g. masked secrets). It only adds to
      :attr:`dirty`: a comment / formatting-only edit (:meth:`mark_text_edited`) is decided by common and stays
      dirty whatever the override returns (sme-sim-common#43).

    Unsaved-changes tracking: ``saved_text`` is the config text last known to be on disk (the loaded
    ``config_text`` at start when ``config_path`` is set, else ``None``). :meth:`reload` recomputes ``dirty``;
    :meth:`mark_saved` / :meth:`mark_dirty` / :meth:`config_changed` / :meth:`save_config` update it. Every
    change of ``dirty`` is broadcast as ``{"type": "dirty", "dirty": bool}``. Runtime values (simulated values,
    run / pause, time scale) never make the config dirty.

    Run / pause, time scale and tick length are read from ``config.simulation`` (``running`` / ``time_scale`` /
    ``tick_seconds``) when the config has them, else from the class defaults.
    """

    queue_size = 1000
    event_size = 500
    stats_interval = 2.0  # seconds between {"type": "stats"} pushes
    max_time_scale = 3600.0
    default_tick_seconds = 1.0
    #: Name of the logger behind ``self.logger`` (products set their own, e.g. ``"sme_modbus_sim.engine"``).
    logger_name = "sme_sim_common.engine"
    #: Identity keys of config lists for the layout-preserving re-dump (:meth:`render_config_text`): list path ->
    #: key or tuple of keys, e.g. ``{"devices": "device_id", "devices[].objects": "name"}``. Lists not listed here
    #: are aligned by ``name`` / ``id`` when every item has a unique one, else by index / replaced.
    yaml_identity_keys: Dict[str, Any] = {}
    #: Placeholder of masked secrets (e.g. ``"********"``): a config value equal to it is treated as unchanged and
    #: never written into ``config_text``.
    yaml_mask: Optional[str] = None
    #: Optional product view of config data used to decide what changed (``normalize`` of
    #: :func:`~sme_sim_common.yaml_merge.merge_yaml_text`): define a method ``def yaml_normalize(self, data)`` (or a
    #: ``staticmethod``) returning e.g. ``Config.model_validate(data).model_dump(mode="json", exclude_defaults=True)``,
    #: so coerced values (``60`` vs ``"60"``) and spelled-out defaults do not rewrite the text.
    yaml_normalize: Any = None

    def __init__(self, config: Any, *, config_text: Optional[str] = None,
                 config_path: Optional[Union[str, Path]] = None, base_dir: Optional[Union[str, Path]] = None):
        self.logger = logging.getLogger(self.logger_name)
        self.config_path = Path(config_path) if config_path else None
        self.base_dir = Path(base_dir) if base_dir else (self.config_path.resolve().parent if self.config_path
                                                         else None)
        self.events: Deque[Dict[str, Any]] = deque(maxlen=self.event_size)
        self._seq = 0
        self._subs: List[asyncio.Queue] = []
        self._task: Optional[asyncio.Task] = None
        self._lock: Optional[asyncio.Lock] = None
        self._stopping = False
        self._stats_at = 0.0
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._wake: Optional[asyncio.Event] = None
        self.sim_time = 0.0
        self.state: Any = None
        sim = getattr(config, "simulation", None)
        self.running: bool = bool(getattr(sim, "running", True))
        self.time_scale: float = float(getattr(sim, "time_scale", 1.0))
        self.tick_seconds: float = float(getattr(sim, "tick_seconds", self.default_tick_seconds))
        self.validate_config(config)
        self._install(self._build(config))
        self.config = config
        self.config_text = config_text if config_text is not None else self.render_config_text(config, base="")
        #: Config text last written to / read from the config file; ``None`` = no file (always dirty).
        self.saved_text: Optional[str] = self.config_text if self.config_path is not None else None
        self._dirty_last: bool = self.dirty

    # ------------------------------------------------------------ hooks

    @abc.abstractmethod
    def _build(self, config: Any) -> Any:
        """Build the runtime state for ``config`` (raise to reject it)."""

    @abc.abstractmethod
    def snapshot(self) -> Dict[str, Any]:
        """Full state for ``GET /api/state`` and the first ``/ws`` message."""

    def validate_config(self, config: Any) -> None:
        """Extra validation before building (raise ``ValueError`` to reject)."""

    def dump_config(self, config: Any) -> Any:
        """Override to control what :meth:`render_config_text` writes: return a ``dict`` (the config data, merged
        into the current ``config_text`` keeping its layout) or a ``str`` (used as ``config_text`` as is, the
        pre-1.5 behaviour: the product then owns the whole text, so keeping run-time values such as the
        ``simulation.running`` / ``time_scale`` mirrored by :meth:`set_running` out of it is its job,
        sme-sim-common#30). Not overridden: the fields that were set (:func:`~sme_sim_common.yaml_merge.config_data`)
        are merged. The base implementation returns the plain :func:`~sme_sim_common.config.dump_yaml` text."""
        return dump_yaml(config)

    def render_config_text(self, config: Any, base: Optional[str] = None, donor: Optional[str] = None) -> str:
        """New ``config_text`` for ``config`` when the text is regenerated (:meth:`config_changed`, :meth:`reload`
        without text, device edits and imports of the web layer): the config data merged into ``base`` (default the
        current ``config_text``) with :func:`~sme_sim_common.yaml_merge.merge_yaml_text`, so comments, key order,
        quoting and flow style of unchanged nodes survive and defaults are not spelled out (sme-sim-common#21).
        ``donor``: an older text whose list items are copied as written when they come back (undo of a device
        delete, sme-sim-common#28). ``simulation.running`` / ``time_scale`` changed at run time by :meth:`set_running`
        keep the values of ``base`` (left out when it has none), so the clock never leaks into the file
        (sme-sim-common#30); a ``str`` from :meth:`dump_config` is used as is: the product owns that text, run-time
        clock included (see :meth:`dump_config`)."""
        if type(self).dump_config is not BaseEngine.dump_config:
            out = self.dump_config(config)
            if isinstance(out, str):
                return out
            data = out
        else:
            data = config_data(config)
        if base is None:
            base = self.__dict__.get("config_text") or ""
        if not base.strip() and self.config_path is not None and self.config_path.suffix.lower() == ".json":
            base = "{}\n"  # #29: no text yet for a .json file: render JSON, not YAML
        data = self._clock_as_written(data, base, config)
        out = merge_yaml_text(base, data, self.yaml_identity_keys, mask=self.yaml_mask,
                              normalize=self.yaml_normalize, donor=donor)
        self._rendered_text = out  # reload() tells a re-rendered text from a user-provided one (#30)
        return out

    def _clock_as_written(self, data: Any, base: str, config: Any = None) -> Any:
        """``data`` with the run-time clock (``simulation.running`` / ``time_scale`` changed by :meth:`set_running`)
        put back to what ``base`` says, or left out when ``base`` has none: the clock is mirrored into
        ``config.simulation`` so run / pause and the time scale survive device edits and undo (sme-sim-common#17),
        but it must not leak into the text on a re-render (sme-sim-common#30). A key whose config value differs
        from the run-time value was set through the config on purpose and is written, and so is every key
        :meth:`clock_keys_to_write` (or :meth:`mark_clock_deliberate`) names for ``config``."""
        keys = self.__dict__.get("_clock_keys")
        if not keys:
            return data
        # the product's answer plus the marks (mark_clock_deliberate / an import's own clock): an override does
        # not have to remember super()
        written = set(self.clock_keys_to_write(self.__dict__.get("config"), config) or ())
        written |= set(self.__dict__.get("_clock_marked") or ())
        self._clock_written = written  # dropped from the record by the reload / config_changed that follows
        return clock_as_written(data, base, {k: getattr(self, k) for k in keys if k not in written})

    def clock_keys_to_write(self, old_config: Any, new_config: Any) -> set:
        """Product interface (sme-sim-common#30): the ``simulation`` keys (``running`` / ``time_scale``) whose
        value in ``new_config`` is written to ``config_text`` even when it equals the run-time value set by
        :meth:`set_running`. Called on every re-render while such a run-time value exists (:meth:`config_changed`,
        :meth:`reload` without text, device edits and imports of the web layer); ``old_config`` is the running
        config (the same object as ``new_config`` for :meth:`config_changed`). Keys not returned are written only
        when their value differs from the run-time one; otherwise they are taken for the run-time mirror and keep
        the text's value.

        Default: none. Common always adds the keys marked with :meth:`mark_clock_deliberate` and, for an import
        without text, those the imported config sets on its own ``simulation`` object (``model_fields_set``,
        :func:`deliberate_clock_keys`), so an override returns only its own keys (no ``super()`` needed). Override
        when your product changes simulation values itself or your import hooks rebuild the simulation block (copy
        it without marking the fields as set)."""
        return set()

    def mark_clock_deliberate(self, keys: Any) -> None:
        """Call-site alternative to overriding :meth:`clock_keys_to_write` (kept for compatibility; always added to
        its answer): the next re-render also writes these ``simulation`` keys, and the next :meth:`reload` / :meth:`config_changed` drops
        them from the run-time record (sme-sim-common#30). Call before that reload / config_changed."""
        self.__dict__["_clock_marked"] = set(keys)

    def _forget_clock_keys(self, text: Optional[str]) -> None:
        """Reset the record of :meth:`set_running` after the config was replaced (sme-sim-common#30): all of it when
        ``text`` is a user-provided text (``PUT /api/config``, an import or undo restoring a text: its clock is the
        file's), else the keys the re-render wrote on purpose (:meth:`clock_keys_to_write`) and those the new config
        sets to something other than the run-time value. Call before :meth:`_sync_simulation`."""
        self.__dict__.pop("_clock_marked", None)
        written = self.__dict__.pop("_clock_written", None) or ()
        rendered = self.__dict__.pop("_rendered_text", None)
        keys = self.__dict__.get("_clock_keys")
        if not keys:
            return
        if text is not None and text != rendered:
            keys.clear()
            return
        for k in written:  # written on purpose: the text now holds them
            keys.discard(k)
        sim = getattr(self.config, "simulation", None)
        for k in list(keys):
            if sim is None or getattr(sim, k, None) != getattr(self, k):
                keys.discard(k)

    def locate_import_error(self, filename: str, located_error: Any,
                            content: Optional[Dict[str, bytes]] = None) -> Any:
        """Product interface (sme-sim-common#39, #55): where in the uploaded file ``filename`` an error of an
        imported configuration that cannot be applied (a :class:`~sme_sim_common.config_errors.LocatedError` with
        ``path`` / ``line``) comes from: ``(row, column)``, ``(sheet, row, column)``, a dict with any of ``sheet`` /
        ``row`` / ``column``, or ``None``. ``content`` is this upload (``{filename: bytes}``, every ``file`` part);
        an override may leave the keyword out. Used by ``POST /api/config/import`` when ``make_base_app`` gets no
        ``import_locate`` and the import hook returned no ``locate`` of its own (the hook's 4th item, preferred: it
        already has this import's mapping). Default: ``None`` (the error keeps ``sheet`` = file name, no row /
        column)."""
        return None

    def _install(self, state: Any) -> None:
        self.state = state

    async def _apply_diff(self, old_config: Any, new_config: Any, new_state: Any) -> None:
        self._install(new_state)

    async def _rollback(self, old_config: Any, old_state: Any, error: BaseException) -> None:
        self._install(old_state)

    def _step(self, dt: float) -> None:
        pass

    def _on_tick(self) -> None:
        pass

    def stats_snapshot(self) -> Optional[Dict[str, Any]]:
        return None

    def is_dirty(self) -> bool:
        """Default dirty test: nothing saved (``saved_text is None``), or ``config_text`` and ``saved_text``
        describe different configurations. Both texts are parsed and, when the config is a pydantic model,
        normalised through ``type(config).model_validate(...).model_dump()``, so a re-dump that only changes
        formatting or spells out defaults (masking, ``to_yaml`` of a device edit) is not dirty. Falls back to the
        raw YAML data when validation fails, and to text comparison when the YAML does not parse. Comment-only
        edits are not this method's concern: :attr:`dirty` adds them itself (:meth:`text_edited_dirty`)."""
        if self.saved_text is None:
            return True
        if self.config_text == self.saved_text:
            return False
        a, b = self._normalized(self.config_text), self._normalized(self.saved_text)
        if a is _UNPARSABLE or b is _UNPARSABLE:
            return True
        return a != b

    def _normalized(self, text: str) -> Any:
        """Comparable form of ``text`` (see :meth:`is_dirty`), cached by text: the dirty test runs on every
        snapshot."""
        cache = self.__dict__.setdefault("_norm_cache", {})
        if text not in cache:
            try:
                data = yaml.safe_load(text)
            except yaml.YAMLError:
                cache[text] = _UNPARSABLE
            else:
                validate = getattr(type(self.config), "model_validate", None)
                norm: Any = ("data", data)
                if validate is not None:
                    try:
                        norm = ("model", validate(data).model_dump())
                    except Exception:  # invalid for the model: compare the raw YAML data
                        pass
                cache[text] = norm
            while len(cache) > 4:
                cache.pop(next(iter(cache)))
        return cache[text]

    @property
    def config_lock(self) -> ConfigEditLock:
        """Config edit lock (:class:`ConfigEditLock`, created on first use; sme-sim-common#42)."""
        lock = self.__dict__.get("_config_lock")
        if lock is None:
            lock = self.__dict__["_config_lock"] = ConfigEditLock()
        return lock

    # ------------------------------------------------------------ unsaved changes

    def text_edited_dirty(self) -> bool:
        """Common's part of :attr:`dirty`: after :meth:`mark_text_edited` (a comment / formatting-only
        ``PUT /api/config``) the texts are compared as written until the next save (sme-sim-common#31 / #43)."""
        return bool(self.__dict__.get("_text_edited")) and self.config_text != self.saved_text

    @property
    def dirty(self) -> bool:
        """True when Save would change the config file: :meth:`text_edited_dirty` (decided by common) or the
        product's :meth:`is_dirty` (which can only add, never clear a text edit; sme-sim-common#43)."""
        return self.text_edited_dirty() or bool(self.is_dirty())

    def _update_dirty(self) -> None:
        """Broadcast ``{"type": "dirty"}`` when ``dirty`` changed since the last broadcast."""
        d = self.dirty
        if d != self._dirty_last:
            self._dirty_last = d
            self.publish({"type": "dirty", "dirty": d})

    def mark_saved(self) -> None:
        """The running ``config_text`` is now on disk (idempotent)."""
        self.saved_text = self.config_text
        self._text_edited = False
        self._update_dirty()

    def mark_dirty(self) -> None:
        """Force the dirty state although the text was not edited (e.g. command line overrides at start)."""
        self.saved_text = None
        self._update_dirty()

    def mark_text_edited(self) -> None:
        """The text was edited without changing the configuration (comments, formatting): until the next save,
        ``dirty`` compares ``config_text`` with ``saved_text`` as written, so putting the saved text back makes
        the config clean again (unlike :meth:`mark_dirty`, ``saved_text`` is kept; sme-sim-common#31)."""
        self._text_edited = True
        self._update_dirty()

    def config_changed(self) -> None:
        """The config objects were changed in place: re-render ``config_text`` (:meth:`render_config_text`, layout
        of the current text kept) and broadcast a dirty change."""
        self.config_text = self.render_config_text(self.config)
        self._forget_clock_keys(None)
        self._update_dirty()

    def save_config(self, path: Optional[Union[str, Path]] = None) -> Path:
        """Write ``config_text`` atomically to ``path`` (default ``config_path``; a given path becomes the new
        ``config_path``), then :meth:`mark_saved`. Raises ``ValueError`` without a path, ``OSError`` on write
        errors."""
        target = Path(path) if path is not None else self.config_path
        if target is None:
            raise ValueError("no config file; give a path to save to")
        write_config_text(target, self.config_text)
        self.config_path = target
        self.log_event("config", f"configuration saved to {target}")
        self.mark_saved()
        return target

    # ------------------------------------------------------------ reload

    async def reload(self, config: Any, text: Optional[str] = None) -> None:
        """Validate -> build -> swap (``_apply_diff``) -> broadcast ``{"type": "reload"}``.

        If validation or building fails nothing is touched; if ``_apply_diff`` fails ``_rollback`` restores the
        old state. Either way the exception is re-raised and the old configuration keeps running."""
        lock = self._lock or asyncio.Lock()
        async with lock:
            text = self._json_text(text)
            self.validate_config(config)
            new_state = self._build(config)
            old_config, old_state = self.config, self.state
            try:
                await self._apply_diff(old_config, config, new_state)
            except Exception as e:
                with contextlib.suppress(Exception):
                    await self._rollback(old_config, old_state, e)
                self.config = old_config
                self.log_event("error", f"reload failed, previous configuration kept: {e}")
                raise
            # rendered before the swap: clock_keys_to_write gets (running config, new config)
            new_text = text if text is not None else self.render_config_text(config)
            self.config = config
            self.config_text = new_text
            self._forget_clock_keys(text)
            self._sync_simulation()
        self.log_event("config", "configuration reloaded")
        self.publish({"type": "reload"})
        self._update_dirty()

    def _json_text(self, text: Optional[str]) -> Optional[str]:
        """``text`` as JSON when the config file is ``.json`` (sme-sim-common#29): a product calling
        ``reload(cfg, yaml_text)`` directly must not leave YAML in ``config_text`` until the next save. JSON text is
        kept as written; a YAML text is laid out like the current JSON text when there is one. ``ValueError`` (before
        anything is touched) when the text has no JSON form."""
        if text is None or self.config_path is None or self.config_path.suffix.lower() != ".json":
            return text
        from .config import _as_json_text

        out = _as_json_text(text)
        if out is text:
            return text
        try:
            json.loads((self.__dict__.get("config_text") or "").lstrip(chr(0xFEFF)))
            return merge_yaml_text(self.config_text, json.loads(out))
        except ValueError:
            return out

    def _sync_simulation(self) -> None:
        sim = getattr(self.config, "simulation", None)
        if sim is not None:
            self.running = bool(getattr(sim, "running", self.running))
            self.time_scale = float(getattr(sim, "time_scale", self.time_scale))
            self.tick_seconds = float(getattr(sim, "tick_seconds", self.tick_seconds))

    # ------------------------------------------------------------ pub / sub

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=self.queue_size)
        self._subs.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        with contextlib.suppress(ValueError):
            self._subs.remove(q)

    @property
    def subscribers(self) -> int:
        return len(self._subs)

    def publish(self, msg: Dict[str, Any]) -> None:
        """Fan ``msg`` out to every subscriber; a slow consumer loses its oldest message, never blocks us."""
        for q in list(self._subs):
            if q.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                q.put_nowait(msg)

    def log_event(self, level: str, message: str, **fields: Any) -> Dict[str, Any]:
        """Append an event (``seq`` / ``t`` / ``level`` / ``message`` + ``fields``), log it, publish
        ``{"type": "log", "event": ev}`` and return it."""
        self._seq += 1
        ev = {"seq": self._seq, "t": time.time(), "level": level, "message": message, **fields}
        self.events.append(ev)
        lg = self.logger
        (lg.error if level == "error" else lg.warning if level == "warning" else lg.info)(message)
        self.publish({"type": "log", "event": ev})
        return ev

    def event_history(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """The most recent events (oldest first)."""
        ev = list(self.events)
        return ev[-limit:] if limit else ev

    # ------------------------------------------------------------ simulation clock

    def set_running(self, running: Optional[bool] = None, time_scale: Optional[float] = None) -> None:
        """Run / pause and change the time scale; mirrored into ``config.simulation`` when it exists (run-time
        state: a re-rendered ``config_text`` keeps the values the text had, see :meth:`render_config_text`)."""
        if time_scale is not None:
            ts = float(time_scale)
            if not 0 < ts <= self.max_time_scale:
                raise ValueError(f"time_scale must be in (0, {self.max_time_scale:g}]")
            self.time_scale = ts
        if running is not None:
            self.running = bool(running)
        sim = getattr(self.config, "simulation", None)
        if sim is not None:
            for k in ("running", "time_scale"):
                with contextlib.suppress(AttributeError, TypeError, ValueError):
                    setattr(sim, k, getattr(self, k))
                    # run-time value: kept out of re-rendered config text (#30, see _clock_as_written)
                    self.__dict__.setdefault("_clock_keys", set()).add(k)
        self.log_event("info", f"simulation {'running' if self.running else 'paused'} (x{self.time_scale:g})")
        self.publish({"type": "simulation", "running": self.running, "time_scale": self.time_scale})

    def step(self, dt: float) -> None:
        """Advance simulated time by ``dt`` seconds (tests call this directly)."""
        self.sim_time += dt
        self._step(dt)

    def tick(self) -> None:
        """One scheduler tick: step when running, then ``_on_tick`` and the stats push."""
        if self.running:
            self.step(self.tick_seconds * self.time_scale)
        self._on_tick()
        now = time.monotonic()
        if self._subs and now >= self._stats_at:
            stats = self.stats_snapshot()
            if stats is not None:
                self._stats_at = now + self.stats_interval
                self.publish({"type": "stats", "t": time.time(), "stats": stats})

    async def start(self) -> None:
        self._lock = asyncio.Lock()
        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        self._stopping = False
        self._task = asyncio.create_task(self._run())

    def wake(self) -> None:
        """Run one extra ``_on_tick`` (scan for changes, push) as soon as possible, without advancing simulated
        time or shifting the tick schedule. Several wakes before it runs coalesce into one. Thread-safe: may be
        called from any thread (e.g. a protocol stack's callback); a no-op before :meth:`start` / after the loop
        closed."""
        loop, ev = self._loop, self._wake
        if loop is None or ev is None or loop.is_closed():
            return
        try:
            current = asyncio.get_running_loop()
        except RuntimeError:
            current = None
        if current is loop:
            ev.set()
        else:
            with contextlib.suppress(RuntimeError):  # loop closed in the meantime
                loop.call_soon_threadsafe(ev.set)

    async def stop(self) -> None:
        self._stopping = True
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
            self._task = None

    async def _guarded(self, fn, what: str) -> None:
        async with self._lock:
            try:
                fn()
            except Exception as e:  # keep the loop alive; surface the error
                self.log_event("error", f"{what} failed: {type(e).__name__}: {e}")

    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        if self._wake is None:
            self._wake = asyncio.Event()
        wake = self._wake
        nxt = loop.time()
        while not self._stopping:
            if loop.time() >= nxt:
                wake.clear()  # the due tick covers a pending wake-up
                await self._guarded(self.tick, "tick")
                nxt = max(nxt + self.tick_seconds, loop.time())
            # asyncio.timeout, not wait_for: on Python 3.11 wait_for returns the inner result when a cancel
            # arrives just as wake.wait() completes, swallowing the cancellation and keeping the task alive.
            try:
                async with asyncio.timeout(max(0.0, nxt - loop.time())):
                    await wake.wait()
            except TimeoutError:
                continue
            wake.clear()
            if loop.time() < nxt:  # woken between ticks: scan / push only, the schedule is unchanged
                await self._guarded(self._on_tick, "wake")
