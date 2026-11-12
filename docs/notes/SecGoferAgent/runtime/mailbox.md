# mailbox（用户消息投递箱）

> 所属模块：`src/sec/runtime/mailbox.py`

## 职责

`run()` 跑起来之后，用户还想说话。两种语义，两条**独立**通道：

| 通道 | 语义 | 模型什么时候看到 | 检查点 |
| --- | --- | --- | --- |
| `steer()` | **引导**：插进当前 turn | 下一次内层迭代（最多等一个工具步骤） | `loop.py` 内层每轮后 |
| `follow_up()` | **追加**：当前 turn 结束后开新 turn | 下一轮外层循环 | `loop.py` 外层 |

对齐 `sec-main` desktop 的 `control.steering` / `control.follow_ups`。

## 核心抽象

```python
mailbox = Mailbox()
task = asyncio.create_task(
    agent.run("开始", settings=..., mailbox=mailbox)
)
mailbox.steer("顺便看下日志")      # 当前 turn 内插入
mailbox.follow_up("再做一件事")    # 排队，turn 结束后
```

`Agent.run(mailbox=)` 会把两条通道接到 `user_messages` / `follow_ups` 上。
也可以直接传裸 `AsyncIterator`（`run(user_messages=..., follow_ups=...)`）。

## 关键决策

### ① 非阻塞：「没消息」用 `StopAsyncIteration` 表达

`loop._drain()` 的契约是「取一条，没有就返回 None」。

如果 `__anext__` 用 `await queue.get()`，队列空时会**永久阻塞** —— run 再也结束不了。
实测：`follow_up` 之后整个 run 卡死（`wait_for` 超时才回来）。

所以用 `get_nowait()`，空了抛 `StopAsyncIteration`。loop 每轮都会重新 `_drain`，
下次 push 照样能取到。

### ② 两条队列而不是一条

一条队列的语义退化成「到达时机决定一切」：用户在工具执行到一半时点「追加」，
实际却插进了当前 turn（因为 `_drain` 在内层每轮后都会检查）。

实测差别（同一个 `sleep(0.2)` 的工具，中途投一条消息）：

```
steer      模型调用=2  每次看到=[['开始'], ['开始', '第二句']]        ← 同一 turn
follow_up  模型调用=3  每次看到=[['开始'], ['开始'], ['开始', '第二句']]  ← 新 turn
```

### ③ 外层先取 `follow_ups`，再取 `user_messages`

后者是**兜底**：steering 恰好在 turn 结束那一瞬到达时，不能被丢掉。

## 参考分析

- **LangChain** 没有运行时投递：中途追加要自己取消再重跑。
- **Vercel AI SDK** 的 `useChat` 只有「重新提交」，没有 steer 概念。
- **desktop（本项目）** 用 `asyncio.Queue` + `while not empty: get_nowait()` 遍历，
  语义等价。这里包成 `AsyncIterator` 是为了复用已有的 `_drain` 契约。

## 未实现

- 没有「投递回执」：`steer()` 不知道模型有没有真的看到（只能从事件流推断）
- 不跨 run：run 结束后 `Mailbox` 就作废（新 run 要新建）
