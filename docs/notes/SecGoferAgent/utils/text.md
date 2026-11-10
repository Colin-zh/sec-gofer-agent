---
tags: [utils, design]
所属模块: src/sec/utils/text.py
---

# 文本切分

> 对应源码：`src/sec/utils/text.py`。

## 职责（先看这个）

把长文本切成**不破坏语义**的块，供 knowledge 入库分块、episodic 索引复用。

```python
from sec.utils.text import split_text

split_text("第一段。第二句！\n\n第二段……", chunk_size=50)
# → ["第一段。第二句！", "第二段……"]
```

## 核心抽象（重点代码 + 说明）

```python
_SENTENCE_ENDS = "。．.！!？?；;…"

def split_text(text: str, chunk_size: int) -> list[str]: ...
```

切分策略（四步）：

1. **按 `\n\n` 切段落**
2. **段落内按句尾符号切句**（保留句尾符号）
3. **句子聚合到 `chunk_size`**——累加不超限，避免碎片化
4. **超长单句硬切**——无句号的代码/日志，按字符切

```
输入: "这是一句话。这是第二句话！还有很长很长的一段没有句号..."
      ↓ 按句尾切
      ["这是一句话。", "这是第二句话！", "还有很长..."]
      ↓ 聚合到 chunk_size
      ["这是一句话。这是第二句话！", "还有很长..."]
```

## 关键决策（含方案对比）

### 决策 1：段落 + 句子两级，而非固定窗口

| 方案 | 问题 |
| --- | --- |
| 固定字符窗口（每 512 字切一刀） | 会把句子/段落切成两半，语义断裂 |
| **段落 → 句子 → 聚合** | 块边界落在自然语义边界 |
| 按 token 切 | 需要 tokenizer 依赖，且不同模型不同 |

选两级切分：**零依赖，且块边界对 RAG 更友好**（检索命中后拼回的上下文更连贯）。

### 决策 2：超长单句硬切（兜底）

代码块、日志行常常整段无句号。没有兜底会导致：

- 一个 chunk 里塞 5000 字的代码
- 超过 embedding 模型上限，被截断丢失信息

### 决策 3：`chunk_size` 按字符而非 token

| 方案 | 问题 |
| --- | --- |
| 字符 | 中文/英文密度不同（1 汉字 ≈ 1.5 token，1 英文词 ≈ 1.3 token） |
| token | 需要 tokenizer；不同 embedding 模型不一致 |

选字符：**调用方按 embedding 模型上限折算**（如 `chunk_size = max_tokens * 1.2`），保持 `utils` 零依赖。

### 决策 4：不保留重叠（overlap）

很多 RAG 实现用 10–20% 重叠防止边界信息丢失。我们没做，理由：

- 重叠会让同一内容被索引多次，检索结果重复
- 需要时由调用方在 chunk 边界外自行处理

如果后续评估显示「边界信息丢失」是问题，再加 `overlap` 参数。

## 参考分析（只引开源框架）

| 框架 | 借鉴点 |
| --- | --- |
| **LangChain `RecursiveCharacterTextSplitter`** | 按分隔符优先级递归切分（段落 → 句子 → 词） |
| **LlamaIndex `SentenceSplitter`** | 句子级 + 重叠窗口 |
| **chonkie** | 轻量 chunker，支持 token/句/语义三种 |

## 对应实现

> `src/sec/utils/text.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 8 | `def split_text` | 段落 + 句子级切分。 |

## 相关

- [[cognition/knowledge/知识总览]]（入库分块）
- [[episodic]]（消息索引分块）
- [[通用函数总览]]（包 MOC）
