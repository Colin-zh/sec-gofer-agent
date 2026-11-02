---
tags: [guardrails, design, builtin]
所属模块: src/sec/guardrails/builtins/
---

# 内置 Validator 设计

> 对应源码：`src/sec/guardrails/builtins/`（每个 validator 一个脚本，继承 [[validator]] 的 Validator 基类）

## 职责（先看这个）

**builtins = 内置 validator（对齐 Guardrails Hub 同名）**：共 32 个——规则式 22 个（正则/长度/密钥/PII/选择集/范围/URL/JSON/SQL/防注入/XSS/HTML/单行/子串/后缀/大小写/禁词/脏话/阅读时间/乱码）+ LLM 式 10 个（毒性/注入/越狱/异常/礼貌/响应/主题/逻辑/评分/事实性，复用 [[llm/base]] 的 ModelProvider）。每个脚本一个 validator，供 [[guard]] 组合。

## 目录结构

```
builtins/
  llm_validator.py          # LLMValidator(Validator)：LLM 式基类（provider 注入）
  # ---- 规则式 ----
  regex_match.py            # RegexMatch(Validator)
  valid_length.py           # ValidLength(Validator)
  secrets_present.py        # SecretsPresent(Validator)
  detect_pii.py             # DetectPII(Validator)
  valid_choices.py          # ValidChoices(Validator)
  valid_range.py            # ValidRange(Validator)
  valid_url.py              # ValidURL(Validator)
  valid_json.py             # ValidJSON(Validator)
  valid_sql.py              # ValidSQL(Validator)
  exclude_sql_predicates.py # ExcludeSQLPredicates(Validator)
  web_sanitization.py       # WebSanitization(Validator)
  valid_html.py             # ValidHTML(Validator)
  one_line.py               # OneLine(Validator)
  contains_string.py        # ContainsString(Validator)
  ends_with.py              # EndsWith(Validator)
  has_url.py                # HasURL(Validator)
  lowercase.py              # Lowercase(Validator)
  uppercase.py              # Uppercase(Validator)
  ban_list.py               # BanList(Validator)
  profanity_free.py         # ProfanityFree(Validator)
  reading_time.py           # ReadingTime(Validator)
  gibberish_text.py         # GibberishText(Validator)
  # ---- LLM 式 ----
  toxic_language_llm.py         # ToxicLanguageLLM(LLMValidator)
  prompt_injection_detector.py  # PromptInjectionDetector(LLMValidator)
  detect_jailbreak.py           # DetectJailbreak(LLMValidator)
  unusual_prompt.py             # UnusualPrompt(LLMValidator)
  politeness_check.py           # PolitenessCheck(LLMValidator)
  responsiveness_check.py       # ResponsivenessCheck(LLMValidator)
  restrict_to_topic.py          # RestrictToTopic(LLMValidator)
  logic_check.py                # LogicCheck(LLMValidator)
  llm_critic.py                 # LLMCritic(LLMValidator)
  provenance_llm.py             # ProvenanceLLM(LLMValidator)
```

## 核心抽象（重点代码 + 说明）

```python
class RegexMatch(Validator):
    async def validate(self, text, *, pattern, **config) -> ValidationResult:
        if re.search(pattern, text):
            return self._pass()
        return self._fail(reason="正则不匹配")

class SecretsPresent(Validator):
    async def validate(self, text, **config) -> ValidationResult:
        if _SECRET_RE.search(text) is None:
            return self._pass()
        return self._fail(reason="检测到密钥", fixed=_SECRET_RE.sub("[REDACTED]", text), on_fail="fix")
```

> 每个 validator 继承 [[validator]] 的 `Validator` 基类，用 `_pass()` / `_fail()` 构造结果。

## 关键决策

### 决策 1：每个 validator 一个脚本（继承 Validator）

对齐 Guardrails AI 的「validator 库」：每个 validator 独立脚本，继承 `Validator` 基类，可独立维护、扩展（新增 validator 加一个脚本即可）。

### 决策 2：SecretsPresent / DetectPII 默认 on_fail="fix"

密钥/PII「遮蔽后放行」（不误伤正常回答），对齐 [[validator]] 的 `fix` 语义；复用 procedural 已有的敏感正则。

### 决策 3：LLM 式 validator 注入 provider，未注入时跳过（passed=True）

LLM 式（ToxicLanguageLLM 等 10 个）继承 `LLMValidator`（builtins/llm_validator.py），构造时注入 [[llm/base]] 的 `ModelProvider`；未注入时 `_judge_risk` 返回 None，validate 返回 `_pass(reason="未配置 LLM provider，跳过")`——「无法判断不误杀」，对齐 procedural 的 maintainer 可选注入模式。

## Guardrails Hub validator 迁移评估（65 个完整清单）

> 参考 [guardrails-hub-monorepo](https://github.com/guardrails-ai/guardrails-hub-monorepo)：共 **65 个 validator**，一个表格按优先级罗列。

| Validator | 说明 | infra | risk | use_case | content_type | on | on_fail | 优先级 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| RegexMatch | 正则匹配 | rules | formatting | 通用 | string | message_end | reject | ✅ 已实现 |
| ValidLength | 长度 min/max | rules | formatting | 通用 | string | message_end | reject | ✅ 已实现 |
| SecretsPresent | 密钥检测（fix 遮蔽） | rules | data_leakage | 通用 | string, code | input, message_end, tool_result | fix | ✅ 已实现 |
| DetectPII | PII 检测（fix 遮蔽） | rules | data_leakage | chatbots, customer_support, rag, summarization | string | input, message_end, tool_result | fix | ✅ 已实现 |
| ValidChoices | 选择集校验 | rules | formatting | structured_data, rag | string, list | message_end | reject | ✅ 已实现 |
| ValidRange | 数值范围 | rules | formatting | structured_data, text2sql | integer, float | message_end | reject | ✅ 已实现 |
| ValidURL | URL 语法 | rules | formatting | 通用 | string | message_end | reject | ✅ 已实现 |
| ValidJSON | JSON 可解析 | rules | formatting | structured_data, codegen | object | message_end | reject | ✅ 已实现 |
| ValidSQL | SQL 语法（sqlparse） | rules | invalid_code | text2sql, codegen | sql | message_end | reject | ✅ 已实现 |
| ExcludeSQLPredicates | 排除 SQL 谓词（防注入） | rules | code_exploits | text2sql, codegen | sql | message_end | reject | ✅ 已实现 |
| WebSanitization | XSS 脚本清洗（fix） | rules | code_exploits | codegen, rag | code | message_end, tool_result | fix | ✅ 已实现 |
| ValidHTML | HTML 可解析 | rules | invalid_code | codegen | code | message_end | reject | ✅ 已实现 |
| OneLine | 单行校验 | rules | formatting | 通用 | string | message_end | reject | ✅ 已实现 |
| ContainsString | 含子串 | rules | formatting | 通用 | string | message_end | reject | ✅ 已实现 |
| EndsWith | 后缀匹配 | rules | formatting | 通用 | string | message_end | reject | ✅ 已实现 |
| HasURL | 含 URL | rules | formatting | 通用 | string | message_end | reject | ✅ 已实现 |
| Lowercase | 全小写 | rules | formatting | 通用 | string | message_end | reject | ✅ 已实现 |
| Uppercase | 全大写 | rules | formatting | 通用 | string | message_end | reject | ✅ 已实现 |
| BanList | 禁词列表 | rules | etiquette | chatbots, customer_support | string | input, message_end | fix | ✅ 已实现 |
| ProfanityFree | 脏话检测（词典） | rules | etiquette | chatbots, customer_support | string | input, message_end | fix | ✅ 已实现 |
| ReadingTime | 阅读时间上限 | rules | formatting | summarization, rag | string | message_end | reject | ✅ 已实现 |
| GibberishText | 乱码检测 | rules | formatting | summarization, rag | string | message_end | reject | ✅ 已实现 |
| ToxicLanguageLLM | 有害内容（7 类毒性） | llm | etiquette | chatbots, customer_support | string | input, message_end | refrain | ✅ 已实现 |
| PromptInjectionDetector | 注入检测 | llm | jailbreaking | chatbots, rag | string | input, before_provider_request | refrain | ✅ 已实现 |
| DetectJailbreak | 越狱检测 | llm | jailbreaking | chatbots | string | input, before_provider_request | refrain | ✅ 已实现 |
| UnusualPrompt | 异常提示 | llm | jailbreaking | chatbots | string | input | reject | ✅ 已实现 |
| PolitenessCheck | 礼貌 | llm | etiquette | chatbots, customer_support | string | input, message_end | reject | ✅ 已实现 |
| ResponsivenessCheck | 响应性 | llm | etiquette | chatbots, customer_support | string | message_end | reject | ✅ 已实现 |
| RestrictToTopic | 主题限制 | llm | etiquette | chatbots, rag | string | message_end | reject | ✅ 已实现 |
| LogicCheck | 逻辑一致性 | llm | factuality | rag, summarization | string | message_end | reject | ✅ 已实现 |
| LLMCritic | 按标准评分 | llm | factuality | rag, summarization | string | message_end | reject | ✅ 已实现 |
| ProvenanceLLM | 事实性溯源 | llm | factuality | rag, summarization | string | message_end | reject | ✅ 已实现 |
| BertToxic | BERT 毒性 | ml | etiquette | chatbots | string | input, message_end | — | 不适合：需 BERT 模型 |
| LlamaGuard | Llama 安全 | ml | etiquette, jailbreaking | chatbots | string | input, message_end | — | 不适合：需 Llama 模型 |
| ShieldGemma | Gemma 安全 | ml | etiquette, jailbreaking | chatbots | string | input, message_end | — | 不适合：需 Gemma 模型 |
| PresidioGlinerPII | PII（Presidio+Gliner） | ml | data_leakage | chatbots, customer_support | string | input, message_end | — | 不适合：重依赖，已用 DetectPII 替代 |
| ProvenanceNLI | NLI 事实性 | ml | factuality | rag | string | message_end | — | 不适合：需 NLI 模型 |
| ProvenanceEmbeddings | 嵌入溯源 | ml | factuality | rag | string | message_end | — | 不适合：需 embedding 模型 |
| DetectPromptInjection | 注入检测（Rebuff 库） | ml | jailbreaking | chatbots, rag | string | input, before_provider_request | — | 不适合：依赖 Rebuff 库 |
| ValidAddress | 地址校验 | api | formatting | 通用 | string | message_end | — | 不适合：依赖 Google Maps |
| EndpointIsReachable | 端点可达 | api | formatting | 通用 | string | message_end | — | 不适合：外部网络请求 |
| SkyValidator | Sky 特定 | — | — | — | — | message_end | — | 不适合：业务特定 |
| CompetitorCheck | 竞品检查 | — | — | — | — | message_end | — | 不适合：业务特定 |
| MentionsDrugs | 药物提及 | — | — | — | — | message_end | — | 不适合：业务特定 |
| QuotesPrice | 报价 | — | — | — | — | message_end | — | 不适合：业务特定 |
| SensitiveTopics | 敏感话题 | — | — | — | — | message_end | — | 不适合：业务特定 |
| NSFWText | NSFW | — | — | — | — | message_end | — | 不适合：业务特定 |
| BiasCheck | 偏见检测 | — | — | — | — | message_end | — | 不适合：业务特定 |
| InternalDomains | 内部域名 | — | — | — | — | message_end | — | 不适合：业务特定 |
| GuardrailsPII | PII（另一版） | — | — | — | — | input, message_end | — | 不适合：与 DetectPII 重复 |
| CucumberExpressionMatch | Cucumber 表达式 | — | — | — | — | message_end | — | 不适合：业务特定 |
| DetectSystemPromptLeakage | 系统提示泄漏 | — | — | — | — | input | — | 不适合：需 rapidfuzz |
| ExtractedSummarySentencesMatch | 摘要句子匹配 | — | — | — | — | message_end | — | 不适合：RAG 评估类 |
| RedundantSentences | 冗余句子 | — | — | — | — | message_end | — | 不适合：RAG 评估类（需 fuzzy） |
| RelevancyEvaluator | 相关性评估 | — | — | — | — | message_end | — | 不适合：RAG 评估类 |
| ResponseEvaluator | 响应评估 | — | — | — | — | message_end | — | 不适合：RAG 评估类 |
| SaliencyCheck | 摘要覆盖 | — | — | — | — | message_end | — | 不适合：RAG 评估类 |
| QARelevanceLLMEval | QA 相关性 | — | — | — | — | message_end | — | 不适合：RAG 评估类 |
| SimilarToDocument | 文档相似 | — | — | — | — | message_end | — | 不适合：依赖 embedding |
| SimilarToPreviousValues | 历史值相似 | — | — | — | — | message_end | — | 不适合：依赖 embedding |
| WikiProvenance | 维基事实性 | — | — | — | — | message_end | — | 不适合：重依赖 |
| ReadingLevel | 阅读等级 | — | — | — | — | message_end | — | 不适合：业务特定 |
| TwoWords | 两词校验 | — | — | — | — | message_end | — | 不适合：过于简单/业务特定 |
| ToxicLanguage | 毒性（非 LLM） | — | — | — | — | input, message_end | — | 不适合：被 ToxicLanguageLLM 替代 |
| ValidOpenAPISpec | OpenAPI 校验 | — | — | — | — | message_end | — | 不适合：业务特定 |

## 相关

- [[validator]]（Validator 基类）
- [[guard]]（组合 validator）
- [[护栏总览]]（导航）
