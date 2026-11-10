---
tags: [utils, design, security]
所属模块: src/sec/utils/redact.py
---

# 脱敏

> 对应源码：`src/sec/utils/redact.py`。

## 职责（先看这个）

**敏感信息遮蔽的单一来源**——logging 的事件 sink 与 guardrails 的 validator 共用同一套正则，避免两处规则漂移。

```python
from sec.utils.redact import redact, redact_secrets, redact_pii

redact("api_key=sk-abc123 联系我 13800138000")
# → "api_key=[REDACTED] 联系我 [REDACTED]"
```

## 核心抽象（重点代码 + 说明）

```python
SECRET_RE = re.compile(r"(?i)\b(?:api[_-]?key|password|secret|access[_-]?token)\s*[:=]\s*\S+")
PII_RE = re.compile(
    r"(?:\+?86[- ]?)?1[3-9]\d{9}"      # 手机号（可带 +86）
    r"|\b[\w.-]+@[\w.-]+\.\w+\b"       # 邮箱
    r"|\b\d{17}[\dXx]\b"               # 身份证
)

def redact_secrets(text: str) -> str:   # 保留键名，只遮蔽值
def redact_pii(text: str) -> str:       # 整体替换为 [REDACTED]
def redact(text: str) -> str:           # 两者叠加（日志用）
```

### 输出形态

| 输入 | `redact_secrets` | `redact` |
| --- | --- | --- |
| `api_key=sk-abc` | `api_key=[REDACTED]` | `api_key=[REDACTED]` |
| `password: hunter2` | `password:[REDACTED]` | `password:[REDACTED]` |
| `13800138000` | 不变 | `[REDACTED]` |
| `a@b.com` | 不变 | `[REDACTED]` |

## 关键决策（含方案对比）

### 决策 1：密钥保留键名，PII 整体遮蔽

| 方案 | 结果 | 问题 |
| --- | --- | --- |
| 全部整体替换 | `[REDACTED]` | 日志里看不出「哪个字段漏了密钥」，排查困难 |
| **密钥保留键名** | `api_key=[REDACTED]` | ✅ 可诊断 |
| PII 保留部分 | `138****8000` | 仍可能被重识别（ID 数量少时） |

**选**：密钥保留键名（诊断价值高），PII 整体遮蔽（合规优先）。

### 决策 2：正则而非模型

| 方案 | 问题 |
| --- | --- |
| 正则 | 快、无依赖、可预测；漏报有限（结构化字段覆盖好） |
| NER 模型 | 慢、要依赖、需要 GPU/额外包 |

选正则：**日志脱敏是「降低泄露面」，不是「保证零泄露」**——真正的合规要在采集前就不记录（见 `_LOG_EVENTS` 白名单）。

### 决策 3：单一来源，两处消费

```
utils/redact.py
   ├─ utils/logging.py           RedactFilter（日志字段）
   └─ agent/hooks.py             _redact_value（事件 sink 递归脱敏）
```

如果两处各写一份正则，规则会漂移（一处加了身份证，另一处漏）。

### 决策 4：不做「可配置规则」

当前是硬编码正则。若未来支持自定义（如项目特定的密钥格式），再抽 `RedactRule` 列表；现在不做。

## 参考分析（只引开源框架）

| 框架 | 借鉴点 |
| --- | --- |
| **structlog / loguru** | processor 链式脱敏 |
| **OpenTelemetry Collector** | `attributes` processor 的 redact action |
| **Pydantic SecretStr** | 值不可打印（类型级，不是文本级） |

## 对应实现

> `src/sec/utils/redact.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 42 | `def redact_secrets` | 遮蔽密钥值（保留键名，便于诊断）。 |
| 47 | `def redact_pii` | 遮蔽 PII（手机号/邮箱/身份证）。 |
| 52 | `def redact` | 通用脱敏（密钥 + PII 叠加），供日志/事件 sink 使用。 |
| 57 | `def redact_mapping` | 递归处理 dict / list：**按字段名**整体遮蔽敏感值。 |

## 相关

- [[logging]]（`RedactFilter` 消费）
- [[hooks]]（事件 sink 递归脱敏）
- [[通用函数总览]]（包 MOC）
