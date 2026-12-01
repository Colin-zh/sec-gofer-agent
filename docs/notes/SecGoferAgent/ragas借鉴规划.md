---
tags: [ragas, design, plan]
所属模块: src/sec/evaluation/
status: plan; 10 项借鉴的排序与设计（未实现）
---

# ragas 借鉴规划（10 项）

> 指标 / prompt 基础 / 数据模型 / judge 已对齐完成（见 [[evaluation/指标详解]]、[[prompt/提示词总览]]、[[evaluation/jev-judge]]）。
> 本文件规划**剩下 10 项值得借鉴的能力**，按「补可信度 → 补数据来源 → 补 RSI 搜索器」排序。

## 总览

| # | 能力 | 优先级 | 改动面 | 新增位置 | ragas 位置 |
| --- | --- | --- | --- | --- | --- |
| ⑦ | 列校验 / column_map | **P0** | 小 | `evaluation/validation.py` | `validation.py` |
| ⑧ | `train_test_split` | **P0** | 小 | `evaluation/sample.py`（`EvaluationDataset`） | `dataset.py` |
| ⑥ | 可复现 seed / 指标超时 | **P0** | 小 | `evaluation/runner.py` + `bounds.py` | `run_config.py` |
| ⑤ | LLM 缓存 | **P0** | 小 | `llm/cache.py` | `cache.py` |
| ① | Judge 校准 | **P1** | 中 | `evaluation/calibration.py` | `metrics/base.py::align/validate_alignment` |
| ④ | 动态 few-shot 检索 | **P1** | 中 | `prompt/fewshot.py` | `prompt/dynamic_few_shot.py` |
| ⑨ | headline 切分器（给现有 `split_text` 加标题锚点） | **P2** | 小 | `utils/text.py`（扩展）+ `Knowledge.ingest()` | `testset/transforms/splitters/headline.py` |
| ② | 合成测试集 | **P2** | 大 | `evaluation/synthesis/` | `testset/` |
| ③ | Prompt 优化 + Loss | **P3** | 大 | `rsi/optimize.py` | `optimizers/` + `losses.py` |
| ⑩ | per-model 成本表 | **P3** | 小 | `llm/pricing.py` | `cost.py` |

**原则**：
1. 每项都可**单独落地**，不阻塞彼此；除 ①↔④、②↔⑨ 有依赖外，其余正交。
2. 全部**纯新增**，不改现有指标/协议（除 `EvaluationDataset` 加方法、`evaluate()` 加参数）。
3. 只借**机制**，不借 ragas 的 LangChain/LlamaIndex 依赖、pydantic 数据模型、遥测上报。

---

## 实施状态

| # | 能力 | 状态 | 落点 |
| --- | --- | --- | --- |
| ⑦ | 列校验 / column_map | ✅ 已实现 | `evaluation/validation.py` |
| ⑧ | `train_test_split` | ✅ 已实现 | `EvaluationDataset.split` / `.from_rows` |
| ⑥ | 指标超时（seed 见 ⑧） | ✅ 已实现 | `evaluate(timeout_per_metric=…)` |
| ⑤ | LLM 缓存 | ✅ 已实现 | `llm/cache.py` |
| ④ | 动态 few-shot 检索 | ✅ 已实现 | `prompt/fewshot.py` + `SchemaPrompt.ato_string` |
| ① | Judge 校准 | ✅ 阶段 A（只验证） | `evaluation/calibration.py` |
| ⑨ | headline 切分器 | ⏸ 待排期 | `utils/text.py`（扩展） |
| ② | 合成测试集（**单跳**，按 A 方案） | ✅ 已实现 | `evaluation/synthesis.py` |
| ③ | Prompt 优化 + Loss | ✅ 已实现 | `rsi/optimize.py` |
| ⑩ | per-model 成本表 | ⏸ 待排期 | `llm/pricing.py` |

### 实现时的三处偏离（比原设计更保守）

1. **⑦ 不把「缺列」一律当错**：`Metric.optional_columns()` 内省 `ascore` 里声明为
   `X | None` 的列——`ExactMatch.ascore(reference: str | None, …)` 本来就会返回
   `skipped`，跑前拦它会把「指标按设计跳过」误报成配置错误。
2. **① 只做阶段 A（validate）**：`align`（把人工标签变 few-shot）需要每个指标
   暴露自己的 prompt 对象。**A 方案已补上这个缺口**——`Metric.prompts()` /
   `prompt_instructions()` / `set_instructions()` 用基类内省实现，派生类无需改。
   剩下的只是把 `ExampleStore` 接到 `SchemaPrompt.example_store`，按指标接入即可。
3. **⑥ 的 seed 不在 `evaluate()` 里**：`evaluate()` 目前没有任何随机源
   （`gather` 顺序确定、指标本身不抽样），加一个没人用的 `seed` 参数就是死代码。
   可复现性落在真正有随机的地方：`EvaluationDataset.split(seed=…)` /
   `Perturbation.seed` / 合成器的 `SynthesisConfig.seed`。
4. **② 只做单跳（A 方案）**：多跳需要实体关系图（ragas 的
   `KnowledgeGraph` + `relationship_builders`），留到单跳不够用时再做。
5. **③ 只变异 `instructions` 一个字段**：ragas 的优化器也只改指标 prompt，
   搜索空间天然窄，碰不到护栏 / `max_steps`。候选是 `dict[str, str]`（`{prompt 名:
   instruction}`），**每个子代只改一个 key**（ragas 是整组一起改）——归因更清楚。
   crossover 未实现（每对父代多一次 LLM 调用），后续需要再加。

### ragas 优化器怎么选的（③ 的依据）

- **变异对象**：指标自己的 prompt（`metric.get_prompts()`），**不是**被测 agent 的配置。
- **判据**：人工标注集上跑指标得 `y_pred`，`loss_fn(y_true, y_pred)` 作适应度。
- **两个 Loss**：`BinaryMetricLoss`（accuracy/f1，越大越好）/ `MSELoss`（越小越好）。
- **ragas 的 bug**：它用 `argmax(losses)` 选最优——对 `MSELoss` 方向是反的（会选出最差）。
  sec 用 `Loss.higher_is_better` + `best_index()` 统一裁决，并有回归测试。

---

# P0：便宜、先捡（1~2 天级）

## ⑦ 列校验 / column_map

### 借鉴点（ragas `validation.py`）
```python
validate_required_columns(dataset, metrics)   # 指标所需列 ⊆ 样本列
validate_supported_metrics(dataset, metrics)  # SingleTurn 指标 vs MultiTurn 样本
remap_column_names(dataset, column_map)       # {标准列: 用户列} 反向重命名
```

### 为什么
sec 现在靠 `_score()` 内省 `required_columns()` 从 `sample.to_dict()` 取值——**列缺失会静默传 `None`**，指标把它当「输入为空」返回 `status="error"`。问题是：这是**数据集配置错误**，不该伪装成「指标失败」。

### 落地方案
新增 `src/sec/evaluation/validation.py`：

```python
def validate_metrics(
    samples: Sequence[SingleTurnSample | MultiTurnSample],
    metrics: Sequence[Metric],
) -> None:
    """跑前校验：列齐 + 样本类型匹配。不合规抛 ValueError（含缺哪列/哪个指标）。"""

def remap_columns(sample: SingleTurnSample, mapping: dict[str, str]) -> SingleTurnSample:
    """用户自定义列名 → 标准列名，如 {"question": "user_input"}。"""
```

- 在 `evaluate()` / `run_sample()` 入口调用 `validate_metrics()`。
- 校验规则：
  - `metric.required_columns()` 的每个列名必须是样本的合法列（`SingleTurnSample` 字段集 / `MultiTurnSample` 字段集）。
  - 单轮指标不能塞进多轮样本（反之亦然）——按 `ascore` 签名含 `user_input: tuple` 还是 `str` 判定，或显式 `sample_type` 属性（见决策点）。

### 分期
- A：`validate_metrics`（列齐 + 类型匹配）；
- B：`column_map`（自定义列名映射）。

### 风险
样本类型判定不能靠签名字符串猜——建议给 `Metric` 加 `sample_type: Literal["single","multi"] | None = None`（`None` = 两者都支持），显式声明。

---

## ⑧ `EvaluationDataset.train_test_split`

### 借鉴点（ragas `DataTable.train_test_split`）
```python
dataset.train_test_split(test_size=0.2, random_state=42, stratify=...)
```

### 为什么
① 校准要拆 train/test；② 合成集要拆 train/dev/test 防泄漏。现在的 `EvaluationDataset` 没有拆分能力。

### 落地方案
给 `src/sec/evaluation/sample.py::EvaluationDataset` 加：

```python
def split(
    self,
    test_size: float = 0.2,
    *,
    seed: int = 42,
    stratify_key: str | None = None,   # 按 metadata 的某个 key 分层
) -> tuple[EvaluationDataset, EvaluationDataset]:
```

- 实现：`random.Random(seed).sample`；分层按 `sample.metadata[stratify_key]` 分组（可选）。
- **不引入** ragas 的 `DataTable` / `backends` 抽象（sec 有自己的 `storage/`，frozen dataclass 够用）。

### 分期
- A：随机拆分 + seed；B：分层拆分。

### 风险
合成集拆分必须在**生成后、进回归集前**做，否则调参泄漏。

---

## ⑥ 可复现 seed / 指标超时

### 借鉴点（ragas `RunConfig`）
```python
RunConfig(timeout=180, max_retries=10, max_wait=60, max_workers=16,
          exception_types=(Exception,), seed=42)  # + np.random.default_rng(seed)
```

### 为什么
- **评估必须可复现**：LLM 有温度、合成有抽样、扰动有随机顺序——没有 seed，两次跑结果不可比，`diff` 就失去意义。
- **单指标可能挂死**：judge 卡住会拖死整批。

### 落地方案
- `EvalConfig`（[[rsi/bounds]]，已声明 sampling/confidence/perturbation）补 `seed: int = 42`；`evaluate()` 用它初始化一个 `random.Random` / `numpy` Generator，传给需要抽样的地方（扰动、合成、拆分）。
- `evaluate(..., timeout_per_metric: float | None = None)`：`_score()` 里
  ```python
  await asyncio.wait_for(metric.ascore(**cols), timeout=timeout_per_metric)
  ```
  超时 → `status="error"`（不是 `skipped`）。

### 分期
- A：`seed` 贯穿（便宜，先做）；B：`timeout_per_metric`。

### 风险
超时设太短会把慢但正常的 judge（如双判官 Jev）判成 error；默认 `None`（不限），按需开。

---

## ⑤ LLM 缓存

### 借鉴点（ragas `cache.py`）
```python
class CacheInterface(ABC): get/set/has_key
class DiskCacheBackend(CacheInterface)          # 落盘 JSON
def cacher(cache_backend): ...                  # hash(func + args) 命中即返回
```

### 为什么
评估/合成会**重复打同一个 LLM**（同一批 case 反复跑、judge 同 prompt、校准集复用）。缓存能省掉大头成本，也让「同输入同输出」可复现。

### 落地方案
新增 `src/sec/llm/cache.py`：

```python
class CacheBackend(Protocol):
    def get(self, key: str) -> Any | None: ...
    def set(self, key: str, value: Any) -> None: ...

class DiskCacheBackend:      # <dir>/<sha256[:2]>/<sha256>.json
class InMemoryCacheBackend:  # dict

def cache_key(model: str, messages, tools, options) -> str:
    """sha256(model + 序列化(messages) + 序列化(tools) + 序列化(options))。"""

def cached(backend: CacheBackend): ...  # 装饰 provider.complete / judge 调用
```

- 开关：`Settings.llm_cache_dir`（可选）；默认**关**（生产避免陈旧）。
- **key 必须含 prompt 版本**，否则改了 prompt 还命中旧缓存 → 评估假绿。

### 分期
- A：`DiskCacheBackend` + `cached`（离线评估用）；B：命中率/节省成本统计。

### 风险
陈旧缓存 + 跨模型串味（key 要含 model 全名）；评估时要能「强制绕过缓存」。

---

# P1：补「评估可信度」（最有价值）

## ① Judge 校准

### 借鉴点（ragas `metrics/base.py::SimpleLLMMetric`）
```python
metric.align_and_validate(dataset, embedding_model, llm, test_size=0.2, random_state=42)
  = dataset.train_test_split(...)          # 拆 train/test
  → metric.align(train, embedding_model)   # 标注样本 → dynamic few-shot
  → metric.validate_alignment(llm, test)   # 跑测试集，算 κ / 一致率

# validate_alignment 返回 {correlation, agreement_rate, df}
# correlation: cohen_kappa（discrete）/ pearson（numeric）（metrics/discrete.py、numeric.py）
```

### 为什么（这是当前最大的缺口）
sec 现在只会「出分」，**从不回答「judge 准不准」**。LLM judge 不是事实真值——不知道它和人工标签的一致度，分数就没有解释力。review 里 P1 明确说「建立 judge 校准集」。

### 落地方案
新增 `src/sec/evaluation/calibration.py`：

```python
@dataclass(frozen=True, slots=True)
class CalibrationSample:
    sample: SingleTurnSample            # 输入（user_input 等）
    gold_value: float                   # 人工标签（0~1 或 rubric 分）
    gold_reason: str = ""
    annotator: str = ""

@dataclass(frozen=True, slots=True)
class CalibrationReport:
    metric: str
    n: int
    correlation: float                  # discrete→Cohen's κ / numeric→Pearson
    agreement_rate: float               # 与 gold 完全一致的比例
    confusion: dict[tuple[float, float], int]  # (gold, pred) → 计数
    passed: bool                        # κ >= kappa_threshold

async def calibrate(
    metric: Metric,
    gold: Sequence[CalibrationSample],
    *,
    embedder: "Embedder | None" = None,
    test_size: float = 0.2,
    seed: int = 42,
    kappa_threshold: float = 0.6,       # Landis & Koch：「好」
) -> CalibrationReport:
    train, test = split(gold, test_size, seed)
    if embedder is not None:
        metric = align(metric, train, embedder)   # ← 依赖 ④
    preds = [await metric.ascore(...) for test]
    return CalibrationReport(...)
```

- **`align` 依赖 ④**：把 train 的标注样本做成 dynamic few-shot（embedding 检索最相似示例塞进 prompt）。没有 ④ 时，`calibrate` 只做 `validate_alignment`（不注入示例）。
- κ 分级（Landis & Koch）：<0.4 差 / 0.4–0.6 中 / 0.6–0.8 好 / >0.8 优。
- 落在报告：`EvaluationReport` 加 `calibrations: tuple[CalibrationReport, ...]`，`render()` 展示「judge 可信度」。

### 分期
- **A**：`calibrate` 的「只验证」版（不依赖 ④）——先能量化「judge 和人工差多少」；
- **B**：接 `align`（依赖 ④），把标注变成 few-shot 提升一致度。

### 风险
- 人工标注成本 → 先做**小样本分层校准**（每类 20~30 条），不要全量。
- 校准集必须与回归集**分离**（否则既当考卷又当答案）。
- κ 对「稀有类别」会低估 → 同时看 confusion 和 per-value 召回。

---

## ④ 动态 few-shot 检索

### 借鉴点（ragas `prompt/dynamic_few_shot.py` + `few_shot_pydantic_prompt.py`）
```python
class SimpleExampleStore(ABC): add_example / get_examples
class SimpleInMemoryExampleStore(SimpleExampleStore):  # embedding 最近邻 + threshold
class DynamicFewShotPrompt(Prompt):                    # format 时按相似度插 top_k 示例
class FewShotPydanticPrompt(PydanticPrompt): ExampleStore 可插拔
```

### 为什么
静态 few-shot 只能写死几个例子；**按当前输入检索最相似的示例**能显著提升 judge 稳定性。也是 ① 的 `align` 的执行底座。

### 落地方案
新增 `src/sec/prompt/fewshot.py`：

```python
class ExampleStore(Protocol):
    def add_example(self, inp: Any, out: Any) -> None: ...
    async def get_nearest(self, query: Any, *, k: int = 3, threshold: float = 0.7) -> list[tuple[Any, Any]]: ...

class EmbeddingExampleStore:      # 需要 Embedder
    def __init__(self, embedder: Embedder) -> None: ...
```

- 扩展 `SchemaPrompt`：可选 `example_store`；`to_string(data)` 时
  - 静态 `examples` 与动态 top-k 合并（动态优先、去重）；
  - 相似度 < `threshold` 不注入（避免塞不相关示例）。
- 与 ① 联动：`align` 把标注样本 `add_example` 进 store。

### 分期
- A：`EmbeddingExampleStore` + `SchemaPrompt` 动态示例；
- B：接 ① 的 `align`。

### 风险
示例会撑大 prompt（每例几百 token）→ 必须 `k` 小（默认 3）+ `clip`；示例里若含敏感数据，注入前要脱敏。

---

# P2：补「数据来源」

## ⑨ headline 切分器

### 借鉴点（ragas `testset/transforms/splitters/headline.py`）

**它是「标题锚点 + token 预算」切分器，不是 Markdown 解析器。**

```text
node.properties["page_content"]   ← 原文
node.properties["headlines"]      ← 标题列表（LLM 抽的 / 调用方给的）
        ↓ HeadlineSplitter.split(node)
   CHUNK 节点 × N + (child / next) 关系
```

- 标题**不由它自己解析**：上游 `HeadlinesExtractor`（LLM，prompt 是「抽出能把文本切成独立小节的重要标题，关注 L2/L3」）或调用方传入。所以 Markdown 只是**一种来源**——PDF / 网页 / 纯文本靠 LLM 抽标题也能用。
- 算法三步：
  1. 整篇 `< min_tokens`（默认 300）→ 不切，原样返回；
  2. 逐标题 `text.find(headline)` 定位 → 得到切分边界并切片；
  3. `adjust_chunks` 修预算：块 `> max_tokens`（1000）按**词数比例**近似硬拆；块 `< min_tokens` **向后累积合并**，攒够才吐。
- 关系：`child`（文档→块，溯源）+ `next`（块 i→i+1，**原文顺序链**）。`next` 是多跳合成与上下文扩展检索的地基。

**两个参数的含义**：`min_tokens` = 防碎片（避免「一个标题 + 一行正文」的垃圾块）；`max_tokens` = 防撑爆上下文。token 用 **tiktoken**（`cl100k_base`）数，不是字符数。

### 为什么（修正：sec 已有切分，缺的只是标题锚点）

sec **已经有 chunking 函数**，不是空白：

```python
# src/sec/cognition/knowledge/api.py:98  Knowledge.ingest()
chunks = split_text(document.text, chunk_size)   # chunk_size=800

# src/sec/utils/text.py:48  split_text()
#   按 \n\n 切段落 → 段落内按 。．.！!？?；;… 切句
#   → 句子聚合到 chunk_size（不切断句子）→ 超长单句字符硬切兜底
```

也就是说，ragas 那套的「**预算 + 不切句子 + 小段合并**」sec 已经有了（用 chars 不用 tokens）。**唯独缺「标题锚点」**。

所以 ⑨ 不是「从零造切分器」，而是「**给现有 `split_text` 加一层标题边界**」：

| | 现状 | 加标题锚点后 |
| --- | --- | --- |
| 边界 | 段落 + 句子 | 段落 + 句子 + **标题** |
| 块大小 | `chunk_size=800` chars | 同 + `min_chars` 合并 |
| `locator` | `chunk-0` / `chunk-1` | `h:Detailed Analysis/Specialized Techniques#2` |

### 两个用途不要混用

| | ragas 的用途（合成） | sec 的用途（检索） |
| --- | --- | --- |
| 目的 | 给 LLM 读懂一小节，好出题 | 精准命中 |
| 块大小 | 300–1000 **tokens**（大） | 800 **chars**（中） |
| 产物 | CHUNK 节点 + `next` 链 | `KnowledgeChunk` + `content_hash` |
| 幂等要求 | 无 | **必须** |

→ 共用 `Splitter` **协议**，两套**配置**；不要塞同一个实例。

### 落地方案

**扩展现有函数，不新增模块**（`src/sec/utils/text.py`）：

```python
def split_by_headings(
    text: str,
    headings: Sequence[str],
    *,
    max_chars: int = 800,
    min_chars: int = 200,     # 小段向后合并，避免「标题 + 一行正文」的碎片
) -> list[tuple[str, tuple[str, ...]]]:
    """返回 (chunk_text, heading_path)。内部复用 _split_sentences 做块内聚合。

    归一化匹配：re.sub(r"\s+", "", h).lower() 后定位；找不到→回退段落边界
    （绝不静默少切）。heading_path 从命中的标题层级栈推导。
    """
```

调用侧（`Knowledge.ingest()`）：

```python
async def ingest(
    self, document: Document, *, chunk_size: int = 800,
    headings: Sequence[str] | None = None,   # ← 新增，不传则行为不变
) -> int: ...
```

- `headings` 不传 → 走原 `split_text`，**完全向后兼容**。
- `locator` 从 `chunk-{i}` 升级为 `h:{'/'.join(heading_path)}#{i}`（仍可退回纯序号）。
- 与 ② 共用同一 `split_by_headings`（合成集与知识录入切法一致）。

**在 `split_text` 之上的增量**：

| ragas 的做法 | 问题 | sec 改法 |
| --- | --- | --- |
| `text.find(headline)` | 标题与原文不完全一致（空格/大小写/标点）→ `-1` → **静默跳过**，退化成少切 | **归一化匹配** + 段落边界回退 |
| 超长块按**词数比例**拆 | 近似，可能仍超 | 复用 `split_text` 的句级切 + 预算合并 |
| 依赖 **tiktoken** | 中英混排字符↔token 比例差很大 | 沿用 `chars`（不引新依赖） |
| 只存 flat `headlines` | 无法按章节过滤/展示 | `heading_path` 落进 `locator` |

### ⚠️ 工程后果：改切分器 = 全量重嵌入

`content_hash = sha256(chunk.text)`（`ingestion.py:14`）。切分结果一变 → **所有 hash 变** → 幂等去重失效 → 整库重嵌 + 重建索引。

所以切分策略必须**版本化**：要么把 `splitter_version` 编进 hash（`sha256(version + text)`），要么在 `Document.version` 上体现并重导入时先 `archive_document`。否则升级切分器会**静默产生一库新旧混杂的块**。

### 分期
- A：`split_by_headings` + `Knowledge.ingest(headings=...)`（向后兼容）；
- B：内置 LLM 标题抽取（可选）；
- C：语义切分（embedding 边界检测，可选）。

### 风险
- 切分粒度直接影响检索与合成质量——要有「按 chunk 大小 / 命中率」的回归对比（`docs/tutorials/tutorial/demos/09` 的检索指标）。
- 中文标题常无 `#` 前缀且层级靠缩进/编号表达，headings 抽取要单独适配。
- **切分器版本必须进 hash**（见上），否则升级即脏库。

---

## ② 合成测试集

### 借鉴点（ragas `testset/`，4908 行）
```text
Documents
  → KnowledgeGraph（Node=chunk/entity，Relationship=关系）
  → Transforms（splitters / extractors(regex·llm·embedding) / relationship_builders / filters）
  → Synthesizers（SingleHopSpecific / MultiHopAbstract / MultiHopSpecific）
  → Testset(TestsetSample = SingleTurn/MultiTurnSample + synthesizer_name)
```

API：`TestsetGenerator.from_langchain(llm, embed).generate_with_langchain_docs(docs, testset_size, query_distribution=...)`。

### 为什么
sec 现在数据集只能**手写 `Case`**——这正是「回归集从哪来」的瓶颈。

### 落地方案
新增 `src/sec/evaluation/synthesis/`：

```text
synthesis/
├── graph.py          # KnowledgeGraph / Node / Relationship
├── transforms.py     # Transform 协议 + 复用 ⑨ Splitter + 实体抽取 + 关系构建
├── synthesizers.py   # Synthesizer 协议 + SingleHop / MultiHop
└── generator.py      # TestsetGenerator.from_documents(...).generate(size, distribution)
```

产出：`SingleTurnSample`（`user_input` + `reference` + `reference_contexts`），`metadata` 至少含：
```python
{"synthesized": True, "synthesizer": "single_hop", "source_chunk_ids": [...], "generator_model": "..."}
```

**硬约束**（review P3）：
- 只生成**候选**，不进回归集；人工/确定性核验后才纳入。
- 标注来源与生成模型版本（可追溯）。
- train/dev/test 分离，防「针对测试答案调优」。

### 分期
- **A（最小版）**：单跳——chunk →（LLM 出 question + reference），不做 KnowledgeGraph；
- **B**：知识图谱 + 多跳（entity 关联两段 chunk 生成多跳问题）；
- **C**：persona / 场景分布（可选，按需）。

### 风险
- LLM 合成的 reference 可能是**错的**（幻觉）→ 必须人工核验，或至少用 `Faithfulness`/`AnswerCorrectness` 过滤。
- 成本：`testset_size × 每样本生成调用` 不便宜 → 先用小规模 + 缓存（⑤）。

---

# P3：补「RSI 搜索器」

## ③ Prompt 优化 + Loss

### 借鉴点（ragas `optimizers/` + `losses.py`）
```python
class Optimizer(ABC): optimize(...)
class GeneticOptimizer(Optimizer):   # initialize_population / crossover / feedback_mutation
                                     # evaluate_candidate / evaluate_fitness
class DSPyOptimizer(Optimizer):      # 接 DSPy 做 instruction tuning

class Loss(ABC): __call__(predicted, actual) -> float
class MSELoss(Loss):                 # numeric
class BinaryMetricLoss(Loss):        # accuracy / f1（discrete）
```

### 为什么
这是 RSI 里「**怎么改 prompt**」那一环。sec 的 `HarnessBounds`（[[rsi/bounds]]）已就位——正好当「受约束的搜索器」的落地场景。

### 落地方案
新增 `src/sec/rsi/optimize.py`：

```text
optimize/
├── loss.py     # Loss 协议 + MSELoss + BinaryMetricLoss（可插拔评估函数）
├── base.py     # Optimizer 协议：optimize(spec, train, bounds) -> Candidate
└── genetic.py  # 最小遗传搜索：候选 instruction 集合 → 评估 → 选择/变异
```

**硬约束**：
- 搜索**只能动 `HarnessBounds.mutable` 字段**；碰到 `pinned` / `MetaBounds`（护栏、指标阈值、数据集）直接拒绝（`check_diff` 已有三态）。
- 每次只改**一类字段**（归因清晰）。
- 采纳判据用 `ReportDiff.accepted`（有改善且无回退）。

### 分期
- **A**：`loss.py`（先只把「评估函数」抽象出来，供校准/优化共用）；
- **B**：`genetic.py` 最小版——只对 `instructions` 一个字符串做变异/选择；
- **C**：DSPy（不引入依赖，若要用走可选 extra）。

### 风险
**Reward hacking**：不放 `bounds` 就会「放松护栏 / 抬高 max_steps / 换最强模型」。这是为什么 `bounds` 必须先于本项落地——顺序是硬约束。

---

## ⑩ per-model 成本表

### 借鉴点（ragas `cost.py`）
```python
class TokenUsage(BaseModel):          # input/output tokens + __add__
    def cost(per_in, per_out) -> float
get_token_usage_for_openai / anthropic / bedrock / azure_ai
```

### 为什么
sec 有 `CostProfile`（6 维）和 `Usage.cost_usd`，但**若 provider 不返回 cost，就是 `None`**——成本画像会缺一维。

### 落地方案
新增 `src/sec/llm/pricing.py`：

```python
PRICING: dict[str, tuple[float, float]] = {   # model 前缀 → (每 in-token, 每 out-token)
    "gpt-4o": (2.5e-6, 10e-6),
    "claude-sonnet": (3e-6, 15e-6),
    ...
}

def estimate_cost(model: str, usage: Usage) -> float | None:
    """provider 未给 cost_usd 时兜底估算；查不到返回 None（不假装 0）。"""
```

- 单价表**可被 `Settings` 覆盖**（单价会变）。
- 报告里区分「provider 实测 cost」与「估算 cost」。

### 分期
- A：静态单价表 + `estimate_cost` 兜底；B：从 provider 响应解析（provider 支持时）。

### 风险
单价过时 → 必须标「估算」；不同 provider 的 token 计数口径不同（cache token 算不算）。

---

# 不建议抄（保持立场）

| 不抄 | 原因 |
| --- | --- |
| `_analytics.py` 遥测上报 | sec 不做匿名上报 |
| `experiment.py` 的 **Git 自动提交** | 违反「无明确授权不 commit」 |
| `evaluate()` 的 **NaN 异常处理** | 会把「judge 挂了」混成质量退化；sec 用 `status="error"` |
| `integrations/` / `llms/adapters` / `embeddings/` 的框架包装 | sec 已有 `ModelProvider` / `Embedder`，引入是负债 |
| pydantic 大而全数据模型 | sec 已定 frozen dataclass |
| `testset` 的 persona / graph_queries 全量 | 先用最小单跳，避免过度设计 |

# 路线图

```text
P0（便宜先捡，1~2 天）
  ⑦ 列校验 → ⑧ split → ⑥ seed → ⑤ 缓存

P1（评估可信度，最高价值）
  ① 校准（A: validate_alignment）→ ④ few-shot → ① 校准（B: align）

P2（数据来源）
  ⑨ headline splitter → ② 合成（A: 单跳 → B: 多跳）

P3（RSI）
  ③ Loss → ③ genetic（必须晚于 bounds）→ ⑩ pricing
```

# 验收标准

| # | 做完的标志 |
| --- | --- |
| ⑦ | 缺列/类型不匹配 → `evaluate()` 开头抛清晰 `ValueError`；有对应测试 |
| ⑧ | `EvaluationDataset.split(0.2, seed=42)` 两次结果一致；分层可用 |
| ⑥ | 固定 seed 两次评估 report 完全一致；超时样本标 `error` 不挂整批 |
| ⑤ | 同输入第二次命中缓存（日志可见）；改 prompt 后不命中 |
| ① | 给一个 judge 出 `CalibrationReport`（κ + agreement + confusion）；κ 分级可读 |
| ④ | `SchemaPrompt` 能按输入动态注入 ≤3 条相似示例；不相似不注入 |
| ⑨ | `split_by_headings` 能把长文切成 `(text, heading_path)`；小段合并；标题找不到时回退到段落边界而非静默少切；不传 headings 时 `ingest` 行为不变 |
| ② | 给一批文档出 N 条 `SingleTurnSample` 候选，`metadata` 可追溯，且明确「候选未核验」 |
| ③ | 能在 `bounds.mutable` 内对 `instructions` 做变异搜索，产出 `Candidate` + `ReportDiff` |
| ⑩ | provider 无 cost 时能估算；报告区分「实测/估算」 |

# 相关

- [[evaluation/评估总览]]（MOC）
- [[evaluation/指标速查]]（已对齐的指标索引）
- [[evaluation/指标详解]]（已对齐指标的计算逻辑）
- [[evaluation/jev-judge]]（judge 后端）
- [[rsi/bounds]]（③ 的前置硬约束）
- [[evaluation/report]]（`diff` / `Candidate`）
- [[evaluation/cost]]（⑩ 的落点）
- [[prompt/提示词总览]]（④ 的落点）
- [[llm/模型总览]]（⑤⑥⑩ 的落点）
- [[cognition/knowledge/知识总览]]（⑨ 的落点）
