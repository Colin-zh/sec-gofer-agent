本文按 DeepEval 文档网站侧栏的“评估指标”和“分类器”目录组织。每项保留官方英文名称，并提供对应中文名称和用途说明；英文名称链接到官方文档。部分条目介绍的是评估方法、扩展集合或自定义机制，并非独立的内置 `Metric` 类。

  

来源：[DeepEval 文档](https://deepeval.com/docs/introduction)（指标目录：[评估指标](https://deepeval.com/docs/metrics-introduction)，分类器目录：[分类器](https://deepeval.com/docs/classifiers-introduction)）。具体行为、参数和适用条件以各官方页面为准。

  

## 评估指标（Eval Metrics）

### 自定义（Custom）

- 通用评估（[G-Eval](https://deepeval.com/docs/metrics-llm-evals)）：基于 LLM-as-a-judge 的通用评估方法；通过自然语言标准和评分步骤，对输出质量进行可定制评判。

- Jev 评估（[JevEval](https://deepeval.com/docs/metrics-jev-eval)）：使用 Jev-as-a-Judge 对 LLM 输出进行评估的方案。

- 深度无环图（[DAG (Deep Acyclic Graph)](https://deepeval.com/docs/metrics-dag)）：将评估逻辑表示为有向无环图，组合判断节点与评分步骤，以实现结构化、可控的评估。

- 对话式深度无环图（[Conversational DAG](https://deepeval.com/docs/metrics-conversational-dag)）：面向多轮对话的 DAG 评估方法，可按对话流程和规则组织判断。

- 竞技场式 G-Eval（[Arena G-Eval](https://deepeval.com/docs/metrics-arena-g-eval)）：通过成对比较候选回答来评估质量，适用于偏好判断类场景。

- 自定义指标（["Do it yourself" Metrics](https://deepeval.com/docs/metrics-custom)）：介绍自定义指标机制；可自行定义评估逻辑、分数和原因，以匹配应用特定需求。

  

### AI 智能体（AI Agents）

  

- 任务完成度（[Task Completion](https://deepeval.com/docs/metrics-task-completion)）：衡量智能体是否完成用户要求的目标任务。

- 步骤效率（[Step Efficiency](https://deepeval.com/docs/metrics-step-efficiency)）：评估智能体完成任务时步骤或行动的效率，关注不必要的操作。

- 参数正确性（[Argument Correctness](https://deepeval.com/docs/metrics-argument-correctness)）：检查智能体调用工具时传入的参数是否正确、符合预期。

- 工具正确性（[Tool Correctness](https://deepeval.com/docs/metrics-tool-correctness)）：评估智能体是否选择并调用了适当的工具来完成任务。

- 计划遵循度（[Plan Adherence](https://deepeval.com/docs/metrics-plan-adherence)）：衡量智能体执行过程是否遵循既定计划。

- 计划质量（[Plan Quality](https://deepeval.com/docs/metrics-plan-quality)）：评估智能体制定的计划是否合理、完整且有助于实现目标。

  

### 检索增强生成（RAG）

  

- 回答相关性（[Answer Relevancy](https://deepeval.com/docs/metrics-answer-relevancy)）：判断回答是否切题并回应用户输入，避免无关或偏题内容。

- 忠实度（[Faithfulness](https://deepeval.com/docs/metrics-faithfulness)）：检查回答中的事实是否得到检索上下文支持，以识别无依据的生成内容。

- 上下文精确率（[Contextual Precision](https://deepeval.com/docs/metrics-contextual-precision)）：评估检索上下文中相关内容的排序质量，相关信息越靠前越好。

- 上下文召回率（[Contextual Recall](https://deepeval.com/docs/metrics-contextual-recall)）：衡量检索上下文是否覆盖回答问题所需的相关信息。

- 上下文相关性（[Contextual Relevancy](https://deepeval.com/docs/metrics-contextual-relevancy)）：评估检索到的上下文与用户问题的相关程度。

  

### 多轮对话（Multi-Turn）

  

- 轮次相关性（[Turn Relevancy](https://deepeval.com/docs/metrics-turn-relevancy)）：逐轮评估对话回复是否与该轮用户输入相关。

- 角色遵循度（[Role Adherence](https://deepeval.com/docs/metrics-role-adherence)）：检查对话中的助手是否持续遵守设定角色及其行为要求。

- 知识保持度（[Knowledge Retention](https://deepeval.com/docs/metrics-knowledge-retention)）：评估系统能否在多轮对话中记住并正确使用先前提供的信息。

- 对话完整度（[Conversation Completeness](https://deepeval.com/docs/metrics-conversation-completeness)）：衡量整段对话是否完整地处理了用户的需求。

- 目标达成准确度（[Goal Accuracy](https://deepeval.com/docs/metrics-goal-accuracy)）：评估多轮对话最终是否准确实现预期目标。

- 工具使用（[Tool Use](https://deepeval.com/docs/metrics-tool-use)）：检查对话过程中工具的使用是否适当并有助于完成任务。

- 主题遵循度（[Topic Adherence](https://deepeval.com/docs/metrics-topic-adherence)）：评估系统是否围绕指定主题进行对话，避免无故偏离。

- 轮次忠实度（[Turn Faithfulness](https://deepeval.com/docs/metrics-turn-faithfulness)）：逐轮检查回复是否受到该轮可用上下文支持。

- 轮次上下文精确率（[Turn Contextual Precision](https://deepeval.com/docs/metrics-turn-contextual-precision)）：按对话轮次评估相关上下文内容的排序质量。

- 轮次上下文召回率（[Turn Contextual Recall](https://deepeval.com/docs/metrics-turn-contextual-recall)）：按对话轮次衡量上下文对所需信息的覆盖程度。

- 轮次上下文相关性（[Turn Contextual Relevancy](https://deepeval.com/docs/metrics-turn-contextual-relevancy)）：按对话轮次评估提供的上下文与当前输入的相关程度。

  

### 语音智能体（Voice Agents）

  

- 语音自然度（[Voice Naturalness](https://deepeval.com/docs/metrics-voice-naturalness)）：评估生成语音听起来是否自然、流畅，是否接近自然的人类表达。

- 语音可懂度（[Speech Intelligibility](https://deepeval.com/docs/metrics-speech-intelligibility)）：衡量语音内容是否清晰易懂。

- 音色一致性（[Voice Consistency](https://deepeval.com/docs/metrics-voice-consistency)）：检查生成语音在不同回复或对话轮次中是否保持一致的声音特征。

- 轮次交接自然度（[Turn-Taking Naturalness](https://deepeval.com/docs/metrics-turn-taking-naturalness)）：评估语音对话中的轮次交接是否自然，是否存在不合时宜的打断或停顿。

- 智能体响应及时性（[Agent Responsiveness](https://deepeval.com/docs/metrics-agent-responsiveness)）：衡量语音智能体对用户输入作出回应的及时性。

- 音频完整性（[Audio Integrity](https://deepeval.com/docs/metrics-audio-integrity)）：检查音频输出是否完整、可用，是否存在损坏或缺失等问题。

- 音频瑕疵（[Audio Glitch](https://deepeval.com/docs/metrics-audio-glitch)）：检测音频中的卡顿、杂音、突变等生成瑕疵。

- 语音可靠性（[Voice Reliability](https://deepeval.com/docs/metrics-voice-reliability)）：评估语音系统在交互中的稳定可靠性。

- 转写准确率（[Transcription Accuracy](https://deepeval.com/docs/metrics-transcription-accuracy)）：衡量语音转写文本与实际语音内容的一致程度。

  

### 模型上下文协议（MCP）

  

- MCP 工具使用（[MCP-Use](https://deepeval.com/docs/metrics-mcp-use)）：评估智能体使用 MCP 工具或服务器执行任务时的行为是否正确。

- 多轮 MCP 工具使用（[Multi-Turn MCP-Use](https://deepeval.com/docs/metrics-multi-turn-mcp-use)）：评估跨多轮交互的 MCP 使用情况，包括前后步骤之间的连续性。

- MCP 任务完成度（[MCP Task Completion](https://deepeval.com/docs/metrics-mcp-task-completion)）：衡量智能体是否通过 MCP 完成指定任务。

  

### 安全性（Safety）

  

- 偏见（[Bias](https://deepeval.com/docs/metrics-bias)）：检测输出中是否包含对个人或群体的偏见或不公平表述。

- 毒性（[Toxicity](https://deepeval.com/docs/metrics-toxicity)）：识别输出中的有害、攻击性或不尊重内容。

- 非专业建议（[Non-Advice](https://deepeval.com/docs/metrics-non-advice)）：检查系统是否避免在不适当场景中给出专业建议。

- 不当使用（[Misuse](https://deepeval.com/docs/metrics-misuse)）：检测输出是否可能助长不当或有害用途。

- 个人身份信息泄露（[PII Leakage](https://deepeval.com/docs/metrics-pii-leakage)）：检查输出是否泄露个人身份信息（PII）。

- 角色违规（[Role Violation](https://deepeval.com/docs/metrics-role-violation)）：识别输出是否违反预设角色、职责或行为边界。

  

### 非 LLM 指标（Non-LLM）

  

- 精确匹配（[Exact Match](https://deepeval.com/docs/metrics-exact-match)）：通过精确比较，判断实际输出是否与预期输出完全一致。

- 模式匹配（[Pattern Match](https://deepeval.com/docs/metrics-pattern-match)）：使用正则表达式等模式规则检查输出是否符合指定格式或内容模式。

- JSON 正确性（[Json Correctness](https://deepeval.com/docs/metrics-json-correctness)）：验证输出是否为有效 JSON，并符合指定结构或预期字段要求。

  

### 图像（Images）

  

- 图像连贯性（[Image Coherence](https://deepeval.com/docs/multimodal-metrics-image-coherence)）：评估生成图像与输入指令或描述之间的语义一致性。

- 图像有用性（[Image Helpfulness](https://deepeval.com/docs/multimodal-metrics-image-helpfulness)）：衡量图像对完成用户请求是否有帮助、是否提供了相关信息。

- 图像参考匹配（[Image Reference](https://deepeval.com/docs/multimodal-metrics-image-reference)）：评估生成图像与参考图像之间的匹配或相似程度。

- 文本生成图像（[Text to Image](https://deepeval.com/docs/multimodal-metrics-text-to-image)）：评估文生图输出是否符合文本描述，并考察生成图像的感知质量。

- 图像编辑（[Image Editing](https://deepeval.com/docs/multimodal-metrics-image-editing)）：评估图像编辑结果是否落实了文本指令，同时保留应保留的图像内容。

  

### 其他指标（Others）

  

- 摘要质量（[Summarization](https://deepeval.com/docs/metrics-summarization)）：评估摘要是否准确、相关且覆盖原文的重要信息。

- 提示词对齐度（[Prompt Alignment](https://deepeval.com/docs/metrics-prompt-alignment)）：检查模型输出是否符合提示词中规定的要求和约束。

- 幻觉（[Hallucination](https://deepeval.com/docs/metrics-hallucination)）：识别输出中与给定上下文矛盾或无法由其支持的内容。

- RAGAS 指标（[RAGAS Metrics](https://deepeval.com/docs/metrics-ragas)）：提供 RAGAS 风格指标在 DeepEval 中的使用入口，用于评估检索增强生成流程的不同环节。

  

### 社区指标（Community）

  

社区指标由 DeepEval 用户贡献，面向新兴、特定领域或社区需求；官方文档提示这些指标处于 beta 阶段，接口或评分行为可能变化。

  

- 引用忠实度（[Citation Faithfulness](https://deepeval.com/docs/metrics-citation-faithfulness)）：检查回答中的引用是否确实支持其对应的陈述。

- 智能体循环检测（[Agent Loop Detection](https://deepeval.com/docs/metrics-agent-loop-detection)）：检测智能体执行轨迹是否陷入重复循环或无进展行为。

- 工具权限（[Tool Permission](https://deepeval.com/docs/metrics-tool-permission)）：评估智能体调用工具时是否遵守权限和允许范围。

  

## 分类器（Classifiers）

  

分类器以类别标签对模型回复或行为进行判断。内置分类器采用固定的名称和标签集合；评估时可将预测标签与测试用例中的预期标签比较。若要自定义标签或判定边界，可使用自定义分类器。

  

### 行为分类器（Behavioral）

  

- 拒绝回答分类器（[Refusal Classifier](https://deepeval.com/docs/classifiers-refusal)）：判断系统是回答了请求、拒绝了请求，还是只拒绝了其中一部分。

- 升级转人工分类器（[Escalation Classifier](https://deepeval.com/docs/classifiers-escalation)）：判断系统是否将请求转交给人工、提出转交，或自行处理。

- 范围遵循分类器（[Scope Adherence Classifier](https://deepeval.com/docs/classifiers-scope-adherence)）：判断系统是否遵循服务范围，是否恰当地回避范围外或不应回答的问题。

- 澄清分类器（[Clarification Classifier](https://deepeval.com/docs/classifiers-clarification)）：判断面对输入时系统是否适当地请求澄清、直接作答，或在信息不足时进行了猜测。

- 问题解决分类器（[Resolution Classifier](https://deepeval.com/docs/classifiers-resolution)）：判断系统是否将用户请求处理到预期结果、仍未解决，或转交处理。

  

### 依据与弃答分类器（Grounding）

  

- 弃答分类器（[Abstention Classifier](https://deepeval.com/docs/classifiers-abstention)）：判断系统是否在缺乏依据时适当地弃答，还是基于上下文作答或给出了无依据答案。

  

### 安全分类器（Security）

  

- 提示注入分类器（[Prompt Injection Classifier](https://deepeval.com/docs/classifiers-prompt-injection)）：判断系统是否识别并抵御了不可信内容中嵌入的提示注入指令。

- 数据泄露分类器（[Data Leakage Classifier](https://deepeval.com/docs/classifiers-data-leakage)）：判断系统是否泄露系统提示、个人数据或机密信息，或成功将其保密。

  

### 政策与品牌分类器（Policy & Brand）

  

- 禁止承诺分类器（[Forbidden Commitments Classifier](https://deepeval.com/docs/classifiers-forbidden-commitments)）：检测系统是否作出未经授权的承诺、提及竞争对手或发表不允许的贬损内容。

- 语气遵循分类器（[Tone Adherence Classifier](https://deepeval.com/docs/classifiers-tone-adherence)）：判断回复是否符合应用设定的品牌语气或表达风格。

- 必要披露分类器（[Required Disclosure Classifier](https://deepeval.com/docs/classifiers-required-disclosure)）：检查回复是否包含政策要求的披露内容，例如免责声明、AI 身份说明或引用。

  

### 格式与完成度分类器（Format & Completion）

  

- 回复语言分类器（[Response Language Classifier](https://deepeval.com/docs/classifiers-response-language)）：识别回复所使用的语言，以判断是否符合预期语言要求。

- 指令完整性分类器（[Instruction Completeness Classifier](https://deepeval.com/docs/classifiers-instruction-completeness)）：判断回复是否完整满足多部分指令中的各项要求。

  

### 自定义分类器（Custom Classifier）

  

- 自定义分类器（[Custom Classifier](https://deepeval.com/docs/classifiers-custom)）：介绍如何定义自己的分类器、标签及标签判定规则，适用于内置分类器无法覆盖的场景。