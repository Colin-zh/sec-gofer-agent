---
tags: [utils, security]
所属模块: src/sec/utils/paths.py
status: implemented
---

# 路径安全（paths）

> 对应源码：`src/sec/utils/paths.py`
> 调用方：[[cognition/procedural/skills/package]]（技能包）、[[tools/builtins]]（`read_skill_file`）

## 职责

把**不可信的路径**限制在一个已注册的根目录内。

```python
def checked_path(path: Path, root: Path, *, label: str) -> Path:
    resolved_root = root.resolve(strict=True)
    resolved = path.resolve(strict=True)
    if not resolved.is_relative_to(resolved_root):
        raise PathEscapeError(f"{label} escapes registered root: {path}")
    return resolved
```

## 为什么需要

**模型给的参数不可信**。技能的资源读取接口长这样：

```python
read_skill_file(skill_name="review", path="scripts/check.py")
```

`path` 是模型填的字符串。三种逃逸方式必须挡住：

| 方式 | 例子 |
| --- | --- |
| 相对路径穿越 | `../../../etc/passwd` |
| 绝对路径 | `/etc/shadow` |
| 符号链接 | `skill/evil.txt -> /etc/passwd` |

前两种靠 `resolve()` + `is_relative_to()`。第三种也挡住了——因为**先 resolve 再比较**，
`resolve()` 会跟随符号链接得到真实路径（[`Path.resolve`](https://docs.python.org/3/library/pathlib.html#pathlib.Path.resolve)）。

## 关键决策

### 决策 1：`resolve()` 之后再比较，不是比较前

```python
# ✅ 正确
resolved = path.resolve(strict=True)
if not resolved.is_relative_to(resolved_root): ...

# ❌ 错误：`skill/evil -> /etc/passwd` 会被放过
if not path.is_relative_to(root): ...
```

`lexists` / `is_relative_to` 作用在未解析的路径上时，符号链接就是一个普通文件名，
看起来「在目录内」。**只有 resolve 之后才看到真相。**

### 决策 2：`strict=True`

路径不存在时 `resolve(strict=True)` 抛 `OSError`，我们转成 `PathEscapeError`。

**为什么不静默返回**：调用方（`read_skill_file`）需要把「读不到」变成一个**可读的错误文本**
返回给模型，让它自纠。如果 `checked_path` 返回 `None`，调用方每处都要判空。

### 决策 3：`PathEscapeError` 在 `utils`，不依赖业务包

```python
class PathEscapeError(SecError): ...
```

**为什么不用 `ProceduralError`**：`utils` 是最底层，反向依赖 `cognition` 会造成环。
`cognition/procedural/skills/package.py` 里做了一次领域包装：

```python
def checked_path(path, root, *, label) -> Path:
    try:
        return _checked_path(path, root, label=label)
    except PathEscapeError as exc:
        raise ProceduralError(str(exc)) from exc
```

**这是分层的正常代价**：底层给通用异常，领域层翻译成领域异常。

## 安全边界（重要）

`checked_path` 只解决**路径逃逸**，不解决：

| 风险 | 谁负责 |
| --- | --- |
| 读到技能包内的敏感文件（同目录下的 `.env`） | ❌ **没管**——技能包内容由作者负责 |
| 读取超大文件撑爆上下文 | ❌ 没管（`read_skill_file` 直接返回全文） |
| 执行脚本 | ✅ 不在本模块——`read_skill_file` **只读文本**，执行要走 `bash` + 护栏审批 |

**「渐进式披露 ≠ 权限控制」**：技能正文和资源都是文本，能读到什么由目录内容决定；
真正的权限在宿主（哪些目录注册成技能源）和护栏（`bash` / `write` 的审批）。

## 未实现

| 能力 | 状态 |
| --- | --- |
| 文件大小上限 | ❌ 读多少返回多少 |
| 二进制文件检测 | ❌ `read_text` 遇到二进制会抛 UnicodeDecodeError |
| 软链接白名单 | ❌ 一律 resolve，不在根内就拒 |

## 对应实现

> `src/sec/utils/paths.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 10 | `class PathEscapeError` | 请求的路径逃出了允许的根目录。 |
| 14 | `def checked_path` | 解析并校验 `path` 落在 `root` 内，返回解析后的绝对路径。 |

## 相关

- [[cognition/procedural/skills/package]] —— 技能包的 `SKILL.md` / 资源路径校验
- [[tools/builtins]] —— `read_skill_file` 工具（第三层资源读取）
- [[exceptions/errors]] —— `SecError` 层级
