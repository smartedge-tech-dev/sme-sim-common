# sme-sim-common

[English](README.md) | **日本語** | [简体中文](README.zh-CN.md)

smart-edge のシミュレーターシリーズ（SME BACnetSim、SME ModbusSim、SME OCPPSim、SME SerialHub）の共通ランタイムです。
Web シェル（ヘッダー、メニュー、テーマ、言語、About）、ベンダー文言、`common.*` UI 文字列、プロトコルに依存しない Python 層
（Web ヘルパー、設定 I/O、ビヘイビア、デバイステンプレート、テスト補助、PyInstaller フック）を提供します。
`templates/` ディレクトリには、各製品が手作業でコピーするビルド時の雛形（CI、リリース、パッケージング、ドキュメント、ページ）を置いています。wheel には含まれません。

MIT ライセンス。開発は [smart-edge（智届科技）](https://smartedge-tech.com)。

## インストール

```bash
pip install "sme-sim-common>=1.0,<2"          # 製品の pyproject.toml の dependencies に記載
pip install "sme-sim-common[xlsx]>=1.0,<2"    # .xlsx インポート／エクスポート補助（openpyxl）付き
pip install -e ../sme-sim-common              # チェックアウトを使ったローカル開発
```

Python 3.11 以上。

## 製品での使い方

### 共通静的ファイルのマウント

```python
from fastapi import FastAPI
from sme_sim_common.web import mount_common, mount_product_static

app = FastAPI()
mount_common(app)                          # /sme-sim-common/{shell,vendor,i18n,brand}/... を配信
mount_product_static(app, STATIC_DIR)      # 製品自身の /static（ディレクトリが無ければスキップ）
```

共通ファイルは独自のプレフィックス `/sme-sim-common` で配信し、`/static` の下には置きません。
Starlette は登録順にマウントを照合するため、入れ子にすると製品の `/static` に吸い込まれます。

### 最小のアプリ

```python
import argparse
from pathlib import Path

from sme_sim_common.cli import add_common_args, run_web
from sme_sim_common.web import make_base_app

ap = add_common_args(argparse.ArgumentParser(), default_http_port=8080, app_name="sme-my-sim")
args = ap.parse_args()
engine = MyEngine(...)                     # sme_sim_common.engine.EngineProtocol に従う（または BaseEngine を継承）
app = make_base_app(engine, config_path=args.config, static_dir=Path(__file__).parent / "static")
run_web(app, args)                         # uvicorn を args.host / args.http_port で起動し、ブラウザを開く
```

### ページの骨格

`templates/static/index.html` から始めます。読み込み順は固定です：

1. `/sme-sim-common/shell/shell.css`、次に製品の `/static/style.css`
2. `<head>` 内で `/sme-sim-common/shell/shell.js`（`data-storage="<dist 名>"` は localStorage のプレフィックス。保存済みテーマを初回描画前に適用）
3. `/sme-sim-common/vendor/vendor.js`、次に `/sme-sim-common/i18n/common.js`
4. 製品の辞書 `/static/i18n/en.js`・`ja.js`・`zh.js`、最後に `/static/app.js`

共通アセットには `?v=` のバージョンクエリが付き、アップグレード後に古いシェルがキャッシュから使われるのを防ぎます。
`Shell.version` は sme-sim-common のバージョンを返し、About ダイアログにも表示されます。

### ベンダー

`vendor/vendor.js` は会社プリセット `Shell.vendors.smartEdge` と `vendor.*` 文字列を登録します。製品は明示的に渡します：

```js
Shell.init({ ...PRODUCT, vendor: Shell.vendors.smartEdge });
```

会社の文言はここだけで管理し、次の共通パッケージのリリースで全製品に反映されます。

### i18n プレフィックス

| プレフィックス | 所有者 |
|---|---|
| `shell.*` | sme-sim-common：UI フレームワーク（メニュー、テーマ、言語、ヘルプ、About）— `shell.js` |
| `vendor.*` | sme-sim-common：会社文言 — `vendor/vendor.js` |
| `common.*` | sme-sim-common：共通層が提供する機能 — `i18n/common.js` |
| その他 | 製品 — `static/i18n/{en,ja,zh}.js` |

製品は予約済みの 3 プレフィックスを定義してはいけません。製品のテストで確認します：

```python
from sme_sim_common.testing import check_i18n_keys

def test_no_reserved_i18n_keys():
    check_i18n_keys(STATIC_DIR)
```

`common.*` のキーはメニュー上の位置ではなく機能で命名し、シリーズのどの製品でも曖昧にならないようにします
（例：`ws.on` ではなく `common.backend.connected`）。

### 主色

製品ごとに主色を持ちます。`shell.css` の既定はブランドブルー `#087def` です。製品は `style.css` の 3 か所
（`:root`、`:root[data-theme="dark"]`、`prefers-color-scheme: dark` ブロック）で `--accent`・`--accent-ink`・`--accent-weak` を上書きします
（`templates/static/style.css` 参照）。ベンダー領域は `--vendor-accent`（常にブランドブルー）を使い、上書きしません。

### 拡張ポイント

いずれも任意です。製品は標準ルートを作り直さず、これらを渡します。

- デバイスキー：`key_type`（既定は `device_key` フィールドの型、`int` か `str`）でパスパラメーターを変換します
  —— `make_base_app(engine, device_key="device_id")` は `/api/devices/1001/config` を `1001` として扱います。
- `create_hook(engine, body) -> dict`：新規デバイスを検証前に補完します
  （`create_hook=lambda e, b: {**b, "device_id": b.get("device_id") or free_id(e)}`）。
- `duplicate_hook(engine, dev, new_key, body) -> dict`：「既に存在する」チェックの前に呼ばれ、キーを変更できます
  （`duplicate_hook=lambda e, d, k, b: {**d, "unit": free_unit(e)}`）。フックなしの場合、複製のキーは
  `{key}_copy`（`str` キー）または最大値 + 1（`int` キー）です。
- `simulation_hook(engine, rest) -> dict | None`：`POST /api/simulation` の `running` / `time_scale` 以外の
  フィールドを受け取り、dict の戻り値はレスポンスにマージされます（`simulation_hook=lambda e, rest: e.apply_set_time(rest)`）。
- `TemplateRegistry(..., extra_keys=("identification",))`：ユーザーテンプレートで追加のトップレベルキーを許可します。
  `registry.expand_device_extras(dev)` はデバイス側のフィールドとマージした値を返し（デバイスの非空値が優先、dict は浅くマージ）、
  `device_as_template` もそれを書き出します。
- `import_hooks={".csv": import_ede, ".zip": import_ede, ".yaml": import_text}`（`POST /api/config/import`）：
  `hook(engine, files: dict[name, bytes]) -> (config | None, messages[, config_text])`。`.xlsx`（およびその他の拡張子）は
  従来どおり `XlsxSchema` が処理します。イベントログには警告件数と先頭 5 件が記録されます。
- `add_common_args(ap, ..., open_browser=False)`：既定でブラウザーを開きません（`--browser` で開く。`--no-browser` も残ります）。
- `engine.wake()`：模擬時間を進めず、tick のリズムも崩さずに `_on_tick`（スキャン・プッシュ）を 1 回すぐ実行します。
  スレッドセーフです（`stack.on_write = lambda *a: engine.wake()`）。
- `BaseEngine` サブクラスの `logger_name = "sme_my_sim.engine"`：`self.logger` の名前になり、エンジン内部のログはすべてこれを使います。
- `src_key` キーワード（または `**kwargs`）を受け取る `duplicate_hook` には複製元のキーも渡されます
  （例「複製元 + 1 以降の最初の空き」：`def dup(engine, dev, new_key, body, *, src_key)`）。受け取らないフックは
  従来どおり呼ばれます。`dev` は新しいコピー（複製元のダンプ + 新キー）で、複製元そのものは渡されません。
- 存在しないデバイスの 404 は変換後のキーを表示します：`unknown device 1008`（`int` キーは引用符なし）。
- `Sheet(..., open_columns=True)`：エクスポート時、列のないスカラー項目を既知列の後ろに出現順で動的列として出力し、
  `text_1`〜`text_12` が往復で欠けません。`export_rows` は `(rows, {sheet: [(header, help), ...]})` を返して
  追加列を明示することもできます（明示分が先）。
- `export_rows` は `(rows, extra_columns, warnings)` も返せます（`extra_columns` は `None` 可）：製品独自の
  エクスポート警告（参照先なし等）が `export_xlsx` から共通パッケージの警告（セル文字数上限等）より先に返ります。
- `Sheet(..., required_headers=("value",))`：列の存在のみ必須でセルは空でも可（`required` は従来どおり
  「存在かつ非空」）。`skip_blank=("value",)`：`value` が空の行はエラーにせず読み飛ばします（`Network` のような
  key / value シート向け）。
- ビヘイビアエディタのポイント別制限：`behavior_targets_hook(engine, key)` はポイント名に加えて dict も返せます。
  `{"point": "coil1", "behavior_kinds": ["pulse", "expr", "follow"]}` はそのポイントの PUT で受け付ける種類を
  制限し（削除 / `none` は常に可、それ以外は 400 で許可種類を表示）、`Shell.behaviorEditor` の選択肢も絞ります。
  `{"point": "ir1", "editable": False, "reason": "read-only input register"}` は存在するが編集できないポイント
  （PUT は 409、`detail` に reason。エディタはダイアログを開かずエラートーストで理由を表示）。このとき
  `GET .../behavior-targets` は `"targets": [...]` も返します。ポイント名だけを返す製品は従来どおりです。

### 設定の書き戻し

結果は `atomic_write_text` で書き込みます。どちらも変更しない部分のコメントを保持し、レイアウトが特殊な場合は
より広い範囲の書き直しに切り替わります。

- `replace_yaml_block(text, "network", value)`：トップレベルのブロックを 1 つ置き換えます。
- `merge_yaml_text(engine.config_text, data, keys={"devices": "device_id"}, mask="********")`：現在のテキストを基準に
  `data` を書き出し、値が変わったノードだけを書き換えます（コメント・キー順・引用符・flow スタイルは保持）。リストは登録した
  キー（なければ `name` / `id`）で対応付け、mask と同じ値は変更なしとして扱います。`yaml.safe_load(結果) == data` を保証し、
  できない場合は全体を dump し直します。`BaseEngine` は `config_text` を再生成する箇所すべてでこれを使います。engine に
  `yaml_identity_keys` / `yaml_mask` を設定してください。
- `replace_yaml_list_item(text, "chargers", "id", "0123", item)`：`id` が `"0123"`（`str` で比較）の
  リスト項目だけを置き換え、該当がなければ `item` を末尾に追加し、`item=None` なら削除します。
  他の項目の行とコメントはそのまま残ります。
- 設定テキストのエラー（`sme_sim_common.config_errors`）：`locate_errors(exc, text, model=..., locate=..., hints=...)`
  が YAML / JSON の構文エラーと pydantic `ValidationError` を 1 エラー 1 行の `<path>: <message> (hint: ...)`（行番号付き）
  にします。`PUT /api/config` と `run_validate` は対応済みで、製品固有の `locate` / `hints` は
  `make_base_app(config_errors=...)` / `run_validate(config_errors=...)` で渡します。

### MCP エンドポイント・`/healthz`・JSON ログ

`pip install "sme-sim-common[mcp]"` で公式 `mcp` SDK (2.x) が入る。製品はツール (通常は既存 HTTP API 操作
1 つにつき 1 つ) を登録し、Web UI と同じポートの `/mcp` (MCP streamable HTTP、stateless、JSON 応答) で公開する。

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

- `register_tool(name, description, input_schema=None, handler=None, *, read_only=None, destructive=None)`。
  `input_schema` は JSON schema dict (`type: object`)・pydantic モデル・`None`。handler は async 可。
- `ToolError`・`bad(...)`・`ValueError` 等は MCP ツールエラー (`isError: true`) になる。未知のツール名は
  JSON-RPC エラー (`-32602`)。
- `register_http_tool(...)` は製品自身のルートをプロセス内で呼ぶ (Web UI と同じ検証・フック)。
- `mount(app, host=args.host)`: ループバック host では非ループバックの `Host` / `Origin` を拒否する。認証はない。
- stdio は `await mcp.run_stdio(app)`。`make_base_app` は常に `GET /healthz` を提供する。
- `logs.setup_logging(verbose=, log_format="text"|"json")`。`add_common_args(..., log_format=True)` で
  `--log-format` が増える。詳細は英語版 README を参照。

### 任意のトークン認証

既定はオフで、トークン未指定なら挙動は一切変わらない。`add_common_args` が `--token`（既定は
`$SME_SIM_TOKEN`、フラグ優先）を追加し、`run_web` がアプリを `sme_sim_common.auth.TokenAuthMiddleware` で包む
（純 ASGI、HTTP と WebSocket の両方。UI・HTTP API・`/ws`・`/mcp` を保護し、`GET /healthz` は素通し）。

```bash
sme-x-sim --host 0.0.0.0 --token "$(openssl rand -hex 16)"
docker run -p 8090:8090 -e SME_SIM_TOKEN=change-me <image>
```

- スクリプト / MCP クライアントは `Authorization: Bearer <token>` を送る。
- ブラウザは一度 `http://host:port/?token=<token>` を開く。検証後、HttpOnly・SameSite=Strict の Cookie
  （`sme_sim_token_<port>`）に保存し、token を除いた URL へ 302 する。Cookie のないブラウザには簡単な入力ページ、
  それ以外のクライアントには `401`（`{"detail", "error"}`）を返す。自動で開くブラウザの URL には `?token=` が付く。
- WebSocket：トークンなし・不一致、または `Origin` が同一ホストでない場合は `1008` で close（Origin チェックは
  トークン設定時のみ）。
- uvicorn のアクセスログでは `token=` を `token=***` にマスクする。
- トークンが守るのは Web UI / HTTP API のポートだけで、製品の他のポート（Modbus TCP・BACnet/IP・OCPP の
  Mini CSMS など）は対象外。`run_web` を使わない製品は `app = TokenAuthMiddleware(app, token)` で自分で包む。

### 移行時の注意

- `state` は `BaseEngine` のインスタンス属性（`_build` の結果）です。サブクラスで `state()` メソッドを定義してはいけません。
- `BaseEngine.event_history(limit)` は共通イベントログです。製品独自の履歴（例：ポイントごとの
  `history(device_id, key)` API）とは衝突しません。
- `product_routers` に渡した FastAPI `APIRouter` のルートは `app.routes` に平坦に展開されます（`include_router` で
  包みません）。`APIRoute` のままなので依存性注入は通常どおり使えます。

### テストとパッケージング

- pytest プラグイン（asyncio タイムアウト＋ハングダンプ）は `pytest11` エントリーポイントで自動的に有効になります。
- PyInstaller フック（`pyinstaller40` エントリーポイント）が共通静的ファイルと uvicorn の hidden imports を収集するため、
  製品の spec には自製品のファイルだけを書きます。

## シリーズのポート表

姉妹製品を同時に起動できるよう、Web UI の既定ポートをここで管理します。新製品はまずここに登録します。

| 製品 | 既定 HTTP ポート |
|---|---|
| SME BACnetSim | 8080 |
| SME ModbusSim | 8081 |
| SME OCPPSim | 8082 |
| SME SerialHub | 未定 |

## シリーズの主色表

| 製品 | `--accent` | `--accent-ink` | `--accent-weak` | ダークテーマ |
|---|---|---|---|---|
| SME BACnetSim | `#087def`（ブランドブルー、シェル既定） | `#fff` | `#e7f2fe` | シェル既定（`#3d9bff` / `#fff` / `#11304f`） |
| SME ModbusSim | `#0f766e`（ティール） | `#ffffff` | `#ccfbf1` | `#2dd4bf` / `#042f2e` / `#134e4a` |
| SME OCPPSim | `#b45309`（アンバー） | `#ffffff` | `#fef3c7` | `#fbbf24` / `#451a03` / `#78350f` |
| SME SerialHub | 未定 | 未定 | 未定 | 未定 |

## common に入れるもの

製品の開発が common のリリースを待つことはありません。

- **製品で先に書き、あとで昇格する。** 新しいヘルパーはまず製品自身のモジュールに置きます。2 つ目の製品が
  必要としたときに初めて common へ移し、最初の製品も common 版に切り替えます。
- **プロトコルではなくフックを。** 製品が必要とする拡張ポイント（フック、省略可能な引数）は common に追加
  できます。プロトコル固有の振る舞い（BACnet、Modbus、OCPP など）は製品に残します。
- **登録表の変更はドキュメントのみ。** ポート表・主色表への行追加はプルリクエストが必要ですが、リリースは
  不要です。
- **中核の形の変更は設計の議論。** 新しいフックではなく `make_base_app` や `BaseEngine` の形そのものを
  変える必要がある場合は、パッチを当てる前に issue を立てて議論します。

## バージョン方針

- セマンティックバージョニング。初回リリースは `1.0.0`。1.x では後方互換の追加（新しいキー、新しい任意引数、新しいモジュール）と修正のみ行い、
  破壊的変更は 2.0 となるため原則行いません。
- 製品の依存指定は `sme-sim-common>=1.0,<2`。
- バージョンの唯一の情報源は `sme_sim_common.__version__`。`Shell.version` も同じ値です。

## テンプレート

新製品・移行製品でのテンプレート導入手順は [`templates/CHECKLIST.md`](templates/CHECKLIST.md) を参照してください
（プレースホルダー、ポート／主色の登録、i18n ルール、PyInstaller、PyPI trusted publishing）。

## sme-sim-common のリリース

1. `__version__` と `CHANGELOG.md` の `## [x.y.z] - YYYY-MM-DD` セクションを更新します。
2. タグ `vx.y.z` を push します。`.github/workflows/release.yml` が sdist と wheel をビルドして `twine` で検査し、
   trusted publishing（environment `pypi`）で PyPI に公開し、CHANGELOG のセクションをノートとして GitHub Release を作成します。
   ワークフローのファイル名 `release.yml` と environment 名 `pypi` は PyPI に登録済みのため、変更しないでください。

## ライセンス

MIT — [LICENSE](LICENSE) を参照。
