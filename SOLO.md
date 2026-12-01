# 独奏让声的办理字段

沿用 README.md 中的原请求格式、键域、移调、场内请求号和回执。

| 入口 | 增量字段 |
| --- | --- |
| `POST /sessions` | 同时交 `polyphony_limit`（1–128 的 JSON 整数）和 `yield_keyboard_id`（布置中的键盘号）启用让声。两字段均省略时为普通场。启用后，开排结果回报这两个字段及本场的 `yield_policy`，取 `fixed` 或 `reassign`。 |
| `POST /keys/press` | `foreground` 为 JSON 布尔值，省略等同 `false`。启用场中，非让位键盘可交 `true` 办理独奏。启用场的按键回执及原号查询带原 `foreground`，待查时也可核对该标记。 |
| `GET /sessions/{id}/sound` | 启用场的 `pitches` 仍表示实际正在响的音高，新增升序 `muted_pitches` 表示仍按着而暂静的音高。`operations` 仍按已实际办成的请求列绑定音高，包括暂静键和它的有效松键。 |

`fixed` 在同一次独奏中沿用首个让位音。容量充足时恢复实响，本次独奏内再需让位时仍沿用该选择。`reassign` 沿用最近的让位选择，在超额且该音失格时，取最低合格替代音。受保护来源加入后，该音就失去让位资格。导致超额的按键若按公布口径无处让位，返回 409，原持键和实响流水保持。

每次实际办理引出的起停都标该次请求号，终场停音沿用 `null`。暂静键已实际松开时，其音从暂静列表消失。终场件保留实响流水和原单结局，封存后的实响和暂静列表均为空。

请求字段无效或无独奏资格返回 422，未知布置、场次或键盘返回 404。同号异参沿用 `request_conflict`。容量冲突或已有独奏键在按的拒绝为首办终局，可按原号查到 `rejected`，同参补投复领该结果。POST 未核定时返回 202，GET 原号仍按原接口回报 `pending`、`completed` 或 `rejected`。等待中的松键在所引按键最终被拒后按 `invalid_reference` 结清。普通场和已封存的旧场保持原响应形状。

## 两段排练例子

用 `/layouts` 登记键域 48–72、移调均为 0 的 A、B 两台键盘，布置号 `weekend`。每段独立开排，开排正文为 `{"layout_id":"weekend","polyphony_limit":2,"yield_keyboard_id":"A"}`。后续请求使用开排返回的 `session_id`。

- A 沿 `/keys/press` 交 `backing`、键位 60。B 交普通键 `lead`、键位 64，再交 `solo`、键位 67、`foreground=true`。查听响 64、67，暂静 60，新增 `solo` 的止 60、起 67。在暂静期间把 A 移调至 +2，B 沿 `/keys/release` 引用 `press_id=solo` 松键，先止 67 再恢复原 60。若 A 已先引用 `press_id=backing` 松键，则不恢复 60。
- A 按 60、64，B 按独奏 67，先让 60。B 再普通按 60。`fixed` 拒绝该按键且 64 续响。`reassign` 准办，止 64 再起 60，67 续响。

根目录的 `.pointwise-runtime.json` 登记启动、探活、原回归和普通场演示。独奏功能交付后可运行 `python3 -B solo_scenarios.py` 核对以上请求及失答和停排情形。
