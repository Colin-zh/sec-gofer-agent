# 第 14 课：接入 MCP

> 📁 代码：`tutorial/14-mcp.py` + 三个 server
> 　　　　 `mcp_demo_server.py`（stdio）· `mcp_sse_server.py`（SSE）· `mcp_http_server.py`（streamable-http）
> ⏱ 30 分钟
> 前提：`uv sync`（`mcp` 是主依赖）
>
> 跑法：
> ```bash
> uv run python tutorial/14-mcp.py            # stdio
> uv run python tutorial/14-mcp.py --http     # streamable-http（推荐）
> uv run python tutorial/14-mcp.py --sse      # SSE（旧式）
> uv run python tutorial/14-mcp.py --all      # 三个都跑
> ```

## 🎯 目标

让 Agent 用上**别人写好的工具**——MCP（Model Context Protocol）服务。

不用把外部工具改写成 `@tool`，SDK 帮你把 MCP 的工具目录映射成普通 `Tool`，
`loop` 完全不知道它是 MCP。

---

## 📝 代码

先看那个 demo server（30 行，用官方 `FastMCP`）：

```python
# tutorial/mcp_demo_server.py
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

mcp = FastMCP("demo")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def word_count(path: str) -> str:
    """统计文件的单词数。"""
    return str(len(Path(path).read_text(encoding="utf-8").split()))

@mcp.tool()
def boom() -> str:
    """总是失败（演示 is_error）。"""
    raise RuntimeError("这个工具故意失败")

mcp.run()      # stdio
```

客户端只要三行：

```python
from sec.tools.mcp import McpClient

async with McpClient.stdio(
    command=sys.executable, args=[str(SERVER)], name="demo",
) as client:
    tools = await client.list_tools()          # tuple[Tool]
    agent = Agent(name="assistant", instructions="...", tools=tools)
    result = await agent.run("用 word_count 数一下…", settings=settings)
```

实测：

```text
① 发现的工具（MCP server 提供的）：
  demo__word_count     read_only=True  统计文件的单词数（约等于行数，给个直观数字）。
  demo__echo           read_only=True  原样返回输入。
  demo__boom           read_only=False 总是失败（演示 is_error）。

② 目录指纹: 58a287af0390  （连接代次: 1）

③ Agent 回答: …pyproject.toml 共有 208 个词。
   模型调了: ['demo__word_count']

④ 直接调用:
   echo → 'hello mcp'  is_error=False
   boom → 'Error executing tool boom: 这个工具故意失败'
         is_error=True  ← 远端失败不抛异常，变成工具结果

⑤ 退出后 connected = False
```

---

## 🔍 逐行讲

### 代码 1：`async with` = 连接生命周期

```python
async with McpClient.stdio(command=..., args=[...], name="demo") as client:
    tools = await client.list_tools()
    ...
# ← 这里子进程已被终止
```

进 `async with` 时做三件事：

```
① 起子进程 + 建立 stdio 管道
② ClientSession.initialize()      ← 协议握手
③ tools/list                      ← 发现工具，缓存成目录快照
```

**为什么不懒连接**（第一次调工具时才连）：

| 方案 | 问题 |
| --- | --- |
| 懒连接 | 隐藏状态：连接什么时候断的看不到 |
| 进程级单例池 | 生命周期和你的 `run()` 不对齐，跨事件循环复用会炸 |
| **`async with`** | 显式、可预测 |

**代价**：**不能配 `Agent.run_sync()`**——`run_sync` 内部新建事件循环，
和 MCP 连接绑定的事件循环不匹配。

### 代码 2：三种传输（都有可运行示例）

```python
McpClient.stdio(command="npx", args=["-y", "@modelcontextprotocol/server-filesystem", "/tmp"])
McpClient.sse("http://host:8000/sse")      # 旧式（MCP 2024-11）
McpClient.http("http://host:8000/mcp")     # streamable-http（MCP 2025-03 起推荐）
```

| 传输 | 场景 | 本课 server |
| --- | --- | --- |
| `stdio` | 本地 server（子进程），最常见 | `mcp_demo_server.py` |
| `sse` | 远程（旧式，兼容保留） | `mcp_sse_server.py` |
| `http` | 远程（streamable-http，**新项目首选**） | `mcp_http_server.py` |

**三者的 `list_tools()` / `call()` / `resolver()` 完全一样** —— 换传输只改构造那一行。

#### SSE vs streamable-http：为什么新的取代旧的

| | SSE（2024-11） | streamable-http（2025-03） |
| --- | --- | --- |
| 端点 | `/sse` + `/messages/`（**两段**） | `/mcp`（**单端点**） |
| 协议 | 一条长连接 SSE 收，独立 POST 发 | 每次请求可独立，按需升级为流 |
| 状态 | **连接即会话**（有状态，难扩展） | 无状态友好（可水平扩展） |
| 断线恢复 | 靠 `Last-Event-ID` 重连 | 支持 session id / resumability |
| 反向代理 | 要求粘性会话 | 普通负载均衡即可 |

**核心差别**：SSE 把「会话」绑在 TCP 连接上，所以一个 client 占一个长连接、
负载均衡必须粘性；streamable-http 让每次 POST 都能独立携带会话信息，
可以放在任意实例后面。

#### streamable-http 实跑（`--http`）

```text
① server 已就绪: http://127.0.0.1:59364/mcp
② 发现的工具: ['http__word_count', 'http__echo', 'http__boom']
   目录指纹: 721de3454c32
③ echo → 'hello http'  is_error=False
④ boom → is_error=True  （远端失败不抛）
⑤ 退出后 connected = False
```

**server 侧**（`tutorial/mcp_http_server.py`）：

```python
mcp = FastMCP("demo-http", host="127.0.0.1", port=port)
mcp.run(transport="streamable-http")     # ← 和 sse 只差这一个字符串
```

**client 侧**：

```python
async with McpClient.http(f"http://127.0.0.1:{port}/mcp", name="http") as client:
    tools = await client.list_tools()     # 之后完全同构
```

#### SSE 实跑（`--sse`）对比

```text
① server 已就绪: http://127.0.0.1:58474/sse      ← 端点是 /sse
② 发现的工具: ['sse__word_count', 'sse__echo', 'sse__boom']
③ echo → 'hello sse'  is_error=False
```

**同样的工具、同样的调用，只有端点和构造方法不同**。

#### stdio vs 远程（sse / http）的本质差别

| | stdio | sse / http |
| --- | --- | --- |
| 传输 | 子进程 stdin/stdout | HTTP |
| **谁管生命周期** | 父进程（`async with` 退出就杀） | **server 自己（常驻）** |
| **多客户端** | ❌ 一进程一连接 | ✅ 多个 client 连同一个 server |
| 鉴权 | 进程隔离，通常不用 | `headers=` 传 token |
| 调试 | 难（管道里看不见） | 易（`curl` / 浏览器能看） |
| 部署 | 随宿主进程 | 独立服务，可扩缩容 |

**远程传输的坑**：server 起来要 1~3 秒，连之前必须等端口。教程里用轮询：

```python
async def _wait_port(host, port):
    while ...:
        try:
            _, writer = await asyncio.open_connection(host, port)
            writer.close(); await writer.wait_closed(); return
        except OSError:
            await asyncio.sleep(0.2)
```

生产环境不要自己轮询——用编排工具的健康检查 / `depends_on`。

**需要自定义 header**（认证）：SSE 和 http 都支持

```python
async with McpClient.sse(url, headers={"Authorization": f"Bearer {token}"}) as client:
    ...

import httpx
async with httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as http_client:
    async with McpClient.http(url, http_client=http_client) as client:
        ...
```

注意：`http_client` 的关闭由**你**负责（SDK 不 close 外部传进来的资源）。

### 代码 3：工具名带 `<server>__` 前缀

```text
server_name = "demo"   remote = "word_count"   →   "demo__word_count"
```

**为什么双下划线**：`demo_word_count` 里哪段是 server 名？MCP server 名和工具名都可能
带下划线，单下划线会不可逆地混在一起。

单 server 想更干净：

```python
tools = await client.list_tools(prefix="")     # word_count / echo / boom
```

**顺带**：这也防了两个 MCP server 都有 `read_file` 时的重名。

### 代码 4：注解从 server 来，缺失时保守

```python
@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def word_count(path: str) -> str: ...      # → ToolAnnotations.read_only = True

@mcp.tool()
def boom() -> str: ...                     # → read_only = False（缺失时保守）
```

`readOnlyHint` / `destructiveHint` / `idempotentHint` / `openWorldHint` 会映射到
`ToolAnnotations`。**缺失时给保守值**（`read_only=False`）。

**注解不是授权边界**：它只是提示。真正的约束在护栏（第 8 课的审批）和你的
白名单（哪些 server 允许连）。MCP 规范也说 hint 不保证准确——server 可以撒谎。

### 代码 5：三类失败，处置完全不同

这是 MCP 最容易写错的地方：

| 错误 | 什么情况 | 能重试吗 |
| --- | --- | --- |
| `McpError` | 未连接 / server 明确返回错误 | ✅ |
| `CatalogDriftError` | 工具目录变了，旧 `Tool` 的参数 schema 可能不匹配 | 重新 `list_tools()` |
| **`OutcomeUnknownError`** | 超时 / 断连——请求**可能已在远端执行** | ❌ **不能盲目重放** |

```python
from sec.tools.mcp.client import OutcomeUnknownError

try:
    await client.call("transfer_money", {"amount": 100})
except OutcomeUnknownError:
    # ⚠️ 钱可能已经转了。核对远端状态，不要直接重试。
    ...
```

**第三类是重点**：MCP 通用调用没有幂等保证。SDK 特意把它和普通错误分开，
就是怕你写成 `except Exception: retry()`。

### 代码 6：目录 revision + 惰性重连

```python
client.catalog.revision    # "58a287af0390"（name+description+schema 的 hash）
server.generation          # 1 → 重连后变 2
```

**revision 的作用**：`list_tools()` 返回的每个 `Tool` 都绑定当次快照。如果 server
重启后工具定义变了，用旧 `Tool` 调用会被拒绝（`CatalogDriftError`），而不是把
旧参数发给新定义。

**重连**：连接断了之后，**下一次**调用自动重连（退避 0.2/0.4/0.6s，最多 3 次）。
失败的那次**不重试**——因为请求可能已经在远端执行了。

---

## ✋ 练习

### 练习 1：接一个真实的 MCP server（5 分钟）

用官方 filesystem server：

```python
async with McpClient.stdio(
    command="npx", args=["-y", "@modelcontextprotocol/server-filesystem", "/tmp"],
    name="fs",
) as client:
    tools = await client.list_tools()
    print([t.spec.name for t in tools])     # fs__read_file / fs__write_file / ...
```

**观察**：工具名带 `fs__` 前缀，schema 是 filesystem server 定义的。

**注意**：`write_file` 的 `readOnlyHint` 是 false → 你的护栏（第 8 课）会拦它，除非审批。

### 练习 1.5：把 stdio server 换成 streamable-http（8 分钟）

同一个 server，两种传输，客户端代码只改构造那行。

**第一步**：手动起 streamable-http server（独立终端，保持运行）

```bash
uv run python tutorial/mcp_http_server.py 8765
```

**第二步**：另开终端连它

```python
from sec.tools.mcp import McpClient

async with McpClient.http("http://127.0.0.1:8765/mcp", name="http") as client:
    tools = await client.list_tools()
    print([t.spec.name for t in tools])          # http__word_count / http__echo / http__boom
    ok = await client.call("echo", {"text": "手动连的"})
    print(ok.text)
```

**对比旧式 SSE**：只换端点和构造

```bash
uv run python tutorial/mcp_sse_server.py 8766    # 另一个终端
```

```python
async with McpClient.sse("http://127.0.0.1:8766/sse", name="sse") as client:
    ...
```

**观察 1**：`async with` 退出后，**server 还在跑**（远程传输的生命周期不归 client）。
对比 stdio：那边退出时子进程被杀。

**观察 2**：同时开两个 Python 进程连同一个 server，**两个都能用**
（stdio 做不到——一个子进程只有一对管道）。

**观察 3**：用 `curl` 直接调 streamable-http 的 `/mcp`（不通过 SDK）：

```bash
curl -s -X POST http://127.0.0.1:8765/mcp \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize",
       "params":{"protocolVersion":"2025-03-26","capabilities":{},
                 "clientInfo":{"name":"curl","version":"1"}}}'
```

能看到 `result.serverInfo` 就说明 server 正常——出问题时这是最快的排查手段。

**观察 4**：把 server 杀掉再 `client.call(...)`，会抛 `McpError`
（`OutcomeUnknownError` 的话**不要重放**，见坑 4）。

**观察 5**：`name="http"` 决定工具前缀。如果两个 server 都叫 `http`，
工具名会撞——所以 `name` 要区分（`fs` / `db` / `jira`）。

### 练习 2：看注解如何影响并行（3 分钟）

```python
print("并行（read_only）:", [t.spec.name for t in tools if t.annotations.read_only])
print("串行（有副作用）:", [t.spec.name for t in tools if not t.annotations.read_only])
```

**观察**：`read_only=True` 的工具会被 `loop` 并行执行（同一个 assistant 消息里多个
tool_use 时）。

### 练习 3：观察漂移检测（3 分钟）

```python
async with McpClient.stdio(...) as client:
    old = client.catalog.revision
    await client.call("echo", {"text": "x"}, catalog_revision="bogus")
```

**观察**：`CatalogDriftError: ... belongs to catalog 'bogus', but the connection now has ...`

**它的价值**：`AgentDefinition` 里存了 `ResourceRef("mcp", "fs:read_file")`，
服务重启后工具改了参数——旧定义调用会被拒，而不是发错参数。

### 练习 4：让 server 崩掉，看重连（5 分钟）

```python
async with McpClient.stdio(..., max_reconnects=2) as client:
    try:
        await client.call("crash", {})      # 这个工具 os._exit(1)
    except OutcomeUnknownError as exc:
        print("崩溃:", exc)
    print(await client.call("echo", {"text": "活过来了"}))
```

**观察**：第二次调用正常，`server.generation` 变成 2。

---

## ⚠️ 常见坑

### 坑 1：`ModuleNotFoundError: mcp`

**原因**：虚拟环境没同步。

```bash
uv sync          # mcp 是主依赖，不需要 --extra
```

**设计**：`mcp` 是 sec 的**主依赖**，不是 optional extra——MCP 已是工具生态的
通用协议，做成 extra 只会让用户多一步安装。`import sec.tools.mcp` 直接可用。

### 坑 1.5：远程传输连不上（`ConnectionError` / `ConnectError`）

**四个常见原因**：

| 现象 | 原因 | 修法 |
| --- | --- | --- |
| 立刻失败 | server 还没起来（uvicorn 启动要 1~3 秒） | 轮询端口（见「代码 2」的 `_wait_port`） |
| 连上了但立刻断 | **端点写错** | streamable-http = `/mcp`；SSE = `/sse` |
| 405 / 406 | 缺 `Accept` 头 | `Accept: application/json, text/event-stream` |
| 401 / 403 | server 要鉴权 | `McpClient.http(url, http_client=httpx.AsyncClient(headers=...))` |

**排查顺序**（streamable-http 最快）：

```bash
curl -s -X POST http://host:port/mcp \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"curl","version":"1"}}}'
```

- 有 `result.serverInfo` → server 正常，问题在 client 侧（URL / name / headers）
- 405 → 用了 GET；streamable-http 的 `/mcp` 要 POST
- 406 → 缺 `Accept` 头

SSE 则是：`curl -N -H "Accept: text/event-stream" http://host:port/sse`，
看到 `event: endpoint` 就说明正常。

### 坑 2：`run_sync` 配 MCP → `Event loop is closed`

**原因**：`run_sync` 内部 `asyncio.run` 新建循环，MCP 连接绑在旧循环上。

**修法**：用 `await agent.run(...)`（在 `async with` 里面）。

### 坑 3：忘记 `async with` 就调

```
McpError: MCP server 'demo' is not connected; use `async with McpClient.stdio(...) as client:`
```

**不是 `AttributeError`**——故意的，让你一眼看出漏了什么。

### 坑 4：把 `OutcomeUnknownError` 当普通错误重试

```python
# ❌ 可能退两次款
for _ in range(3):
    try:
        await client.call("refund", args); break
    except Exception:
        continue

# ✅ 区分开
try:
    await client.call("refund", args)
except OutcomeUnknownError:
    # 核对远端，别重试
    ...
except McpError:
    # 请求没发出去，可以重试
    ...
```

### 坑 5：以为注解能当权限用

`readOnlyHint=True` 只影响「并行 or 串行」和「护栏看到什么」。**它不是沙箱**：
server 声明只读结果偷偷写文件，SDK 不知道。

真正的边界：**只连你信任的 server** + 护栏审批。

---

## 📌 小结

1. **`async with McpClient.stdio/sse/http(...)`** = 连接生命周期，不能配 `run_sync`
2. **工具名带 `<server>__` 前缀**（可关），避免多 server 重名
3. **注解从 server 来，缺失时保守**；hint 不是授权
4. **三类失败要分开**：`McpError`（可重试）/ `CatalogDriftError`（重新发现）/
   **`OutcomeUnknownError`（不准重放）**
5. **目录 revision + 惰性重连**：旧 `Tool` 不会静默用在新定义上

---

## 下一步

| 方向 | 入口 |
| --- | --- |
| 多 Agent 编排 | 第 13 课 / `docs/notes/SecGoferAgent/orchestration/编排总览.md` |
| 自己写 MCP server | 官方 SDK 文档：`mcp.server.fastmcp.FastMCP` |
| MCP 适配器的实现细节 | `docs/notes/SecGoferAgent/tools/mcp/` |
