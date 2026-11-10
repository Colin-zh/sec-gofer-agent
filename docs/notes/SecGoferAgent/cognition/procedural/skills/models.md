---
tags: [cognition, skills, design, models]
所属模块: src/sec/cognition/procedural/skills/models.py
status: implemented
---

# 技能数据模型（models）

> 对应源码：`src/sec/cognition/procedural/skills/models.py`（31 行）

## 职责

两个**纯数据类**：技能目录项（对外）与 catalog 条目（内部）。

```python
@dataclass(frozen=True, slots=True)
class Skill:
    """技能目录项；资源根目录默认是正文文件的父目录。"""
    name: str
    description: str
    path: Path
    when_to_use: str = ""
    package_root: Path | None = None

@dataclass(frozen=True, slots=True)
class _CatalogEntry:
    skill: Skill
    repository_package: str | None = None   # 仓库来源时的包路径前缀
```

## 关键决策

### 决策 1：`Skill` 只有元数据，不含正文

| 字段 | 用途 |
| --- | --- |
| `name` | 目录内唯一标识（= 目录名） |
| `description` | **模型判断「要不要用」的唯一依据** |
| `when_to_use` | 更强的路由提示（可选） |
| `path` | `SKILL.md` 的绝对路径 |
| `package_root` | 相对路径的解析基准（正文里引用 `references/x.md` 时） |

**为什么不放 `content`**：`Skill` 会被注入 prompt（只取 name + description + when_to_use）。
正文通过 `SkillSource.load(name)` 按需取——这是「元数据常驻、正文按需」的数据层体现。

### 决策 2：`__post_init__` 校验 + **规范化路径**

```python
def __post_init__(self) -> None:
    if not self.name.strip() or not self.description.strip():
        raise ValueError("skill name and description must not be empty")
    path = Path(self.path).resolve()
    root = Path(self.package_root).resolve() if self.package_root is not None else path.parent
    object.__setattr__(self, "path", path)              # frozen 类的规范化技巧
    object.__setattr__(self, "package_root", root)
```

**两个要点**：

| 要点 | 原因 |
| --- | --- |
| `name` / `description` 非空 | 空描述会让模型无法判断何时用 → 技能等于不存在 |
| `object.__setattr__` 规范化 | `frozen=True` 禁止赋值，但构造时规范化是安全的（还没有外部引用） |

**`package_root` 默认 `path.parent`**：单文件技能（`skills/x.md`）也能工作，不必强制目录结构。

### 决策 3：`_CatalogEntry` 区分「仓库来源」

```python
@dataclass(frozen=True, slots=True)
class _CatalogEntry:
    skill: Skill
    repository_package: str | None = None
```

| `repository_package` | 含义 |
| --- | --- |
| `None` | 本地目录/显式注册 |
| `"skills/code-review"` | Git 仓库里的包路径 |

**为什么需要它**：仓库来源的正文要从 Git 读（`repository.read(relative, revision=)`），
而不是从文件系统——两者路径语义不同。

## 与 `block.ProceduralBlock` 的关系

```
Skill（元数据）        → 注入 prompt
ProceduralBlock（正文） → 由 SkillSource.load() 产出，归 procedural snapshot
```

`ProceduralBlock` 在 `cognition/block.py`（不在本模块），因为它同时被 procedural 的
规则/偏好产出——见 [[block]]。

## 对应实现

> `src/sec/cognition/procedural/skills/models.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 10 | `class Skill` | 技能目录项；资源根目录默认是正文文件的父目录。 |

## 相关

- [[cognition/procedural/skills/source]]（谁产出 `Skill`）
- [[cognition/procedural/skills/package]]（谁解析 frontmatter）
- [[block]]（正文类型）
