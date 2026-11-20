---
tags: [apps, server, design, manual, docs]
所属模块: apps/server/src/sec_server/manual.py
status: implemented
---

# 能力手册（设计文档进产品）

> 把 `docs/notes` 里的设计文档直接搬进 Web 界面（`/manual`，侧栏「能力手册」）。
> **只读**：产品不产生文档，只渲染仓库里的 md。

## 一、为什么读文件、不进 DB

`docs/notes` 是**同一个 Obsidian vault**（167 篇 md，带 front-matter 与 wiki 双链），
本来就随仓库走（git diff / `scripts/check_docs.py` 校验断链）。再抄一份进 DB 只会
产生两份真相：改文档要同步两次，还容易忘记。

所以这条链路的定位是「**文档的只读视图**」：

| 谁 | 职责 |
| --- | --- |
| 仓库（`docs/notes`） | 唯一真相 |
| server（`manual.py`） | 扫目录 / 解析 front-matter / 双链改写 / 标题与大纲抽取 / 全文搜索 |
| web（`pages/manual.tsx`） | markdown → 元素，样式复用聊天里的 `.markdown` |

## 二、三条端点

| 端点 | 做什么 |
| --- | --- |
| `GET /api/manual/tree` | 扫目录 → 分组（vault 子库 → 二级目录）+ 每篇 front-matter 元信息 |
| `GET /api/manual/page?path=` | 读单篇：剥 front-matter、抽标题/大纲、双链换成 `/manual/<path>` 链接 |
| `GET /api/manual/search?q=` | 全量扫正文：标题/路径命中优先，其次正文，带命中片段 |

`docs_root` 默认 `./docs/notes`，可用 `SEC_DOCS_ROOT` 覆盖（容器里是 `/app/docs/notes`）。

左侧分组顺序是 **`_GROUP_ORDER` 显式写死**的，不靠字母序：

```
Sec-Gofer-Agent总览（根目录的 应用总览.md）→ SDK 能力 → 服务端 → 前端
```

根目录那篇的 key 是中文，字母序会把它甩到最后；想调顺序改那个元组即可
（没登记的分组排在最后、内部按字母序）。

## 三、渲染前处理（前端不做文档理解）

`page()` 交出去之前做四件事，都在 server 侧：

1. **剥 front-matter** → `tags` / `status` / `所属模块` 变成结构化字段（页面顶部渲染成标签）
2. **文件名与文档标题分开** —— 顶部那行（`.manual-title`）显示 **文件名**（`xxx.md`，
   小号等宽灰字），回答「我读的是哪个文件」；正文保留文档自己的 `# 标题`，回答
   「这篇讲什么」。两个信息不重复，也不互相顶替
3. **双链改写**：Obsidian 的 wiki 链接（双方括号 + 目标，可带 `|显示文本`）改写成
   `[显示文本](/manual/<真实路径>)`，规则照抄 `check_docs.py` 的宽松匹配：
   - 带 `/` 的按 vault 相对路径匹配，也允许**省略子库前缀**
     （`[[cognition/memory/记忆总览]]`）
   - **不带 `/` 的按文件名匹配**（`[[记忆总览]]`）
   - 表格里 Obsidian 的转义管道（`|` 前多一个反斜杠）要**去掉尾部反斜杠**
   - `[[记忆总览#某个小节]]` 的锚点拼回 URL
   - **解析不到就原样保留**（不伪造链接，让断链在界面上看得见）
   - **代码块与行内代码里的方括号语法不动** —— 文档里很多是 Python 的
     嵌套下标 `list[list[X]]`、JS 的二维数组字面量，它们看起来也是双链
4. **抽大纲**：`##`/`###` 两级，右栏渲染。**id 不在服务端造** —— 交给前端按
   *渲染后的真实标题文本* 生成（`slugify`：中文保留、空白标点折成 `-`，重名追加
   `-2`），这样代码块里的 `## xxx`、多一个空格之类都不会让大纲和正文错位

## 四、缓存策略

按**目录签名**（每个 `.md` 的 `(相对路径, mtime)`）失效，和 `AgentRegistry` 同一套思路：

- 宿主上改文档 → 下次请求自动重扫（页面右上角「刷新同步」按钮就是强制重拉）
- 167 篇 ≈ 2MB，重扫是毫秒级，不需要更复杂的索引
- **单进程假设**：缓存挂在实例上，多 worker 时各自一份（内容一样，只是各扫一次）

> ⚠️ 容器部署要注意：Dockerfile 里 `COPY docs/notes` 是**构建时快照**，改了宿主文件
> 容器看不见。`docker-compose.yml` 因此把 `./docs/notes` **只读挂载**进 server
> （`/app/docs/notes:ro`）—— 有仓库的部署走挂载，纯镜像部署走 COPY 的那份。

## 五、前端渲染

- **三栏 flex**：左目录树、中正文、右大纲；`min-height: 0` 让左右各自滚动
- **目录折叠是三态**（`overrides: Map<key, boolean>`）：没点过 ⇒ 看它是不是**当前文档
  所在的目录**（默认展开，方便定位）；点过 ⇒ **听用户的**（当前目录也能收起）。
  换文档时清掉新位置那一条覆盖，让它重新按「当前目录」展开
  —— 早期写成「集合 or 当前目录」，那个 `or` 让当前目录永远收不起来
- **正文**走共享的 `components/Markdown.tsx`（`react-markdown` + `remark-gfm`）：
  - `internalPrefix="/manual"` 的链接用 `<Link>`（SPA 跳转，不整页刷新），其余外链新标签
  - `mermaid` 开关：` ```mermaid ` 代码块渲染成 SVG（见下）
- **搜索**：debounce 200ms，命中时**整个左树被替换**成结果列表，清空输入回到树
- **右栏大纲可点击跳转**（`jumpTo`）：
  - 点了 `scrollIntoView({ behavior: "smooth" })`，`scroll-margin-top` 让目标不贴边
  - **跳转期间有 1.5s 保护窗口**（`jumpLock`）：不做滚动高亮改判，否则文末那节
    「顶不到最上面」会被立刻改判成前一节，看起来像没点中；用户一动滚轮就解锁
  - **防内容变高**：mermaid 图是异步渲染的，会在平滑滚动途中把正文撑高、导致
    「少滚一截」。锁定期内用 `ResizeObserver` 盯住正文，把目标重新钉回顶部
  - 滚动高亮（scroll spy）：正文里最后一个越过顶部的标题 = 当前节；**滚到底时
    直接认最后一节**（文末没有足够内容让它顶到最上面）
  - 正文末尾留 55vh 空白，弱化「最后一节顶不上去」的观感
  - 带 `#锚点` 进来（`[[文档#小节]]` 转出来的链接）会在 id 生成后自动定位

### mermaid 图

文档里的 ```` ```mermaid ```` 块（例：[[Sec-Gofer-Agent架构]] 的分层架构图）由
`components/Mermaid.tsx` 渲染：

- **动态 `import("mermaid")`**：mermaid 本体 680KB（gz 167KB），只有真遇到图才加载，
  独立 chunk；没图的文档不付这个代价
- `securityLevel: "strict"`：文档内容当纯文本，标签里写 HTML 不会执行
- `themeVariables` 对齐应用的亮色配色（`--border` / `--accent-soft` 那一套），
  不用 mermaid 默认的紫绿
- **渲染失败不吞**：退回代码块 + 显示错误，方便发现文档里画错的图
- 聊天页暂不开 mermaid（流式输出每帧尝试渲染太贵），要开只需传 `mermaid` 属性

## 六、取舍与遗留

| 决策 | 理由 |
| --- | --- |
| 读文件不读 DB | 文档已在 git 里，双份真相必然漂移 |
| 服务端做解析 | 前端不打包 2MB md，也不用实现 front-matter/双链解析 |
| 宽松双链匹配 | 和 `check_docs.py` 一致：断链由脚本把关，运行时宁可多解析成功 |
| 只读、不出根目录 | 路径必须落在 `docs_root` 内且 `.md`，`../` 直接 404 |

**遗留**：

- 手册范围是全量 167 篇，没有「按角色/权限过滤」；front-matter 的 `所属模块`
  也还只是文本，没做成跳到源码/追踪页的入口
