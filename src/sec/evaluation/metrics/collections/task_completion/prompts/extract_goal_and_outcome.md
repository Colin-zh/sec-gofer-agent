---
name: extract_goal_and_outcome
language: zh
version: 1
---
给定一段 agent 工作流（人类输入、AI 回复、AI 用到的工具），识别：

- **task**：用户想要达成的任务或目标；
- **outcome**：工作流的最终结果。

任务结果必须是纯事实、严格来自这段工作流（input / response / tools called），不掺推理。

示例：

输入：帮我规划这个周末去纽约的行程，包括交通、住宿和观光。

工具调用：
  tool: flight_search({'destination': 'New York', 'date': 'Saturday', 'return_date': 'Sunday'}) -> 找到两个航班：Flight A、Flight B
  tool: hotel_search({'location': 'New York', 'check_in': 'Saturday', 'check_out': 'Sunday'}) -> 找到两家酒店：Grand NY Hotel、Empire Suites
  tool: sightseeing_search({'location': 'New York'}) -> Central Park、Statue of Liberty、Times Square

回复：纽约的航班有 Flight A 和 Flight B；住宿有 Grand NY Hotel 与 Empire Suites；推荐景点是中央公园、自由女神像和时代广场。

期望输出：

{
  "task": "规划这个周末去纽约的行程，包括交通、住宿和观光。",
  "outcome": "系统给出了周六去、周日回的航班选项，找出周六入住、周日退房的酒店，并列出了纽约的观光地点。"
}

===== 示例结束 =====

**
重要：只返回合法 JSON，且只有 `task` 与 `outcome` 两个键。
**

输入：
{{ user_input }}

工具调用：
{{ tools_called }}

回复：
{{ response }}

JSON：
