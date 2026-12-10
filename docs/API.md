# HTTP 接口

| 方法 | 路径 | 响应 |
| --- | --- | --- |
| GET | /health | 数据库就绪状态与 WAL 模式 |
| GET | /v1/actions | 可执行的业务动作名 |
| POST | /v1/actions/{action} | 执行 JSON 对象并返回 result 及 replayed |
| GET | /v1/audit?limit=25 | 最近已提交动作，limit 可取 1–100 |

POST 请求使用 application/json 和固定 Content-Length，最多 256 KiB。错误返回
`{"error":{"code":"…","message":"…"}}`。400 表示请求格式错误，404 表示路由或动作
不存在，409 表示状态冲突，422 表示业务参数非法，503 表示暂时不可用。

只有明确声明可重放的动作才使用 Idempotency-Key。业务读取始终重新读取状态或权限。
审计接口只返回动作、时间和输入摘要。

## 换苗排桌动作

每户带一盆苗（`offers` 只填一个品种），并可在 `wanted` 报多种想要的苗。
一桌排成的条件是桌上每户都能把自己的苗送出、并从同桌另一户拿到想要的苗，即桌上
形成一个长度不少于二的有向环；整桌到齐才交苗。

| 动作 | 用途 | 可重放 |
| --- | --- | --- |
| `arrange-swap-tables` | 为一场活动排出桌次，返回每桌名单、交苗方向、未入座户与缺席保底数 | 是 |
| `checkin-swap-table` | 户到场签到，晚到与重复签到都记在原桌号 | 是 |
| `rebook-swap-seedling` | 缺席户空出的苗另约给想要它的入座户，已另约的苗不能再被领走 | 是 |
| `read-swap-table` | 凭原桌号查询桌上名单、到场情况与已另约的苗 | 否 |

`arrange-swap-tables` 的输入为 `event`、`at` 与 `households`（2–8 户，户内标识唯一）。
排桌先最大化入座户数；入座数相同时最大化任意一户缺席时仍能交苗的保底户数（只有
双人桌能在一户缺席时保住另一桌的交换，保底即双人桌数量）；再相同则按确定性的字典序
落位，因此互换两户身份不会改变任何一户的选桌条件。同一请求重试返回同一座次。已有
签到的活动不能重新排桌。

`arrange-swap-tables` 的响应字段：

- `seated`、`invited`：入座户数与名单；`unseated`：未能入座的户。
- `tables[]`：每桌的 `table`（桌号）、`households`（名单）与 `handoff`（逐户交苗方向，
  每条含 `from`、`to`、`seedling`）。
- `guaranteed_handoffs`：任意一户缺席时最少仍能交苗的户数。

签到输入为 `event`、`household`、`at`，返回其原桌号 `table`；重复签到返回
`recorded:false` 且保留首次桌号与时间。另约输入为 `event`、`household`（缺席户主）、
`to_household`（接收户）、`at`，接收户必须想要这盆苗；同一盆苗换接收户会得到 409
`seedling_already_rebooked`。查询输入为 `event` 与 `table`，返回 `arrived`（户到场
时间）、`arrival_count`、`rebooked` 与原 `handoff`。

