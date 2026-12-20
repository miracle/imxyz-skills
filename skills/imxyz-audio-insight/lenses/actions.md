---
id: actions
name: 行动项
description: 找全录音里的待办和约定，每条带负责人、原始时间表述和原话证据
full_transcript: false
outputs: [insights/actions.md, actions.json]
---
从录音里找出所有还没完成、之后需要有人去做的事。这一步要同时写两个文件：机器可读的 `actions.json` 和给人看的 `insights/actions.md`。

## 哪些算行动项

- 某人明确承诺要做的事：「这个我来」「我明天把方案发你」。
- 被明确指派给某人的事：「小王你负责测试」。
- 双方明确约定的事：下一次会议、电话、见面、交付。
- 对方提出、当场没有解决、需要有人跟进的请求或问题。
- 根据明确的需求可以合理推出的下一步。这类要标为 `inferred`，并且必须有原话依据。

## 哪些不算

- 已经完成、被拒绝、被取消的事。改过期的只保留最后的安排。
- 念头和可能性：「也许可以试试」「有空研究一下」，除非说话人明确决定要做。
- 背景介绍、泛泛的愿望、没有具体动作的讨论。

## 字段规则

- `title`：简短的动宾短语，如「发送修改后的方案」。不要出现 Speaker 编号。
- `owner`：负责人。能从对话确认名字才写名字；否则写「说话人 N」；判断不了写 null。
- `owner_side`：`self`（录音者本人）、`other`（对方或其他人）、`both`（双方约定）、`unknown`。
- `commitment`：`explicit`（本人明确承诺或被明确指派）、`agreed`（双方明确约定）、`inferred`（根据请求或需求推出）。
- `evidence`：能支撑这一条的原话，从转录稿里逐字复制一段连续的文字，不能改写，不能用省略号拼接。
- `ref`：evidence 所在的段号，如 `"S1-42"`；跨段时写成数组 `["S1-42", "S1-43"]`。
- `raw_time`：原话里的时间表述，逐字照抄（如「下周三之前」「月底」）。没有就写 null。
- `date`：只有能根据录音时间（`source.json` 的 `recorded_at`）确定具体日期时才填，格式 `YYYY-MM-DD`；「月底」「过几天」这类不能确定到某一天的，写 null。
  - `recorded_at_source` 是「文件修改时间」时，这个时间可能是拷贝或下载的时间，不能直接用来推算。有相对时间（「明天」「周三之前」）需要换算时，先问用户录音日期，把确认的时间写进 `reference_time` 并加 `"reference_confirmed": true`；用户不确定或不想答，date 一律写 null。
- `time`：只有原话里有具体钟点（如「下午三点」「10:30」）才填，格式 `HH:MM`。原话只说「下午」「明天」时写 null，绝不补默认钟点。
- 每条只写一件事；重复的只保留一条；按重要性排序。

## actions.json 格式

```json
{
  "reference_time": "录音时间，抄自 source.json 的 recorded_at",
  "items": [
    {
      "title": "发送修改后的方案",
      "owner": "说话人 1",
      "owner_side": "self",
      "commitment": "explicit",
      "evidence": "我明天下午把调整后的方案发给你",
      "ref": "S1-12",
      "raw_time": "明天下午",
      "date": "2026-03-06",
      "time": null
    }
  ]
}
```

没有行动项时写 `{"reference_time": "...", "items": []}`。

## insights/actions.md 格式

```markdown
## 行动项

| 事项 | 负责人 | 时间 | 依据 |
|---|---|---|---|
| 发送修改后的方案 | 说话人 1 | 明天下午（2026-03-06） | “我明天下午把调整后的方案发给你”[[S1-12]] |

## 推断出的跟进
（commitment 为 inferred 的条目单独列在这里，说明推断依据）

## 没有负责人的事
（owner 为 null 的条目，提醒用户分配）
```

`ai.py verify` 会逐条核对：evidence 必须是所引段落的连续原文，raw_time 必须出现在原文里，没有钟点不能填 time，date 不能早于录音日期；录音时间只来自文件修改时间且未经用户确认时，不能填 date。
