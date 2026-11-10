---
tags: [config, design]
所属模块: src/sec/config/settings.py
---

# 配置管理设计

> 对应源码：`src/sec/config/settings.py`

## 职责（先看这个）

**Settings = SDK 的「统一配置入口」**：集中管理所有可配置参数（模型、密钥、运行、上下文、存储、护栏、观测），各模块从这里引用。

```python
settings = Settings.from_env()                        # 读环境变量
settings = Settings.from_env(openai_api_key="sk-xxx")  # 显式覆盖

result = await run(settings, registry, "助手", "北京几度？")  # runner 消费 settings
```

## 核心抽象（重点代码 + 说明）

### 1. Settings：完整配置模型

所有可配置参数，按分组组织（每个字段带说明）：

| 分组 | 参数 | 默认值 | 说明 | 环境变量 | 阶段 |
| --- | --- | --- | --- | --- | --- |
| 模型 | `provider` | `"openai"` | 默认 provider（openai / anthropic） | `SEC_PROVIDER` | P1 |
| | `openai_api_key` | None | OpenAI 密钥 | `OPENAI_API_KEY` | P1 |
| | `openai_model` | `"gpt-4o-mini"` | OpenAI 模型名 | `OPENAI_MODEL` | P1 |
| | `openai_base_url` | None | 自定义端点（本地/Ollama 等） | `OPENAI_BASE_URL` | P1 |
| | `anthropic_api_key` | None | Anthropic 密钥 | `ANTHROPIC_API_KEY` | P1 |
| | `anthropic_model` | `"claude-sonnet-4-5"` | Anthropic 模型名 | `ANTHROPIC_MODEL` | P1 |
| Embedding | `embedding_base_url` | None | OpenAI 兼容向量 API 根地址 | `EMBEDDING_BASE_URL` | 已实现 |
| | `embedding_model` | None | 服务实际提供的向量模型名 | `EMBEDDING_MODEL` | 已实现 |
| | `embedding_api_key` | None | 独立密钥，免鉴权服务可留空 | `EMBEDDING_API_KEY` | 已实现 |
| 运行 | `max_steps` | 10 | 最大步数（内层模型调用上限） | `SEC_MAX_STEPS` | P1 |
| | `max_output_tokens` | None | 单次模型调用最大输出 token | `SEC_MAX_OUTPUT_TOKENS` | P1 |
| | `timeout` | 60.0 | 请求超时（秒） | `SEC_TIMEOUT` | P1 |
| | `max_retries` | 3 | provider 层重试次数（SDK max_retries） | `SEC_MAX_RETRIES` | P1 |
| 上下文 | `context_window_tokens` | 128000 | 上下文窗口大小 | `SEC_CONTEXT_WINDOW_TOKENS` | P2 |
| | `compression_threshold` | 0.8 | 压缩阈值（窗口占比，构建时换算绝对 token） | `SEC_COMPRESSION_THRESHOLD` | P2 |
| | `keep_recent_tokens` | 20000 | 压缩时保留的最近 token | `SEC_KEEP_RECENT_TOKENS` | P2 |
| | `context_compression` | False | 压缩开关（默认关，显式开启） | `SEC_CONTEXT_COMPRESSION` | P2 |
| 存储 | `storage_backend` | `None` | 会话存储后端；`None` = 按「有 database_url 就用 database」推断 | `SEC_STORAGE_BACKEND` | P2 |
| | `database_url` | None | 会话存储 URL（SQLite 等） | `SEC_DATABASE_URL` | P2 |
| 护栏 | `guardrails_enabled` | True | 护栏开关 | `SEC_GUARDRAILS_ENABLED` | P4 |
| | `yolo_mode` | False | 跳过审批（危险工具也放行） | `SEC_YOLO_MODE` | P4 |
| 观测 | `tracing_enabled` | True | 追踪开关 | `SEC_TRACING_ENABLED` | P4 |

> P2/P4 的参数**先预留带说明**，对应模块实现时直接消费，无需再改 Settings。

### 2. from_env：加载工厂（优先级）

```python
@classmethod
def from_env(cls, **overrides) -> Settings:
    load_dotenv()   # 读 .env（gitignore 了，密钥不落代码）
    return cls(...) # 每个字段按优先级：显式 overrides > 环境变量 > 默认值
```

优先级：**显式 overrides > 环境变量 > 默认值**。

### 3. 密钥安全

密钥**只从环境变量或显式传入**读取（`load_dotenv` 读 `.env`），不落任何配置文件——`.env` 已在 `.gitignore` 中。

### 4. 模块引用：`_build_provider` 按 provider 分派

```python
def _build_provider(settings):
    if settings.provider == "openai":
        return OpenAIProvider(...)
    elif settings.provider == "anthropic":
        return AnthropicProvider(...)
    else:
        raise ValueError(f"unsupported provider: {settings.provider}")
```

当前 runner 已构建 OpenAIProvider / AnthropicProvider，不再是 Anthropic 留桩。

Embedding 使用同一个 Settings，不由宿主另行读取环境变量：

```python
settings = Settings.from_env()
embedder = OpenAICompatibleEmbedder.from_settings(settings)
memory = Memory(embedder, db, provider)
```

配置缺失不影响仅聊天场景；构造 embedder 时才验证 embedding_base_url/model 必填非空，缺失抛 ValueError。embedding_api_key 不自动回退聊天密钥，timeout 复用 settings.timeout；保持现有 embedding 客户端不自动重试的行为。客户端由宿主关闭，Memory 不接管其生命周期。

## 关键决策

### 决策 1：配置载体用 dataclass，而非 pydantic

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. dataclass | 字段明确的 dataclass | 简单，类型安全 | 手动校验 | 中 |
| B. pydantic | pydantic BaseModel | 自动验证 + 环境变量加载 | 重 | 高 |

**选择 A**。配置项虽多但类型简单，dataclass 够用。

### 决策 2：加载用「环境变量 + 显式覆盖」，而非配置文件

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 只环境变量 | os.environ 读取 | 简单 | 不灵活 | 低 |
| B. 配置文件 | yaml/toml | 结构化 | 密钥落文件，不安全 | 中 |
| C. 环境变量 + 覆盖 | 环境变量为主，显式覆盖 | 密钥安全 + 灵活 | 优先级逻辑 | 高 |

**选择 C**。

### 决策 3：P2/P4 参数先预留

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 只用 P1 参数 | 实现多少配多少 | 不冗余 | 后续加参数要改 Settings | 低 |
| B. 预留全量参数 | 分组列全 + 标注阶段 | 模块实现时直接消费 | 部分参数暂未用 | 高 |

**选择 B**。配置清单完整、带说明，避免后续反复改 Settings。

### 决策 4：压缩默认关闭，显式开启

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 默认开启 | 无感获得压缩保护 | 开箱即用 | 意外调 LLM 产生摘要成本 |
| B. 默认关闭 | 显式开启才压缩 | 可控、无意外成本 | 需用户感知开关 |

**选择 B**。压缩会调 LLM（摘要成本），默认关闭避免意外成本；用户显式 `context_compression=True` 开启。

## 参考分析（开源框架）

| 框架 | 配置管理 | 借鉴点 |
| --- | --- | --- |
| **OpenAI SDK** | 环境变量 `OPENAI_API_KEY` | 密钥走环境变量 |
| **pi**（开源） | settings.json + 环境变量 | 集中配置 + 环境变量覆盖 |
| **LangChain** | pydantic-settings | 类型安全的配置模型 |

本设计借鉴 OpenAI 的「密钥走环境变量」和 pi 的「集中配置」，用 dataclass 保持轻量。

## 对应实现

> `src/sec/config/settings.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 47 | `class Settings` | SDK 全局配置（所有可配置参数）。 |

## 相关

- [[runner]]（消费 settings 构造 provider）
- [[openai_provider]] / [[anthropic_provider]]（从 settings 取 api_key/model）
- [[context]]（P2 消费上下文参数）
- [[engine]]（P2 消费 database_url）
- [[policy]]（P4 消费护栏参数）
- [[Sec-Gofer-Agent架构]]
- [[Sec-Gofer-Agent架构]]
