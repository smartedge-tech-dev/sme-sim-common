// Vendored from sme-bac-sim v0.4.0 (d8382883dd7a6f2942659e7e230eef5f153274ca) sme_bacnet_sim/static/shell/shell.js; see sme-sim-common design §6.
"use strict";
/*
 * Reusable application shell (MIT): header with brand + dropdown menu bar, compact status area,
 * mobile nav, footer, about dialog, toasts, theme (system/light/dark) and a tiny i18n helper.
 * It has no protocol / product knowledge; the app passes everything in through Shell.init().
 *
 * Load this file in <head> (not deferred) so the stored theme is applied before first paint.
 * Optional: <script src=".../shell.js" data-storage="myapp"> sets the localStorage key prefix.
 *
 * API
 *   Shell.addStrings(lang, dict)        merge UI strings into I18N[lang]
 *   Shell.t(key, vars)                  translate; "{name}" placeholders are filled from vars
 *   Shell.applyI18n(root)               fill [data-i18n], [data-i18n-placeholder|title|aria-label]
 *   Shell.init({product, tagline, logoSvg, version, license, year, links, about, menus, vendor, copyright})
 *     copyright: i18n key or plain text for the copyright line ({year} {product} {license} {version} filled in);
 *            default "shell.footer.copyright".
 *     links: {home, repo, docs, issues, license, vendor: {name, url}}   (links.vendor: legacy "by X" footer)
 *     vendor: {name, nameLocal, url, contactUrl, email, logoSvg | logoUrl, blurb, services: [key]}
 *            the company behind the product: footer credit + contact link, About section, Help item.
 *            blurb / services are i18n keys (or plain text). Everything is optional except name.
 *     about: [[labelKey, value], ...]   extra rows for the About dialog
 *     features: {dirty, undo, importResult, logFilter, behaviorEditor}  shell UI features, all on by default;
 *            pass false to turn one off. Unknown keys are ignored with a console warning. A feature only shows
 *            when the backend declares the capability (e.g. "dirty" needs a `dirty` field in /api/state).
 *     menus: [{id, label, items: [item]}]
 *     item:  {id, label, onClick | href (+download) | submenu: [item], checked, radio, disabled, title}
 *            or {separator: true}.  Labels are i18n keys (a missing key renders as-is).
 *   Shell.updateItem(id, patch)         change a menu item (label, checked, disabled, submenu, ...)
 *   Shell.setStatus(html)               set the always-visible status area (right side of header)
 *   Shell.setVersion(v)                 update version in footer / about
 *   Shell.version                       sme-sim-common version: data-common-version on the shell.js <script>,
 *                                       else its ?v= query (both rendered by make_base_app); "" if unknown
 *   Shell.vendors                       vendor presets registered by vendor/vendor.js (e.g. Shell.vendors.smartEdge)
 *   Shell.toast(msg, kind)              kind: "info" | "ok" | "error"
 *   Shell.themeItem()                   ready-made "Theme > System/Light/Dark" menu item
 *   Shell.helpMenu()                    ready-made Help menu built from links
 *   Shell.openAbout(), Shell.setTheme(t), Shell.getTheme(), Shell.closeMenus()
 *   Shell.feature(name)                 true when a shell UI feature is enabled (see init features)
 *   Shell.importResult(result, {file, summary})  import result dialog: summary, Sheet / Row / Column / Message
 *                                       table of every error and warning, "Copy all". `result` is the
 *                                       POST /api/config/import JSON body (success or error) or an Error with
 *                                       .errors. Uses error_details / warning_details when present, else parses
 *                                       "<sheet> row N, column 'x': msg" / "line N: msg". Shown only when called
 *                                       (the shell never watches requests), the importResult feature is on and
 *                                       there is something to list. Returns a Promise of whether it was shown,
 *                                       resolved when the dialog closes.
 *   Shell.undoBar(msg, onUndo, seconds) undo bar in the toast stack (#sh-undo-bar, one at a time; default 10 s):
 *                                       `msg` is the product's text, the button runs `onUndo()` (may return a
 *                                       Promise) or, when `onUndo` is a token string (the `undo` field of a
 *                                       DELETE / import response), POSTs /api/undo/{token} and toasts "Restored"
 *                                       or, when `runtime_restored` is false, "Configuration restored; runtime
 *                                       state was reset". Returns the bar element, or null when the undo feature
 *                                       is off. The shell never shows it by itself.
 *   Shell.undo(token)                   POST /api/undo/{token}; Promise of the JSON body (rejects on HTTP errors)
 *   Shell.downloadCsv(name, header, rows)  save a CSV file: UTF-8 BOM, CRLF, RFC 4180 quoting; text cells starting
 *                                       with "=", "+", "-", "@", "\uff20", TAB or CR get a leading "'" (formula
 *                                       injection guard). ".csv" is appended to name when missing. Returns the text.
 *   Shell.eventKind(ev)                 the filter kind of an event: ev.kind, else ev.level, else "".
 *   Shell.logFilter(host, opts)         mountable event-log toolbar (features.logFilter): kind multi-select (kinds
 *                                       appearing later are shown by default) + Export CSV. The shell has no log
 *                                       pane of its own and never touches the product's: host (element or id) is
 *                                       where the product wants the toolbar, or null to place ctl.el itself.
 *                                       opts: {onChange(ctl), name: "events", columns: [..], row(ev) -> [..]}.
 *                                       Returns null when the feature is off, else ctl = {el, update(events),
 *                                       shows(ev), filter(events?), exportCsv(), kinds(), hidden()}.
 *   Shell.behaviorEditor({device, point, spec, title, yaml, kinds, onApplied, refresh})  behavior dialog (#sh-behavior,
 *                                       features.behaviorEditor) built from GET /api/behaviors: type select + one
 *                                       field per schema parameter, "Advanced: YAML" mode (opens there when `spec`
 *                                       has keys the schema lacks). Apply PUTs /api/devices/{device}/points/{point}/
 *                                       behavior. Only when the backend answers `editable: true` (the product
 *                                       registered behavior_apply_hook); else resolves null without a dialog.
 *                                       Promise of the PUT response, or null when cancelled. The shell adds no entry.
 *                                       Type list per point: `kinds: [type, ..]` if given, else the point's
 *                                       `behavior_kinds` from GET /api/devices/{device}/behavior-targets (`targets`);
 *                                       a point listed there with `editable: false` gets an error toast with its
 *                                       `reason` and no dialog (resolves null). No list = every schema type.
 *   Shell.behaviorsEditable()           Promise<bool>: feature on and the backend is `editable` (show your entry)
 *   Shell.behaviorYaml(spec)            a flat behavior spec as YAML text
 *   Shell.onMessage(msg)                optional: hand every /ws message to the shell (the shell opens no WS);
 *                                       it reads `dirty` / `has_file` from the snapshot and {type: "dirty"} pushes
 *   Shell.refreshDirty()                re-read the unsaved state with one GET /api/state (call after a
 *                                       product-side save / import / PUT config when not forwarding WS messages)
 *   Shell.dirty                         true / false, or null while the backend has not declared `dirty`
 *   window event "shell:dirtychange" {detail: {dirty, hasFile}} fires whenever the unsaved state changes.
 *   window event "shell:themechange" {detail: {theme, effective}} fires whenever colors change.
 */
(function (global) {
  const doc = global.document;

  // ---------------------------------------------------------------- i18n
  const I18N = (global.I18N = global.I18N || {});
  I18N.en = Object.assign({
    "shell.menu": "Menu",
    "shell.close": "Close",
    "shell.theme": "Theme",
    "shell.theme.system": "System",
    "shell.theme.light": "Light",
    "shell.theme.dark": "Dark",
    "shell.help": "Help",
    "shell.help.docs": "README / Docs",
    "shell.help.issue": "Report an issue",
    "shell.help.about": "About…",
    "shell.about.title": "About {product}",
    "shell.about.version": "Version",
    "shell.about.license": "License",
    "shell.about.common": "Common library",
    "shell.link.github": "GitHub",
    "shell.link.docs": "Docs",
    "shell.link.license": "License {license}",
    "shell.footer.copyright": "© {year} {product} contributors · {license} License · v{version}",
    "shell.footer.by": "by",
    "shell.top": "Back to top",
    "shell.lang": "Language",
    "shell.dirty": "Unsaved",
    "shell.dirty.title": "The configuration has unsaved changes — click to save",
    "shell.dirty.nofile": "Not saved to file",
    "shell.dirty.nofile.title": "The configuration is not saved to a file (started without a config file)",
    "shell.dirty.nofile.hint": "There is no config file to save to — use Save As / download to keep these changes",
    "shell.dirty.saved": "Configuration saved to {path}",
    "shell.dirty.save_failed": "Save failed: {error}",
    "shell.import.title": "Import result",
    "shell.import.failed": "Import failed: {n} error(s). The configuration was not changed.",
    "shell.import.warned": "Imported with {n} warning(s).",
    "shell.import.errors": "Errors ({n})",
    "shell.import.warnings": "Warnings ({n})",
    "shell.import.sheet": "Sheet",
    "shell.import.row": "Row",
    "shell.import.column": "Column",
    "shell.import.message": "Message",
    "shell.import.copy": "Copy all",
    "shell.import.copied": "Copied to the clipboard",
    "shell.undo.button": "Undo",
    "shell.undo.done": "Restored",
    "shell.undo.runtime_reset": "Configuration restored; runtime state was reset",
    "shell.undo.failed": "Undo failed: {error}",
    "shell.import.copy_failed": "Could not copy to the clipboard",
    "shell.log.kinds": "Event kinds",
    "shell.log.kinds.all": "All kinds",
    "shell.log.kinds.some": "{n} of {total} kinds",
    "shell.log.kinds.select_all": "All",
    "shell.log.kinds.select_none": "None",
    "shell.log.export": "Export CSV",
    "shell.beh.title": "Behavior: {point}",
    "shell.beh.type": "Type",
    "shell.beh.none": "None (static value)",
    "shell.beh.advanced": "Advanced: YAML",
    "shell.beh.apply": "Apply",
    "shell.beh.cancel": "Cancel",
    "shell.beh.required": "{name} is required",
    "shell.beh.optional": "optional",
    "shell.beh.yaml_hint": "The whole behavior as YAML (type and parameters). Keys the form does not know are kept.",
    "shell.beh.kind.expr": "number or expression",
    "shell.beh.saved": "Behavior applied",
    "shell.beh.not_editable": "{point} cannot take a behavior",
  }, I18N.en || {});
  I18N.ja = Object.assign({
    "shell.menu": "メニュー",
    "shell.close": "閉じる",
    "shell.theme": "テーマ",
    "shell.theme.system": "システム設定に従う",
    "shell.theme.light": "ライト",
    "shell.theme.dark": "ダーク",
    "shell.help": "ヘルプ",
    "shell.help.docs": "README / ドキュメント",
    "shell.help.issue": "不具合を報告",
    "shell.help.about": "バージョン情報…",
    "shell.about.title": "{product} について",
    "shell.about.version": "バージョン",
    "shell.about.license": "ライセンス",
    "shell.about.common": "共通ライブラリ",
    "shell.link.github": "GitHub",
    "shell.link.docs": "ドキュメント",
    "shell.link.license": "{license} ライセンス",
    "shell.footer.copyright": "© {year} {product} contributors · {license} License · v{version}",
    "shell.footer.by": "by",
    "shell.top": "ページの先頭へ",
    "shell.lang": "言語",
    "shell.dirty": "未保存",
    "shell.dirty.title": "設定に未保存の変更があります — クリックで保存",
    "shell.dirty.nofile": "ファイル未保存",
    "shell.dirty.nofile.title": "設定はファイルに保存されていません（設定ファイルなしで起動）",
    "shell.dirty.nofile.hint": "保存先の設定ファイルがありません — 変更を残すには「名前を付けて保存」/ ダウンロードを使ってください",
    "shell.dirty.saved": "設定を {path} に保存しました",
    "shell.dirty.save_failed": "保存に失敗しました: {error}",
    "shell.import.title": "インポート結果",
    "shell.import.failed": "インポートに失敗しました：エラー {n} 件。設定は変更されていません。",
    "shell.import.warned": "警告 {n} 件でインポートしました。",
    "shell.import.errors": "エラー（{n}）",
    "shell.import.warnings": "警告（{n}）",
    "shell.import.sheet": "シート",
    "shell.import.row": "行",
    "shell.import.column": "列",
    "shell.import.message": "メッセージ",
    "shell.import.copy": "すべてコピー",
    "shell.import.copied": "クリップボードにコピーしました",
    "shell.log.kinds": "イベント種別",
    "shell.log.kinds.all": "すべての種別",
    "shell.log.kinds.some": "{n} / {total} 種別",
    "shell.log.kinds.select_all": "すべて",
    "shell.log.kinds.select_none": "なし",
    "shell.log.export": "CSV エクスポート",
    "shell.beh.title": "ビヘイビア: {point}",
    "shell.beh.type": "種類",
    "shell.beh.none": "なし（固定値）",
    "shell.beh.advanced": "詳細: YAML",
    "shell.beh.apply": "適用",
    "shell.beh.cancel": "キャンセル",
    "shell.beh.required": "{name} は必須です",
    "shell.beh.optional": "任意",
    "shell.beh.yaml_hint": "ビヘイビア全体（type とパラメータ）を YAML で記述します。フォームにないキーも保持されます。",
    "shell.beh.kind.expr": "数値または式",
    "shell.beh.saved": "ビヘイビアを適用しました",
    "shell.beh.not_editable": "{point} にはビヘイビアを設定できません",
    "shell.undo.button": "元に戻す",
    "shell.undo.done": "元に戻しました",
    "shell.undo.runtime_reset": "設定を元に戻しました。実行状態はリセットされています",
    "shell.undo.failed": "元に戻せませんでした: {error}",
    "shell.import.copy_failed": "クリップボードにコピーできませんでした",
  }, I18N.ja || {});
  I18N.zh = Object.assign({
    "shell.menu": "菜单",
    "shell.close": "关闭",
    "shell.theme": "主题",
    "shell.theme.system": "跟随系统",
    "shell.theme.light": "浅色",
    "shell.theme.dark": "深色",
    "shell.help": "帮助",
    "shell.help.docs": "README / 文档",
    "shell.help.issue": "报告问题",
    "shell.help.about": "关于…",
    "shell.about.title": "关于 {product}",
    "shell.about.version": "版本",
    "shell.about.license": "许可证",
    "shell.about.common": "公共库",
    "shell.link.github": "GitHub",
    "shell.link.docs": "文档",
    "shell.link.license": "{license} 许可证",
    "shell.footer.copyright": "© {year} {product} contributors · {license} License · v{version}",
    "shell.footer.by": "by",
    "shell.top": "回到顶部",
    "shell.lang": "语言",
    "shell.dirty": "未保存",
    "shell.dirty.title": "配置有未保存的更改 — 点击保存",
    "shell.dirty.nofile": "未保存到文件",
    "shell.dirty.nofile.title": "配置尚未保存到文件（启动时未指定配置文件）",
    "shell.dirty.nofile.hint": "没有可写回的配置文件 — 请用另存为 / 下载保留这些更改",
    "shell.dirty.saved": "配置已保存到 {path}",
    "shell.dirty.save_failed": "保存失败：{error}",
    "shell.import.title": "导入结果",
    "shell.import.failed": "导入失败：{n} 个错误，配置未改变。",
    "shell.import.warned": "已导入，有 {n} 个警告。",
    "shell.import.errors": "错误（{n}）",
    "shell.import.warnings": "警告（{n}）",
    "shell.import.sheet": "工作表",
    "shell.import.row": "行",
    "shell.import.column": "列",
    "shell.import.message": "消息",
    "shell.import.copy": "全部复制",
    "shell.import.copied": "已复制到剪贴板",
    "shell.log.kinds": "事件种类",
    "shell.log.kinds.all": "全部种类",
    "shell.log.kinds.some": "{n} / {total} 种类",
    "shell.log.kinds.select_all": "全选",
    "shell.log.kinds.select_none": "全不选",
    "shell.log.export": "导出 CSV",
    "shell.beh.title": "行为: {point}",
    "shell.beh.type": "类型",
    "shell.beh.none": "无（固定值）",
    "shell.beh.advanced": "高级: YAML",
    "shell.beh.apply": "应用",
    "shell.beh.cancel": "取消",
    "shell.beh.required": "{name} 为必填项",
    "shell.beh.optional": "可选",
    "shell.beh.yaml_hint": "用 YAML 描述整个行为（type 与参数）。表单中没有的键也会保留。",
    "shell.beh.kind.expr": "数值或表达式",
    "shell.beh.saved": "行为已应用",
    "shell.beh.not_editable": "{point} 不能设置行为",
    "shell.undo.button": "撤销",
    "shell.undo.done": "已恢复",
    "shell.undo.runtime_reset": "已恢复配置，运行状态已重置",
    "shell.undo.failed": "撤销失败：{error}",
    "shell.import.copy_failed": "无法复制到剪贴板",
  }, I18N.zh || {});

  // UI languages, labelled in their own language. "zh" is Simplified Chinese.
  const LANGS = { en: "English", ja: "日本語", zh: "简体中文" };
  const HTML_LANG = { en: "en", ja: "ja", zh: "zh-CN" };
  const langKey = `${(doc.currentScript && doc.currentScript.dataset.storage) || "shell"}.lang`;
  function detectLang() {
    let saved = null;
    try { saved = global.localStorage.getItem(langKey); } catch (e) { /* storage blocked */ }
    if (saved && saved in LANGS) return saved;
    for (const l of (global.navigator && (global.navigator.languages || [global.navigator.language])) || []) {
      const base = String(l || "").toLowerCase().split("-")[0];
      if (base in LANGS) return base;
    }
    return "en";
  }
  let lang = detectLang();
  doc.documentElement.lang = HTML_LANG[lang];
  // Menus, dialogs and tables are rendered once from the dictionary, so switching reloads the page.
  function setLang(l) {
    if (!(l in LANGS) || l === lang) return;
    try { global.localStorage.setItem(langKey, l); } catch (e) { /* storage blocked */ }
    global.location.reload();
  }

  function t(key, vars) {
    let s = (I18N[lang] && I18N[lang][key]) ?? (I18N.en && I18N.en[key]) ?? key;
    if (vars) s = String(s).replace(/\{(\w+)\}/g, (m, k) => (k in vars ? String(vars[k]) : m));
    return s;
  }
  function addStrings(l, dict) { I18N[l] = Object.assign(I18N[l] || {}, dict); }
  function applyI18n(root) {
    root = root || doc;
    root.querySelectorAll("[data-i18n]").forEach((el) => { el.textContent = t(el.dataset.i18n); });
    for (const attr of ["placeholder", "title", "aria-label"]) {
      root.querySelectorAll(`[data-i18n-${attr}]`).forEach((el) => el.setAttribute(attr, t(el.getAttribute(`data-i18n-${attr}`))));
    }
  }

  // ---------------------------------------------------------------- theme
  const script = doc.currentScript;
  // Version of the shared package (sme-sim-common), shown in About for troubleshooting.
  const COMMON_VERSION = (function () {
    if (!script) return "";
    if (script.dataset.commonVersion) return script.dataset.commonVersion;
    try { return new URL(script.src, global.location.href).searchParams.get("v") || ""; } catch (e) { return ""; }
  })();
  const storeKey = `${(script && script.dataset.storage) || "shell"}.theme`;
  const THEMES = ["system", "light", "dark"];
  const mqDark = global.matchMedia ? global.matchMedia("(prefers-color-scheme: dark)") : null;
  let theme = "system";

  function storeGet(k) { try { return global.localStorage.getItem(k); } catch (e) { return null; } }
  function storeSet(k, v) { try { global.localStorage.setItem(k, v); } catch (e) { /* storage unavailable */ } }
  function effectiveTheme() { return theme === "system" ? (mqDark && mqDark.matches ? "dark" : "light") : theme; }
  function emitTheme() {
    global.dispatchEvent(new CustomEvent("shell:themechange", { detail: { theme, effective: effectiveTheme() } }));
  }
  function applyTheme(th) {
    theme = THEMES.includes(th) ? th : "system";
    const root = doc.documentElement;
    if (theme === "system") root.removeAttribute("data-theme"); else root.setAttribute("data-theme", theme);
  }
  function setTheme(th) {
    applyTheme(th);
    storeSet(storeKey, theme);
    for (const x of THEMES) updateItem(`shell.theme.${x}`, { checked: x === theme });
    emitTheme();
  }
  applyTheme(storeGet(storeKey));
  if (mqDark) {
    const onSys = () => { if (theme === "system") emitTheme(); };
    if (mqDark.addEventListener) mqDark.addEventListener("change", onSys); else if (mqDark.addListener) mqDark.addListener(onSys);
  }

  // ---------------------------------------------------------------- helpers
  let cfg = { product: "", tagline: "", logoSvg: "", version: "", license: "MIT", year: new Date().getFullYear(), links: {}, about: [], menus: [] };
  const items = new Map(); // id -> {item, el}
  let header = null, footer = null, aboutDlg = null, toastBox = null;
  const mqMobile = global.matchMedia ? global.matchMedia("(max-width: 1000px)") : { matches: false };

  function h(tag, attrs, ...kids) {
    const el = doc.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === "class") el.className = v;
      else if (k === "html") el.innerHTML = v;
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? "" : v);
    }
    for (const c of kids.flat(Infinity)) if (c != null && c !== false) el.append(c);
    return el;
  }
  const extLink = (href, text, cls) => h("a", { href, class: cls, target: "_blank", rel: "noopener" }, text);

  // ---------------------------------------------------------------- menus
  function renderItem(item) {
    if (item.separator) return h("li", { role: "separator", class: "sh-sep" });
    const hasCheck = "checked" in item && item.checked !== undefined;
    const role = hasCheck ? (item.radio ? "menuitemradio" : "menuitemcheckbox") : "menuitem";
    const kids = [h("span", { class: "sh-check", "aria-hidden": "true" }), h("span", { class: "sh-ilbl" }, t(item.label))];
    let ctl;
    if (item.href && !item.disabled) {
      const external = /^https?:/i.test(item.href);
      ctl = h("a", { role, href: item.href, title: item.title, download: item.download ? "" : null,
        target: external ? "_blank" : null, rel: external ? "noopener" : null }, kids);
    } else {
      ctl = h("button", { type: "button", role, title: item.title, disabled: !!item.disabled }, kids);
    }
    if (hasCheck) ctl.setAttribute("aria-checked", item.checked ? "true" : "false");
    const li = h("li", { role: "none", class: `sh-item${hasCheck && item.checked ? " is-checked" : ""}${item.radio ? " is-radio" : ""}` }, ctl);
    if (item.submenu) {
      li.classList.add("sh-sub");
      ctl.setAttribute("aria-haspopup", "true");
      ctl.setAttribute("aria-expanded", "false");
      ctl.append(h("span", { class: "sh-caret", "aria-hidden": "true" }, "▸"));
      li.append(h("ul", { class: "sh-panel sh-subpanel", role: "menu" }, item.submenu.map(renderItem)));
    }
    ctl.addEventListener("click", (e) => {
      if (item.submenu) {
        e.preventDefault(); e.stopPropagation();
        const open = !li.classList.contains("open");
        li.classList.toggle("open", open);
        ctl.setAttribute("aria-expanded", String(open));
        return;
      }
      if (item.disabled) return;
      closeMenus(null, true);
      if (item.onClick) { e.preventDefault(); item.onClick(e); }
    });
    if (item.id) items.set(item.id, { item, el: li });
    return li;
  }

  function updateItem(id, patch) {
    const rec = items.get(id);
    if (!rec) return;
    Object.assign(rec.item, patch);
    const focused = rec.el.contains(doc.activeElement);
    const wasOpen = rec.el.classList.contains("open");
    const li = renderItem(rec.item);
    if (wasOpen) { li.classList.add("open"); li.firstChild.setAttribute("aria-expanded", "true"); }
    rec.el.replaceWith(li);
    rec.el = li;
    if (focused) li.firstChild.focus();
  }

  function renderMenus() {
    return h("ul", { class: "sh-menubar", role: "menubar" }, cfg.menus.map((m, i) => {
      const panelId = `sh-m-${m.id}`;
      const btn = h("button", { type: "button", class: "sh-menubtn", role: "menuitem", "aria-haspopup": "true",
        "aria-expanded": "false", "aria-controls": panelId },
        h("span", { class: "sh-num", "aria-hidden": "true" }, String(i + 1).padStart(2, "0")),
        h("span", { class: "sh-lbl" }, t(m.label)),
        h("span", { class: "sh-arrow", "aria-hidden": "true" }, "→"));
      const li = h("li", { class: "sh-menu", role: "none" }, btn,
        h("ul", { class: "sh-panel", role: "menu", id: panelId }, m.items.map(renderItem)));
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        if (li.classList.contains("open")) closeMenus(); else openMenu(li);
      });
      btn.addEventListener("mouseenter", () => {
        // Desktop menu-bar behavior: once a menu is open, hovering another one switches to it.
        if (!mqMobile.matches && header.querySelector(".sh-menu.open") && !li.classList.contains("open")) openMenu(li);
      });
      return li;
    }));
  }

  function openMenu(li) {
    closeMenus(li);
    li.classList.add("open");
    li.querySelector(".sh-menubtn").setAttribute("aria-expanded", "true");
  }

  function closeMenus(except, closeNav) {
    if (!header) return;
    header.querySelectorAll(".sh-menu.open, .sh-sub.open").forEach((li) => {
      if (li === except) return;
      li.classList.remove("open");
      const b = li.querySelector(".sh-menubtn") || li.firstChild;
      if (b) b.setAttribute("aria-expanded", "false");
    });
    if (closeNav) setNav(false);
  }

  function setNav(open) {
    header.classList.toggle("nav-open", open);
    header.querySelector(".sh-burger").setAttribute("aria-expanded", String(open));
  }

  function onKey(e) {
    if (e.key === "Escape") {
      const openBtn = header.querySelector(".sh-menu.open > .sh-menubtn");
      const navOpen = header.classList.contains("nav-open");
      if (!openBtn && !navOpen) return;
      closeMenus(null, true);
      (openBtn || header.querySelector(".sh-burger")).focus();
      return;
    }
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    const menu = header.querySelector(".sh-menu.open");
    if (!menu || !menu.contains(doc.activeElement)) return;
    // Arrow keys move focus through the visible, enabled entries of the open menu.
    const list = [...menu.querySelectorAll(".sh-item > button:not([disabled]), .sh-item > a")].filter((x) => x.offsetParent);
    if (!list.length) return;
    e.preventDefault();
    const i = list.indexOf(doc.activeElement);
    const n = e.key === "ArrowDown" ? (i + 1) % list.length : (i <= 0 ? list.length - 1 : i - 1);
    list[n].focus();
  }

  // ---------------------------------------------------------------- brand / footer / about
  function brand(cls) {
    return h("span", { class: `sh-brandbox ${cls || ""}` },
      h("span", { class: "sh-mark", "aria-hidden": "true", html: cfg.logoSvg }),
      h("span", { class: "sh-type" }, h("span", { class: "sh-name" }, cfg.product), h("span", { class: "sh-tag" }, cfg.tagline)));
  }

  function linkList(cls) {
    const L = cfg.links, out = [];
    if (L.repo) out.push(extLink(L.repo, t("shell.link.github")));
    if (L.docs) out.push(extLink(L.docs, t("shell.link.docs")));
    if (L.license) out.push(extLink(L.license, t("shell.link.license", { license: cfg.license })));
    return h("nav", { class: cls }, out);
  }

  function copyright() {
    return t(cfg.copyright || "shell.footer.copyright", { year: cfg.year, product: cfg.product, license: cfg.license, version: cfg.version || "?" });
  }
  // ---- vendor (company behind the product); all specifics come from cfg.vendor
  function vendorName(v) { return v.nameLocal ? `${v.name} (${v.nameLocal})` : v.name; }
  function vendorLogo(v, cls) {
    const alt = t("vendor.logo", { name: v.name });
    if (v.logoSvg) return h("span", { class: `sh-vlogo ${cls || ""}`, role: "img", "aria-label": alt, html: v.logoSvg });
    if (v.logoUrl) return h("img", { class: `sh-vlogo ${cls || ""}`, src: v.logoUrl, alt, width: 14, height: 14 });
    return null;
  }
  function vendorContact(v) { return v.contactUrl || (v.email ? `mailto:${v.email}` : v.url); }

  function vendorLine() {
    const v = cfg.vendor;
    if (v && v.name) {
      const contact = vendorContact(v);
      return h("span", { class: "sh-by", title: `${t("vendor.developedBy")} ${vendorName(v)}` },
        vendorLogo(v), `${t("vendor.developedBy")} `,
        v.url ? extLink(v.url, vendorName(v)) : vendorName(v),
        contact ? [` · ${t("vendor.customDev")}: `, extLink(contact, t("vendor.contactUs"))] : null);
    }
    const lv = cfg.links.vendor;
    return lv ? h("span", { class: "sh-by" }, `${t("shell.footer.by")} `, extLink(lv.url, lv.name)) : null;
  }

  // Website / contact page / e-mail links, shared by the About dialog and the full footer.
  function vendorLinks(v, cls) {
    const out = [];
    if (v.url) out.push(extLink(v.url, t("vendor.website")));
    if (v.contactUrl) out.push(extLink(v.contactUrl, t("vendor.contactPage")));
    if (v.email) out.push(h("a", { href: `mailto:${v.email}` }, v.email));
    return out.length ? h("nav", { class: cls }, out) : null;
  }

  function vendorFoot() {
    const v = cfg.vendor;
    if (!v || !v.name) return null;
    return h("div", { class: "sh-foot-vendor" }, vendorLogo(v, "sh-vlogo-lg"),
      h("span", null, vendorName(v)), vendorLinks(v, "sh-foot-links"));
  }

  function vendorAbout() {
    const v = cfg.vendor;
    if (!v || !v.name) return null;
    const services = (v.services || []).map((k) => h("li", null, t(k)));
    return h("section", { class: "sh-about-vendor" },
      h("div", { class: "sh-vendor-head" }, vendorLogo(v, "sh-vlogo-lg"), h("strong", null, vendorName(v))),
      v.blurb ? h("p", { class: "sh-vendor-blurb" }, t(v.blurb)) : null,
      services.length ? [h("p", { class: "sh-vendor-h" }, t("vendor.available")), h("ul", { class: "sh-vendor-svc" }, services)] : null,
      vendorLinks(v, "sh-about-links"));
  }

  function renderFooter() {
    const top = h("button", { type: "button", class: "sh-top", "aria-label": t("shell.top"), title: t("shell.top"),
      onclick: () => global.scrollTo({ top: 0, behavior: "smooth" }) }, "↑");
    return h("footer", { class: "sh-footer" },
      h("div", { class: "sh-foot-top" }, brand(), linkList("sh-foot-links"), top),
      vendorFoot(),
      h("div", { class: "sh-foot-bottom" }, h("span", { class: "sh-copy" }, copyright()), vendorLine()));
  }

  function renderAbout() {
    const rows = [[t("shell.about.version"), cfg.version ? `v${cfg.version}` : "?"], [t("shell.about.license"), cfg.license]]
      .concat((cfg.about || []).map(([k, v]) => [t(k), v]))
      .concat(COMMON_VERSION ? [[t("shell.about.common"), `sme-sim-common v${COMMON_VERSION}`]] : []);
    const dlg = h("dialog", { class: "sh-dialog sh-about", "aria-label": t("shell.about.title", { product: cfg.product }) },
      h("form", { method: "dialog", class: "sh-about-body" },
        brand("sh-about-brand"),
        h("dl", { class: "sh-about-rows" }, rows.map(([k, v]) => [h("dt", null, k), h("dd", null, v)])),
        linkList("sh-about-links"),
        vendorAbout(),
        h("p", { class: "sh-about-copy" }, copyright(), cfg.vendor ? null : [" ", vendorLine()]),
        h("div", { class: "sh-about-btns" }, h("button", { class: "btn primary", value: "close" }, t("shell.close")))));
    return dlg;
  }

  function openAbout() {
    const fresh = renderAbout();
    if (aboutDlg) aboutDlg.replaceWith(fresh); else doc.body.append(fresh);
    aboutDlg = fresh;
    aboutDlg.showModal();
  }

  function setVersion(v) {
    if (!v || v === cfg.version) return;
    cfg.version = v;
    if (footer) footer.querySelector(".sh-copy").textContent = copyright();
  }

  // ---------------------------------------------------------------- import result dialog
  // Products call Shell.importResult() with the import response; the shell never intercepts requests itself.
  const IMPORT_ROW_RE = /^(.+?) row (\d+)(?:, column (['"])(.*?)\3)?: ([\s\S]*)$/;
  const IMPORT_LINE_RE = /^line (\d+): ([\s\S]*)$/;
  function parseImportMsg(text) {
    let m = IMPORT_ROW_RE.exec(text);
    if (m) return { sheet: m[1], row: Number(m[2]), column: m[3] ? m[4] : undefined, message: m[5] };
    m = IMPORT_LINE_RE.exec(text);
    if (m) return { sheet: "", line: Number(m[1]), message: m[2] };
    return { sheet: "", message: text };
  }
  function importRows(texts, details) {
    const list = (Array.isArray(texts) ? texts : []).map(String);
    if (Array.isArray(details) && details.length === list.length) {
      return list.map((text, i) => Object.assign({ text }, details[i] || { sheet: "", message: text }));
    }
    return list.map((text) => Object.assign({ text }, parseImportMsg(text)));
  }
  async function copyText(text, host) {
    try { await global.navigator.clipboard.writeText(text); return true; } catch (e) { /* not a secure context */ }
    const ta = h("textarea", { style: "position:fixed;opacity:0", "aria-hidden": "true" });
    ta.value = text;
    (host || doc.body).append(ta);
    ta.select();
    let ok = false;
    try { ok = doc.execCommand("copy"); } catch (e) { ok = false; }
    ta.remove();
    return ok;
  }
  // "Copy all" text: one tab-separated block per section, header and labels in the UI language (the backend
  // message itself is copied as-is).
  function importCopyLines(kind, rows) {
    if (!rows.length) return [];
    const cell = (v) => (v == null ? "" : String(v).replace(/[\t\r\n]+/g, " "));
    return ["", t(`shell.import.${kind}`, { n: rows.length }),
      ["sheet", "row", "column", "message"].map((k) => t(`shell.import.${k}`)).join("\t"),
      ...rows.map((r) => [r.sheet, r.row != null ? r.row : r.line, r.column,
        (r.path ? `${r.path}: ` : "") + (r.message != null ? r.message : r.text)].map(cell).join("\t"))];
  }
  function importTable(kind, rows) {
    if (!rows.length) return null;
    const cell = (v) => h("td", null, v == null ? "" : String(v));
    return [
      h("p", { class: `sh-import-h ${kind}` }, t(`shell.import.${kind}`, { n: rows.length })),
      h("div", { class: "sh-import-scroll" }, h("table", { class: "sh-import-table" },
        h("thead", null, h("tr", null, ["sheet", "row", "column", "message"].map((k) => h("th", { scope: "col" }, t(`shell.import.${k}`))))),
        h("tbody", null, rows.map((r) => h("tr", null, cell(r.sheet), cell(r.row != null ? r.row : r.line), cell(r.column),
          h("td", { class: "sh-import-msg" }, r.path ? h("span", { class: "sh-import-path" }, `${r.path}: `) : null,
            String(r.message != null ? r.message : r.text)))))))];
  }
  let importDlg = null;
  function importResult(result, opts) {
    const o = opts || {};
    if (!feature("importResult")) return Promise.resolve(false);
    const r = result || {};
    let errors = importRows(r.errors, r.error_details);
    const warnings = importRows(r.warnings, r.warning_details);
    const failed = errors.length > 0 || (r.ok !== true && !!(r.error || r.message || r.detail));
    if (failed && !errors.length) {
      errors = importRows([r.error || r.message || (typeof r.detail === "string" ? r.detail : "")]);
    }
    if (!errors.length && !warnings.length) return Promise.resolve(false);
    const summary = o.summary || (failed ? t("shell.import.failed", { n: errors.length }) : t("shell.import.warned", { n: warnings.length }));
    const lines = [o.file ? `${summary} (${o.file})` : summary];
    lines.push(...importCopyLines("errors", errors), ...importCopyLines("warnings", warnings));
    const copyBtn = h("button", { type: "button", class: "btn", id: "sh-import-copy" }, t("shell.import.copy"));
    const dlg = h("dialog", { id: "sh-import-result", class: "sh-dialog sh-import", "aria-labelledby": "sh-import-title" },
      h("form", { method: "dialog", class: "sh-import-body" },
        h("h2", { id: "sh-import-title", class: "sh-import-title" }, t("shell.import.title")),
        h("p", { id: "sh-import-summary", class: failed ? "sh-import-summary bad" : "sh-import-summary" }, summary),
        o.file ? h("p", { class: "sh-import-file" }, String(o.file)) : null,
        importTable("errors", errors),
        importTable("warnings", warnings),
        h("div", { class: "sh-import-btns" }, copyBtn, h("button", { class: "btn primary", value: "close" }, t("shell.close")))));
    copyBtn.addEventListener("click", async () => {
      const ok = await copyText(lines.join("\n"), dlg);
      toast(ok ? t("shell.import.copied") : t("shell.import.copy_failed"), ok ? "ok" : "error");
    });
    if (importDlg) { if (importDlg.open) importDlg.close(); importDlg.replaceWith(dlg); } else doc.body.append(dlg);
    importDlg = dlg;
    return new Promise((resolve) => {
      dlg.addEventListener("close", () => resolve(true), { once: true });
      dlg.showModal();
    });
  }

  // ---------------------------------------------------------------- behavior editor
  // Built from GET /api/behaviors ({types, editable}); the product opens it for one of its points (the shell adds
  // no entry of its own). Shown only when the backend says `editable` (the product registered an apply hook).
  let behInfo = null;
  function behaviorInfo(refresh) {
    if (!behInfo || refresh) {
      behInfo = global.fetch("/api/behaviors").then((r) => (r.ok ? r.json() : null)).catch(() => null)
        .then((b) => (b && !Array.isArray(b) && Array.isArray(b.types)
          ? { types: b.types, editable: b.editable === true } : { types: Array.isArray(b) ? b : [], editable: false }));
    }
    return behInfo;
  }
  // The point's entry in GET .../behavior-targets `targets` (products using the dict form of
  // behavior_targets_hook), or null: no route, a plain point list, or the point is not listed.
  function behaviorTarget(o) {
    if (Array.isArray(o.kinds)) return Promise.resolve({ point: String(o.point), editable: true, behavior_kinds: o.kinds.map(String) });
    return global.fetch(`/api/devices/${encodeURIComponent(o.device)}/behavior-targets`)
      .then((r) => (r.ok ? r.json() : null)).catch(() => null)
      .then((b) => (b && Array.isArray(b.targets) && b.targets.find((x) => x && x.point === String(o.point))) || null);
  }
  function behaviorsEditable() {
    if (!feature("behaviorEditor")) return Promise.resolve(false);
    return behaviorInfo().then((i) => i.editable);
  }
  const YAML_PLAIN = /^[A-Za-z_][\w.\-/ ]*$/;
  const YAML_WORDS = /^(true|false|yes|no|on|off|null|~|y|n)$/i;
  function yamlScalar(v) {
    if (v === null || v === undefined) return "null";
    if (typeof v === "number" || typeof v === "boolean") return String(v);
    if (typeof v === "string") return YAML_PLAIN.test(v) && !YAML_WORDS.test(v) && v.trim() === v ? v : JSON.stringify(v);
    return JSON.stringify(v);  // nested values: JSON is valid YAML flow style
  }
  function behaviorYaml(spec) {
    const s = spec && typeof spec === "object" ? spec : {};
    const keys = Object.keys(s);
    if (!keys.length) return "type: none\n";
    keys.sort((a, b) => (a === "type" ? -1 : b === "type" ? 1 : 0));
    return keys.map((k) => `${k}: ${yamlScalar(s[k])}`).join("\n") + "\n";
  }
  const NUM_RE = /^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/;
  let behDlg = null;
  function behaviorEditor(opts) {
    const o = opts || {};
    if (!feature("behaviorEditor")) return Promise.resolve(null);
    return behaviorInfo(o.refresh).then((info) => {
      if (!info.editable) return null;
      return behaviorTarget(o).then((target) => {
        if (target && target.editable === false) {
          toast(target.reason || t("shell.beh.not_editable", { point: o.point }), "error");
          return null;
        }
        return behaviorDialog(o, info, target && Array.isArray(target.behavior_kinds) ? target.behavior_kinds : null);
      });
    });
  }
  function behaviorDialog(o, info, allowed) {
    const spec = o.spec && typeof o.spec === "object" ? o.spec : {};
    const byType = {};
    info.types.forEach((x) => { byType[x.type] = x; });
    const known = byType[spec.type];
    const sel = h("select", { id: "sh-beh-type" }, h("option", { value: "none" }, t("shell.beh.none")),
      // Only the point's allowed types (#20); the current type stays listed so the dialog shows it.
      info.types.filter((x) => !allowed || allowed.includes(x.type) || x.type === spec.type)
        .map((x) => h("option", { value: x.type }, x.type)));
    sel.value = known ? spec.type : "none";
    const fields = h("div", { id: "sh-beh-fields", class: "sh-beh-fields" });
    const adv = h("input", { type: "checkbox", id: "sh-beh-adv" });
    const yamlTa = h("textarea", { id: "sh-beh-yaml", class: "sh-beh-yaml", rows: "8", spellcheck: "false" });
    const yamlBox = h("div", { class: "sh-beh-yamlbox" }, h("p", { class: "sh-beh-hint" }, t("shell.beh.yaml_hint")), yamlTa);
    const err = h("p", { id: "sh-beh-err", class: "sh-beh-err", role: "alert" });
    const typeRow = h("label", { class: "sh-beh-row" }, h("span", null, t("shell.beh.type")), sel);
    const inputs = {};
    function renderFields(values) {
      fields.textContent = "";
      Object.keys(inputs).forEach((k) => delete inputs[k]);
      const ty = byType[sel.value];
      if (!ty) return;
      ty.params.forEach((p) => {
        const v = values[p.name];
        let el;
        if (p.kind === "bool") {
          el = h("input", { type: "checkbox" });
          el.checked = v !== undefined ? v === true : p.default === true;
        } else if (p.kind === "choice") {
          el = h("select", null, (p.choices || []).map((c) => h("option", { value: String(c) }, String(c))));
          el.value = String(v !== undefined ? v : p.default != null ? p.default : (p.choices || [""])[0]);
        } else {
          const attrs = p.kind === "number" ? { type: "number", step: "any" } : { type: "text", spellcheck: "false" };
          if (p.kind === "number" && p.min != null) attrs.min = String(p.min);
          if (p.kind === "number" && p.max != null) attrs.max = String(p.max);
          el = h("input", attrs);
          if (p.default != null) el.placeholder = String(p.default);
          else if (!p.required) el.placeholder = t("shell.beh.optional");
          if (p.kind === "expr") el.title = t("shell.beh.kind.expr");
          el.value = v !== undefined && v !== null ? String(v) : "";
        }
        el.id = `sh-beh-p-${p.name}`;
        el.name = p.name;
        inputs[p.name] = { p, el };
        fields.append(h("label", { class: p.kind === "bool" ? "sh-beh-row sh-beh-check" : "sh-beh-row" },
          h("span", null, p.name + (p.required ? " *" : "")), el));
      });
    }
    function collect() {
      if (sel.value === "none") return { spec: { type: "none" } };
      const out = { type: sel.value };
      // Keys the form does not show survive a form edit when the type stays the same.
      if (sel.value === spec.type) Object.keys(spec).forEach((k) => { if (!(k in inputs)) out[k] = spec[k]; });
      for (const name of Object.keys(inputs)) {
        const { p, el } = inputs[name];
        if (p.kind === "bool") { out[name] = el.checked; continue; }
        if (p.kind === "choice") { out[name] = el.value; continue; }
        const raw = el.value.trim();
        if (!raw) {
          if (p.required) return { error: t("shell.beh.required", { name }) };
          delete out[name];
          continue;
        }
        out[name] = (p.kind === "number" || p.kind === "expr") && NUM_RE.test(raw) ? Number(raw) : raw;
      }
      return { spec: out };
    }
    function setAdv(on) {
      adv.checked = on;
      yamlBox.hidden = !on;
      fields.hidden = on;
      typeRow.hidden = on;
    }
    sel.addEventListener("change", () => renderFields(sel.value === spec.type ? spec : {}));
    adv.addEventListener("change", () => {
      if (adv.checked) { const c = collect(); yamlTa.value = behaviorYaml(c.spec || spec); }
      setAdv(adv.checked);
    });
    const applyBtn = h("button", { type: "submit", id: "sh-beh-apply", class: "btn primary", value: "apply" }, t("shell.beh.apply"));
    const cancelBtn = h("button", { type: "button", id: "sh-beh-cancel", class: "btn" }, t("shell.beh.cancel"));
    const title = o.title || t("shell.beh.title", { point: o.point });
    const form = h("form", { method: "dialog", class: "sh-beh-body" },
      h("h2", { id: "sh-beh-title", class: "sh-beh-title" }, String(title)),
      typeRow, fields,
      h("label", { class: "sh-beh-row sh-beh-check" }, h("span", null, t("shell.beh.advanced")), adv),
      yamlBox, err,
      h("div", { class: "sh-beh-btns" }, cancelBtn, applyBtn));
    const dlg = h("dialog", { id: "sh-behavior", class: "sh-dialog sh-beh", "aria-labelledby": "sh-beh-title" }, form);
    renderFields(known ? spec : {});
    // Keys the form does not know (or a type the schema lacks) open in YAML mode so nothing is lost.
    const extra = known && Object.keys(spec).some((k) => k !== "type" && !known.params.some((p) => p.name === k));
    const startAdv = Boolean(o.yaml || extra || (spec.type && !known && spec.type !== "none" && spec.type !== "static"));
    if (startAdv) yamlTa.value = behaviorYaml(spec);
    setAdv(startAdv);
    let result = null;
    cancelBtn.addEventListener("click", () => dlg.close());
    form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      let body;
      if (adv.checked) body = { yaml: yamlTa.value };
      else {
        const c = collect();
        if (c.error) { err.textContent = c.error; return; }
        body = { behavior: c.spec };
      }
      err.textContent = "";
      applyBtn.disabled = true;
      const url = `/api/devices/${encodeURIComponent(o.device)}/points/${encodeURIComponent(o.point)}/behavior`;
      global.fetch(url, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
        .then((r) => r.json().catch(() => null).then((b) => {
          if (!r.ok) throw new Error(errorText(b, r.status));
          result = b || { ok: true };
          dlg.close();
          toast(t("shell.beh.saved"), "ok");
          if (typeof o.onApplied === "function") o.onApplied(result);
        }))
        .catch((e) => { err.textContent = e.message || String(e); })
        .then(() => { applyBtn.disabled = false; });
    });
    if (behDlg) { if (behDlg.open) behDlg.close(); behDlg.replaceWith(dlg); } else doc.body.append(dlg);
    behDlg = dlg;
    return new Promise((resolve) => {
      dlg.addEventListener("close", () => resolve(result), { once: true });
      dlg.showModal();
    });
  }

  // ---------------------------------------------------------------- ready-made menus
  function themeItem() {
    return { id: "shell.theme", label: "shell.theme", submenu: THEMES.map((x) => ({
      id: `shell.theme.${x}`, label: `shell.theme.${x}`, radio: true, checked: x === theme, onClick: () => setTheme(x) })) };
  }
  function langItem() {
    return { id: "shell.lang", label: "shell.lang", submenu: Object.entries(LANGS).map(([x, name]) => ({
      id: `shell.lang.${x}`, label: name, radio: true, checked: x === lang, onClick: () => setLang(x) })) };
  }
  function helpMenu(extra) {
    const L = cfg.links, its = [];
    if (L.docs) its.push({ id: "shell.help.docs", label: "shell.help.docs", href: L.docs });
    if (L.issues) its.push({ id: "shell.help.issue", label: "shell.help.issue", href: L.issues });
    if (extra) its.push(...extra);
    if (its.length) its.push({ separator: true });
    const v = cfg.vendor, contact = v && v.name ? vendorContact(v) : null;
    if (contact) its.push({ id: "shell.help.custom", label: "vendor.help.custom", href: contact });
    its.push({ id: "shell.help.about", label: "shell.help.about", onClick: openAbout });
    return { id: "help", label: "shell.help", items: its };
  }

  // ---------------------------------------------------------------- toast / status
  function toast(msg, kind) {
    if (!toastBox) { toastBox = h("div", { class: "sh-toasts", "aria-live": "polite" }); doc.body.append(toastBox); }
    const el = h("div", { class: `sh-toast sh-toast-${kind || "info"}`, role: kind === "error" ? "alert" : "status" }, String(msg));
    const kill = () => el.remove();
    el.addEventListener("click", kill);
    toastBox.append(el);
    while (toastBox.children.length > 4) toastBox.firstChild.remove();
    setTimeout(kill, kind === "error" ? 7000 : 4000);
    return el;
  }
  // Undo bar: products call it after their own delete / import request (the shell never wraps fetch).
  function undo(token) {
    return global.fetch(`/api/undo/${encodeURIComponent(token)}`, { method: "POST" }).then((r) => r.json()
      .catch(() => ({})).then((body) => {
        if (!r.ok) throw new Error((body && body.detail) || `HTTP ${r.status}`);
        return body;
      }));
  }
  function undoBar(msg, onUndo, seconds) {
    if (!feature("undo")) return null;
    if (!toastBox) { toastBox = h("div", { class: "sh-toasts", "aria-live": "polite" }); doc.body.append(toastBox); }
    const old = doc.getElementById("sh-undo-bar");
    if (old) old.remove();
    const btn = h("button", { type: "button", class: "sh-undo-btn" }, t("shell.undo.button"));
    const el = h("div", { id: "sh-undo-bar", class: "sh-toast sh-undo", role: "status" },
      h("span", { class: "sh-undo-msg" }, String(msg)), btn);
    const timer = setTimeout(() => el.remove(), Math.max(1, Number(seconds) || 10) * 1000);
    btn.addEventListener("click", () => {
      clearTimeout(timer);
      btn.disabled = true;
      const run = typeof onUndo === "string"
        ? undo(onUndo).then((body) => toast(t(body && body.runtime_restored === false
          ? "shell.undo.runtime_reset" : "shell.undo.done"), "ok"))
        : Promise.resolve(onUndo && onUndo());
      run.catch((e) => toast(t("shell.undo.failed", { error: (e && e.message) || String(e) }), "error"))
        .finally(() => el.remove());
    });
    toastBox.append(el);
    return el;
  }
  function setStatus(html) {
    const el = header && header.querySelector(".sh-status");
    if (el) el.innerHTML = html;
    return el;
  }

  // ---------------------------------------------------------------- event log filter + CSV
  // Same values as sme_sim_common.xlsx.FORMULA_PREFIXES (keep both in sync): text cells starting with one of
  // these are written with a leading "'" so spreadsheet apps show them as text instead of evaluating them.
  const FORMULA_PREFIXES = ["=", "+", "-", "@", "＠", "\t", "\r"];
  function csvCell(v) {
    let s = v == null ? "" : String(v);
    if (typeof v === "string" && FORMULA_PREFIXES.some((p) => s.startsWith(p))) s = `'${s}`;
    return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  }
  function downloadCsv(name, header, rows) {
    const lines = (header ? [header] : []).concat(rows || []).map((r) => Array.from(r || [], csvCell).join(","));
    const text = "﻿" + lines.map((l) => l + "\r\n").join("");
    let file = String(name || "export");
    if (!/\.csv$/i.test(file)) file += ".csv";
    if (global.URL && global.URL.createObjectURL && global.Blob) {
      const a = h("a", { href: global.URL.createObjectURL(new global.Blob([text], { type: "text/csv;charset=utf-8" })),
        download: file, hidden: true });
      doc.body.append(a);
      a.click();
      a.remove();
      setTimeout(() => global.URL.revokeObjectURL(a.href), 1000);
    }
    return text;
  }
  // OCPP-style events carry only `level`; products with their own categories add `kind`.
  function eventKind(ev) {
    const k = ev && (ev.kind != null ? ev.kind : ev.level);
    return k == null ? "" : String(k);
  }
  // File name time stamp in local time (yyyyMMddHHmmss), matching the times shown in the UI.
  function stamp(d) {
    const x = d || new Date();
    const p = (n) => String(n).padStart(2, "0");
    return `${x.getFullYear()}${p(x.getMonth() + 1)}${p(x.getDate())}${p(x.getHours())}${p(x.getMinutes())}${p(x.getSeconds())}`;
  }
  function logFilter(host, opts) {
    if (!feature("logFilter")) return null;
    const o = opts || {};
    const hide = new Set();  // hidden kinds, so a kind seen for the first time is shown
    let kinds = [];
    let events = [];
    const sum = h("summary", { class: "sh-logf-sum" });
    const list = h("div", { class: "sh-logf-list" });
    const exp = h("button", { type: "button", class: "sh-logf-btn" }, t("shell.log.export"));
    const el = h("div", { class: "sh-logf", role: "group", "aria-label": t("shell.log.kinds") },
      h("details", { class: "sh-logf-kinds" }, sum, list), exp);
    const shows = (ev) => !hide.has(eventKind(ev));
    function render() {
      const n = kinds.filter((k) => !hide.has(k)).length;
      sum.textContent = n === kinds.length ? t("shell.log.kinds.all") : t("shell.log.kinds.some", { n, total: kinds.length });
      list.replaceChildren(...kinds.map((k) => {
        const cb = h("input", { type: "checkbox", value: k });
        cb.checked = !hide.has(k);
        return h("label", null, cb, ` ${k || "-"}`);
      }), h("div", { class: "sh-logf-all" },
        h("button", { type: "button", class: "sh-logf-btn", "data-all": "1" }, t("shell.log.kinds.select_all")),
        h("button", { type: "button", class: "sh-logf-btn", "data-all": "0" }, t("shell.log.kinds.select_none"))));
    }
    const changed = () => { render(); if (o.onChange) o.onChange(ctl); };
    list.addEventListener("change", (e) => {
      const cb = e.target;
      if (!cb.matches("input[type=checkbox]")) return;
      if (cb.checked) hide.delete(cb.value); else hide.add(cb.value);
      changed();
    });
    list.addEventListener("click", (e) => {
      const b = e.target.closest("button[data-all]");
      if (!b) return;
      if (b.getAttribute("data-all") === "1") hide.clear(); else kinds.forEach((k) => hide.add(k));
      changed();
    });
    function exportCsv() {
      const row = o.row || ((ev) => [typeof ev.t === "number" ? new Date(ev.t * 1000).toISOString() : (ev.t || ""),
        ev.level, eventKind(ev), ev.message]);
      return downloadCsv(`${o.name || "events"}-${stamp()}`, o.columns || ["time", "level", "kind", "message"],
        events.filter(shows).map(row));
    }
    exp.addEventListener("click", exportCsv);
    const ctl = {
      el, shows, exportCsv,
      update(evs) {
        events = Array.from(evs || []);
        kinds = [...new Set(events.map(eventKind))].sort();
        render();
        return ctl;
      },
      filter: (evs) => Array.from(evs || events).filter(shows),
      kinds: () => kinds.slice(),
      hidden: () => [...hide],
    };
    const target = typeof host === "string" ? doc.getElementById(host) : host;
    if (target) target.append(el);
    render();
    return ctl;
  }

  // ---------------------------------------------------------------- features
  // Shell UI features appear automatically once the backend declares the capability; products may turn any off.
  const FEATURE_DEFAULTS = { dirty: true, undo: true, importResult: true, logFilter: true, behaviorEditor: true };
  let features = Object.assign({}, FEATURE_DEFAULTS);
  function setFeatures(f) {
    features = Object.assign({}, FEATURE_DEFAULTS);
    for (const k of Object.keys(f || {})) {
      if (k in FEATURE_DEFAULTS) features[k] = f[k] !== false;
      else if (global.console) global.console.warn(`Shell.init: unknown feature "${k}" ignored`);
    }
  }
  function feature(name) { return !!features[name]; }

  // ---------------------------------------------------------------- unsaved changes (dirty)
  // The shell opens no WebSocket: it reads /api/state once on init and after its own save; products may forward
  // their /ws messages with Shell.onMessage(). Backends without a `dirty` field keep `known` false: nothing shows.
  const dirtyState = { known: false, dirty: false, hasFile: true };
  let dirtyEl = null, dirtySaving = false, dirtyWired = false;
  function renderDirty() {
    if (!dirtyEl) return;
    dirtyEl.hidden = !(feature("dirty") && dirtyState.known && dirtyState.dirty);
    dirtyEl.disabled = dirtySaving;
    dirtyEl.textContent = t(dirtyState.hasFile ? "shell.dirty" : "shell.dirty.nofile");
    dirtyEl.title = t(dirtyState.hasFile ? "shell.dirty.title" : "shell.dirty.nofile.title");
  }
  function setDirty(dirty, hasFile) {
    const before = `${dirtyState.known}/${dirtyState.dirty}/${dirtyState.hasFile}`;
    dirtyState.known = true;
    dirtyState.dirty = !!dirty;
    if (typeof hasFile === "boolean") dirtyState.hasFile = hasFile;
    renderDirty();
    if (before !== `${dirtyState.known}/${dirtyState.dirty}/${dirtyState.hasFile}`) {
      global.dispatchEvent(new CustomEvent("shell:dirtychange", { detail: { dirty: dirtyState.dirty, hasFile: dirtyState.hasFile } }));
    }
  }
  function readState(s) {  // /api/state body or the /ws snapshot's data
    if (s && typeof s === "object" && typeof s.dirty === "boolean") setDirty(s.dirty, s.has_file);
  }
  function onMessage(msg) {
    if (!msg || typeof msg !== "object" || !feature("dirty")) return;
    if (msg.type === "snapshot") readState(msg.data);
    else if (msg.type === "dirty" && typeof msg.dirty === "boolean") setDirty(msg.dirty);
  }
  function refreshDirty() {
    if (!feature("dirty") || !global.fetch) return Promise.resolve();
    return global.fetch("/api/state", { headers: { Accept: "application/json" } })
      .then((r) => (r.ok ? r.json() : null)).then(readState).catch(() => { /* old or product-specific backend */ });
  }
  function errorText(body, status) {
    const d = body && body.detail;
    if (typeof d === "string") return d;
    if (d && typeof d.message === "string") return d.message;
    return `HTTP ${status}`;
  }
  function saveDirty() {
    if (dirtySaving) return;
    // No Save As in the shell: without a config file only explain where the product's Save As / download is.
    if (!dirtyState.hasFile) { toast(t("shell.dirty.nofile.hint"), "info"); return; }
    dirtySaving = true;
    renderDirty();
    global.fetch("/api/config/save", { method: "POST" })
      .then((r) => r.json().catch(() => null).then((body) => {
        if (!r.ok) throw new Error(errorText(body, r.status));
        toast(t("shell.dirty.saved", { path: (body && body.path) || "" }), "ok");
      }))
      .catch((e) => toast(t("shell.dirty.save_failed", { error: e.message || String(e) }), "error"))
      .then(() => { dirtySaving = false; renderDirty(); return refreshDirty(); });
  }
  function initDirty() {
    if (!feature("dirty")) return;
    if (!dirtyWired) {
      dirtyWired = true;
      // The browser shows its own text; asked only while the backend reports unsaved changes.
      global.addEventListener("beforeunload", (e) => {
        if (feature("dirty") && dirtyState.known && dirtyState.dirty) { e.preventDefault(); e.returnValue = ""; }
      });
    }
    refreshDirty();
  }

  // ---------------------------------------------------------------- init
  function init(options) {
    // Help menu helpers read cfg.links, so merge links before menus are built by the caller.
    cfg = Object.assign(cfg, options || {});
    cfg.links = cfg.links || {};
    const menus = typeof cfg.menus === "function" ? cfg.menus() : cfg.menus;
    cfg.menus = menus || [];
    setFeatures(cfg.features);

    const burger = h("button", { type: "button", class: "sh-burger", "aria-expanded": "false", "aria-controls": "sh-nav",
      "aria-label": t("shell.menu") }, h("span"), h("span"));
    header = h("header", { class: "sh-header" },
      h("div", { class: "sh-headin" },
        h("a", { class: "sh-brand", href: cfg.links.home || "./", "aria-label": cfg.product }, brand()),
        h("nav", { class: "sh-nav", id: "sh-nav", "aria-label": t("shell.menu") }, renderMenus()),
        h("div", { class: "sh-status" }),
        dirtyEl = h("button", { type: "button", id: "sh-dirty", class: "sh-dirty", "aria-live": "polite" }),
        burger));
    dirtyEl.hidden = true;
    dirtyEl.addEventListener("click", (e) => { e.stopPropagation(); saveDirty(); });
    burger.addEventListener("click", (e) => {
      e.stopPropagation();
      const open = !header.classList.contains("nav-open");
      closeMenus();
      setNav(open);
    });
    footer = renderFooter();

    const body = doc.body;
    body.prepend(header);
    const content = body.querySelector(".sh-body");
    if (content) content.after(footer); else body.append(footer);

    // Outside click closes menus and the mobile nav (status widgets in the header count as "outside").
    doc.addEventListener("click", (e) => { if (!e.target.closest(".sh-menubar, .sh-burger")) closeMenus(null, true); });
    doc.addEventListener("keydown", onKey);
    const onMq = () => closeMenus(null, true);
    if (mqMobile.addEventListener) mqMobile.addEventListener("change", onMq);
    applyI18n(doc);
    renderDirty();
    initDirty();
    return header;
  }

  global.Shell = {
    init, t, addStrings, applyI18n, updateItem, setStatus, setVersion, toast,
    version: COMMON_VERSION, vendors: {},
    themeItem, langItem, setLang, helpMenu, openAbout, setTheme, getTheme: () => theme, effectiveTheme,
    closeMenus: () => closeMenus(null, true),
    feature, onMessage, refreshDirty, importResult, undoBar, undo, downloadCsv, eventKind, logFilter,
    behaviorEditor, behaviorsEditable, behaviorYaml,
    get dirty() { return dirtyState.known ? dirtyState.dirty : null; },
    get lang() { return lang; },
  };
})(window);
