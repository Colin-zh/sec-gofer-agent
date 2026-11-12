/** 六个占位页面。数据接口待接（见 SecGoferServer/api.md）。 */

import { PlaceholderPage } from "./placeholder";

export function CommandsPage() {
  return (
    <PlaceholderPage
      title="快捷指令"
      icon="instructions"
      source="GET /api/commands（静态清单，暂未建）"
      desktop="commands_page.py"
      features={[
        "列出所有 / 斜杠命令及其说明（desktop 的 commands_page.py 是搜索式参考）",
        "点击命令 → 填进输入框（而不是直接发送）",
        "数据可来自 SDK 的 CommandRegistry，或 server 侧硬编码清单",
      ]}
    />
  );
}

export function TasksPage() {
  return (
    <PlaceholderPage
      title="定时任务"
      icon="timer"
      source="GET/POST/PATCH/DELETE /api/tasks（P5）"
      desktop="scheduled_tasks_page.py"
      features={[
        "列表：名称 / cron / 上次状态 / 下次执行时间",
        "新建：cron 表达式 + prompt + 选 agent",
        "启停 / 删除；「立即执行一次」复用 POST /sessions + /messages",
        "server 侧需要 APScheduler + scheduled_tasks 表（见 deploy.md）",
      ]}
    />
  );
}

export function KnowledgePage() {
  return (
    <PlaceholderPage
      title="知识管理"
      icon="memory"
      source="GET /api/knowledge/corpora · POST /api/knowledge/ingest（P4）"
      desktop="knowledge_page.py"
      features={[
        "语料库列表 + 每个库的文档数与索引状态",
        "录入文档（分块 → 向量 + 关键词双索引）",
        "检索试跑：给 query 看命中的 chunk 与分数",
        "依赖 Cognition.build(embedder=, db=, provider=) 在 lifespan 里构造一次",
      ]}
    />
  );
}

export function MemoryPage() {
  return (
    <PlaceholderPage
      title="长期记忆"
      icon="memory"
      source="GET/POST/DELETE /api/memories（P4）"
      desktop="memory_page.py"
      features={[
        "按 scope（user_id）与 kind（semantic / episodic）分组浏览",
        "手动写一条事实 / 删除（删除要同时清 keyword index，防幽灵记忆）",
        "显示每条记忆的来源与置信度",
        "SDK 已有记忆能力，缺的只是 REST 门面",
      ]}
    />
  );
}

export function ToolsPage() {
  return (
    <PlaceholderPage
      title="扩展能力"
      icon="components"
      source="GET /api/tools · /api/mcp/servers（P2）"
      desktop="tool_page.py"
      features={[
        "按 desktop 的六个分类展示：智能体 / 提示词库 / 工具 / 技能 / MCP / 插件",
        "工具详情：ToolSpec 参数 + ToolAnnotations 四维注解（决定并行与审批）",
        "MCP：连接 / 断开 server（stdio / sse / http），显示 catalog revision",
        "Agent 资源走 harness 目录（GET /api/agents + diff），不是 DB",
      ]}
    />
  );
}

export function TracePage() {
  return (
    <PlaceholderPage
      title="执行 Trace"
      icon="trace"
      source="GET /api/sessions/{sid}/trace · /api/traces（P3）"
      desktop="trace_page.py + trace_store.py"
      features={[
        "按 run 列出每个 step：模型调用 / 工具调用 / 交接，各带耗时与 token",
        "点开单步看完整请求与响应（reasoning、tool_use 参数、tool_result）",
        "并发、重试、审批等待都标在时间轴上（谁在等谁）",
        "数据源：SDK 的 EventBus 事件 + UsageLedger；server 侧落 trace_store 表",
      ]}
    />
  );
}
