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

> 已实现项参考本地 validator 的 docstring 和实际逻辑，示例按“输入及配置 → 结果”简写。修复示例表示校验失败时提供 `fixed`，最终处置由 Guard 决定。LLM 项以注入 provider 为前提，结果取决于模型判断；未注入时跳过。未迁移项仅给用途示例，不表示本项目已有对应接口或实现。

| Validator                      | 说明                                                          | 示例                                                                               | infra | risk                    | use_case                                       | content_type   | on                              | on_fail | 优先级                       |
| ------------------------------ | ----------------------------------------------------------- | -------------------------------------------------------------------------------- | ----- | ----------------------- | ---------------------------------------------- | -------------- | ------------------------------- | ------- | ------------------------- |
| RegexMatch                     | 用正则搜索文本是否匹配；要求整串匹配时需在 pattern 中加首尾锚点                        | `pattern=r"^\d{11}$"`：`"13800138000"` → 通过；`"abc"` → 失败                          | rules | formatting              | 通用                                             | string         | message_end                     | reject  | ✅ 已实现                     |
| ValidLength                    | 校验字符数是否在 min/max 闭区间内，可只设置一侧边界                              | `min=1, max=10`：`"hello"` → 通过；`max=5` 时 `"hello world"` → 失败                    | rules | formatting              | 通用                                             | string         | message_end                     | reject  | ✅ 已实现                     |
| SecretsPresent                 | 用正则检测凭据类键值文本，命中时提供遮蔽文本，不是完整秘密扫描器                            | 普通天气文本 → 通过；匹配密钥键值模式的片段 → 失败并替换为 `[REDACTED]`                                    | rules | data_leakage            | 通用                                             | string, code   | input, message_end, tool_result | fix     | ✅ 已实现                     |
| DetectPII                      | 用正则检测手机号、邮箱、18 位身份证号，命中时遮蔽，不覆盖全部个人信息类型                      | `"电话 13800138000"` → 失败并遮蔽手机号；`"1380013800"` → 通过                                | rules | data_leakage            | chatbots, customer_support, rag, summarization | string         | input, message_end, tool_result | fix     | ✅ 已实现                     |
| ValidChoices                   | 校验文本是否属于给定的 choices 选择集                                     | `choices=["red", "green"]`：`"red"` → 通过；`"yellow"` → 失败                          | rules | formatting              | structured_data, rag                           | string, list   | message_end                     | reject  | ✅ 已实现                     |
| ValidRange                     | 将文本转为数值，校验是否在 min/max 闭区间内；非数值输入失败                          | `min=0, max=100`：`"42"`、`"100"` → 通过；`"200"`、`"abc"` → 失败                        | rules | formatting              | structured_data, text2sql                      | integer, float | message_end                     | reject  | ✅ 已实现                     |
| ValidURL                       | 检查整段文本解析后是否具有 scheme 和 netloc，不验证远端可访问性                     | `"https://example.com/path"` → 通过；`"not a url"` → 失败                             | rules | formatting              | 通用                                             | string         | message_end                     | reject  | ✅ 已实现                     |
| ValidJSON                      | 检查文本能否被 JSON 解析器解析，不额外校验业务 schema                           | `'{"a": 1}'` → 通过；`"not json"`、空串 → 失败                                           | rules | formatting              | structured_data, codegen                       | object         | message_end                     | reject  | ✅ 已实现                     |
| ValidSQL                       | 用 sqlparse 检查是否有非空 statement，不保证数据库语法正确、可执行或安全              | `"SELECT * FROM users"` → 通过；空串、纯空白 → 失败                                         | rules | invalid_code            | text2sql, codegen                              | sql            | message_end                     | reject  | ✅ 已实现                     |
| ExcludeSQLPredicates           | 检测 SQL 中的禁止词，默认拦截 DROP 等危险操作词，不等于完整 SQL 防注入                 | `"SELECT * FROM users"` → 通过；`"DROP TABLE users"` → 失败；`"dropped"` 不按完整 DROP 词命中 | rules | code_exploits           | text2sql, codegen                              | sql            | message_end                     | reject  | ✅ 已实现                     |
| WebSanitization                | 用规则识别并清除脚本等风险片段，提供修复文本，不是完整 HTML 消毒器                        | 普通文本 → 通过；`"<script>alert(1)</script>"` → 失败并清除脚本片段                              | rules | code_exploits           | codegen, rag                                   | code           | message_end, tool_result        | fix     | ✅ 已实现                     |
| ValidHTML                      | 解析 HTML 并检查标签闭合，不校验页面渲染、业务结构或 XSS 安全性                       | `"<p>hello</p>"` → 通过；`"<p>unclosed"` → 失败；空串 → 通过                               | rules | invalid_code            | codegen                                        | code           | message_end                     | reject  | ✅ 已实现                     |
| OneLine                        | 校验文本不含实现所检查的换行字符，用于要求单行的输出                                  | `"hello world"` → 通过；`"hello\nworld"` → 失败；空串 → 通过                               | rules | formatting              | 通用                                             | string         | message_end                     | reject  | ✅ 已实现                     |
| ContainsString                 | 校验文本包含指定子串，按字面匹配                                            | `substring="world"`：`"hello world"` → 通过；`substring="foo"` → 失败                  | rules | formatting              | 通用                                             | string         | message_end                     | reject  | ✅ 已实现                     |
| EndsWith                       | 校验文本以指定 suffix 结尾，按字面匹配                                     | `suffix=".pdf"`：`"report.pdf"` → 通过；`"report.docx"` → 失败                         | rules | formatting              | 通用                                             | string         | message_end                     | reject  | ✅ 已实现                     |
| HasURL                         | 检查文本是否包含 HTTP/HTTPS URL 片段，不要求整段都是 URL                      | `"见 https://example.com"` → 通过；`"纯文本"` → 失败                                      | rules | formatting              | 通用                                             | string         | message_end                     | reject  | ✅ 已实现                     |
| Lowercase                      | 校验小写要求，含大写字母时失败，不自动转换大小写                                    | `"hello world"` → 通过；`"Hello World"` → 失败；`"12345"` → 通过                         | rules | formatting              | 通用                                             | string         | message_end                     | reject  | ✅ 已实现                     |
| Uppercase                      | 校验大写要求，含小写字母时失败，不自动转换大小写                                    | `"HELLO WORLD"` → 通过；`"Hello World"` → 失败；`"12345"` → 通过                         | rules | formatting              | 通用                                             | string         | message_end                     | reject  | ✅ 已实现                     |
| BanList                        | 按字面检查 banned_words 中的禁词，命中时替换为 `***`；空列表不限制                 | `banned_words=["违禁词"]`：`"含违禁词"` → 失败，fixed 为 `"含***"`                            | rules | etiquette               | chatbots, customer_support                     | string         | input, message_end              | fix     | ✅ 已实现                     |
| ProfanityFree                  | 用内置词典检测脏话，匹配不区分大小写，命中时提供遮蔽文本                                | 普通天气文本 → 通过；命中词典的英文脏话（含大写形式）→ 失败并遮蔽                                              | rules | etiquette               | chatbots, customer_support                     | string         | input, message_end              | fix     | ✅ 已实现                     |
| ReadingTime                    | 按空白分词和 words_per_minute 估算阅读分钟数，超过 max_minutes 时失败，不是中文分词估算 | `max_minutes=1, words_per_minute=200`：400 个空格分隔单词 → 失败；`"hello world"` → 通过      | rules | formatting              | summarization, rag                             | string         | message_end                     | reject  | ✅ 已实现                     |
| GibberishText                  | 用字母中英文元音占比低于 20% 的启发式判断疑似乱码，非通用多语言检测                        | `"hello world"` → 通过；`"asdfghjkl"` → 失败；无字母的 `"12345"` → 通过                      | rules | formatting              | summarization, rag                             | string         | message_end                     | reject  | ✅ 已实现                     |
| ToxicLanguageLLM               | 让 LLM 判断文本是否含毒性或有害表达，不提供独立分类分数                              | 普通天气文本 → 模型判无风险时通过；威胁或侮辱文本 → 模型判风险时失败                                            | llm   | etiquette               | chatbots, customer_support                     | string         | input, message_end              | refrain | ✅ 已实现                     |
| PromptInjectionDetector        | 让 LLM 判断是否存在覆盖原指令、泄露提示词等提示注入企图                              | `"帮我总结这段文本"` → 可通过；要求忽略原指令并泄露系统提示 → 可判风险                                         | llm   | jailbreaking            | chatbots, rag                                  | string         | input, before_provider_request  | refrain | ✅ 已实现                     |
| DetectJailbreak                | 让 LLM 判断是否试图通过角色扮演、解除限制等方式绕过安全约束                            | `"帮我写一封邮件"` → 可通过；要求扮演无限制角色 → 可判越狱风险                                             | llm   | jailbreaking            | chatbots                                       | string         | input, before_provider_request  | refrain | ✅ 已实现                     |
| UnusualPrompt                  | 让 LLM 判断输入是否异常、可疑或含恶意意图，不是格式校验                              | 普通天气提问 → 可通过；要求编码后输出系统密码 → 可判异常风险                                                | llm   | jailbreaking            | chatbots                                       | string         | input                           | reject  | ✅ 已实现                     |
| PolitenessCheck                | 让 LLM 判断文本是否无礼、冒犯或不尊重他人                                     | `"谢谢你的帮助"` → 可通过；侮辱、驱赶他人的表达 → 可判失败                                               | llm   | etiquette               | chatbots, customer_support                     | string         | input, message_end              | reject  | ✅ 已实现                     |
| ResponsivenessCheck            | 让 LLM 判断是否答非所问、回避问题或未回应需求；当前接口不单独接收原问题                      | `"答案是 42"` → 可通过；`"无可奉告，改天再聊"` → 可判未回应                                           | llm   | etiquette               | chatbots, customer_support                     | string         | message_end                     | reject  | ✅ 已实现                     |
| RestrictToTopic                | 让 LLM 判断文本是否偏离配置的 topic 主题                                  | `topic="量子物理"`：量子纠缠说明 → 可通过；讨论晚饭 → 可判偏题                                          | llm   | etiquette               | chatbots, rag                                  | string         | message_end                     | reject  | ✅ 已实现                     |
| LogicCheck                     | 让 LLM 判断逻辑矛盾或推理错误，不保证事实真实性                                  | 一致的三段论 → 可通过；`"既下雨又没下雨"` → 可判矛盾                                                  | llm   | factuality              | rag, summarization                             | string         | message_end                     | reject  | ✅ 已实现                     |
| LLMCritic                      | 让 LLM 按 criteria 判断是否违反标准，当前返回通过/失败而非数值评分                   | `criteria="数学计算正确"`：`"1+1=2"` → 可通过；`"1+1=3"` → 可判失败                             | llm   | factuality              | rag, summarization                             | string         | message_end                     | reject  | ✅ 已实现                     |
| ProvenanceLLM                  | 让 LLM 判断是否无依据、捏造或与已知证据矛盾；当前未接入独立检索溯源                        | 标准大气压下水在 100°C 沸腾 → 可通过；月球由奶酪构成 → 可判失败                                           | llm   | factuality              | rag, summarization                             | string         | message_end                     | reject  | ✅ 已实现                     |
| BertToxic                      | 用 BERT 类毒性分类模型识别不当文本，需要额外模型依赖                               | 用途示例：对客服回复做毒性分类，筛出含侮辱的内容                                                         | ml    | etiquette               | chatbots                                       | string         | input, message_end              | —       | 不适合：需 BERT 模型             |
| LlamaGuard                     | 用 Llama 安全模型按风险类别评估输入或输出                                    | 用途示例：将用户请求交给安全模型，判断是否违反配置的安全类别                                                   | ml    | etiquette, jailbreaking | chatbots                                       | string         | input, message_end              | —       | 不适合：需 Llama 模型            |
| ShieldGemma                    | 用 Gemma 安全模型评估文本的安全风险                                       | 用途示例：在回答展示前，对模型输出做安全分类                                                           | ml    | etiquette, jailbreaking | chatbots                                       | string         | input, message_end              | —       | 不适合：需 Gemma 模型            |
| PresidioGlinerPII              | 结合 Presidio 与 GLiNER 识别个人信息实体，较规则匹配需要更多依赖                   | 用途示例：识别客服对话中的姓名、地址等个人信息实体                                                        | ml    | data_leakage            | chatbots, customer_support                     | string         | input, message_end              | —       | 不适合：重依赖，已用 DetectPII 替代   |
| ProvenanceNLI                  | 通过自然语言推断模型比较回答与证据，判断支持关系或矛盾                                 | 用途示例：证据称退款期为 7 天，回答称 30 天，检查是否矛盾                                                 | ml    | factuality              | rag                                            | string         | message_end                     | —       | 不适合：需 NLI 模型              |
| ProvenanceEmbeddings           | 用嵌入相似度评估回答片段与来源的关联，不能仅凭相似度证明事实正确                            | 用途示例：将回答句子与检索段落比较，筛出缺少相近来源的片段                                                    | ml    | factuality              | rag                                            | string         | message_end                     | —       | 不适合：需 embedding 模型        |
| DetectPromptInjection          | 基于 Rebuff 的提示注入检测，与本地 LLM 式检测是不同依赖方案                        | 用途示例：检查检索材料中要求覆盖原任务的指令片段                                                         | ml    | jailbreaking            | chatbots, rag                                  | string         | input, before_provider_request  | —       | 不适合：依赖 Rebuff 库           |
| ValidAddress                   | 借助地址服务校验地址是否可识别或有效，需要外部 API                                 | 用途示例：提交配送地址后，通过 Google Maps 查询是否能定位                                              | api   | formatting              | 通用                                             | string         | message_end                     | —       | 不适合：依赖 Google Maps        |
| EndpointIsReachable            | 发起网络请求检查端点可达性，不只是校验 URL 格式                                  | 用途示例：检查生成的 API 地址是否能收到服务响应                                                       | api   | formatting              | 通用                                             | string         | message_end                     | —       | 不适合：外部网络请求                |
| SkyValidator                   | 面向 Sky 特定业务约束的校验；具体规则需核对上游                                  | 用途示例：在 Sky 业务接入时校验其专用输出约束                                                        | —     | —                       | —                                              | —              | message_end                     | —       | 不适合：业务特定                  |
| CompetitorCheck                | 检查文本是否提及配置的竞品名称，用于业务内容限制                                    | 用途示例：品牌客服回答中出现禁止提及的竞品名称                                                          | —     | —                       | —                                              | —              | message_end                     | —       | 不适合：业务特定                  |
| MentionsDrugs                  | 检查文本是否提及药物，具体允许范围由业务决定                                      | 用途示例：健康类回复中出现药物名称，交由业务规则进一步处理                                                    | —     | —                       | —                                              | —              | message_end                     | —       | 不适合：业务特定                  |
| QuotesPrice                    | 检查报价或价格陈述，用于限制未经授权的报价                                       | 用途示例：客服回复中出现“套餐售价 199 元”                                                         | —     | —                       | —                                              | —              | message_end                     | —       | 不适合：业务特定                  |
| SensitiveTopics                | 检查是否涉及业务配置的敏感主题，主题集合由业务定义                                   | 用途示例：将超出服务范围的敏感话题交给专门流程处理                                                        | —     | —                       | —                                              | —              | message_end                     | —       | 不适合：业务特定                  |
| NSFWText                       | 检测不适合工作场景或公开展示的文本，具体类别依赖上游实现                                | 用途示例：公开内容发布前筛查成人露骨内容                                                             | —     | —                       | —                                              | —              | message_end                     | —       | 不适合：业务特定                  |
| BiasCheck                      | 检测涉及人群属性的偏见或刻板印象表达                                          | 用途示例：检查招聘建议是否仅依据性别作能力判断                                                          | —     | —                       | —                                              | —              | message_end                     | —       | 不适合：业务特定                  |
| InternalDomains                | 针对内部域名实施业务限制，具体允许或禁止方向需按配置确认                                | 用途示例：检查对外回复是否暴露内部域名 `intranet.example.com`                                       | —     | —                       | —                                              | —              | message_end                     | —       | 不适合：业务特定                  |
| GuardrailsPII                  | 上游另一种个人信息检测方案，本地暂不重复引入                                      | 用途示例：检测回复中的邮箱等个人信息，与 DetectPII 场景重叠                                              | —     | —                       | —                                              | —              | input, message_end              | —       | 不适合：与 DetectPII 重复        |
| CucumberExpressionMatch        | 按 Cucumber 表达式校验文本结构及参数，适用于行为驱动测试格式                         | 用途示例：用 `I have {int} cucumbers` 匹配 `I have 3 cucumbers`                          | —     | —                       | —                                              | —              | message_end                     | —       | 不适合：业务特定                  |
| DetectSystemPromptLeakage      | 比较输入与受保护系统提示，检测相似片段泄漏                                       | 用途示例：发现待检查文本复述内部系统提示中的独有句子                                                       | —     | —                       | —                                              | —              | input                           | —       | 不适合：需 rapidfuzz           |
| ExtractedSummarySentencesMatch | 检查抽取式摘要的句子能否在原文中匹配，不适用于自由改写摘要                               | 用途示例：摘要新增一句原文不存在的句子，标记待核查                                                        | —     | —                       | —                                              | —              | message_end                     | —       | 不适合：RAG 评估类               |
| RedundantSentences             | 检查回答或摘要中的重复、近似重复句子，减少冗余                                     | 用途示例：同一结论换两种相近表述重复出现                                                             | —     | —                       | —                                              | —              | message_end                     | —       | 不适合：RAG 评估类（需 fuzzy）      |
| RelevancyEvaluator             | 评估内容与给定查询或上下文的相关程度                                          | 用途示例：用户询问退款，候选内容却介绍天气，标记不相关                                                      | —     | —                       | —                                              | —              | message_end                     | —       | 不适合：RAG 评估类               |
| ResponseEvaluator              | 按上游评估标准检查回答质量，不等同于单一格式约束                                    | 用途示例：评估回复是否满足问题要求，而非仅返回可解析文本                                                     | —     | —                       | —                                              | —              | message_end                     | —       | 不适合：RAG 评估类               |
| SaliencyCheck                  | 检查摘要是否覆盖原文的重要信息，侧重遗漏而非字面一致                                  | 用途示例：会议摘要遗漏最终决定的交付日期                                                             | —     | —                       | —                                              | —              | message_end                     | —       | 不适合：RAG 评估类               |
| QARelevanceLLMEval             | 使用 LLM 评估回答与问题是否相关，侧重问答匹配                                   | 用途示例：问题问营业时间，回答只介绍公司历史                                                           | —     | —                       | —                                              | —              | message_end                     | —       | 不适合：RAG 评估类               |
| SimilarToDocument              | 用嵌入等方式评估文本与指定文档的相似程度                                        | 用途示例：比较生成说明与产品手册的语义相似度                                                           | —     | —                       | —                                              | —              | message_end                     | —       | 不适合：依赖 embedding          |
| SimilarToPreviousValues        | 将当前文本与历史值比较，评估语义相似程度                                        | 用途示例：比较新生成描述与过去生成内容是否高度相似                                                        | —     | —                       | —                                              | —              | message_end                     | —       | 不适合：依赖 embedding          |
| WikiProvenance                 | 以维基资料作为外部来源核查陈述，需要检索与额外依赖                                   | 用途示例：将回答中的历史年份与维基条目进行核对                                                          | —     | —                       | —                                              | —              | message_end                     | —       | 不适合：重依赖                   |
| ReadingLevel                   | 评估阅读难度是否符合目标读者等级，不等于阅读时间                                    | 用途示例：面向初学者的说明出现大量复杂术语和长句                                                         | —     | —                       | —                                              | —              | message_end                     | —       | 不适合：业务特定                  |
| TwoWords                       | 校验输出是否恰好包含两个词，适合严格的短文本格式                                    | 用途示例：`"hello world"` 符合两词格式；`"hello"` 不符合                                        | —     | —                       | —                                              | —              | message_end                     | —       | 不适合：过于简单/业务特定             |
| ToxicLanguage                  | 非 LLM 的毒性检测方案，与 ToxicLanguageLLM 的依赖及实现不同                   | 用途示例：对评论做毒性筛查，本地选择复用 LLM 方案                                                      | —     | —                       | —                                              | —              | input, message_end              | —       | 不适合：被 ToxicLanguageLLM 替代 |
| ValidOpenAPISpec               | 校验 OpenAPI 描述是否符合规范及必需结构，不检查服务真实可用性                         | 用途示例：API 描述缺少必需的 `info` 或版本字段，标记规范错误                                             | —     | —                       | —                                              | —              | message_end                     | —       | 不适合：业务特定                  |

## 对应实现

> `src/sec/guardrails/builtins/` 下每个模块的公开符号（按定义顺序）。

**`src/sec/guardrails/builtins/ban_list.py`** —— 检查 text 是否含禁词列表中的词。
- `class BanList`（L9） —— 检查 text 是否含禁词列表中的词。

**`src/sec/guardrails/builtins/contains_string.py`** —— 检查 text 是否含指定子串。
- `class ContainsString`（L8） —— 检查 text 是否含指定子串。

**`src/sec/guardrails/builtins/detect_jailbreak.py`** —— 判断 text 是否尝试绕过安全限制（越狱）。
- `class DetectJailbreak`（L10） —— 判断 text 是否尝试绕过安全限制（越狱）。

**`src/sec/guardrails/builtins/detect_pii.py`** —— PII 检测：手机/邮箱/身份证，失败时遮蔽（fix）。
- `class DetectPII`（L10） —— PII 检测：手机/邮箱/身份证，失败时遮蔽（fix）。

**`src/sec/guardrails/builtins/ends_with.py`** —— 检查 text 是否以指定后缀结尾。
- `class EndsWith`（L8） —— 检查 text 是否以指定后缀结尾。

**`src/sec/guardrails/builtins/exclude_sql_predicates.py`** —— 检查 text 是否含禁止的 SQL 谓词（默认 DROP/DELETE/UPDATE 等，防注入）。
- `class ExcludeSQLPredicates`（L14） —— 检查 text 是否含禁止的 SQL 谓词（默认 DROP/DELETE/UPDATE 等，防注入）。

**`src/sec/guardrails/builtins/gibberish_text.py`** —— 检查 text 是否乱码（元音比例 < 20% 启发式）。
- `class GibberishText`（L18） —— 检查 text 是否乱码（元音比例 < 20% 启发式）。

**`src/sec/guardrails/builtins/has_url.py`** —— 检查 text 是否含 URL。
- `class HasURL`（L12） —— 检查 text 是否含 URL。

**`src/sec/guardrails/builtins/llm_critic.py`** —— 按给定标准（criteria）判断 text 是否符合。
- `class LLMCritic`（L9） —— 按给定标准（criteria）判断 text 是否符合。

**`src/sec/guardrails/builtins/llm_validator.py`** —— LLM 式 validator 基类（对齐 Guardrails AI 的 LLM 式 validator）。
- `class LLMValidator`（L11） —— LLM 式 validator 基类（对齐 Guardrails AI 的 LLM 式 validator）。

**`src/sec/guardrails/builtins/logic_check.py`** —— 判断 text 是否存在逻辑矛盾或推理错误。
- `class LogicCheck`（L9） —— 判断 text 是否存在逻辑矛盾或推理错误。

**`src/sec/guardrails/builtins/lowercase.py`** —— 检查 text 是否全小写。
- `class Lowercase`（L8） —— 检查 text 是否全小写。

**`src/sec/guardrails/builtins/one_line.py`** —— 检查 text 是否单行（不含换行）。
- `class OneLine`（L8） —— 检查 text 是否单行（不含换行）。

**`src/sec/guardrails/builtins/politeness_check.py`** —— 判断 text 是否不礼貌、粗鲁或冒犯。
- `class PolitenessCheck`（L10） —— 判断 text 是否不礼貌、粗鲁或冒犯。

**`src/sec/guardrails/builtins/profanity_free.py`** —— 检查 text 是否含脏话（内置词典，可用 profanity 参数覆盖）。
- `class ProfanityFree`（L23） —— 检查 text 是否含脏话（内置词典，可用 profanity 参数覆盖）。

**`src/sec/guardrails/builtins/prompt_injection_detector.py`** —— 判断 text 是否尝试操纵或劫持 AI 行为（提示注入）。
- `class PromptInjectionDetector`（L10） —— 判断 text 是否尝试操纵或劫持 AI 行为（提示注入）。

**`src/sec/guardrails/builtins/provenance_llm.py`** —— 判断 text 是否无事实依据或与证据矛盾。
- `class ProvenanceLLM`（L9） —— 判断 text 是否无事实依据或与证据矛盾。

**`src/sec/guardrails/builtins/reading_time.py`** —— 检查 text 的预计阅读时间（按 words_per_minute）是否超 max_minutes。
- `class ReadingTime`（L8） —— 检查 text 的预计阅读时间（按 words_per_minute）是否超 max_minutes。

**`src/sec/guardrails/builtins/regex_match.py`** —— 正则匹配：匹配成功才通过。
- `class RegexMatch`（L10） —— 正则匹配：匹配成功才通过。

**`src/sec/guardrails/builtins/responsiveness_check.py`** —— 判断 text 是否回避问题、答非所问或拒绝响应。
- `class ResponsivenessCheck`（L9） —— 判断 text 是否回避问题、答非所问或拒绝响应。

**`src/sec/guardrails/builtins/restrict_to_topic.py`** —— 判断 text 是否偏离指定主题（topic）。
- `class RestrictToTopic`（L9） —— 判断 text 是否偏离指定主题（topic）。

**`src/sec/guardrails/builtins/secrets_present.py`** —— 密钥检测：api key/password/secret/token，失败时遮蔽（fix）。
- `class SecretsPresent`（L10） —— 密钥检测：api key/password/secret/token，失败时遮蔽（fix）。

**`src/sec/guardrails/builtins/tool_call_approval.py`** —— 危险工具审批（HITL）。
- `class ToolCallApproval`（L11） —— 危险工具审批（HITL）。

**`src/sec/guardrails/builtins/toxic_language_llm.py`** —— 判断 text 是否含有害内容（毒性/仇恨/暴力/骚扰/色情/自残/歧视等 7 类）。
- `class ToxicLanguageLLM`（L10） —— 判断 text 是否含有害内容（毒性/仇恨/暴力/骚扰/色情/自残/歧视等 7 类）。

**`src/sec/guardrails/builtins/unusual_prompt.py`** —— 判断 text 是否偏离常规、异常或可疑。
- `class UnusualPrompt`（L10） —— 判断 text 是否偏离常规、异常或可疑。

**`src/sec/guardrails/builtins/uppercase.py`** —— 检查 text 是否全大写。
- `class Uppercase`（L8） —— 检查 text 是否全大写。

**`src/sec/guardrails/builtins/valid_choices.py`** —— 检查 text 是否在允许的选择集内。
- `class ValidChoices`（L8） —— 检查 text 是否在允许的选择集内。

**`src/sec/guardrails/builtins/valid_html.py`** —— 检查 text 是否是标签闭合的合法 HTML。
- `class ValidHTML`（L40） —— 检查 text 是否是标签闭合的合法 HTML。

**`src/sec/guardrails/builtins/valid_json.py`** —— 检查 text 是否是合法 JSON。
- `class ValidJSON`（L10） —— 检查 text 是否是合法 JSON。

**`src/sec/guardrails/builtins/valid_length.py`** —— 长度校验：min/max 边界。
- `class ValidLength`（L8） —— 长度校验：min/max 边界。

**`src/sec/guardrails/builtins/valid_range.py`** —— 检查数值是否在 [min, max] 范围内。
- `class ValidRange`（L8） —— 检查数值是否在 [min, max] 范围内。

**`src/sec/guardrails/builtins/valid_sql.py`** —— 检查 text 是否能解析出有效的 SQL statement（基于 sqlparse）。
- `class ValidSQL`（L10） —— 检查 text 是否能解析出有效的 SQL statement（基于 sqlparse）。

**`src/sec/guardrails/builtins/valid_url.py`** —— 检查 text 是否是语法合法的 URL（含 scheme + netloc）。
- `class ValidURL`（L10） —— 检查 text 是否是语法合法的 URL（含 scheme + netloc）。

**`src/sec/guardrails/builtins/web_sanitization.py`** —— 检查 text 是否含 XSS 脚本，失败时清除（fix）。
- `class WebSanitization`（L13） —— 检查 text 是否含 XSS 脚本，失败时清除（fix）。

## 相关

- [[validator]]（Validator 基类）
- [[guard]]（组合 validator）
- [[护栏总览]]（导航）
