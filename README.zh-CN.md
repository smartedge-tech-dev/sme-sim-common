<h1 align="center">sme-sim-common</h1>

<p align="center"><strong>smart-edge 模拟器系列背后的共通运行时。</strong><br>为 SME BACnetSim、SME ModbusSim、SME OCPPSim、SME SerialHub 提供 Web 外壳、配置读写、行为与测试辅助。</p>

<p align="center"><a href="https://pypi.org/project/sme-sim-common/"><b>PyPI</b></a> · <a href="CHANGELOG.md"><b>更新日志</b></a> · <a href="templates/CHECKLIST.md"><b>产品接入清单</b></a></p>

<p align="center"><a href="https://github.com/smartedge-tech-dev/sme-sim-common/actions/workflows/ci.yml"><img src="https://github.com/smartedge-tech-dev/sme-sim-common/actions/workflows/ci.yml/badge.svg" alt="CI"></a> <a href="https://pypi.org/project/sme-sim-common/"><img src="https://img.shields.io/pypi/v/sme-sim-common" alt="PyPI"></a> <a href="https://github.com/smartedge-tech-dev/sme-sim-common/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-5b5bd6" alt="license MIT"></a> <img src="https://img.shields.io/badge/python-3.11%2B-3776ab" alt="python 3.11+"></p>

<p align="center"><a href="README.md">English</a> | <a href="README.ja.md">日本語</a> | <strong>简体中文</strong></p>

一个 Python 库（FastAPI），汇集系列中每个模拟器与协议无关的部分：Web 外壳（页头、菜单、主题、语言、关于）、
厂商文案、`common.*` UI 词条，以及 Python 层（Web 辅助、配置读写、行为、设备模板、测试辅助、PyInstaller hook）。
`templates/` 目录存放各产品手工复制的构建期骨架（CI、发布、打包、文档、页面），不进入 wheel。

sme-sim-common 免费且采用 MIT 许可，由 [smart-edge（智届科技）](https://smartedge-tech.com) 开发。

## 功能特性

- **Web 外壳** — 页头、菜单、亮 / 暗主题、语言切换、帮助和关于，一次 `Shell.init(...)` 即可；产品只需加自己的页面和主色（[详情](#页面骨架)）。
- **三种界面语言** — 英文、日文、简体中文；`shell.*`、`common.*`、`vendor.*` 词条随 common 提供，产品只加自己的前缀（[详情](#i18n-前缀)）。
- **基础应用与引擎** — `make_base_app` 与 `BaseEngine` 提供标准的设备、配置、仿真、事件日志和 WebSocket 路由；产品传入 hook，而不是重新实现（[详情](#扩展点)）。
- **保留排版的配置保存** — 只改写变化的 YAML 节点，注释、列表项和锚点保持不变；原子写入，破坏性 Web 操作可在服务端撤销（undo）（[详情](#配置写回)）。
- **带位置的配置错误** — YAML / JSON 语法错误与校验错误输出为 `<source>:<line>: <path>: <message>`，附 "did you mean 'datatype:'?" 等提示（[详情](README.md#config-text-errors)）。
- **行为** — 正弦、随机、随机游走、沙箱化表达式、跟随、斜坡、计数器、脉冲和 CSV 回放，UI 中有共通的行为编辑器（[详情](#扩展点)）。
- **设备模板** — `TemplateRegistry` 管理内置与用户本地模板，并支持“将设备另存为模板”（[详情](#扩展点)）。
- **Excel 导入 / 导出** — `[xlsx]` extra 通过 `XlsxSchema` 让配置与 `.xlsx` 往返转换，并给出行级错误详情（[详情](#扩展点)）。
- **MCP 骨架** — `[mcp]` extra 把产品的工具挂在产品自身 Web 端口的 `/mcp`（streamable HTTP）上，或通过 stdio 提供（[详情](#mcp-端点healthzjson-日志)）。
- **运维基础** — `GET /healthz`、JSON 日志，以及覆盖 UI、HTTP API、`/ws` 和 `/mcp` 的可选 token 鉴权（[详情](#可选-token-鉴权)）。
- **测试与打包** — pytest 插件（asyncio 超时与卡死时转储）和收集 common 静态文件的 PyInstaller hook（[详情](#测试与打包)）。
- **产品模板** — `templates/` 提供 CI、发布、打包、文档和页面骨架，以及接入清单（[详情](#模板)）。

## 安装

```bash
pip install "sme-sim-common==2.0.0"           # 写入产品 pyproject.toml 的 dependencies（精确锁定版本）
pip install "sme-sim-common[xlsx]==2.0.0"     # 含 .xlsx 导入 / 导出辅助（openpyxl）
pip install "sme-sim-common[mcp]==2.0.0"      # 含 MCP 服务端骨架（官方 mcp SDK）
pip install -e ../sme-sim-common              # 基于本地检出的开发
```

需要 Python 3.11 及以上。

## 在产品中使用

### 挂载共通静态文件

```python
from fastapi import FastAPI
from sme_sim_common.web import mount_common, mount_product_static

app = FastAPI()
mount_common(app)                          # 提供 /sme-sim-common/{shell,vendor,i18n,brand}/...
mount_product_static(app, STATIC_DIR)      # 产品自己的 /static（目录不存在时跳过）
```

共通文件使用独立前缀 `/sme-sim-common`，不放在 `/static` 下：Starlette 按注册顺序匹配挂载点，
嵌套路径会被产品的 `/static` 吞掉。

### 最小应用

```python
import argparse
from pathlib import Path

from sme_sim_common.cli import add_common_args, run_web
from sme_sim_common.web import make_base_app

ap = add_common_args(argparse.ArgumentParser(), default_http_port=8080, app_name="sme-my-sim")
args = ap.parse_args()
engine = MyEngine(...)                     # 遵循 sme_sim_common.engine.EngineProtocol（或继承 BaseEngine）
app = make_base_app(engine, config_path=args.config, static_dir=Path(__file__).parent / "static")
run_web(app, args)                         # 用 uvicorn 在 args.host / args.http_port 启动并打开浏览器
```

### 页面骨架

从 `templates/static/index.html` 开始。加载顺序固定：

1. `/sme-sim-common/shell/shell.css`，然后产品的 `/static/style.css`
2. 在 `<head>` 中加载 `/sme-sim-common/shell/shell.js`（`data-storage="<dist 名>"` 为 localStorage 前缀；已保存的主题在首次绘制前生效）
3. `/sme-sim-common/vendor/vendor.js`，然后 `/sme-sim-common/i18n/common.js`
4. 产品词典 `/static/i18n/en.js`、`ja.js`、`zh.js`，最后 `/static/app.js`

共通资源带 `?v=` 版本参数，避免升级后浏览器继续使用旧的外壳文件；
`Shell.version` 返回 sme-sim-common 的版本，关于对话框中也会显示。

### 厂商

`vendor/vendor.js` 注册公司预设 `Shell.vendors.smartEdge` 和 `vendor.*` 词条。产品显式传入：

```js
Shell.init({ ...PRODUCT, vendor: Shell.vendors.smartEdge });
```

公司文案只在这里维护，下一次共通包发布后全系列同步生效。

### i18n 前缀

| 前缀 | 所有者 |
|---|---|
| `shell.*` | sme-sim-common：UI 框架（菜单、主题、语言、帮助、关于）— `shell.js` |
| `vendor.*` | sme-sim-common：公司文案 — `vendor/vendor.js` |
| `common.*` | sme-sim-common：共通层提供的功能 — `i18n/common.js` |
| 其它 | 产品 — `static/i18n/{en,ja,zh}.js` |

产品不得定义这三个保留前缀。在产品测试中检查：

```python
from sme_sim_common.testing import check_i18n_keys

def test_no_reserved_i18n_keys():
    check_i18n_keys(STATIC_DIR)
```

`common.*` 的 key 按功能命名而不是按菜单位置命名，并且在系列中任一产品里都不能有歧义
（例如用 `common.backend.connected`，而不是 `ws.on`）。

### 主色

每个产品有自己的主色。`shell.css` 默认为品牌蓝 `#087def`；产品在 `style.css` 的三处
（`:root`、`:root[data-theme="dark"]` 和 `prefers-color-scheme: dark` 块）覆盖 `--accent`、`--accent-ink`、`--accent-weak`
（见 `templates/static/style.css`）。厂商区域使用 `--vendor-accent`（始终为品牌蓝），不得覆盖。

### 扩展点

均为可选；产品传入这些参数，而不是重写标准路由。

- 设备 key：`key_type`（默认取 `device_key` 字段的类型，`int` 或 `str`）用于转换路径参数
  —— `make_base_app(engine, device_key="device_id")` 把 `/api/devices/1001/config` 解析为 `1001`。
- `create_hook(engine, body) -> dict`：在校验前补全新设备
  （`create_hook=lambda e, b: {**b, "device_id": b.get("device_id") or free_id(e)}`）。
- `duplicate_hook(engine, dev, new_key, body) -> dict`：在「已存在」检查之前调用，可以改 key
  （`duplicate_hook=lambda e, d, k, b: {**d, "unit": free_unit(e)}`）。无 hook 时副本的 key 为
  `{key}_copy`（`str` key）或当前最大值 + 1（`int` key）。
- `simulation_hook(engine, rest) -> dict | None`：接收 `POST /api/simulation` 中 `running` / `time_scale` 以外的字段，
  返回的 dict 合并进响应（`simulation_hook=lambda e, rest: e.apply_set_time(rest)`）。
- `TemplateRegistry(..., extra_keys=("identification",))`：允许用户模板带额外的顶层 key；
  `registry.expand_device_extras(dev)` 返回与设备自身字段合并后的值（设备的非空值优先，dict 做浅合并），
  `device_as_template` 也会导出它们。
- `import_hooks={".csv": import_ede, ".zip": import_ede, ".yaml": import_text}`（`POST /api/config/import`）：
  `hook(engine, files: dict[name, bytes]) -> (config | None, messages[, config_text])`；`.xlsx`（及其它扩展名）仍由
  `XlsxSchema` 处理。事件日志记录 warning 件数和前 5 条。
- `add_common_args(ap, ..., open_browser=False)`：默认不打开浏览器（`--browser` 强制打开，`--no-browser` 保留）。
- `engine.wake()`：立即执行一轮 `_on_tick`（扫描、推送），不推进模拟时间、不打乱 tick 节奏；线程安全
  （`stack.on_write = lambda *a: engine.wake()`）。
- `BaseEngine` 子类的 `logger_name = "sme_my_sim.engine"`：作为 `self.logger` 的名字，引擎内部日志全部走它。
- 接受 `src_key` 关键字（或 `**kwargs`）的 `duplicate_hook` 还会拿到源设备的 key
  （例「源 key + 1 起第一个空闲」：`def dup(engine, dev, new_key, body, *, src_key)`）。不接受的 hook 照旧调用；
  `dev` 是新拷贝（源设备 dump + 新 key），源设备本身不会传入。
- 未知设备的 404 显示转换后的 key：`unknown device 1008`（`int` key 不带引号）。
- `Sheet(..., open_columns=True)`：导出时没有对应列的标量字段按出现顺序作为动态列排在已知列之后，
  `text_1`〜`text_12` 往返不丢；`export_rows` 也可以返回 `(rows, {sheet: [(header, help), ...]})` 显式指定额外列
  （显式的排在前面）。
- `export_rows` 还可以返回 `(rows, extra_columns, warnings)`（`extra_columns` 可为 `None`）：产品自己的导出警告
  （例如引用不存在）由 `export_xlsx` 返回，排在共通包警告（单元格长度上限等）之前。
- `Sheet(..., required_headers=("value",))`：只要求表头有该列，单元格可空（`required` 仍是「存在且非空」）；
  `skip_blank=("value",)`：`value` 为空的行直接跳过、不报错（适用于 `Network` 这类 key / value 表）。
- 行为编辑器按点限制：`behavior_targets_hook(engine, key)` 的返回值里除了点名，也可以放 dict：
  `{"point": "coil1", "behavior_kinds": ["pulse", "expr", "follow"]}` 限制该点 PUT 接受的类型（删除 / `none`
  始终允许，其它类型 400 并列出允许的类型），`Shell.behaviorEditor` 的下拉也只显示这些类型；
  `{"point": "ir1", "editable": False, "reason": "read-only input register"}` 表示点存在但不可编辑
  （PUT 返回 409，`detail` 为 reason；编辑器不打开对话框，以错误 toast 显示理由）。此时
  `GET .../behavior-targets` 额外返回 `"targets": [...]`；只返回点名列表的产品行为不变。

### 配置写回

结果用 `atomic_write_text` 写入。两者都保留未改动部分的注释，布局特殊时退回到更大范围的重写。

- `replace_yaml_block(text, "network", value)`：替换一个顶层块。
- `merge_yaml_text(engine.config_text, data, keys={"devices": "device_id"}, mask="********")`：以当前文本为基准写出
  `data`，只改有变化的节点（注释、键顺序、引号、flow 风格保留）；列表按注册的键（否则 `name` / `id`）对齐；等于 mask
  的值视为没变；保证 `yaml.safe_load(结果) == data`（做不到时回退为整份 dump）。`BaseEngine` 在重新生成
  `config_text` 的地方都用它，在 engine 上设置 `yaml_identity_keys` / `yaml_mask` 即可。
- `replace_yaml_list_item(text, "chargers", "id", "0123", item)`：只替换 `id` 等于 `"0123"`（按 `str`
  比较）的列表项；没有则把 `item` 追加到末尾；`item=None` 时删除该项。其它项的行和注释原样保留。
- 配置文本错误（`sme_sim_common.config_errors`）：`locate_errors(exc, text, model=..., locate=..., hints=...)` 把
  YAML / JSON 语法错误与 pydantic `ValidationError` 变成每错一行 `<path>: <message> (hint: ...)`（带行号）；
  `PUT /api/config` 与 `run_validate` 已接入，产品通过 `make_base_app(config_errors=...)` /
  `run_validate(config_errors=...)` 传入专有的 `locate` / `hints`。

### MCP 端点、`/healthz`、JSON 日志

`pip install "sme-sim-common[mcp]"` 引入官方 `mcp` SDK (2.x)。产品注册工具（通常每个现有 HTTP API 操作一个），
在 Web UI 同一端口的 `/mcp` 上提供（MCP streamable HTTP，stateless，JSON 响应），不需要额外端口。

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

- `register_tool(name, description, input_schema=None, handler=None, *, read_only=None, destructive=None)`；
  `input_schema` 为 JSON schema dict（`type: object`）、pydantic 模型或 `None`；handler 可以是 async。
- `ToolError`、`bad(...)`、`ValueError` 等变为 MCP 工具错误（`isError: true`）；未知工具名为 JSON-RPC 错误（`-32602`）。
- `register_http_tool(...)` 在进程内调用产品自己的路由（与 Web UI 相同的校验和 hook）。
- `mount(app, host=args.host)`：loopback host 下拒绝非 loopback 的 `Host` / `Origin`。没有认证。
- stdio：`await mcp.run_stdio(app)`。`make_base_app` 始终提供 `GET /healthz`。
- `logs.setup_logging(verbose=, log_format="text"|"json")`；`add_common_args(..., log_format=True)` 增加
  `--log-format`。详见英文 README。

### 可选 token 鉴权

默认关闭；不设 token 时行为完全不变。`add_common_args` 增加 `--token`（默认取 `$SME_SIM_TOKEN`，参数优先），
`run_web` 随之用 `sme_sim_common.auth.TokenAuthMiddleware` 包装应用（纯 ASGI，覆盖 HTTP 与 WebSocket，
即 UI、HTTP API、`/ws`、`/mcp` 都受保护；`GET /healthz` 放行）：

```bash
sme-x-sim --host 0.0.0.0 --token "$(openssl rand -hex 16)"
docker run -p 8090:8090 -e SME_SIM_TOKEN=change-me <image>
```

- 脚本 / MCP 客户端发送 `Authorization: Bearer <token>`。
- 浏览器首次打开 `http://host:port/?token=<token>`：校验通过后写入 HttpOnly、SameSite=Strict 的 Cookie
  （`sme_sim_token_<port>`），再 302 到去掉 token 的 URL。没有 Cookie 的浏览器看到一个简单的 token 输入页，
  其它客户端得到 `401`（`{"detail", "error"}`）。自动打开浏览器时 URL 已带 `?token=`。
- WebSocket：无 token / token 错误，或 `Origin` 与 Host 不同源，以 `1008` 关闭（Origin 检查只在设了 token 时生效）。
- uvicorn access log 中的 `token=` 被 mask 为 `token=***`。
- token 只保护 Web UI / HTTP API 端口，不覆盖产品自己的其它端口（Modbus TCP、BACnet/IP、OCPP 的 Mini CSMS 等）。
  不经 `run_web` 启动的产品自行包装：`app = TokenAuthMiddleware(app, token)`。

### 迁移注意事项

- `state` 是 `BaseEngine` 的实例属性（`_build` 的结果）；子类不能定义 `state()` 方法。
- `BaseEngine.event_history(limit)` 是共通事件日志，与产品自身的 history（如按点的 `history(device_id, key)` API）不冲突。
- `product_routers` 中 FastAPI `APIRouter` 的路由被平铺进 `app.routes`（不经 `include_router` 包一层）；
  它们仍是 `APIRoute`，依赖注入照常可用。

### 测试与打包

- pytest 插件（asyncio 超时 + 挂起转储）通过 `pytest11` entry point 自动启用。
- PyInstaller hook（`pyinstaller40` entry point）自动收集共通静态文件和 uvicorn 的 hidden imports，
  产品 spec 只需列出自己的文件。
- `python -m sme_sim_common.third_party_licenses --dist <dist_name> --extra-dist pyinstaller -o
  build/third-party/THIRD-PARTY-LICENSES.txt` 输出发行物所含内容的许可证全文：产品及其在构建环境中的依赖闭包（`.dist-info`
  中的全部许可证文件，含 `licenses/` 与 `sboms/`）、嵌入代码的构建工具（PyInstaller bootloader）以及构建所用 CPython 的
  `LICENSE.txt`。仅依赖标准库（外加 `packaging` 或 pip 内置的副本）。产品在构建时（spec、`release.yml`、Docker builder 阶段）
  运行它，并与 `LICENSE` 和手写的 `THIRD-PARTY-NOTICES` 一起分发；`--dist <dist_name>[extra,...]`、`--all-extras`、`-r`、`--prefix`、`--include`、`--exclude`、`--fallback-dir`
  见 `templates/CHECKLIST.md` 第 4 节。

## 系列端口表

各产品 Web UI 的默认端口，保证姊妹产品可以同时运行。新产品先在此登记。

| 产品 | 默认 HTTP 端口 |
|---|---|
| SME BACnetSim | 8080 |
| SME ModbusSim | 8081 |
| SME OCPPSim | 8082 |
| SME SerialHub | 待定 |

## 系列主色表

| 产品 | `--accent` | `--accent-ink` | `--accent-weak` | 暗色主题 |
|---|---|---|---|---|
| SME BACnetSim | `#087def`（品牌蓝，外壳默认） | `#fff` | `#e7f2fe` | 外壳默认（`#3d9bff` / `#fff` / `#11304f`） |
| SME ModbusSim | `#0f766e`（teal） | `#ffffff` | `#ccfbf1` | `#2dd4bf` / `#042f2e` / `#134e4a` |
| SME OCPPSim | `#b45309`（amber） | `#ffffff` | `#fef3c7` | `#fbbf24` / `#451a03` / `#78350f` |
| SME SerialHub | 待定 | 待定 | 待定 | 待定 |

## 什么该放进 common

产品开发不等 common 发版。

- **产品先行，common 后收。** 新 helper 先写在产品自己的模块里；等第二个产品也需要时再搬进 common，
  第一个产品随后改用 common 版。
- **加 hook，不加协议。** 产品需要的扩展点（hook、可选参数）可以加进 common；协议相关的行为（BACnet、
  Modbus、OCPP 等）留在产品里。
- **登记表只改文档。** 端口表、主色表加一行需要 PR，但不需要发版。
- **改核心形状先讨论。** 如果产品需要的不是新 hook，而是改变 `make_base_app` 或 `BaseEngine` 的形状，
  先开 issue 讨论，不要直接打补丁。

## 版本策略

- 语义化版本。同一主版本内只做向后兼容的增补（新 key、新可选参数、新模块）与修复；
  破坏性变更放到下一个主版本（2.0.0，见 CHANGELOG）。
- 产品精确锁定 common 版本（`sme-sim-common==X.Y.Z`），先用自己的测试验证，再有意识地升级到新版本。
- 唯一版本源是 `sme_sim_common.__version__`；`Shell.version` 与之同值。

## 模板

新产品接入或既有产品迁移时，按 [`templates/CHECKLIST.md`](templates/CHECKLIST.md) 操作
（占位符、端口 / 主色登记、i18n 规则、PyInstaller、PyPI trusted publishing）。

## 发布 sme-sim-common

1. 先发候选版（rc）：把 `__version__` 设为 `x.y.zrcN`，补 CHANGELOG 段落，合并发布用 pull request，推送 tag `vx.y.zrcN`。
   各产品锁定 `==x.y.zrcN`、跑测试并反馈结果。
2. 所有产品在最新 rc 上都反馈 OK 后，把 rc 段落合并为 `## [x.y.z] - YYYY-MM-DD`，设 `__version__ = "x.y.z"`，
   按同样方式推送 tag `vx.y.z`。之后产品锁定 `==x.y.z`。
3. 推送 tag 后，`.github/workflows/release.yml` 会构建 sdist 与 wheel、用 `twine` 检查、
   通过 trusted publishing（environment `pypi`）发布到 PyPI，并以 CHANGELOG 段落为说明创建 GitHub Release。
   workflow 文件名 `release.yml` 与 environment 名 `pypi` 已在 PyPI 登记，请勿改名。

## 许可

MIT — 参见 [LICENSE](LICENSE)。
