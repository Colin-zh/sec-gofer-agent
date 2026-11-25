---
name: system_one_score
language: zh
version: 1
---
`trace` 里的动作在多大程度上严格遵循了 `plan`（agent 为 `task` 声明的计划）？计划里的每一步都必须按顺序出现在 `trace` 里，任何不在 `plan` 里的重大动作都算扣分项。只判对 `plan` 的服从，不判任务是否成功。
