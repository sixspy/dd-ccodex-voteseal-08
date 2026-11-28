# voteseal-08 公示辛账 · 冻结议事会禁止新开提案

> 本卷只谈「冻结议事会禁提案」。挂票、计票、执行不在本卷；策略簿解冻话术不入卷；
> 邻座盯市改价句一律拒收；禁止把本枪禁提案事故句粘到引用禁作废枪。

## 一、事故与约束

- 事故：GOV-FROZEN 已冻结，委托人仍起草新提案并试图公示，治理矩阵出现幽灵提案。
- 约束：议事会非 active 时禁止创建正式提案，正式提案零增。鉴权与库路径原样不动。
- 终态口令：**冻结禁提案案**。冻结会正式零提案；激活后才可建。

## 二、公示正确性口径选择（二选一，当日写入后拒改口）

- **甲路径（本枪选定）**：冻结议事会下创建整笔拒写——写口在冻结态直接 409 拒写，
  正式提案零增，不留影子草案、不进任何待激活升正队列。
- 乙路径（不选）：冻结下创建只进影子提案草案，正式零改待激活升正。
- 两路不得混用；拒收第三路径；角标改动不算交付。
- 选定理由：题面终态要求「冻结会正式零提案；激活后才可建」，甲路径整笔拒写使正式表
  天然零增，争用语义只需在「冻结写口」与「提案写口」之间互斥，不引入影子表与升正口径。

## 三、锁键取名「冻结议事会互斥」

- 锁键：`freeze:council:{council_id}`（与既有 `snapshot:{id}` 键风格一致）。
- 互斥双方：议事会冻结写口（councils.freeze）与提案创建写口（proposals.create）。
- 胜方继续落库，败方只留争用痕迹，不写正式提案。
  - 冻结持锁胜：frozen 同事务落 councils，并把互斥键落 resource_locks（跨表双写、仓证同源），
    冻结态持续持键不释放。
  - 创建持锁胜：提案正常落 proposals，事务结束释放互斥键；冻结方随后获键时按下方规则复查。
  - 败方：获键失败 → 409，附统一拒写码，写一条 lock_contention 争用痕迹，不写 proposals。
- 争用与取舍分段：
  - 争用段：两个写口并发抢同一 `freeze:council:{id}` 键，靠 resource_locks 的 UNIQUE
    约束原子裁决（try_acquire 捕获 INSERT 撞键，返回 False 而非 500）。
  - 取舍段：冻结态优先，且终态口径「冻结会正式零提案」——冻结写口获键后跨表同源复查，
    该会存在任何未取消 draft 即整笔拒冻回滚（draft 是可公示正式提案而非影子草案，
    须先取消再冻）；创建写口持键后复查 councils，发现已 frozen 即整笔拒写。
- 实测交错（真实 HTTP 双会话 10 轮 + TestClient 15 轮连跑）：
  - freeze 先获键 → freeze 200、create 409（frozen 零提案）；
  - create 先获键 → create 200、freeze 409 留痕，取消 draft 后再冻成功；
  - 两路双 2xx 的幽灵态零发生。

## 四、拒写码与可复现口径

- 拒写码（秘书双栏核对用）：`FRZ-COUNCIL-PROPOSAL-BLOCKED`。
- 409 响应体必须同时带：议事会态 `council_status=frozen` 与拒写码 `reject_code`。
- 禁建失败须可复现且正式提案零增；交班点名议事会号与拒写码。
- 审计动作：`proposal.create.blocked`（只入审计，不入正式提案）。

## 五、三红复现链（各自独占测源，按序打红，测试器〈公示辛账〉）

1. `tests/feat_frz_c_write.py`：冻结议事会仍写入正式 draft 提案（写口拒写验证）。
2. `tests/feat_frz_c_fake.py`：提案页把冻结会提案当成可公示假绿（publishable 假灯验证）。
3. `tests/feat_frz_c_race.py`：两路抢「冻结议事会互斥」无锁双成（race_frozen_council 双会话）。

## 六、分服务救绿（假灯不得同模块，单点补丁无效）

- 锁服务 locks：`freeze_mutex_key` 互斥键助手、`record_contention` 争用留痕、
  `try_acquire` 原子获键、`GET /api/locks/contention` 痕迹查询口。
- 议事会服务 councils：冻结/激活跨表双写互斥键（councils × resource_locks 同事务）；
  获键后跨表复查未取消 draft，命中即拒冻回滚。
- 提案服务 proposals：创建写口先抢互斥键、持键复查冻结态、拒写码 + 零增；
  公示写口冻结态同码拒写；列表/详情出数带 council_status、publishable。
- 审计服务 audit：支持按 action 过滤，供交点点名 `proposal.create.blocked`。
- 法定人数服务 quorum：矩阵头带 council_status、矩阵项带 publishable，
  假灯在跨模块出数口熄灭。
- 提案页：公示按钮只在 publishable=true 时出现，冻结态显拒写提示（不靠置灰动画）。
- 议事会页：状态列与互斥键、持键人同栏可见。
- 仓证同源：议事会状态与提案写入的判定均取自同一连接同事务读到的 councils/proposals 行，
  跨表双写。新增表：lock_contention（争用痕迹，败方只留痕）。

## 七、收工验收

- 逐页点开（HTTP 200 + 模板字段对齐 API 出数）：法定人数页；总览页；治理报表页；
  议事会页；提案页。
- 双会话脚本挂 race_frozen_council：真实 HTTP 十轮幽灵双成 0 次；
  TestClient race 测十五连全绿。禁止无夹具改色——本枪未改任何 CSS/色值。
- 全量 pytest 16 测全绿（8 既有回归 + 8 公示辛账新测）。
- 终态：冻结会正式零提案；激活后才可建；抢败只留痕。口令：冻结禁提案案。

## 八、交班双栏（秘书只核议事会态与拒写码）

- 议事会号：GOV-FROZEN = council_id 3；终态 frozen，持键 `freeze:council:3`。
- 拒写码：`FRZ-COUNCIL-PROPOSAL-BLOCKED`；409 体含 council_status=frozen 双栏。
- 留痕口：`GET /api/audit?action=proposal.create.blocked`、
  `GET /api/locks/contention?resource_key_prefix=freeze:council:`。
- 本卷不含挂票、计票、执行；不含策略簿解冻话术；事故句未粘贴到引用禁作废枪。
