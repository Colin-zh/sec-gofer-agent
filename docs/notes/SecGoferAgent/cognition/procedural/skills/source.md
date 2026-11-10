---
tags: [cognition, skills, design, source]
所属模块: src/sec/cognition/procedural/skills/source.py
status: implemented
---

# 技能来源（source）

> 对应源码：`src/sec/cognition/procedural/skills/source.py`（327 行）
> 依赖：[[cognition/procedural/skills/models]]、[[cognition/procedural/skills/package]]、[[block]]

## 职责

`SkillSource` 是**技能的唯一入口**：发现有哪些技能、按名取正文。

```
发现（catalog）                      读取（loader）
├── _directory_skills（扫描目录）     ├── _load_entry（取一个技能的正文）
├── _repository_entries（Git 仓库）    ├── load(name)（公开）
├── _catalog（合并 + 去重 + 缓存）      ├── _read_resource（取资源文件）
└── discover()（公开）                 └── read_resource(name, path)（公开）
```

## 三种来源

```python
SkillSource(
    skills=(Skill("a", "描述", path),),      # ① 显式注册
    directories=[Path("./skills")],          # ② 目录扫描
    repository=platform_repo,                # ③ Git 仓库（已发布）
    repository_prefix="skills",
)
```

合并规则：

| 情况 | 行为 |
| --- | --- |
| 三种来源都有同名技能 | **报错**（`duplicate skill name`），不静默覆盖 |
| 目录里有子目录但没有 `SKILL.md` | 跳过（不是技能包） |
| 仓库里没有 `prefix/name/SKILL.md` | 不在 catalog 里 |

## 公开 API（4 个）

```python
class SkillSource:
    def discover(self) -> tuple[Skill, ...]: ...          # 列出全部技能元数据
    async def load(self, name: str) -> ProceduralBlock: ...   # 取正文
    async def read_resource(self, name: str, path: str | Path) -> str: ...  # 取辅助文件
    def refresh(self) -> None: ...                         # 丢弃缓存，强制重扫
    def validate_context(self, context: HasUserId) -> None: ...  # 仓库归属校验
```

### `discover()` —— 元数据

返回 `tuple[Skill, ...]`。注入 prompt 时只取 `name` / `description` / `when_to_use`。

### `load(name)` —— 正文

```python
block = await source.load("code-review")
block.content   # 已剥 frontmatter 的正文
block.content_hash   # 全文 sha256（版本标识）
```

**为什么剥 frontmatter**：元数据已单独注入 prompt，正文再带一遍是重复信息
（约 50–100 token/技能）。见 [[block]] 的 `_strip_frontmatter`。

### `read_resource(name, path)` —— 辅助文件

```python
text = await source.read_resource("code-review", "references/checklist.md")
```

**三重防护**：

| 防护 | 实现 |
| --- | --- |
| 路径穿越 | `checked_path`（拒绝 `..` / 绝对路径 / 盘符） |
| 大小限制 | 1 MB（`_RESOURCE_SIZE_LIMIT`） |
| 包内限制 | 必须在该技能的 `package_root` 之下 |

**为什么限 1 MB**：资源文件会进模型上下文；无上限等于让技能撑爆窗口。

## 关键决策

### 决策 1：mtime 指纹缓存（性能）

`Procedural.load()` **每 turn 调用一次**，每次都全量扫目录会很贵。

```python
def _stamp(self) -> tuple[Any, ...]:
    """目录 mtime + 每个 SKILL.md 的 (mtime_ns, size)。"""
    for root in self._directories:
        parts.append((str(root), root.stat().st_mtime_ns))
        with os.scandir(root) as entries:            # DirEntry 自带类型缓存
            for entry in sorted(entries, key=lambda e: e.name):
                parts.append((entry.path, _file_stamp(Path(entry.path) / "SKILL.md")))
    return tuple(parts)

def _catalog(self, revision=None):
    key = (self._stamp(), revision)
    if cached and cached[0] == key:
        return cached[1], cached[2]        # 命中：≈1ms（100 技能）
    ...                                     # 未命中：全量扫描 ≈13ms
```

**实测**（100 个技能，10 turn）：

| | 优化前 | 优化后 |
| --- | --- | --- |
| 无变化（绝大多数 turn） | 16 ms | **1.2 ms** |
| 有变化 | 16 ms | 16 ms（仅一次） |

**保留自动热更新**——新增/改内容/删除，下一次 `load` 立刻生效。

对比参考项目（都放弃热更新换性能）：

| | 缓存 | 刷新 |
| --- | --- | --- |
| pi | 启动扫一次 | `/reload` 手动 |
| sleuth | 进程级 `_SKILLS` | `refresh_skills(force=True)` |
| sec-main | `_available_snapshot` | `resources.reload()` |
| **本项目** | mtime 指纹 | 自动 + `refresh()` 兜底 |

### 决策 2：`os.scandir` 而非 `iterdir + is_dir + is_symlink`

```python
with os.scandir(root) as entries:
    children = sorted(entries, key=lambda entry: entry.name)
```

`DirEntry.is_dir()` / `.is_symlink()` 有类型缓存（一次 syscall），
比 `Path.iterdir()` + 逐个 `stat` 快约 2 倍（实测 1.29ms → 0.70ms）。

### 决策 3：`refresh()` 显式兜底

```python
def refresh(self) -> None:
    """丢弃目录指纹缓存，强制下次全量重扫。"""
```

**正常不需要**（mtime 变了缓存自动失效）。用于 mtime 不可靠的场景：

| 场景 | 为什么 mtime 不可靠 |
| --- | --- |
| 网络盘（NFS / SMB） | 时间戳精度低或缓存 |
| 容器挂载（bind mount） | 宿主改动可能不更新 mtime |
| 秒级精度的文件系统 | 同一秒内多次改动 |

### 决策 4：catalog 与 loader 不拆成两个类

文档目标结构里有 `catalog.py` / `loader.py`，**我们保留在 `source.py` 内**。

| 方案 | 问题 |
| --- | --- |
| A. 拆两个类 | 发现与读取共享 **catalog 缓存 + pinned revision** → 要引入「谁持有 catalog、缓存如何同步」 |
| **B. 一个类，方法分组** | ✅ 状态单一；155 行的解析原语已提到 `package.py` |

**这是我实测过的**：试过 mixin 拆分，pyright 报 20+ 个「mixin 没有 `_directories`」，
需要给每个 mixin 声明状态；成本和收益不成比例。

### 决策 5：仓库 revision 在 turn 内钉住

```python
def _catalog(self, revision: str | None = None):
    if self._repository is not None and revision is None:
        revision = self._repository.revision    # 读当前 HEAD
```

`Procedural.load` 会先算出一份 `(path, revision)` 列表，再传给所有 source：

```python
# runtime 层（procedural/api.py）
revisions = [(str(repo.path), await asyncio.to_thread(lambda: repo.revision)) for repo in repos]
pinned_context = replace(context, _repository_revisions=tuple(revisions))
```

**为什么**：同一 turn 内所有技能/规则必须看到同一份仓库快照，
否则「规则的 v1 + 技能的 v2」会让行为不一致。

## 与 `block.py` 的分工

```
block.py（共享）              source.py（本文件）
├── ProceduralBlock           ├── SkillSource
├── validate_repository_scope │   ├── 发现（catalog + 缓存）
└── _block / _strip_frontmatter│   └── 读取（load / read_resource）
                              └── 用 block 的原语产出 ProceduralBlock
```

`validate_repository_scope` 在 `block.py` 而非这里——因为 procedural 的
`UserProfile` / `ExecutionRules` 也要用它（见 [[block]] 决策）。

## 参考分析

| 项目 | 技能发现 | 借鉴点 | 差异 |
| --- | --- | --- | --- |
| **pi** | 启动扫一次 + `/reload` | 元数据 + 正文分离 | 它给 `<location>` 让模型用 `read`；我们用 `load_skill` 工具（可白名单） |
| **sleuth** | 进程级 `_SKILLS` + HTTP/S3 源 | ETag 增量 | 无 mtime 指纹 |
| **sec-main** | `ResourceManager.reload()` | `activation: manual/required` | 无自动热更新 |
| **Claude Code** | 文件系统 + `Skill` 工具 | 渐进加载 | 无目录/仓库双来源 |

**共识**：元数据常驻、正文按需。**我们的独有选择**是 mtime 指纹（保留热更新）。

## 对应实现

> `src/sec/cognition/procedural/skills/source.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 37 | `class SkillSource` | 发现显式技能及注册目录中的包，不执行辅助资源。 |

## 相关

- [[cognition/procedural/skills/models]]（`Skill`）
- [[cognition/procedural/skills/package]]（frontmatter 与路径校验）
- [[block]]（`ProceduralBlock` / `validate_repository_scope`）
- [[cognition/procedural/contract]]（谁把这批 `Skill` 注入 prompt）
- [[tools/builtins/skill]]（`make_skill_tool` 消费本模块）
