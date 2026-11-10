---
tags: [cognition, skills, design, package]
所属模块: src/sec/cognition/procedural/skills/package.py
status: implemented
---

# 技能包解析（package）

> 对应源码：`src/sec/cognition/procedural/skills/package.py`（155 行）
> 全是**无状态函数**，不依赖任何实例

## 职责

四个纯函数：读 frontmatter、解析 frontmatter、校验路径、构造 `Skill`。

```python
def read_metadata(skill_file: Path) -> tuple[str, str, str]           # 读文件 + 解析
def parse_metadata(content: str, skill_file: Path) -> tuple[str, str, str]   # 解析
def checked_path(path: Path, root: Path, *, label: str) -> Path       # 路径穿越校验
def package_skill(package_root: Path, catalog_root: Path | None = None) -> Skill
```

## 为什么 frontmatter 自己解析，不用 PyYAML

```python
# 支持的（严格子集）
name: code-review
description: 审查代码：安全 → 正确性 → 风格
when_to_use: 提交前审查改动时
description: |
  多行块标量
  第二行
description: >
  折叠块标量

# 不支持的（会报错）
nested:
  key: value          # 嵌套映射
list: [a, b]          # 列表
anchor: &x value      # 锚点
tag: !!str 123        # 标签
```

| 方案 | 问题 |
| --- | --- |
| A. 用 PyYAML | 引入依赖；YAML 的标签/锚点/类型推断是**注入面**（`!!python/object`）；错误信息不指向行号 |
| **B. 手写严格子集** | ✅ 零依赖；**未知语法立即报错**（不静默忽略）；错误带文件名 + 行号 |

**安全理由**：`SKILL.md` 可能来自用户上传或 Git 仓库（不可信来源）。
YAML 的 `!!python/object` 反序列化是历史上的 RCE 通道。

**这个取舍对生产很重要**：宁可让复杂的 frontmatter 报错，也不引入解析器的攻击面。

## 四个函数

### `read_metadata`

```python
def read_metadata(skill_file: Path) -> tuple[str, str, str]:
    try:
        content = skill_file.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise ProceduralError(f"could not read skill package metadata {skill_file}: {exc}") from exc
    return parse_metadata(content, skill_file)
```

返回 `(name, description, when_to_use)`。

### `parse_metadata`

**严格校验的 5 条规则**：

| 规则 | 报错 |
| --- | --- |
| 首行必须 `---` | `expected opening ---` |
| 必须有闭合 `---` | `missing closing ---` |
| key 必须匹配 `[a-z][a-z0-9_]*` | `unsupported frontmatter key` |
| 不允许缩进行（除块标量） | `unsupported frontmatter syntax` |
| 不允许重复 key | `duplicate frontmatter field` |

**为什么 key 只允许小写+下划线**：避免 `Name` / `name` 两套写法；
也阻止 `__class__` 这类危险名字。

块标量支持 `|`（保留换行）和 `>`（折叠成空格），缩进必须一致：

```python
indentation = min(len(line) - len(line.lstrip(" ")) for line in nonblank)
stripped = [line[indentation:] if line.strip() else "" for line in block_lines]
```

**未知 key 不报错但被忽略**（如 `verification_status`）——允许技能携带维护元数据，
只是 SDK 不消费它。

### `checked_path` —— 防目录穿越

```python
def checked_path(path: Path, root: Path, *, label: str) -> Path:
    """校验 path 在 root 之内（拒绝 ..、绝对路径、Windows 盘符）。"""
```

**为什么必须有**：技能正文可以引用 `references/formats.md`。若不做校验，
恶意技能的 `SKILL.md` 里写 `../../../etc/passwd` 就能读到任意文件。

校验三件事：

```python
relative.is_absolute()          # 绝对路径 → 拒
windows_relative.is_absolute()  # Windows 盘符（`C:\`）→ 拒
".." in relative.parts          # 穿越 → 拒
```

**跨平台**：同时用 `PurePosixPath` 和 `PureWindowsPath` 校验——
在 Linux 上也要拒绝 `C:\foo`（配置可能在 Windows 上写）。

### `package_skill` —— 构造 `Skill`

```python
def package_skill(package_root: Path, catalog_root: Path | None = None) -> Skill:
    root = package_root.resolve(strict=True)          # 必须存在
    if not root.is_dir():
        raise ProceduralError("skill package root is not a directory")
    if catalog_root is not None:
        catalog = catalog_root.resolve(strict=True)
        if not root.is_relative_to(catalog):
            raise ProceduralError("skill package directory escapes registered directory")
    skill_file = checked_path(root / "SKILL.md", root, label="skill metadata file")
    if not skill_file.is_file():
        raise ProceduralError("skill package has no SKILL.md file")
    name, description, when_to_use = read_metadata(skill_file)
    return Skill(name, description, skill_file, when_to_use, root)
```

**三级校验**：包目录存在 → 在 catalog 之内 → `SKILL.md` 在包内。

## 关键决策

### 决策 1：模块级函数，不是 `@staticmethod`

原来是 `SkillSource` 的 4 个 `@staticmethod`（共 155 行，占类体的 35%）。
拆出来之后：

| 收益 | 说明 |
| --- | --- |
| `SkillSource` 从 472 行降到 327 行 | 类专注「发现 + 缓存 + 加载」 |
| 解析函数可独立测试 | 不需要构造 `SkillSource` |
| 依赖更清晰 | `package.py` 只依赖 `Skill` + `ProceduralError` |

### 决策 2：`package_root` 与 `catalog_root` 分开传

```python
package_skill(skill_dir, catalog_dir)   # skill_dir 必须在 catalog_dir 内
```

**为什么要两个**：`package_root` 是要解析的包，`catalog_root` 是「允许的根」。
单一参数会让「这个路径是否越界」无法判断。

## 参考分析

| 项目 | frontmatter 解析 | 借鉴点 | 差异 |
| --- | --- | --- | --- |
| **pi**（`parseFrontmatter`） | 手写严格解析 | 同样不用通用 YAML | 它更宽松（支持更多字段） |
| **sleuth**（`parse_file`） | 手写解析 | 返回 `(metadata, body)` | 它不校验路径穿越 |
| **sec-main**（`_frontmatter`） | 手写 + `activation` 三态 | 严格校验 | 我们无 `activation` 字段 |
| **通用做法**（PyYAML） | 全功能 YAML | —— | 我们**不采用**（依赖 + 注入面） |

**三个私库都手写解析**——因为技能文件来自不可信来源，这是共识。

## 对应实现

> `src/sec/cognition/procedural/skills/package.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 19 | `def read_metadata` | — |
| 27 | `def parse_metadata` | — |
| 127 | `def checked_path` | `utils.paths.checked_path` 的领域包装：把路径错误转成 `ProceduralError`。 |
| 135 | `def package_skill` | — |

## 相关

- [[cognition/procedural/skills/models]]（`Skill`）
- [[cognition/procedural/skills/source]]（调用方）
- [[block]]（`_strip_frontmatter` 也在这里用到）
- [[errors]]（`ProceduralError`）
