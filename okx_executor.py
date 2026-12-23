#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OKX 本地自动执行脚本（跑在老板自己的设备上，密钥只存在本机 config.json，绝不外传）

功能：
  - 读取同目录 orders.json（每盘由参谋给出），按计划在 OKX 下 USDT 永续单
  - 正式单：限价 post-only 入场，整单一次下，挂市价止盈（TP1）止损
  - 条件单：轮询 15m 已收盘 K 线，收盘价满足触发条件后才按正式单方式下单
    （注：计划中的“反抽乏力确认”属人工判断，脚本不做，触发即下，见使用说明）
  - 正式单入场挂单超过 entry_timeout_hours（默认 4 小时）未成交自动撤单
  - 风控：单笔保证金上限、单日亏损预算（在场风险＋今日已实现亏损，了结自动释放）、在场名义上限
  - 急停：同目录出现 STOP 文件 → 撤销全部未成交挂单并停止运行
  - 模式：dry_run=true 只打印将要发送的请求、不真下单；
          demo=true 走 OKX 模拟盘（需模拟盘 API 密钥，请求头 x-simulated-trading）

用法：
  python3 okx_executor.py --check     只读校验密钥与账户模式，不下单
  python3 okx_executor.py             正常运行（持续轮询）
  python3 okx_executor.py --once      只处理一轮就退出
  python3 okx_executor.py --selftest  离线自测（假传输，不联网、不下单）

v1.1（2026-11-30 晚修，源于首日实盘三坑）：
  - 下单前查可用余额：不够 → 安静等待资金释放（日志节流，不刷屏），计划过期自动作罢
  - 下单/触发监控前先校验 OKX 是否上架该永续：未上架（如 XMR）直接跳过并记一条日志
  - 重复错误日志节流（同单同类错误 5 分钟最多一条）

v1.2（2026-11-30 晚，老板指令“没必要分仓”）：
  - 取消 TP1/TP2 两腿拆分：整单一次下，止盈挂 TP1、止损挂计划止损，
    与试验结算口径（先到 TP1 记胜）完全一致；TP2 不再使用

v1.3（2026-11-30 晚，老板指令“改进吧”）：
  - 启动先打印账户快照：可用余额、在场仓位（方向/数量/均价/浮盈亏）、未成交挂单数
  - 成交后转入仓位跟踪：仓位消失（止盈/止损/手动平仓）时记一条“已了结”并停止跟踪，
    executor.log 即实盘对账底稿
  - 每 30 分钟一条心跳：可用余额、跟踪中仓位数、待触发条件单数

v1.4（2026-11-30 晚，老板定规矩“50 几 U 一单就好，一单了结再下”）：
  - 并发闸：同时最多持一单（config max_concurrent_positions，默认 1）。
    有未成交入场挂单、跟踪中仓位、或账户真实持仓（含手动开的）时，新单一律等空位，
    按 orders.json 顺序排队；条件单等空位期间不判触发，计划过期照旧作罢

v2.0（2026-11-30 晚，老板指令“好好处理下”——终结手动粘贴）：
  - 自动喂单：每 5 分钟从固定地址（GitHub 仓库，见 FEED_BASES）拉取 orders.json，
    有变化才覆盖本地文件，老板不用再粘下载命令
  - 自我更新：仓库里的 executor_version.txt 版本高于本机时，自动下载新版脚本，
    先 py_compile＋--selftest 校验，通过才换文件（不留旧版，只留最新版）、自动重启生效；
    校验不过继续跑旧版。老板不用再粘更新命令
  - 同步失败只记日志（节流），绝不影响下单主循环

v2.0.7（2026-12-01 下午，老板指令“启动器只留最新版本”）：
  - 自更新不再留 .bak 旧版备份：新版先过编译＋自测才换文件，换完即最新版唯一副本；
    启动时顺带清掉旧版本遗留的 okx_executor.py.bak，本机与仓库都只留最新版

v2.0.6（2026-12-01 中午，老板指令“实盘不做条件单，只做现价即时单”）：
  - 喂单入口加口径拦截 _policy_skip：kind=conditional 的计划、以及未带 market 标记的
    计划（限价挂单等非即时单），一律标记 skipped_policy 跳过，实盘只下现价市价单。
    试验账不受影响（条件单照常记账，只是真钱不下）

v2.0.5（2026-12-01 中午，老板指令“撤掉一单限制”）：
  - 并发闸（一单了结再下）整体撤除：多单可同时在场，条件单各自独立判触发，
    不再等空位。config 里的 max_concurrent_positions / dust_threshold_usdt 两键失效、忽略。
    单日亏损预算（在场风险＋今日已实现亏损）与单笔保证金上限照旧，是仅剩的两道闸

v2.0.4（2026-12-01 凌晨，老板指令“不应该是直接下吗”）：
  - 计划加 "market": true 时走市价直接成交：按现价折算张数、ordType=market 不带 px，
    止盈止损仍按计划绝对价挂 attachAlgoOrds；不带该字段的计划行为与旧版完全一致
    （轮次单照旧限价 post-only 保 maker，本字段只给盘外 ad-hoc 直下用）

v2.0.3（2026-11-30 深夜，老板点选“两个都改”——去死板）：
  - 单日预算改“在场风险＋今日已实现亏损”口径：单子了结自动释放预算占用
    （旧口径只进不出，赢了的单也占着预算）；已实现亏损从 OKX 持仓历史取真实数，
    取不到才按最大亏损全额计（保守回退）
  - 并发闸加灰尘豁免：名义 < dust_threshold_usdt（默认 5U）的残仓不算占位

v2.0.2（2026-11-30 深夜，实盘事故修复）：
  - 【事故】自更新校验时子进程跑 --selftest，自测里的 reconcile_positions 会把假状态
    写回真实 executor_state.json，把手机上的“已处理名单”整表覆盖——执行器失忆后
    把 R89-AKE 当新单重下了一遍真单（并发闸拦住了后两条）。根治：自测全程改走
    临时目录（STATE/LOG 路径重定向），并加回归断言“自测前后真实状态文件逐字不变”

v2.0.1（2026-11-30 深夜全面审查后修）：
  - fmt_px 小数位数改用 Decimal 指数推导：旧 log10 写法在 tick=0.5/0.05/0.25 时算错
    （tick=0.5 会把 95.5 格式化成 "96"），可能下错价/被 OKX 拒单
  - round_step 加浮点 epsilon：38.9/0.1 在二进制浮点下是 388.99999…，旧写法直接 floor
    会把价格错降一档（38.9→38.8），入场/止盈/止损都受影响（自测回归用例抓到的）
  - place_plan 的“跳过”分级：结构性不可下（超上限/张数不足）才标记已处理；
    预算暂时不够改为等待重试，不再被误标 skipped 永久丢弃（跨日预算重置后能自动恢复）
  - 自更新加版本一致性校验：版本文件与代码内 VERSION 对不上时拒绝更新，
    防版本错位导致每 5 分钟重启一轮的死循环

v2.0.8（2026-12-01 晚，老板嫌 25U 寒酸）：
  - 单笔保证金工作参数 25→50U、单日预算 30→60U，改用代码常量
    （WORKING_MAX_MARGIN_USDT / WORKING_DAILY_BUDGET_USDT），
    原 config 两键（max_margin_per_order_usdt / daily_max_loss_budget_usdt）失效

v2.0.9（2026-12-01 晚，老板令“24 小时在线、捕捉到机会秒出手”）：
  - 喂单拉取间隔 300 秒→60 秒（FEED_SYNC_SECONDS），压缩信号到成交的延迟

v2.0.10（2026-12-01 晚，主代理审计修复）：
  - reconcile_positions 同标的同方向拆单了结记账按组只计一次：
    OKX 端聚合仓位只有一笔已实现盈亏，旧逻辑逐条各计一遍会虚增
    day_realized_loss、误拦后续单（BudgetWait）；取不到实现盈亏时
    改按组内各单 risk 之和计一次

v2.0.11（2026-12-01 深夜，老板令“保证执行器正常运转”）：
  - load_json 加损坏隔离：状态/配置文件解析失败时改名 .corrupt 留证并用
    默认值继续，不再让执行器在启动阶段直接崩掉（状态写入本就是
    tmp+replace 原子替换，此为兜底）
  - 日志加大小轮转：executor.log 超 5MB 自动转存 .old 一份，防长期
    运行把手机存储写满
  - 主循环加连续失败自重启：tick 连续异常 30 轮（约 10 分钟）自动
    execv 重启进程，清掉卡死的连接/句柄状态；成功一轮即清零计数

v2.0.12（2026-12-02，亏因解剖教训“浮盈 ≥1R 后仍全额止损 15 笔 −445U”）：
  - 保本移位：已成交仓位浮盈达 +1R（顺向幅度 ≥ 初始止损距离）时，
    用 POST /api/v5/trade/amend-algos 把附带止损单的触发价原子改到
    入场价（保本位）——不撤单不重挂、全程无“无止损”窗口；不传
    cxlOnFail（默认 false），改失败原止损原样保留、下一轮重试；
    成功才置 breakeven_moved 并把该仓 risk 记 0（预算随之释放，
    此记账口径为待审查决策点，见 manage_breakeven docstring）；
    --once 模式不触发移位；旧状态无入场/止损字段的存量仓跳过

v2.0.13（2026-12-02，实测手机链路 SSL 瞬断修复）：
  - 只读 GET 请求遇传输层错误（SSL UNEXPECTED_EOF、超时、连接重置）
    自动重试，共 3 次尝试、退避 1.5s/3s，每次重试重新签名；
    此前请求单次尝试，2026-12-02 00:44/00:51 两轮仓位复查被瞬断
    整轮打掉（错误被捕获节流记录，未伤仓位保护，但对账侦测被延后）
  - POST（下单/改单）绝不重试：结果未知时盲重试可能重复下单，
    宁可由状态机下一轮核对（保本移位本身即逐轮重试）

v2.0.16（2026-12-02，保本移位存量补录）：
  - v2.0.12 上线前已在场的存量仓，watching 条目缺 entry/stop/direction，
    manage_breakeven 一直算不出 R 而跳过、不在保本覆盖内。本版新增
    backfill_breakeven_fields：每轮对缺字段条目尝试补录——entry 取 OKX
    当前仓位 avgPx，stop/take_profit 取该 inst＋方向下待生效 algo 单的
    触发价；安全闸：候选 algo 的止损价必须全部一致、止盈价也全部一致
    （无歧义，成对同价双单属此类）才补，价不唯一/无 algo/仓位不存在
    一律不补、记日志下轮再试。补录只写 state 字段，绝不下单/撤单/amend；
    补完由 manage_breakeven 正常接管。dry_run/--once 不补录

v2.0.17（2026-12-02，全量代码深读后的一揽子修复）：
  - F3 自更新防降级：远端版本须严格大于本机 VERSION 且严格大于历史见过的
    最高版本 state["max_seen_version"] 才接受，CDN 缓存吐旧版本不再能降级
  - F4 急停撤单覆盖 partially_filled（部分成交单），并逐单校验撤单 sCode
  - F5+F6 喂单序号与内容绑定：feed_seq.txt 新格式 "N:sha256(orders 原文)"，
    哈希不符该源整对作废；双源都有效取序号较大者；旧格式纯整数兼容
  - F1 下单前按 clOrdId 反查：上一轮 POST 响应丢失时先查单，单已在则收编
    进 placed、不重复下单；查单异常/code 非 0 本轮不下单（绝不盲下）
  - F2a place_plan 成功路径在同一次落盘里先写好 handled，与 placed 原子落盘
  - F2b 状态文件损坏恢复出的空状态带 recovered_corrupt 标记：见标记停新单
    （其余流程照常），标记持久保留至人工换状态文件，防失忆重下
  - F7 市价单回退加闸：拉不到现价不下单（禁止用计划价估算张数）；现价已越
    止损/止盈永久跳过；相对计划入场偏离 >5% 暂缓等清喂单/价格回归
  - F8 下单前方向序关系校验：多 stop<entry<tp、空 tp<entry<stop，计划价与
    市价单 ref_entry 各验一遍，不过永久跳过
  - F10 tick 开头每轮先 _roll_day()，切日不再只靠 place_plan 顺带触发
  - F12 保本 amend 收到 sCode 非 0 响应时清除缓存的 algo_id，下轮重新认单
  - F13 查询空响应不当事实：positions/order_status 先查 code，非 0 抛错让
    本轮按失败处理；manage_placed 超时撤单须 sCode=0 才摘除 placed
  - F15 tick 订单循环逐条校验计划结构，畸形条记日志跳过、不打断整轮
  - F16 save_json 落盘 fsync：tmp 写完 flush+fsync 再 replace，目录补 fsync
  - F11 保本补录再加张数唯一性闸：候选 algo 的 sz 集合须恰好一个值才补

v2.0.18（2026-12-02，平仓指令通道）：
  - 新增 commands.json 指令文件（与 orders.json 并列、同走仓库双源同步，
    同步周期同为 60 秒）：主代理经仓库下达平仓指令，执行器逐条执行——
    {"id": "CLOSE-...", "action": "close", "symbol": "PIEVERSEUSDT",
     "fraction": 1.0}；fraction 可选、默认 1.0、范围 (0,1]
  - commands_seq.txt 序号机制与 feed_seq 完全同构：新格式
    "N:sha256(commands.json 原文)" 与内容绑定、哈希不符整对作废、双源取
    序号大者、旧纯整数格式兼容、序号回退整轮忽略——防 CDN 旧指令复活
  - fraction>=1 走 POST /api/v5/trade/close-position 全平（该接口无返回
    订单号：POST 发出且 code=0 即记成功；POST 绝不重试，沿用 request 口径）；
    fraction<1 查持仓张数、按 lotSz 向下取整，下 reduce-only 市价单部分平
  - 指令 id 记入 state["handled_commands"] 并逐条 save_json 原子落盘
    （与 placed 同标准），防状态丢失后重复平仓；查无持仓记日志跳过并标
    handled；畸形指令（非对象/缺 id/symbol）记日志跳过、不堵整轮（同 F15）；
    其他 action 记日志跳过并标 handled；单条执行异常不标 handled、下轮重试
  - v2.0.27 起新增 cancel 动作：{"id", "action": "cancel", "plan_id",
    "symbol"} 撤该计划未成交的限价入场单、释放被占资金（见 v2.0.27 条）

v2.0.19（2026-12-02，账户快照上报——主代理对账不再等截图）：
  - 执行器本来就能用自己的 key 查账户：新增把账户快照（USDT 总额/可用、
    当前持仓逐仓明细、positions-history 最近 20 条）定期提交到喂单仓库的
    account_snapshot.json，主代理读仓库即可对账
  - 写仓库走 GitHub contents API（先 GET 取 sha、404 走创建、再 PUT），
    凭据是可选的 github_token（用户本人粘贴进手机、不经聊天）：来源
    优先 config 字段、字段为空回退同目录 github_token.txt 纯文本文件
    （首选路线，免手改 JSON 写坏导致启动失败）；两处都空 = 上报关闭
  - token 只许碰 account_snapshot.json 这一个文件路径（URL 写死），
    不得用于仓库内任何其他文件；快照内容不含 token
  - 节奏：与喂单同步同处 tick 框架、每 5 分钟至多一次（内存时间戳节流，
    重启后首轮可立即报）；取数全走现有已签名 GET 通道，不新增 OKX POST；
    任一环节失败只记日志、跳过本轮、不重试、不影响主循环与喂单/下单

v2.0.20（2026-12-02，修复 F1 反查误判 51603——新单被永久卡住）：
  - 根因：v2.0.17 的 F1 下单前 clOrdId 反查把任何 code!="0" 都当查询
    失败抛 BudgetWait 下轮重试；但 OKX 对从未下过的 clOrdId 返回的
    正是 code=51603（Order does not exist）——那是「无此单」的正常
    回答。于是 F1 上线后第一笔新单 R5-EU-SOXL 每轮反查都得 51603、
    每轮都被 BudgetWait，卡了 20 分钟下不出去（用户手机日志实锤：
    「下单前反查 R5-EU-SOXL 返回 code=51603，本轮不下单」循环）。
    自测没抓到是因为 Fake 客户端对反查返回的是 code="0"+空 data，
    与真实 OKX 行为不符
  - 修法（只动反查判定）：code=="51603" → 视为无此单（qrows=[]），
    照常往下走正常下单；code=="0" → 原逻辑（收编/下单）；其余非 0
    code 与请求异常 → 维持 BudgetWait 本轮不下，保守口径不动
  - 自测新增回归两条：反查 51603 应继续 place_order 并记 placed；
    反查其他非 0（如 50011）仍 BudgetWait 且不发下单 POST

v2.0.21（2026-12-02，自测在手机环境不密封——真 token 文件让自测必挂且逃逸写仓库）：
  - 根因：v2.0.19 快照自测第一例只把 config 的 github_token 设为空，但
    _resolve_github_token 还会回退读同目录 github_token.txt——手机上该文件
    真实存在（快照通道的真 token），于是「空 token」例实际拿到真 token、
    发出真实 GitHub 请求，断言「零请求」必挂（用户手机跑 .new 自测
    traceback 实锤）；旧有的 GH_TOKEN_PATH 临时替换只罩住排在后面的 txt
    回退一例，罩不到排在前面的 eS0 等例。本地目录没有该文件，所以本地
    三版 Python 全过、测不出。附带险情：逃逸的真请求曾把仓库
    account_snapshot.json 覆盖成测试形状的空数据
  - 修法一（自测密封）：整段快照测试包进单处 save/restore＋try/finally——
    第一例之前先把 GH_TOKEN_PATH 指向临时目录里一个不存在的文件，段末
    finally 统一恢复原值并清理临时目录（与旧的局部替换合并成这一处）；
    txt 回退例在段内改用该密封路径写自己的临时文件。这样脚本同目录放有
    真实 github_token.txt 时跑 --selftest 也必须全过且零真实请求（该场景
    已人工模拟验证：同目录放假 token 文件＋假 key config 跑自测通过；
    运行时自测无法自创同目录场景，只在自测注释里留说明备查）
  - 修法二（快照防空覆盖）：_upload_snapshot 在 PUT 前加闸——组装结果
    balance.total 为 None（OKX 侧余额没取到）时整段跳过不 PUT、只记一条
    节流日志，防空壳快照覆盖仓库里上一份好快照；正常路径行为不变。
    自测新增回归一例：余额返回空 data 时 GitHub 侧零请求

v2.0.22（2026-12-02，提速——压缩信号到成交的延迟）：
  - 喂单同步间隔 FEED_SYNC_SECONDS 60 秒→10 秒，主循环间隔
    poll_seconds 默认 20 秒→5 秒（config 里显式配了仍以 config
    为准）；常态下单延迟由 1–2 分钟降至约 20 秒内。其余交易
    逻辑、风控口径、状态机全部不变，只动这两处节奏常量/默认值

v2.0.25（2026-12-02，记账口径三修——F9/F14 定案）：
  - F9 已实现盈亏串账：_realized_pnl_latest 加 since_ts 参数——只取
    平仓时间（uTime）≥ since_ts−300 秒的历史行，reconcile 传组内最早
    的跟踪起始时间；本集平仓行还没落库时不再误取上一集的盈亏记账，
    无合格行返回 None 走 risk 回退
  - F14a 部分成交风险双计：manage_placed 对 partially_filled 按成交
    比例切分风险——watching 记已成交部分、placed 记未成交部分
    （risk_full 锚定原值只补一次），_budget_used 不再把同一笔算两遍
  - F14b 保本后 risk=0 了结漏查：reconcile 每组一律先查实现盈亏
    （含 risk=0 的保本仓），小亏了结照记 day_realized_loss；查不到
    才按 total_risk 回退。manage_breakeven 的「待审查决策点」就此
    结案：预算口径保留 risk=0、记账口径独立（见其 docstring）

v2.0.24（2026-12-02，ntfy 服务地址改 envs.net）：
  - 主代理侧网络到不了 ntfy.sh（出口代理 403），实测同类公共实例
    ntfy.envs.net 双边可达，NTFY_BASE 改指 envs.net；协议、主题派生、
    加密与序号闸全部不变，feed_push.py 同步改指

v2.0.23（2026-12-02，ntfy 推送通道——信号秒级到达的快车道）：
  - 新增订阅式推送通道：主代理把与 GitHub 通道同序号的 orders/commands
    加密后 POST 到 ntfy.sh 的派生主题，执行器后台 daemon 线程订阅 /json
    流，1–3 秒内收到、验签解密后按 kind 落 orders.json/commands.json 并
    推进 state 序号（序号闸与 _sync_feed/_sync_commands 同口径：序号回退
    忽略、已启用序号时缺失/异常整条丢弃）；下单与平仓执行仍走主循环既有
    路径——commands 只落文件与序号、绝不在订阅线程里执行，执行由
    _sync_commands 在 GitHub 同步到同一份指令时按 handled_commands 去重
    触发（发布端两条通道同发同序号，GitHub 侧最迟下一轮询周期跟上）
  - 加密（仅标准库，与 feed_push.py 逐字一致）：master＝32 字符十六进制
    串的 utf-8 字节；topic＝"okxfd-"＋sha256(master) 前 24 位十六进制；
    enc_key＝sha256(master＋b"|enc")；nonce 16 字节随机，keystream 第 i
    块＝HMAC-SHA256(enc_key, nonce‖i 大端 4 字节)，明文 XOR 得 ct；
    tag＝HMAC-SHA256(enc_key, b"tag"‖nonce‖ct)[:16]；密文文本＝
    base64(nonce‖ct‖tag)；解密先 hmac.compare_digest 验 tag、不过丢弃
  - 密钥来源与 github_token 同构：config 的 ntfy_secret 字段优先，其次
    同目录 ntfy_secret.txt（整文件 strip）；两处皆空 → 不启线程、零请求，
    行为与旧版完全一致。GitHub 轮询通道原样保留（备份＋脚本自更新），
    两通道同序号＋handled 去重，谁先到谁生效、不重复下单；dry_run 时
    订阅照常、只记日志不落文件。订阅断线 5 秒重连（节流日志）

v2.0.26（2026-12-03，老板指令“完全走现价现下单白白浪费太多机会”——实盘改双模式）：
  - _policy_skip 放开限价挂单：计划带 "limit": true（且非条件单）照常下——
    post_only 限价挂在计划入场价、止盈止损随单 attachAlgoOrds、成交即生效；
    挂单生命周期沿用既有 manage_placed（entry_timeout_hours 默认 4 小时未
    成交自动撤、部分成交按比例切分风险、成交转仓位跟踪、保本移位照常接管）
  - 下单前现价只判计划生死：现价已越过计划止损/止盈 → SkipPlan 永久跳过；
    不做市价单的 5% 偏离暂缓（挂着等回踩/反抽正是限价模式的用途）。现价已
    到/越过入场价（多：现价≤入场、空：现价≥入场）时改用普通限价 ordType=
    limit 立即以不劣于入场价成交，不再用 post_only 干等
  - 市价模式（market: true）行为不变；条件单与无 market/limit 标记的计划
    照旧硬拦。双模式的模式选择在主代理喂单时按入场价与现价距离决定

v2.0.27（2026-12-03，远程撤单——死结构委托单不再占住资金）：
  - commands 通道新增 cancel 动作：{"id", "action": "cancel", "plan_id",
    "symbol"}——主代理复核在挂限价入场单结构已坏时下达，执行器撤该
    计划的未成交入场单、释放被占资金，不必等 entry_timeout_hours
    （默认 4 小时）超时
  - 撤前先查 accFillSz：零成交撤成后摘除 placed；部分成交保留 placed，
    下一轮 manage_placed 按 canceled 分支把已成交部分转 watching
    （复用 F14a 切分逻辑）；撤单成功口径与超时撤单一致（code=0 且
    data[0].sCode=0），失败抛错不标 handled、下轮重试；缺 plan_id、
    无在挂单记日志跳过并标 handled（幂等）

v2.0.28（2026-12-03，撤单指令竞态修复）：
  - _exec_cancel_command 撤前先判订单状态：state=filled 不再强撤
    （保留 placed 交 manage_placed 转 watching，备注 already_filled）；
    state=canceled/mmp_canceled 不再强撤（零成交当场摘除、部分成交
    保留条目）；只有 live/partially_filled 或查不到状态才真撤。旧版
    对已成交/已取消的单强撤必然 sCode 非 0、抛错不标 handled，指令
    会被每轮同步反复重试报错

v2.0.29（2026-12-03，远程开关 halt/resume——老板令“各个启动器给我开个手动开启关闭通道”）：
  - commands 通道新增 halt / resume 动作：{"id", "action": "halt"}
    （无 symbol 字段，_process_commands 在 id+symbol 校验前先分流）；
    handled_commands 去重、dry_run 不执行不落 handled、
    recovered_corrupt 在位时不执行，口径与 close/cancel 一致
  - halt：state["halted"]=True 立即 save_json 落盘（进程不退出），
    随后 cancel_all_open 撤销全部未成交挂单释放资金（撤单失败只记
    日志不抛、标志已落盘为准），handled 备注 "halted"；resume：清
    halted 落盘、恢复新单处理，备注 "resumed"
  - tick 下单闸：halted 在位时跳过 orders 下单遍历——不标 handled、
    不动 orders 文件，resume 后排队计划照常处理；喂单/指令同步、
    仓位管理、保本移位、快照上报全部照常
  - 账户快照顶层加 halted 字段，主代理读快照即可确认开关状态
  - 与 STOP 文件的区别：STOP 是本机急停（撤单＋退出进程，重启须跑
    start_termux.sh）；halt 是远程软开关（不退出进程、可远程 resume）

v2.0.30（2026-12-04，commands 改 ntfy 送达即执行——老板令全走 ntfy 减审批卡）：
  - _sync_commands 新增本地落盘处理口 _process_local_commands：GitHub
    序号落后于 ntfy 已落盘序号（或 GitHub 双源拉不到/缺序号）时，不再
    整轮跳过，改读本地 commands.json 按 handled_commands 去重执行——
    close/cancel/halt 指令 ntfy 送达后下一 tick 即执行，不再等主代理
    推 GitHub 同序号触发（旧口径下平仓要等审批卡放行 GitHub 推送，
    急跌时平仓被卡等十几分钟的风险大于双源确认的收益）
  - 安全口径不变：ntfy 载荷 HMAC 验签＋序号闸单调递增＋handled_commands
    id 去重＋dry_run/recovered_corrupt 拦截全保留；GitHub 通道降为备份
    （同序号到达时 _process_commands 去重、不会重复执行）
  - orders 本就 ntfy 送达即下单（落盘后 tick 既有路径处理），本版不动

v2.0.31（2026-12-05，机械型武装线本地盯线——决策前移：武装即预批、触发即下）：
  - 新增 watch 通道：主代理把机械型条件单（触发/作废可由 15m 收盘价与
    量比完全判定）在武装时过实盘筛预批，翻译为结构化 watch 计划经
    ntfy watch 通道（kind="watch"，独立序号闸 watch_seq、落盘文件
    watch.json）喂入；watch 只走 ntfy（时效优先，GitHub 备份通道不承载，
    在盯覆盖由巡盘读快照 active_watches 核对）。执行器主循环每轮以
    已收盘 15m K 线逐根评估（作废优先于触发；trigger.vol_ratio_min 为
    强确认量比门槛——触发根量须 ≥ 此前 8 根已收盘量均值 × 门槛）
  - 触发即按预批单市价执行（复用 place_plan 全套校验：序关系、余额
    预检、现价偏离暂缓等）；触发时硬闸复核：halted/recovered_corrupt
    在位不评估（不推进评估位、恢复后续评）、同 id 已 handled 不重复下、
    过期/作废出局、可用余额不足目标保证金时按灵活口径下调（下限
    10U，再不足记 skipped_funds 出局）；place_plan 暂缓类失败
    （BudgetWait/InsufficientBalance）记 pending_fire，15 分钟内逐轮
    重试、超时出局记 fire_failed；永久跳过（SkipPlan）记 skipped_plan
  - 状态：state["watches"] 存活动 watch（last_eval_ts 逐根去重、
    pending_fire），state["watch_done"] 记终局防落盘文件残留复活，
    state["watch_events"] 留最近 20 条事件；watch.json 为全量武装集，
    文件删除即撤线；commands 新增 cancel_watch 指令（{"id",
    "action": "cancel_watch", "watch_id"}，无 symbol 字段）远程撤线
  - 账户快照顶层加 active_watches（在盯清单）与 watch_events（最近
    10 条），主代理据此对账与核覆盖；模糊型线（滞涨、长下影、lower
    high 等形态判断）不走 watch——由云端钩子进区叫醒主代理裁决

v2.0.32（2026-12-05，watch 武装时刻下限）：
  - watch 评估加 armed_at 下限：只评估武装时刻之后收盘的 15m 根，
    防武装前已收盘的旧根被当作触发证据（详见 _manage_one_watch 注释）

v2.0.33（2026-12-06，用户批准——实盘出场改分段止盈，仅实盘执行、试验侧无关）：
  - place_plan 附带 algo 改三单拆分（只对新计划生效，存量仓及其既有
    algo 单不动）：止损单覆盖全仓、TP1 单挂总张数 50%、TP2 单挂余仓；
    张数拆分按 lot 步进向下取整、TP1 不小于 minSz，余仓不足 minSz 时
    退化为 TP1 全仓（split_tp_sizes）。TP2 价读计划 take_profit2，
    缺失或序关系不成立时按约 3R 约定值（entry ± 3×|entry−stop|）回退
  - 保本移位行为不变（达 +1R amend 止损触发价到入场价）：认单改走
    _find_sl_algo_split 认 SL-only 单（锚：原始止损价 sl_px／移位后
    缓存的 algo_id）；存量仓仍走原双价认领，一字未动
  - TP1 部分成交后余仓止损同步：reconcile_positions 检测到分段仓
    仓位缩量时，amend-algos（newSz）把止损单张数对齐余仓；不依赖
    交易所自动缩量——若查得止损单已缩到余仓张数，只更新账面 sl_sz
    不重复 amend（口径见 _sync_split_sl_sz 与自测注）

v2.0.34（2026-12-06，深挖审计第 6 项，用户裁定修）：
  - 分段止损张数同步加同标的同向并发守卫：同 (inst, posSide) 有 >1 条
    分段仓在场时，OKX 仓位是聚合值、无法归属单条记录，reconcile 本轮
    整组跳过张数同步（防漏同步、防把止损 amend 成聚合张数的超覆盖），
    每组每小时节流记一条日志注明跳过原因与组内单号；单条组同步行为
    与 v2.0.33 一致，保本改价等其余路径不动

v2.0.35（2026-12-06，用户批准）：
  - TP2 回退序关系修复（place_plan 回退路径）：计划缺 TP2 或 TP2 非法时，
    回退 TP2 取「3R 处价格」与「TP1 再向外推 1R 处价格」两者中离入场价
    更远的一个，保证回退 TP2 恒在 TP1 外侧（旧口径只取 3R，TP1 的 R＞3
    时回退 TP2 反落到 TP1 内侧）；回退值仍不在 TP1 外侧（数据异常）时
    退化为不挂 TP2、TP1 全仓出场。存量仓 attach/止损同步路径与 v2.0.34
    并发守卫不动
  - 序号闸收紧：seq 等于已处理值时，仅当内容 sha256 与上次落盘内容完全
    一致才幂等接受（靠既有 handled 去重不重复执行），内容不同整对拒绝
    并记日志；seq 小于已处理值拒绝、大于正常接受（均保持）。ntfy 三通道
    共用 _ntfy_apply 一处改，GitHub 侧 _sync_feed/_sync_commands 各一处
  - 死代码清理：删除 tick 内 conditional 触发分支——_policy_skip 已前置
    拦截全部 conditional 计划（标 skipped_policy），该分支永不可达；
    trigger_hit 函数保留（自测直调覆盖其判定逻辑）

v2.0.37（2026-12-06，split_tp 保本已移位仓认领失败修复）：
  - split_tp 认领旧 OCO 加 algo_id 锚点回退：保本移位后记录 sl_px
    过期（盘口止损已改到入场价），双价认领对不上时，若记录缓存的
    algo_id 在盘口且 tpTriggerPx／张数／posSide 与记录一致，即接受
    为旧 OCO（新三单止损价仍取盘口实际触发价）；任一不符仍拒绝，
    防认错单。无缓存 algo_id 时仍走原拒绝路径
  - 保本移位成功后同步更新记录 sl_px 为新止损价，使记录与盘口保持
    一致，防止今后其他认领路径再因过期价认不上单；_find_sl_algo_split
    两锚（sl_px／algo_id）在此改动后仍各自正确

v2.0.38（2026-12-07，审计确认的可靠性漏洞修复）：
  - ntfy 订阅重连带 since 回放：旧版重连 URL 无 since 参数，断线窗口
    内发布的增量 commands（close/cancel 等）会被静默丢失，只能靠快照
    对账事后发现再重发兜底。现每次连接（含重连）按最后成功消费的
    消息 id 拼 ?since=<id>（锚点双写内存与 state["ntfy_last_msg_id"]、
    进程重启不丢），服务端在同一条连接上先回放锚点之后的缓存消息
    再续推实时消息，断线窗口内的消息自动补投
  - 锚点只在消息被 _ntfy_handle_message 处理完毕（落盘／幂等接受／
    序号闸丢弃均算处理完毕）后才推进，永不越过未处理消息；补投消息
    仍走 _ntfy_apply 序号闸（回退忽略、同序号同内容幂等接受、异内容
    拒绝）与主循环 handled_commands 去重，不会重复下单/重复执行
    指令。无锚点（首次运行）行为与旧版一致；交易语义一字未动

v2.0.41（2026-12-08，快照可观测性——老板指出晚间合并后变慢、NEAR 等待资金一案靠猜耗了 50 分钟）：
  - 账户快照顶层加 applied_seqs（feed/commands/watch 三通道已应用序号）
    与 waiting_plans（orders.json 中尚未 handled 的计划逐条列 id/标的/
    方向/入场/保证金/required_available，其中 required_available＝
    margin＋max(1U, margin×4%)，即下单前资金校验的真实门槛）：主代理
    一帧快照即可区分「未送达／已消费但在等资金／已下单」，不再靠
    可用余额冻结与否反推。只读组装、不新增任何请求、不动交易语义

v2.0.52（2026-12-18，PI 开火未成交根因坐实：OKX 地区合规限制
「You can't trade this pair or borrow this crypto due to local
compliance restrictions」——该标的在本账户不可交易，非隧道非参数）：
  - place_plan 遇合规限制拒绝改抛 SkipPlan 终局（标记已处理），
    不再无限重试；watch 开火同路径自动记 skipped_plan 出局

v2.0.51（2026-12-18，PI watch 触发开火未成交且原因不可见案）：
  - _fire_watch 捕获 place_plan 的非暂缓类异常（OKX 拒绝/网络错误等），
    记 watch_event「fire_error」带原因原文（同因去重、原因变化才再记），
    保持 pending_fire 窗口内重试——此前异常只进手机日志、快照只有
    triggered 一条，主代理无从判断卡在哪一步
  - tick 订单路径同理：place_plan 异常记 state["order_errors"]（最近
    10 条 id/ts/原因），快照顶层带 order_errors 上报
  - 交易语义不变，只加可观测性

v2.0.50（2026-12-15，用户令「在场单按新规重设」）：commands 新增
relayout_tp 指令 {"id","action":"relayout_tp","symbol"}——把带锁利段的
在场仓重设为新出场口径：SL 全仓不动，先挂新 TP2（总张数−TP1 张数、
reduceOnly/mark），再撤锁利单与旧 TP2，更新 watching（lock_sz=0/
lock_px=None/lock_r=0/tp2_sz 新值）；任一步失败回滚新挂单、备注
relayout_failed，不留裸仓。
v2.0.49（2026-12-15，用户裁定「只砍锁利改余仓 75%」，依据沙盘
sandbox_lockprofit_20261215.md：77 单回放锁利成本 −154.58U）：新单默认
取消 +0.5R 锁利段（lock_r 缺省改 0；计划显式给 lock_r>0 仍可启用
锁利段、兼容旧单）；无锁利时分段改 TP1 平 25%（原仓口径）／余 75%
跟 TP2（split_tp_sizes 由 50/50 改 25/75，split_tp 存量改造指令同口径）；
+1R 保本移位保留（事件仓 be_trigger_r=0.5 保本照旧、无锁利叠加）；
存量仓不 retroactive。
v2.0.48（2026-12-11，用户裁定方案一锁利半上线）：新单默认 +0.5R 先平 25% 锁利——
  入场 attachAlgoOrds 改四单：SL 全仓／锁利单（entry±0.5R，25%）／TP1 单
  （25%，原仓口径；与锁利合计 TP1 前落袋 50%）／TP2 单（50% 余仓）。计划可带
  lock_r 改触发 R（合法 [0,1)，0=关锁利退回 TP1 50%/TP2 50%）；锁利价越过或
  等于 TP1、或张数拆不出三段（minSz）时自动退回旧分段。存量仓不 retroactive。
  事件仓 be_trigger_r=0.5 保本移位与锁利同点触发、互补不重复（一个移止损、
  一个平 25%），照常叠加。
v2.0.47（2026-12-11，CPI 后执行器批次九项——全权委托内执行层维护，
不改任何交易规则数字/口径）：
  - ① split_tp 残留触发价字符串直比（旧 OCO tpTriggerPx、幂等 _existing
    的 sl/tp 三处）改 px_eq 数值比较（TRUST 尾零案同款收尾）。
  - ② cancel 对未下单计划如实回报：等待中计划（orders.json 未 handled）
    标 cancelled_waiting 并写 handled 封死后续补下；未触发 watch 撤线
    标 cancelled_watch_not_fired；已 handled 回报原状态；真未知标
    skipped_unknown_plan_not_placed，绝不假报已撤。
  - ③ 快照 waiting_plans 的 required_available 改按生效保证金（放大/
    margin_final 后实值）算，与 place_plan 资金校验同口径，并增列
    margin_effective。
  - ④ _margin_final 由计划字典约定改为代码强制：place_plan 只认内部
    参数 _margin_final（watch 路径传），外部计划自带该字段一律忽略。
  - ⑤ 新单 attachAlgoOrds 与 split_tp 新挂 algo 触发价类型改 mark；
    在场存量 algo 不迁移（保本 amend 不带类型字段、原 last 保持），
    快照 algos 增报 sl_type/tp_type、仓位增报 be_moved/be_trigger_r
    供两实例同帧对照（⑧）。
  - ⑥ 逐单 be_trigger_r：计划可带（事件仓 0.5、缺省 1.0，合法 (0,3]，
    非法 SkipPlan），随 placed→watching 透传，manage_breakeven 按
    fav ≥ dist×be_trigger_r 移位；存量仓无字段按 1.0 不变。
  - ⑦ 事件直打 IOC 封顶：计划带 event_ioc=true（须 market）时改
    ordType=ioc＋限价封顶 entry±0.5R（R=|entry-stop|，与 SOP 成交
    偏离杀线同界；optimal_limit_ioc 无 px、保证不了 0.5R 上界，故
    用 IOC 限价实现封顶），普通市价单不变。
  - ⑧ 两实例保本同帧对照：快照逐仓 be_moved/be_trigger_r（见⑤）＋
    自测双实例同 watching/同现价同帧均移位用例。
  - ⑨ 正式逐单独立定额：计划带 margin_final 时按该值下单、不被
    margin_scale 放大（watch order 同口径）；tick 入口保证金闸改按
    生效保证金对本实例上限 _max_margin() 校验（acc2 margin_final=100
    对上限 120 放行、一号 100 对 50 拦截），取消 acc2 折半喂法的前提。

v2.0.46（2026-12-10，net_mode 归一化——二号首单卡单实证修复）：
  - get_pos_mode 归一化：OKX config 接口 posMode 原值是 "net_mode" /
    "long_short_mode"，旧版原样存下、place_plan 拿 "net" 直比永不命中，
    单向持仓账户被误判双向、set-leverage 误传 posSide=long/short 被
    OKX 51000「Parameter posSide error」拒，每轮死在设杠杆（2026-12-10
    二号首单 WIF 卡约 1 小时，用户发来日志坐实）。归一化后内部只存
    "net" / "long_short_mode" 两值，下游口径不变；双向账户行为零变化。
  - 自测新增 net_mode 用例：config 回 net_mode 时空单 set-leverage
    不带 posSide、下单体 posSide="net"、归一化结果为 "net"。

v2.0.45（2026-12-09，分账户定向——老板裁定两号资金独立、不要求同步）：
  - config 新增 instance_id（默认 "main"，只认 main/acc2，非法回退 main）：
    第二实例配 "acc2"。计划（orders）、指令（commands）、watch 计划可带
    target 字段（"main"/"acc2"；缺省或 "both" = 两实例都处理，向后兼容）：
    非目标实例在 tick / _process_commands / _process_local_watches 三处
    入口跳过——计划与指令标 handled（skipped_target）防重复评估，watch
    计划不进本地武装集。用途：一号没钱、二号有钱时单子只下二号，一号
    不再把别人的单挂进 waiting_plans 等资金释放后过期补下（陈旧执行）。
  - 启动日志改打印生效值：单笔保证金上限按 _max_margin()（config
    max_margin_usdt 优先）、单日亏损预算明示已停用，不再打印写死常量
    （v2.0.44 遗留小修，老板 2026-12-09 令迟点处理、本版一并修）。

v2.0.44（2026-12-09，双实例同步执行——第二账号镜像，主代理按老板令开发）：
  - config 新增 margin_scale（默认 1.0，合法区间 (0, 5]，非法回退 1.0）：
    place_plan 下单保证金＝计划 margin_usdt × margin_scale，张数、余额
    预检、最大亏损核算同按放大后口径；orders.json 落盘内容不改（序号
    哈希绑定口径不变，两实例落盘逐字一致）。第二账号本金约为主账号
    2.3 倍，配 margin_scale=2 实现同步放大（25U 档→50U、50U 档→100U）。
  - config 新增 max_margin_usdt（默认空＝沿用 WORKING_MAX_MARGIN_USDT
    50U）：place_plan 的保证金上限改按本项校验，放大实例配 120U；
    tick 入口对原始计划保证金的 50U 校验不变（喂单口径不放大）。
  - config 新增 snapshot_file（默认 account_snapshot.json，只许裸
    .json 文件名，非法回退默认）：快照上报路径改由 _snapshot_url()
    按本项组装，第二实例配 account_snapshot_2.json + 自有 token
    （只限该路径），两实例快照互不覆盖；token 来源口径不变。
  - watch 触发下单路径同按 margin_scale 放大（灵活下调后以
    _margin_final 标记防 place_plan 二次放大）。

v2.0.43（2026-12-09，触发价比对去尾零——TRUST/LIT 实盘案）：
  - _find_algo 双价认领、v2.0.42 拆分兜底、_find_sl_algo_split、保本补录
    去重四处触发价比对改数值比较（px_eq / _px_norm）：本地 sl_px 经
    fmt_px 按 tickSz 格式化（如 0.066 → "0.0660"），OKX 返回的
    slTriggerPx 按交易所口径去尾零（"0.066"），字符串直比永远对不上。
    实盘后果：TRUST 止损 0.066 的 SL-only 单认领不上，TP1 部分成交后
    止损张数 310→155 未同步；LIT 空达 +1R 后保本移位亦未触发（SL 仍
    2.08）。止损/止盈单本身挂在交易所侧、触发照常成交（且 reduceOnly，
    超量止损只会平掉余仓、不会反向开仓），缺的是执行器侧的移位与同步。
    修复后两路径恢复；其余认领语义（张数、posSide、歧义拒绝）一字未动

v2.0.42（2026-12-08，保本移位认领兜底——ALGO 存量仓盘口已是拆分结构但记录缺 split_tp 标记）：
  - _find_algo 非 split 双价认领失败后加拆分结构兜底：盘口存在 posSide
    一致、张数＝记录全仓张数、slTriggerPx 与记录 sl_px 一致、
    tpTriggerPx 为空的 SL-only 单且恰好一张时，按拆分结构认领该单，
    由 manage_breakeven 照常 amend 到保本价并同步记录 sl_px；候选多于
    一张视为歧义拒绝（防认错单）。ALGO 案即此结构（SL-only 全仓单＋
    TP1/TP2 独立单，记录无 split_tp），旧路径要求同一张单同时带 sl+tp
    两价、结构上永不命中，达 +1R 后每轮只记「没找到附带止损单」空转
    重试。split_tp 既有路径、下单与出场语义一字未动

v2.0.36（2026-12-06，用户指令——存量仓补二段止盈）：
  - commands 新增 split_tp 指令：把 v2.0.33 上线前的存量仓（双价 OCO
    algo 保护、watching 记录无 split_tp 字段）改造成分段布局——先挂
    SL-only 全仓＋TP1-only 25%＋TP2-only 余 75% 三张 conditional algo
    （reduceOnly），再撤旧 OCO，最后给 watching 记录补 split_tp/
    tp1_sz/tp2_sz/tp2_px/sl_sz 字段，使 _sync_split_sl_sz 与分段保本
    路径生效；任一挂单被拒立即撤回本轮新挂单回滚、旧 OCO 保留、备注
    split_tp_failed；撤旧 OCO 失败不更新记录、备注 cancel_old_failed
    便于换新 id 重发；重入时已存在的目标 algo 跳过挂单；tp2 须在 TP1
    外侧否则零改动拒绝。存量仓路径与 _sync_split_sl_sz、
    _find_sl_algo_split 语义一字未动
  - 快照增强：顶层加 version 字段；每仓加 algos 汇总（待生效 algo 的
    sl/tp 触发价与张数），供远程核对挂单结构；查 algo 失败不拖垮快照

v2.0.60（2026-12-23，执行链审计第四轮高严重度 H1/H2/H4/H5/H8/H9/H10
执行器侧；feed_push 配套同轮：市价 expires≤1h、校验补齐、资金预留闸）：
  - H2：waiting 计划 expires_at 到期/解析失败一律标 handled 并记
    order_errors（fail-closed，旧口径解析失败忽略过期检查＝永不过期）；
    watch expires_at 解析失败同样按已过期出局
  - H4：watch 开火 R 护栏 fail-closed——复算异常/序关系不成立/close
    越止损或 TP 一律不开火记 skipped_r；min_r 执行器侧钳制 [1.5,2.5]，
    NaN/inf/缺失/越界在 _watch_plan_bad 拒武装（旧口径缺省 2.0、
    NaN 比较恒 False 任何 R 都开火）
  - H5：同 (inst,pos_side) >1 条 split_tp 记录不再整组跳过止损张数
    同步——按 algoId 逐条认领（claimed 集合防抢单）、目标张数按各条
    覆盖占比分配使合计＝聚合余仓（lot 步进取整）；认领/分配/amend
    任一失败进快照 order_errors 告警，不只记日志。不合并保护单
  - H8：request() 默认 expect_code0=True，确需读 code/sCode 自行裁决
    的调用点（place_order/cancel/amend/place_algo/cancel_algos/
    close_position/order_status/pending_algos/clOrdId 反查）显式
    False 并注明；avail 取不到改 BudgetWait 暂缓不 fail-open
    （last_price 取不到原本即暂缓）
  - H9：leverage 恰为 5 否则 SkipPlan 拒单；lock_r 强制 0（非零/
    NaN 拒单，锁利段已取消）；set_leverage 移到全部校验（现价/序
    关系/偏离/最小张数/资金/clOrdId 反查）通过后、下单前一刻，
    计划被跳过/暂缓时不再污染同标的存量仓杠杆
  - H1 配套：快照 active_watches 增 margin 字段（生效保证金），供
    feed_push 发布前扣减武装线潜在占用

v2.0.61（2026-12-23，执行链审计第四轮中低严重度 M1/M2/M4/M5/M6/
L6/L8 执行器侧；H1-H6/H8-H10 现行口径不回退）：
  - M1：pending_fire 重试（及触发首发）开火前复核——void 被已收盘
    15m 根穿越记 void 出局、按现价复算 R<min_r（序关系/min_r 钳制
    同 H4 fail-closed）记 skipped_r 出局；现价/K 线取不到本轮不开火
    保持 pending。halt 期间 fire_deadline 按 halt 时长顺延（resume
    时统一平移），不再 resume 即 fire_failed
  - M2：限价挂单实际超时＝min(entry_timeout_hours 钳制 ≤4h,
    expires_at 剩余)；placed 记录带 expires_at，manage_placed 对存量
    记录同样钳制 ≤4h 且不越 expires_at，placed 后不超 4h
  - M4：order_errors 扩收 SkipPlan/BudgetWait/InsufficientBalance/
    InstrumentMissing/skipped_*/同 seq 异内容拒绝（orders/commands/
    watch 三通道）；同 id 同因去重、暂缓类同 id 同 kind 30 分钟节流，
    保留最近 30 条防膨胀
  - M5/L6：快照补字段——waiting_plans 加 market/limit/expires_at/
    waiting_sec/waiting_since/reason/reason_kind，active_watches 加
    min_r/margin/pending_fire/armed_at/fire_deadline，watch_events
    与 order_errors 扩到 30 条；commands 终局失败进快照
    command_errors＋handled_commands_failed（split_tp_failed 等
    不再只活在 handled_commands 里不可见）
  - M6：state 并发锁——全局 RLock 串行化 ntfy 线程与主线程
    save_json，save_json 持锁深拷贝后落盘（dump 不再与并发加键
    撞 RuntimeError、seq 推进不被整表落盘覆盖）；_ntfy_apply 的
    state_seq 改在锁内读、拒绝/推进与落盘同锁
  - L8：自更新版本文件可带 sha256（"2.0.62 <hex>"/"sha256:<hex>"/
    两行格式），拉代码后校验哈希不符不换文件不重启；旧纯版本
    格式照常兼容。本版 executor_version.txt 仍写纯版本——手机上
    旧版执行器不认带哈希格式，先升到本版后下一版才可带哈希

v2.0.62（2026-12-23，执行链审计第五轮 executor/halt 侧：高7/高8/
中5/中6/中11/中12/中13/低4/低5/低6/低7；halt 三件套同轮改）：
  - 高8：watch 触发根 ts 记 trigger_ts、last_eval_ts 只推进到
    触发根（旧口径推进到同批最新根，同批后续 void 根被 pending
    复核 floor 跳过照常开火）；pending 复核 floor 用触发根 ts，
    trigger 后同批 void 根继续扫
  - 中5：_sync_feed/_sync_commands 的 seq 复核＋数据文件写回＋
    state 序号推进全程持全局 state 锁（旧口径锁外读 seq/写文件，
    ntfy 窗口内推进新 seq 后主线程可把旧内容写回搁置新单/清场）
  - 中11：回滚撤单（split_tp/adopt/relayout）逐条判 code＋全部
    sCode，失败/异常进 order_errors 告警孤儿 algo（旧口径不查
    返回值、无日志无快照痕）
  - 中12：order_errors 异常类（非终局 kind）同 id 同 kind 30
    分钟节流、节流/去重命中刷新 ts 与最新原因并移至队尾（旧口径
    异常类带变动数字逐轮追加刷满 30 条、去重不刷新 ts）；pending
    复核 void 坏值（kind 非法/price 非有限正数）fail-closed 出局
    不开火（旧口径跳过 void 检查继续开火）
  - 中13：H5 双笔同步分组键按实际仓位侧归一（net 仓位在场时
    net/long/short 记录同组，旧口径拆两组各对齐 cur 可合计
    2×cur 超覆盖）；余数补 lot 循环补至 remainder<lot、补不到
    整组不动告警（旧口径至多一 lot 可欠覆盖）；张数字符串改
    fmt_sz 全精度（旧 {t:g} 六位有效数字可舍入到非 lot 步进）；
    坏 watch 进 order_errors 快照（旧口径静默当撤线摘除无痕）
  - 低4：be_trigger_r 只许恰 1.0（事件仓 +0.5R 保本口径已改
    +1R、执行器只支持 +1R；显式写 0.5 等非 1.0 值 SkipPlan，
    存量记录 0.5 按 1.0 移位）；entry/stop/take_profit 有限正数
    校验（tp=inf 旧口径进 fmt_px 抛错逐轮重试）；placed_at 坏值
    修复为当前时刻继续跟踪（旧口径整轮抛错）
  - 低5：resume 顺延一致——pending fire_deadline 与全部 watch
    expires_at 同按 halt 时长顺延；halted_since 缺失（重启后
    resume 先于 manage）时 pending 至少给满 15 分钟窗、expires
    至少顺延到 now+15 分钟；非 halted 时 resume 不顺延清残留
  - 低6：快照 _num 滤 NaN/inf/bool、整帧递归清洗非有限浮点
    （旧口径 NaN 字面量作废消费端整帧）；waiting_reasons 按
    在册 waiting 清理孤儿；watches/watching 非 dict 条目不拖垮
    整帧快照
  - 低7：版本文件解析严格化——全文只认纯版本/版本＋单 sha256
    两种形态，garbage 尾巴/双 sha/坏 sha 混好 sha 一律 INVALID
    拒绝更新（旧口径 "2.0.62 garbage" 无哈希照常更新、双 sha
    后者胜）

v2.0.63（2026-12-23，执行链审计第五轮全修 executor 侧 F11/F12/
F16/F30-F34/F36/F37；不推 GitHub 由主代理统一推送）：
  - F11：watch 对账保留 resume 顺延的 expires_at（同计划取
    state 与文件两者较晚者，旧口径文件原值覆盖顺延值、长 halt
    后 resume 当轮过期出局）；同 id 重武装（armed_at 变或计划
    指纹变）则以文件为准并清旧 pending（F16）
  - F16：pending 复核与 watch 评估 K 线窗 40→300 根（约 75h）；
    floor 与窗内最旧根之间有根滚出窗口（void 根不可复核）时
    fail-closed 不开火/出局明示；文件自带运行字段
    （pending_fire/trigger_ts 等）不采信，未来 trigger_ts
    拒绝开火出局
  - F12：order_errors 同因去重须 kind 相同（旧口径终局告警可
    被同文异 kind 条目吞掉只活内存）；rollback_cancel_failed
    列终局类不节流合并，同 cid 多张孤儿 algo 逐条留痕；三处
    回滚调用检查返回值，日志如实写已回滚/未撤净须人工核查
  - F30：主下单记录路径 sz 改 fmt_sz（旧 {t:g} 大张数科学
    计数、covered 读回错位）；fmt_sz 对 lot<1e-10 不再印 "0"
  - F31：H5 分配 <min_sz 先尝试从大成员调剂补足、补不了整组
    不动明示；remainder<lot 欠覆盖明示记 order_errors 不再
    静默；net 与 long/short 仓位并存时按记录侧分组，不再全组
    归 net 把 long 仓覆盖一并缩掉
  - F32：watch 对账全程持 state 锁（读文件＋合并＋落盘与 ntfy
    落盘串行）；commands 执行前逐条核 seq 未被新表推进、推进
    则 defer 给新表（halt/resume 顺序不乱）；state seq 损坏
    形态（str/list/bool/float）归一为 None 明示日志，不再锁内
    比较抛 TypeError 整轮失败；save_json 深拷贝后锁外序列化/
    写 tmp/fsync、锁内按代次 replace，fsync 不再堵 ntfy 线程
  - F33：存量 watching be_trigger_r=0.5 等旧值按原计划移位并
    节流明示（旧口径钳 1.0、已达 +0.5R 不移位）；watch 带
    be≠1.0 开火时明示并按 1.0 执行、不整单丢失（新计划直下
    仍只许恰 1.0，place_plan 口径不变）
  - F34：快照 orders 读取失败不删 waiting_reasons 并带
    waiting_plans_error 明示（且不再经 load_json 隔离改名
    orders 文件）；_clean 递归深度保护；pending_reason 非
    pending 时报 None 不报 stale 错误；畸形 placed 进快照
    placed_bad（F37）
  - F36：版本文件容忍 BOM/v 前缀、sha256 分隔符空格与 sha
    内空格 trim；解析不出版本记节流日志不再静默跳过
  - F37：set_leverage 判 sCode；placed_at=bool 按坏值修复不
    立即超时撤单；畸形 placed 条目明示进 order_errors 后清理
    （不可管理条目不永久保留）；resume 顺延上限 7 天、
    halted_since 缺失不复活已过期条目（取代 v2.0.62 低5
    给满 15 分钟窗口径）、halt 期间新武装只顺延武装后时长
"""

import base64
import copy
import gzip
import hashlib
import hmac
import json
import math
import os
import py_compile
import re
import subprocess
import sys
import threading
import time
import urllib.request
import urllib.error
import urllib.parse
from datetime import datetime, timedelta, timezone

BASE = "https://www.okx.com"
VERSION = "2.0.63"
# 主代理工作参数（2026-12-01 用户嫌 25U 寒酸后上调；本金 300 多 U 口径）：
# 单笔保证金上限与单日亏损预算自 v2.0.8 起以此常量为准，
# 原 config 两键（max_margin_per_order_usdt / daily_max_loss_budget_usdt）不再生效。
WORKING_MAX_MARGIN_USDT = 50
# 单日风险预算已于 2026-12-02 被用户撤除（原话：此条没必要，哪怕所有单全损也没多大问题）。
# 置极大值等于停用，机制保留备查；约束只剩单笔保证金上限与下单前可用余额预检。
# 注意：实盘熔断线（台账已确认累计 ≤ −50U 停新单）是用户亲定的另一条规矩，在主代理侧执行，不在此处。
WORKING_DAILY_BUDGET_USDT = 1000000
SELF_PATH = os.path.abspath(__file__)
# 喂单仓库（公开，只放交易计划与脚本本身，无任何密钥/账户信息）；双源互为备份
FEED_BASES = [
    "https://raw.githubusercontent.com/merlinvoya/okx-feed-7f3k9x/main",
    "https://cdn.jsdelivr.net/gh/merlinvoya/okx-feed-7f3k9x@main",
]
FEED_SYNC_SECONDS = 10
# v2.0.19：账户快照上报——github_token 只许碰仓库里这一个文件路径，写死不许他用
SNAPSHOT_SECONDS = 300
GH_SNAPSHOT_URL = ("https://api.github.com/repos/merlinvoya/okx-feed-7f3k9x"
                   "/contents/account_snapshot.json")
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")
ORDERS_PATH = os.path.join(HERE, "orders.json")
COMMANDS_PATH = os.path.join(HERE, "commands.json")
WATCH_PATH = os.path.join(HERE, "watch.json")  # v2.0.31：机械型武装线（watch 通道落盘口）
GH_TOKEN_PATH = os.path.join(HERE, "github_token.txt")
NTFY_SECRET_PATH = os.path.join(HERE, "ntfy_secret.txt")
# v2.0.23：ntfy 推送通道（快车道）——主代理加密发布、执行器订阅秒级到达；
# GitHub 轮询通道原样保留作备份与脚本自更新通道，两边同序号＋handled 去重
NTFY_BASE = "https://ntfy.envs.net"
STATE_PATH = os.path.join(HERE, "executor_state.json")
STOP_PATH = os.path.join(HERE, "STOP")
LOG_PATH = os.path.join(HERE, "executor.log")


def now_iso():
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")


_BJ_TZ = timezone(timedelta(hours=8))


def _bj_now_str():
    """北京时间字符串（快照 ts 与持仓历史时间统一口径，不依赖设备时区设置）"""
    return datetime.now(_BJ_TZ).strftime("%Y-%m-%d %H:%M:%S")


def log(msg):
    line = f"[{now_iso()}] {msg}"
    print(line, flush=True)
    try:
        if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 5_000_000:
            os.replace(LOG_PATH, LOG_PATH + ".old")
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def load_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (ValueError, UnicodeDecodeError, OSError) as e:
        # 文件损坏兜底（v2.0.11）：隔离坏文件留证、用默认值继续，
        # 不让执行器在启动阶段直接崩掉
        try:
            os.replace(path, path + ".corrupt")
        except OSError:
            pass
        log(f"警告：{os.path.basename(path)} 解析失败（{e}），已隔离为 .corrupt 并使用默认值")
        if isinstance(default, dict):
            # v2.0.17（F2b）：状态文件损坏后以空状态继续会“失忆”重下旧单——
            # 在默认状态里打 recovered_corrupt 标记，Executor 见标记停下新单
            # （manage/reconcile 照常），标记随 save_json 持久保留、重启不消失，
            # 直到人工换上完好状态文件
            d = dict(default)
            d["recovered_corrupt"] = True
            return d
        return default


# M6：state 并发锁——ntfy 订阅线程（改 state 序号/锚点）与主线程
# （tick 整表 save_json）共用同一把可重入锁；save_json 持锁深拷贝
# 后落盘，json.dump 迭代的是副本、不与并发加键撞 RuntimeError，
# 且整表写入与 ntfy 的 seq 推进串行、last-writer 不覆盖新序号
_STATE_LOCK = threading.RLock()
# F32：save_json 代次——深拷贝在锁内（结构稳定），序列化/写 tmp/
# fsync 移到锁外（旧口径锁内 fsync 堵 ntfy 线程，halt 等急停
# 指令落盘被拖）；replace 回锁内按代次判定，旧代次快照不许
# 覆盖已落盘的新代次（并发保存乱序完成时 last-writer 仍是
# 最新状态）。tmp 名带 pid/线程/代次防并发互踩同一 tmp。
_SAVE_GEN = {"next": 0, "replaced": {}}


def save_json(path, data):
    with _STATE_LOCK:
        # 深拷贝在锁内做：ntfy 侧改 state 同样持锁（_ntfy_apply/
        # _ntfy_note_msg_id），拷贝期间字典结构稳定；主线程自身
        # 并发改动理论上仍可撞拷贝，撞上重试几次而非崩掉落盘
        for _attempt in range(5):
            try:
                snapshot = copy.deepcopy(data)
                break
            except RuntimeError:
                if _attempt == 4:
                    raise
        _SAVE_GEN["next"] += 1
        gen = _SAVE_GEN["next"]
    txt = json.dumps(snapshot, ensure_ascii=False, indent=1)
    tmp = f"{path}.tmp.{os.getpid()}.{threading.get_ident()}.{gen}"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(txt)
            f.flush()
            os.fsync(f.fileno())  # 落盘前先刷盘，防断电/进程被杀时 tmp 是空/半截文件
        with _STATE_LOCK:
            if gen < _SAVE_GEN["replaced"].get(path, 0):
                # 已有更新代次落盘：本份是旧快照，丢弃不回写
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                return
            os.replace(tmp, path)
            _SAVE_GEN["replaced"][path] = gen
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    try:
        # replace 后再对所在目录 best-effort fsync，让改名本身也落盘（失败不抛）
        dfd = os.open(os.path.dirname(os.path.abspath(path)), os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def _valid_seq(v):
    """F32：state 序号合法性——只认非负 int（bool 不算）。损坏
    形态（str/list/dict/float/负数）返回 None，调用方按未启用
    序号处理并明示日志，不再拿损坏值与新 seq 比较抛 TypeError
    整轮 tick 失败。"""
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        return None
    return v


def _parse_expires_ts(v):
    """expires_at（带时区 ISO）转 epoch 秒；缺失/不可解析/非有限
    返回 None。F11 对账取较晚 expires 与 F37 resume 顺延共用。"""
    if not v:
        return None
    try:
        dt = datetime.fromisoformat(str(v))
        if dt.tzinfo is None:
            dt = dt.astimezone()
        ts = dt.timestamp()
    except (ValueError, TypeError, OverflowError, OSError):
        return None
    return ts if math.isfinite(ts) else None


# ---------------- OKX 客户端 ----------------

class OkxClient:
    def __init__(self, cfg):
        self.key = cfg.get("api_key", "")
        self.secret = cfg.get("api_secret", "")
        self.passphrase = cfg.get("passphrase", "")
        self.demo = bool(cfg.get("demo", True))
        self.dry_run = bool(cfg.get("dry_run", True))
        self.pos_mode = None  # 'net' 或 'long_short_mode'，--check/首次下单时读取

    @staticmethod
    def _ts():
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + \
            f"{datetime.now(timezone.utc).microsecond // 1000:03d}Z"

    def _sign(self, ts, method, path, body):
        msg = f"{ts}{method}{path}{body}".encode("utf-8")
        digest = hmac.new(self.secret.encode("utf-8"), msg, hashlib.sha256).digest()
        return base64.b64encode(digest).decode()

    @staticmethod
    def _check_code(resp, method, path):
        """code 校验（2026-12-23 执行链审计 H8）：code 非 "0" 抛
        RuntimeError，不许把接口拒绝当成功继续。request 默认
        expect_code0=True；确需读 code/sCode 自行裁决的调用点
        （place_order 的 51008 资金/合规终局分支、clOrdId 反查
        51603、cancel/amend/algo/close 的 sCode 判定、order_status/
        pending_algos 的 F13 容忍口径）显式传 False 并在调用点注明。"""
        code = resp.get("code") if isinstance(resp, dict) else None
        if code != "0":
            msg = resp.get("msg") if isinstance(resp, dict) else ""
            raise RuntimeError(f"{method} {path} 返回 code={code}"
                               f"（{msg or '无 msg'}）")
        return resp

    def request(self, method, path, body_obj=None, signed=True,
                expect_code0=True):
        body = json.dumps(body_obj) if body_obj is not None else ""
        if self.dry_run and method in ("POST",):
            log(f"[演练] 不发送：{method} {path} {body}")
            return {"code": "0", "data": [{"ordId": "DRYRUN", "clOrdId": (body_obj or {}).get("clOrdId", "")}], "msg": ""}
        url = BASE + path
        # v2.0.13：GET（只读）遇传输层错误（SSL EOF、超时、连接重置）重试，
        # 共 3 次尝试、退避 1.5s/3s，每次重试重新签名——2026-12-02 实测
        # 手机链路 SSL 瞬断会让仓位复查整轮失败；POST 绝不重试：下单/改单
        # 结果未知时盲重试可能重复下单，宁可由状态机下一轮核对
        # （保本移位本身就逐轮重试）。
        attempts = 3 if method == "GET" else 1
        for attempt in range(1, attempts + 1):
            req = urllib.request.Request(url, method=method,
                                         data=body.encode("utf-8") if body else None)
            req.add_header("Content-Type", "application/json")
            # OKX 前面的 Cloudflare 会按指纹拦 Python 默认请求（403/error 1010），必须带浏览器 UA
            req.add_header("User-Agent",
                           "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                           "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
            req.add_header("Accept", "application/json")
            if self.demo:
                req.add_header("x-simulated-trading", "1")
            if signed:
                ts = self._ts()
                req.add_header("OK-ACCESS-KEY", self.key)
                req.add_header("OK-ACCESS-SIGN", self._sign(ts, method, path, body))
                req.add_header("OK-ACCESS-TIMESTAMP", ts)
                req.add_header("OK-ACCESS-PASSPHRASE", self.passphrase)
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    _r = json.loads(resp.read().decode("utf-8"))
                    if expect_code0:
                        self._check_code(_r, method, path)
                    return _r
            except urllib.error.HTTPError as e:
                raw = e.read().decode("utf-8", "ignore")
                raise RuntimeError(f"HTTP {e.code} {method} {path}: {raw[:300]}")
            except (urllib.error.URLError, OSError) as e:
                if attempt < attempts:
                    time.sleep(1.5 * attempt)
                    continue
                raise RuntimeError(f"网络错误 {method} {path}: {e}")

    def get_pos_mode(self):
        if self.pos_mode:
            return self.pos_mode
        # H8：默认判 code；code=0 但 data 空同样抛错，不许 KeyError/
        # IndexError 裸崩、更不许猜 posMode 继续下单
        r = self.request("GET", "/api/v5/account/config")
        if not r.get("data"):
            raise RuntimeError("account/config 返回空 data，posMode 取不到")
        raw = r["data"][0].get("posMode", "net_mode")
        # v2.0.46：接口原值是 "net_mode"/"long_short_mode"，必须归一化——
        # 旧版原样存下、place_plan 拿 "net" 直比永不命中，单向账户被误判
        # 双向、set-leverage 误传 posSide 被 51000 拒（二号首单实证）
        self.pos_mode = "net" if raw in ("net", "net_mode") else "long_short_mode"
        return self.pos_mode

    def instrument(self, inst_id):
        # H8：默认判 code——接口故障（code 非 0）抛 RuntimeError 暂缓
        # 重试，与未上架（code=0 且 data 空 → InstrumentMissing 终局）
        # 严格区分，旧口径两者都变 InstrumentMissing 会把故障当未上架
        # 永久跳过
        r = self.request("GET", f"/api/v5/public/instruments?instType=SWAP&instId={inst_id}",
                         signed=False)
        if not r.get("data"):
            raise InstrumentMissing(inst_id)
        return r["data"][0]

    def available_usdt(self):
        """交易账户 USDT 可用余额；读不到返回 None——调用方必须
        fail-closed 暂缓（place_plan/_fire_watch 改 BudgetWait/pending
        重试，H8），不许跳过资金预检继续下单。NaN/inf 同样按取不到。"""
        try:
            r = self.request("GET", "/api/v5/account/balance?ccy=USDT")
            det = (r["data"][0].get("details") or [{}])[0]
            v = det.get("availBal")
            v = float(v) if v not in (None, "") else None
            return v if v is not None and math.isfinite(v) else None
        except Exception:
            return None

    def last_price(self, inst_id):
        """最新成交价（市价单折算张数用）；读不到返回 None，调用方
        fail-closed 暂缓（place_plan BudgetWait、保本移位跳过本轮），
        绝不回退计划 entry 估算。NaN/inf/≤0 同样按取不到。"""
        try:
            r = self.request("GET", f"/api/v5/market/ticker?instId={inst_id}", signed=False)
            v = (r.get("data") or [{}])[0].get("last")
            v = float(v) if v not in (None, "") else None
            return v if v is not None and math.isfinite(v) and v > 0 else None
        except Exception:
            return None

    def candles_15m(self, inst_id, limit=5):
        # H8：默认判 code——接口故障抛错让调用方本轮重试，不许空 data
        # 当「无 K 线」静默跳过判定（watch 评估位不推进、下一轮续评）
        r = self.request("GET", f"/api/v5/market/candles?instId={inst_id}&bar=15m&limit={limit}",
                         signed=False)
        return r.get("data", [])

    def set_leverage(self, inst_id, lever, pos_side=None):
        body = {"instId": inst_id, "lever": str(lever), "mgnMode": "isolated"}
        # 双向持仓模式下逐仓设杠杆必须带 posSide，否则 OKX 报 51000 Parameter posSide error
        if pos_side and pos_side != "net":
            body["posSide"] = pos_side
        # 2026-12-23 审计：set_leverage 失败必须抛错、不继续下单——
        # 旧版不判 code，杠杆没设上照样下单，止损/强平全错位
        # F37：code 之外再判 data[0].sCode（H8 残留：code=0 但
        # sCode 非 0 时杠杆同样没设上）；dry_run 假响应无 sCode
        # 字段、缺失容忍，非空非 "0" 才抛错
        r = self.request("POST", "/api/v5/account/set-leverage", body,
                         expect_code0=True)
        d = (r.get("data") or [{}])[0] if isinstance(r, dict) else {}
        scode = d.get("sCode") if isinstance(d, dict) else None
        if scode not in (None, "", "0"):
            raise RuntimeError(
                f"set-leverage 返回 sCode={scode}"
                f"（{d.get('sMsg') or '无 sMsg'}），杠杆未设上不下单")
        return r

    def place_order(self, body):
        # H8 显式容忍：调用方读 code/sCode 自行裁决（51008 资金等待、
        # 合规限制 SkipPlan、其余拒绝抛错重试），不许在此统一抛错打断
        return self.request("POST", "/api/v5/trade/order", body,
                            expect_code0=False)

    def cancel_order(self, inst_id, ord_id):
        # H8 显式容忍：调用方判 code＋sCode（撤单未成功保留跟踪重试）
        return self.request("POST", "/api/v5/trade/cancel-order",
                            {"instId": inst_id, "ordId": ord_id},
                            expect_code0=False)

    def order_status(self, inst_id, ord_id):
        # H8 显式容忍：下方 F13 口径自行判 code（容忍 None/""、非 0 抛错）
        r = self.request("GET", f"/api/v5/trade/order?instId={inst_id}&ordId={ord_id}",
                         expect_code0=False)
        # v2.0.17（F13）：先查 code——非 0（且非空）的空响应不许当“查不到”用，
        # 抛错让调用方本轮按失败处理（防把接口故障误判成订单已结束）
        code = r.get("code")
        if code not in (None, "", "0"):
            raise RuntimeError(f"订单查询返回 code={code}（{r.get('msg') or '无 msg'}）")
        return r["data"][0] if r.get("data") else None

    def pending_algos(self, inst_id):
        """待生效的止盈止损 algo 单（ordType=conditional 单向 / oco 双向，可逗号同查）；
        附带 TP/SL 在入场单成交后即以这种普通 algo 单形态存在，带 algoId。
        接口：GET /api/v5/trade/orders-algo-pending（OKX v5 官方文档 Algo order list）"""
        # H8 显式容忍：下方 F13 口径自行判 code（容忍 None/""、非 0 抛错）
        r = self.request("GET", f"/api/v5/trade/orders-algo-pending?ordType=conditional,oco&instId={inst_id}",
                         expect_code0=False)
        # F13 口径补齐（与 order_status/_find_positions 对齐）：先查 code——
        # 非 0（且非空）的响应不许当“无 algo 单”用，抛错让调用方本轮按
        # 失败处理（防限频等接口故障被误判成无单：split_tp 只查一次、
        # 找不到旧 OCO 即记 handled，补二段止盈会静默丢失）
        code = r.get("code")
        if code not in (None, "", "0"):
            raise RuntimeError(f"待生效 algo 查询返回 code={code}（{r.get('msg') or '无 msg'}）")
        return r.get("data") or []

    def amend_algo_sl(self, inst_id, algo_id, new_sl_trigger_px):
        """原子修改 algo 单的止损触发价（POST /api/v5/trade/amend-algos，官方文档
        Amend algo order：仅支持止盈止损/计划委托单）。只传 instId＋algoId＋
        newSlTriggerPx：不带 posSide（文档无此参数，algoId 已唯一定位订单）；
        不传 cxlOnFail（默认 false——修改失败时原单原样保留，绝不出现无止损窗口）；
        不传 newSlOrdPx/newSlTriggerPxType（原止损的市价执行与原触发类型保持不变——v2.0.47 起新单为 mark、存量 last 不迁移）。
        成功（code=0 且 data[0].sCode=0）返回 True，其余 False（调用方保留原止损重试）"""
        # H8 显式容忍：本方法判 code＋sCode 返回 True/False，调用方
        # 保留原止损重试，不许抛错打断保本移位轮次
        r = self.request("POST", "/api/v5/trade/amend-algos",
                         {"instId": inst_id, "algoId": algo_id,
                          "newSlTriggerPx": new_sl_trigger_px},
                         expect_code0=False)
        d = (r.get("data") or [{}])[0]
        return r.get("code") == "0" and d.get("sCode") == "0"

    def amend_algo_sz(self, inst_id, algo_id, new_sz):
        """v2.0.33：修改 algo 单张数（POST /api/v5/trade/amend-algos 的 newSz
        参数，官方 Amend algo order 支持）。分段止盈仓位部分了结（TP1
        成交等）后把止损单张数对齐余仓时用；只传 instId＋algoId＋newSz，
        不动触发价、不传 cxlOnFail（默认 false，失败原单保留）。
        成功（code=0 且 data[0].sCode=0）返回 True，其余 False"""
        # H8 显式容忍：同 amend_algo_sl，判 code＋sCode 返回 True/False
        r = self.request("POST", "/api/v5/trade/amend-algos",
                         {"instId": inst_id, "algoId": algo_id,
                          "newSz": new_sz},
                         expect_code0=False)
        d = (r.get("data") or [{}])[0]
        return r.get("code") == "0" and d.get("sCode") == "0"

    def place_algo_order(self, body):
        """v2.0.36：下条件委托 algo 单（POST /api/v5/trade/order-algo，
        官方文档 Place algo order）。存量仓补二段止盈用：SL-only／TP-only
        conditional 单（ordType=conditional、reduceOnly=true，触发价类型
        mark（v2.0.47）、执行价 -1 即市价）。返回响应原样，调用方按 code/sCode 判成功。"""
        # H8 显式容忍：调用方按 code/sCode 判成功并做回滚（split_tp/
        # adopt/relayout 三指令），统一抛错会打断回滚路径
        return self.request("POST", "/api/v5/trade/order-algo", body,
                            expect_code0=False)

    def cancel_algos(self, inst_id, algo_ids):
        """v2.0.36：按 algoId 列表撤 algo 单（POST /api/v5/trade/cancel-algos，
        官方文档 Cancel algo order：body 为 [{instId, algoId}, ...]）。
        返回响应原样，调用方按 code/sCode 判成功。"""
        # H8 显式容忍：调用方按 code/sCode 判成功（同 place_algo_order）
        return self.request("POST", "/api/v5/trade/cancel-algos",
                            [{"instId": inst_id, "algoId": aid} for aid in algo_ids],
                            expect_code0=False)

    def close_position(self, inst_id, pos_side=None):
        """市价全平该标的仓位（POST /api/v5/trade/close-position，v2.0.18）：
        mgnMode 用现行 tdMode 口径 isolated；双向持仓模式必须带 posSide 指定
        平哪一侧，net 模式不带。该接口无返回订单号，响应原样交调用方判 code；
        POST 经 request 只发一次、绝不重试（结果未知时盲重试可能重复平仓，
        由状态机下一轮查持仓核对）"""
        body = {"instId": inst_id, "mgnMode": "isolated"}
        if pos_side and pos_side != "net":
            body["posSide"] = pos_side
        # H8 显式容忍：调用方判 code（非 0 抛错不标 handled、下轮重试）
        return self.request("POST", "/api/v5/trade/close-position", body,
                            expect_code0=False)


class InsufficientBalance(Exception):
    """可用余额不足：不是计划无效，等资金释放或计划过期，不刷屏重试"""
    def __init__(self, oid, avail, need):
        super().__init__(f"可用余额 {avail:.2f}U < 本单所需 {need:.2f}U")
        self.oid = oid
        self.avail = avail
        self.need = need


class InstrumentMissing(Exception):
    """OKX 未上架该永续：该单实盘下不了，跳过（只记实验账）"""


class SkipPlan(Exception):
    """计划本身不可下（保证金超配置上限/张数低于最小）：标记已处理，不再重试"""


class BudgetWait(Exception):
    """今日最大亏损预算暂时不够：不标记已处理，等预算释放（跨日重置）后自动重试"""


# ---------------- 工具 ----------------

def to_inst_id(symbol):
    s = symbol.upper().replace("-", "").replace("_", "")
    if s.endswith("USDT"):
        return f"{s[:-4]}-USDT-SWAP"
    return symbol


def round_step(value, step):
    if step <= 0:
        return value
    q = value / step
    # 浮点误差修正：38.9/0.1 = 388.99999…，直接 floor 会错降一档（38.9→38.8），加相对 epsilon
    return math.floor(q + max(1e-9, abs(q) * 1e-12)) * step


def fmt_sz(value):
    """张数字符串全精度格式化（中13）：旧 {t:g} 只有六位有效数字，
    大张数/细 lot 时可舍入到非 lot 步进（如 1234567 张印成
    1.23457e+06、0.000123456 印成 0.000123456 的近似）。先按
    10 位小数 round 去浮点噪声，再 Decimal 归一去尾零。"""
    from decimal import Decimal
    fv = float(value)
    if fv == 0:
        return "0"
    # F30：lot<1e-10 时 round(.,10) 把张数印成 "0"（下单/认领
    # 全错位）；细 lot 走 Decimal 原值归一。常规量级仍 round 10
    # 位去浮点噪声
    if abs(fv) < 1e-10:
        return format(Decimal(str(fv)).normalize(), "f")
    v = round(fv, 10)
    return format(Decimal(str(v)).normalize(), "f")


def fmt_px(value, tick):
    # 按 tickSz 向下取整并格式化。小数位数从 tick 的十进制指数推：
    # 旧写法用 log10 取整，tick=0.5/0.05/0.25 时位数算错（0.5 会把 95.5 印成 "96"），v2.0.1 修
    # 低4：非有限 value/tick 明确抛 ValueError（旧口径 inf 进
    # round_step floor 抛 OverflowError 逐轮重试无终局）
    if not (math.isfinite(float(value)) and math.isfinite(float(tick))):
        raise ValueError(f"fmt_px 非有限输入 value={value!r} tick={tick!r}")
    from decimal import Decimal
    v = round_step(value, tick)
    dec = max(0, -Decimal(str(tick)).as_tuple().exponent)
    return f"{v:.{dec}f}"


def fmt_px_ceil(value, tick):
    """按 tickSz 向上取整格式化（v2.0.47 事件 IOC 空单封顶价用：封顶价
    向上取整才不放宽封顶；多单封顶用 fmt_px 向下取整同理不放宽）。"""
    return fmt_px(-round_step(-value, tick), tick)


def px_eq(a, b):
    """触发价数值相等比较（v2.0.43）：OKX 返回的触发价字符串按交易所口径
    去尾零（如 "0.066"），而本地 fmt_px 按 tickSz 格式化会保留尾零
    （如 tick=0.0001 时 0.066 印成 "0.0660"），字符串直比永远对不上。
    实盘 TRUST 案：止损 0.066 的 SL-only 单因此认领不上，TP1 部分成交后
    止损张数同步与保本移位双双空转（盘口 SL 仍 310 张、LIT 保本亦未移）。
    改按 Decimal 数值比，"0.0660" 与 "0.066" 相等。两值皆空视为相等；
    解析失败返回 False。"""
    if a in (None, "") and b in (None, ""):
        return True
    try:
        from decimal import Decimal
        return Decimal(str(a)) == Decimal(str(b))
    except Exception:
        return False


def _px_norm(v):
    """触发价归一化字符串（v2.0.43）：供保本补录去重用——同一数值不同
    写法（"0.0660" 与 "0.066"）归一为同一键，防误判价格不唯一。"""
    try:
        from decimal import Decimal
        return format(Decimal(str(v)).normalize(), "f")
    except Exception:
        return str(v)


def split_tp_sizes(total, lot, min_sz):
    """v2.0.33 分段止盈张数拆分（纯函数，place_plan 与自测共用）；
    v2.0.49 改口径：TP1 取总张数的 25%（按 lot 步进四舍五入），
    余 75% 跟 TP2；TP1 不小于 min_sz；
    余下为 TP2 余仓。余仓不足 min_sz（总数太小、单张仓、minSz 边界）
    时退化为 TP1 全仓、TP2＝0。返回 (tp1_sz, tp2_sz)，均为 lot 的
    整数倍。总张数本身已由调用方按 lot 取整（round_step）。"""
    if lot <= 0:
        lot = 1
    units = int(round(float(total) / lot))
    if units <= 0:
        return float(total), 0.0
    min_units = int(math.ceil(min_sz / lot - 1e-9))
    if min_units < 1:
        min_units = 1
    tp1_units = int(round(units * 0.25))
    if tp1_units < min_units:
        tp1_units = min_units
    tp2_units = units - tp1_units
    if tp2_units < min_units:
        return units * lot, 0.0
    return tp1_units * lot, tp2_units * lot


def split_lock_sizes(total, lot, min_sz):
    """v2.0.48：锁利分段张数（纯函数）：锁利 25%／TP1 25%／TP2 余仓约 50%，
    各段按 lot 取整且不小于 min_sz；拆不出三段（任一段 <min_sz）返回 None，
    调用方退回 split_tp_sizes 分段（TP1 25%/TP2 75%）。返回 (lock_sz, tp1_sz, tp2_sz)。"""
    if lot <= 0:
        lot = 1
    units = int(round(float(total) / lot))
    min_units = max(1, int(math.ceil(min_sz / lot - 1e-9)))
    lock_u = int(round(units * 0.25))
    tp1_u = int(round(units * 0.25))
    tp2_u = units - lock_u - tp1_u
    if min(lock_u, tp1_u, tp2_u) < min_units:
        return None
    return lock_u * lot, tp1_u * lot, tp2_u * lot


def _ver_tuple(v):
    """语义版本转可比较元组："2.0.17" → (2, 0, 17)；解析不了返回 None"""
    try:
        return tuple(int(x) for x in str(v).strip().split("."))
    except (TypeError, ValueError):
        return None


def _parse_feed_seq(txt):
    """解析 feed_seq.txt：新格式 "N:sha256hex" → (N, hash)；旧格式纯整数
    "N" → (N, None)（无哈希、照旧接受、视为未校验）；解析不了 → (None, None)"""
    if txt is None:
        return None, None
    s = txt.strip()
    if ":" in s:
        n, h = s.split(":", 1)
        try:
            return int(n.strip()), h.strip().lower() or None
        except ValueError:
            return None, None
    try:
        return int(s), None
    except ValueError:
        return None, None


def _parse_version_file(txt):
    """L8＋低7＋F36：解析 executor_version.txt，返回 (版本, sha256 或 None)。
    全文严格只认两种形态（strip 后整串匹配）：
      纯版本 "2.0.63"
      版本＋单 sha256："2.0.63 <64hex>"/"2.0.63 sha256:<64hex>"/
        "2.0.63 sha256=<64hex>"/"2.0.63:sha256:<64hex>"/
        两行 "2.0.63\nsha256=<64hex>"（分隔符同上）
    F36 容忍：BOM 前缀、v/V 版本前缀、sha256 分隔符两侧空格、
    sha 本体内部空格（trim 后须恰 64 hex）。其余一律
    fail-closed：能认出版本号但带 garbage 尾巴/双 sha/坏 sha
    混好 sha → (版本, "INVALID") 调用方拒绝更新；完全认不出
    版本 → (None, None)（调用方记日志明示，不再静默跳过）。"""
    if not txt or not str(txt).strip(" \t\r\n\ufeff"):
        return None, None
    s = str(txt).strip().lstrip("\ufeff").strip()
    m = re.fullmatch(
        r"[vV]?(\d+(?:\.\d+)+)"
        r"(?:(?::\s*sha256\s*:\s*|\s+(?:sha256\s*[:=]\s*)?)"
        r"([0-9a-fA-F][0-9a-fA-F ]*))?",
        s)
    if m:
        if m.group(2) is None:
            return m.group(1), None
        sha = re.sub(r"\s+", "", m.group(2)).lower()
        if re.fullmatch(r"[0-9a-f]{64}", sha):
            return m.group(1), sha
        return m.group(1), "INVALID"
    m = re.match(r"[vV]?(\d+(?:\.\d+)+)", s)
    if m:
        return m.group(1), "INVALID"
    return None, None


def _content_sha256(txt):
    """v2.0.35：序号同值幂等判定用内容哈希——对 strip 后的文本取 sha256
    （与各通道落盘/比对的 strip 口径一致）；同序号重送时，新内容哈希与
    上次落盘内容哈希完全一致才算同一份内容"""
    return hashlib.sha256((txt or "").strip().encode("utf-8")).hexdigest()


def _ntfy_topic(master):
    """ntfy 主题名：由主密钥派生——主题名公开也解不开密文（v2.0.23）"""
    return "okxfd-" + hashlib.sha256(master).hexdigest()[:24]


def _ntfy_enc_key(master):
    return hashlib.sha256(master + b"|enc").digest()


def _ntfy_keystream(enc_key, nonce, nbytes):
    out = bytearray()
    i = 0
    while len(out) < nbytes:
        out += hmac.new(enc_key, nonce + i.to_bytes(4, "big"), hashlib.sha256).digest()
        i += 1
    return bytes(out[:nbytes])


def _ntfy_encrypt(master, plaintext):
    """ntfy 密文（与 feed_push.py 必须逐字一致，改协议两边同步改）：
    nonce=os.urandom(16)；keystream 第 i 块＝HMAC-SHA256(enc_key,
    nonce‖i 大端 4 字节) 拼接截断，明文 XOR 得 ct；tag＝HMAC-SHA256
    (enc_key, b"tag"‖nonce‖ct)[:16]；密文文本＝base64(nonce‖ct‖tag)"""
    if len(plaintext) > 1500:
        plaintext = b"GZ1" + gzip.compress(plaintext)
    enc_key = _ntfy_enc_key(master)
    nonce = os.urandom(16)
    ks = _ntfy_keystream(enc_key, nonce, len(plaintext))
    ct = bytes(a ^ b for a, b in zip(plaintext, ks))
    tag = hmac.new(enc_key, b"tag" + nonce + ct, hashlib.sha256).digest()[:16]
    return base64.b64encode(nonce + ct + tag).decode("ascii")


def _ntfy_decrypt(master, text):
    """ntfy 解密：先 hmac.compare_digest 验 tag，不过或格式不对一律
    返回 None（整条丢弃）；通过才 XOR 解出明文字节"""
    try:
        raw = base64.b64decode(str(text).strip(), validate=True)
    except Exception:
        return None
    if len(raw) < 32:
        return None
    nonce, ct, tag = raw[:16], raw[16:-16], raw[-16:]
    enc_key = _ntfy_enc_key(master)
    want = hmac.new(enc_key, b"tag" + nonce + ct, hashlib.sha256).digest()[:16]
    if not hmac.compare_digest(want, tag):
        return None
    ks = _ntfy_keystream(enc_key, nonce, len(ct))
    pt = bytes(a ^ b for a, b in zip(ct, ks))
    if pt[:3] == b"GZ1":
        try:
            return gzip.decompress(pt[3:])
        except Exception:
            return None
    return pt


def _clordid_for(plan_id):
    """计划的 clOrdId 生成规则（下单与下单前反查共用同一函数，防两处漂移）：
    OKX 只许字母数字，连字符会报 51000 Parameter clOrdId error"""
    return re.sub(r"[^A-Za-z0-9]", "", f"{plan_id}tp1")[:32]


def order_max_loss(o):
    """单笔最大亏损 U = 名义 × 止损距离% ；名义 = 保证金 × 杠杆"""
    entry = float(o["entry"]); stop = float(o["stop"])
    dist = abs(entry - stop) / entry
    return float(o["margin_usdt"]) * float(o.get("leverage", 5)) * dist


def _placed_timeout_hours(plan, now=None):
    """M2：限价挂单实际超时（小时）＝min(entry_timeout_hours 钳制
    ≤4, expires_at 剩余)。旧口径 placed 后从 placed_at 按
    entry_timeout_hours（可任意大）计、与 expires_at 脱钩，实际
    挂单可超预挂 4h 口径。entry_timeout_hours 缺失/非法/非有限
    按默认 4、负值钳 0；expires_at 解析失败按已过期（剩余 0，
    fail-closed 同 H2）；无 expires_at 只受 ≤4h 钳制。"""
    raw = (plan or {}).get("entry_timeout_hours", 4)
    try:
        if isinstance(raw, bool):
            raise ValueError
        timeout = float(raw)
    except (TypeError, ValueError):
        timeout = 4.0
    if not math.isfinite(timeout):
        timeout = 4.0
    timeout = min(max(timeout, 0.0), 4.0)
    exp = (plan or {}).get("expires_at")
    if exp:
        try:
            exp_dt = datetime.fromisoformat(str(exp))
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.astimezone()
            remain_h = (exp_dt.timestamp() - (now or time.time())) / 3600.0
        except (ValueError, TypeError, OverflowError, OSError):
            remain_h = 0.0
        timeout = min(timeout, max(remain_h, 0.0))
    return timeout


# ---------------- 执行核心 ----------------

class Executor:
    def __init__(self, cfg):
        self.cfg = cfg
        self.client = OkxClient(cfg)
        self.state = load_json(STATE_PATH, {"handled": {}, "placed": [], "day": "", "day_maxloss": 0.0})
        self.state.setdefault("watching", [])
        self.state.setdefault("handled_commands", {})  # v2.0.18：已执行平仓指令 id（防重复平）
        self.state.setdefault("watches", [])  # v2.0.31：活动 watch 计划（机械型武装线）
        self.state.setdefault("watch_done", {})  # v2.0.31：watch 终局记录（防落盘文件残留复活）
        self.state.setdefault("watch_events", [])  # v2.0.31：watch 事件流水（快照上报用）
        self.state.setdefault("order_errors", [])  # M4：订单处置/拒绝流水（快照上报）
        self.state.setdefault("command_errors", [])  # L6：commands 终局失败流水（快照上报）
        self.state.setdefault("waiting_reasons", {})  # M5：waiting 计划等待原因/起始时刻
        self._throttle = {}
        self._last_beat = 0.0
        self._last_sync = 0.0
        self._last_snapshot = 0.0  # v2.0.19：快照上报节流（内存时间戳，重启后首轮可立即报）
        self._ntfy_thread = None  # v2.0.23：ntfy 订阅线程（无密钥时不启、恒为 None）
        # M6：与主线程 save_json 共用全局 state 锁（旧 _ntfy_lock 名保留）
        self._state_lock = _STATE_LOCK
        self._ntfy_lock = _STATE_LOCK
        self._ntfy_last_id = self.state.get("ntfy_last_msg_id")  # v2.0.38：ntfy since 回放锚点（最后成功消费的消息 id，持久化在 state）
        self._no_exec = False  # 自测时置 True：自更新只校验换文件、不真的重启进程
        self.breakeven_enabled = True  # v2.0.12：保本移位开关；--once 模式由 main() 关掉
        # F32：state 三通道序号损坏形态启动时归一——清掉坏值按
        # 未启用序号恢复（新 seq 到达即重建），不让损坏值在锁内
        # 比较时抛 TypeError 整轮失败
        for _sk in ("feed_seq", "commands_seq", "watch_seq"):
            if _sk in self.state and _valid_seq(self.state.get(_sk)) is None:
                log(f"警告：state {_sk}={self.state.get(_sk)!r} 形态损坏，"
                    f"已清除按未启用序号恢复（新序号到达后重建）")
                self.state.pop(_sk, None)
        self._roll_day()

    def _state_seq(self, key):
        """F32：读 state 通道序号并归一——合法非负 int 原样返回，
        缺失返回 None，损坏形态节流明示后返回 None（按未启用
        序号处理），绝不把 str/list/bool 拿去与新 seq 比较。"""
        v = self.state.get(key)
        if v is None:
            return None
        vv = _valid_seq(v)
        if vv is None:
            self._log_throttled(
                f"badseq:{key}",
                f"state {key}={v!r} 形态损坏，按未启用序号处理"
                f"（新序号到达后重建）", minutes=30)
        return vv

    def _log_throttled(self, key, msg, minutes=30):
        """同一 key 的重复日志最多每 minutes 分钟一条，防失败刷屏"""
        now = time.time()
        _th = getattr(self, "_throttle", None)
        if _th is None:
            _th = self._throttle = {}
        if now - _th.get(key, 0) >= minutes * 60:
            log(msg)
            _th[key] = now

    # M4＋中12：order_errors 节流口径——终局类（SkipPlan/
    # InstrumentMissing/skipped_*/expired_plan/fire_failed）同 id
    # 同原因去重、不同原因照记；非终局类（BudgetWait/
    # InsufficientBalance/seq_conflict 及一切异常类 kind，如
    # RuntimeError/ConnectionError/None）同 id 同 kind 30 分钟
    # 节流——旧口径异常类原因带变动数字时逐轮追加、30 条上限被
    # 刷满挤掉终局告警。节流/去重命中刷新 ts＋最新原因并移至
    # 队尾（旧口径去重不刷新 ts，持续数日快照显示旧时间）。
    # F12：rollback_cancel_failed 列终局类——同 cid 多张 algo
    # 回滚失败逐条留痕（reason 带 algoId 各异），不许被同 kind
    # 30 分钟节流合并只剩最后一条、孤儿单在快照上不可见
    _ORDER_ERROR_TERMINAL_KINDS = frozenset(
        ("SkipPlan", "InstrumentMissing", "expired_plan", "fire_failed",
         "rollback_cancel_failed"))

    @classmethod
    def _order_error_throttled_kind(cls, kind):
        if kind in cls._ORDER_ERROR_TERMINAL_KINDS:
            return False
        if isinstance(kind, str) and kind.startswith("skipped_"):
            return False
        return True

    def _record_order_error(self, oid, reason, kind=None):
        """记一条 order_errors 随快照上报（最近 30 条，M4/M5/中12）。
        返回是否新记（节流/去重命中只刷新不算新记）。"""
        errs = self.state.setdefault("order_errors", [])
        reason = str(reason)[:300]
        now = time.time()
        throttled = self._order_error_throttled_kind(kind)
        for i, e in enumerate(errs):
            if not isinstance(e, dict) or e.get("id") != oid:
                continue
            # F12：同因去重须 kind 相同——旧口径只看 reason 文本，
            # 终局告警与同文异 kind 条目撞上时不落盘只活内存
            same_reason = (e.get("error") == reason
                           and e.get("kind") == kind)
            same_kind_window = (
                throttled and e.get("kind") == kind
                and now - float(e.get("ts_epoch") or 0) < 1800)
            if same_reason or same_kind_window:
                e["ts"] = _bj_now_str()
                e["ts_epoch"] = now
                e["error"] = reason
                if kind is not None:
                    e["kind"] = kind
                errs.append(errs.pop(i))  # 移至队尾，快照按最近排序
                return False
        errs.append({"id": oid, "ts": _bj_now_str(), "ts_epoch": now,
                     "kind": kind, "error": reason})
        del errs[:-30]
        return True

    def _record_command_error(self, cid, action, note):
        """L6：commands 终局失败记 command_errors 随快照上报（最近
        30 条，同 id 同备注去重）——旧口径 split_tp_failed 等只进
        handled_commands、快照不可见，主代理无从知晓失败。"""
        errs = self.state.setdefault("command_errors", [])
        note = str(note)[:300]
        for i, e in enumerate(errs):
            if isinstance(e, dict) and e.get("id") == cid \
                    and e.get("error") == note:
                e["ts"] = _bj_now_str()
                e["ts_epoch"] = time.time()
                errs.append(errs.pop(i))
                return False
        errs.append({"id": cid, "action": action, "ts": _bj_now_str(),
                     "ts_epoch": time.time(), "error": note})
        del errs[:-30]
        return True

    @staticmethod
    def _command_note_failed(note):
        """handled_commands 备注是否终局失败（L6/M5 快照口径）：
        *_failed 与 skipped_*（skipped_target 是别实例的单、非失败）"""
        note = str(note or "")
        return note.endswith("_failed") or (
            note.startswith("skipped_") and note != "skipped_target")

    def _note_waiting(self, oid, kind, reason):
        """M5：记 waiting 计划等待原因与起始时刻（快照 waiting_plans
        带 waiting_sec/reason）；已在等只更新原因、不重置起始时刻"""
        wr = self.state.setdefault("waiting_reasons", {})
        cur = wr.get(oid) or {}
        wr[oid] = {"kind": kind, "reason": str(reason)[:300],
                   "since_epoch": cur.get("since_epoch") or time.time()}

    def _clear_waiting(self, oid):
        self.state.setdefault("waiting_reasons", {}).pop(oid, None)

    def _roll_day(self):
        today = datetime.now().strftime("%Y-%m-%d")
        if self.state.get("day") != today:
            self.state["day"] = today
            self.state["day_realized_loss"] = 0.0
            save_json(STATE_PATH, self.state)

    def _budget_used(self):
        """今日预算占用＝在场风险（挂单/持仓中各单最大亏损，现算）＋今日已实现亏损。
        单子了结即自动释放占用（v2.0.3；旧 day_maxloss 只进不出，太死板）"""
        open_risk = sum(float(p.get("risk") or 0) for p in self.state.get("placed", []))
        open_risk += sum(float(w.get("risk") or 0) for w in self.state.get("watching", []))
        return open_risk + float(self.state.get("day_realized_loss", 0.0))

    def _realized_pnl_latest(self, inst, since_ts=None):
        """从 OKX 持仓历史取该标的已平仓的实现盈亏（U）；取不到返回 None。
        v2.0.25（F9）：给了 since_ts（epoch 秒）时，只认平仓时间（行内 uTime，
        毫秒）≥ (since_ts−300 秒) 的行——本集平仓的历史行还没落库时，旧实现
        无条件取最近一行会把上一集的盈亏记到本集头上（串账）；无合格行
        返回 None 走 risk 回退。since_ts 为 None 时保持旧行为（取第一行）。"""
        floor_ms = None
        if since_ts is not None:
            try:
                floor_ms = (float(since_ts) - 300.0) * 1000.0
            except (TypeError, ValueError):
                floor_ms = None
        try:
            r = self.client.request("GET", f"/api/v5/account/positions-history?instType=SWAP&instId={inst}&limit=5")
            for row in r.get("data", []):
                if row.get("instId") != inst:
                    continue
                if floor_ms is not None:
                    try:
                        if float(row.get("uTime") or 0) < floor_ms:
                            continue
                    except (TypeError, ValueError):
                        continue
                v = row.get("realizedPnl")
                return float(v) if v not in (None, "") else None
        except Exception:
            pass
        return None

    # ---- 下单：正式单（条件单触发后也走这里）----
    def place_plan(self, o, _margin_final=False):
        # v2.0.47④：_margin_final 只认内部参数（watch 路径已定额时传 True），
        # 外部计划字典自带的 _margin_final 字段一律忽略（代码强制、非约定）
        # v2.0.17（F2b）：状态曾损坏恢复 → 停下任何新单（防失忆重下），
        # 等人工换上完好状态文件；抛 BudgetWait 让 tick 不标已处理、逐轮重试检查
        if self.state.get("recovered_corrupt"):
            raise BudgetWait("状态文件曾损坏（recovered_corrupt），已停下新单，等待人工处理")
        # v2.0.17（F8）：方向序关系校验（计划价）——多单 stop<entry<tp、
        # 空单 tp<entry<stop，任一不成立说明计划本身写错，永久跳过不重试
        # 低4：entry/stop/take_profit 须有限正数——tp=inf 旧口径
        # 过序关系后进 fmt_px 抛错逐轮重试无终局，NaN 序关系恒
        # False 报序关系错位；不可解析旧口径裸抛 ValueError 进
        # tick 异常类逐轮重试。一律 SkipPlan 终局留痕。
        try:
            if any(isinstance(o.get(k), bool)
                   for k in ("entry", "stop", "take_profit")):
                raise ValueError("bool")
            _e = float(o["entry"]); _s = float(o["stop"]); _t = float(o["take_profit"])
        except (TypeError, ValueError, KeyError):
            raise SkipPlan(f"entry/stop/take_profit 不可解析："
                           f"entry={o.get('entry')!r} stop={o.get('stop')!r} "
                           f"take_profit={o.get('take_profit')!r}")
        if not all(math.isfinite(_v) and _v > 0 for _v in (_e, _s, _t)):
            raise SkipPlan(f"entry/stop/take_profit 非有限正数："
                           f"entry={_e} stop={_s} take_profit={_t}")
        if o["direction"] == "long":
            if not (_s < _e < _t):
                raise SkipPlan(f"多单价格序关系不成立：止损 {_s} < 入场 {_e} < 止盈 {_t} 不满足")
        elif o["direction"] == "short":
            if not (_t < _e < _s):
                raise SkipPlan(f"空单价格序关系不成立：止盈 {_t} < 入场 {_e} < 止损 {_s} 不满足")
        else:
            raise SkipPlan(f"方向非法：{o.get('direction')!r}")
        inst = to_inst_id(o["symbol"])
        info = self.client.instrument(inst)
        ct_val = float(info["ctVal"]); lot = float(info["lotSz"])
        min_sz = float(info["minSz"]); tick = float(info["tickSz"])
        # H9：执行器侧杠杆钳制恰为 5——绕过 feed_push 手工写
        # leverage=20 旧口径照样 20 倍下单；非 5/NaN/inf/bool 拒单
        _lev_raw = o.get("leverage", 5)
        try:
            if isinstance(_lev_raw, bool):
                raise ValueError
            _lev_f = float(_lev_raw)
        except (TypeError, ValueError):
            raise SkipPlan(f"leverage={_lev_raw!r} 非法（须恰为 5）")
        if not math.isfinite(_lev_f) or _lev_f != 5:
            raise SkipPlan(f"leverage={_lev_raw!r} 非 5，拒单（执行器侧钳制）")
        lever = 5
        # v2.0.44 放大 / v2.0.47⑨ margin_final 独立定额 / ④ 内部定额：
        # 生效保证金统一走 _effective_margin（落盘计划不动、序号哈希不变）
        try:
            margin = self._effective_margin(o, internal_final=_margin_final)
        except (TypeError, ValueError) as e:
            raise SkipPlan(f"保证金字段非法：{e}")
        # v2.0.47⑥：逐单保本触发 R（事件仓 0.5、普通仓缺省 1.0）
        be_r = self._valid_be_trigger_r(o.get("be_trigger_r"))
        if o.get("be_trigger_r") is not None and be_r is None:
            raise SkipPlan(f"be_trigger_r={o.get('be_trigger_r')!r} 非法（只许恰 1.0，保本 +1R）")
        if be_r is None:
            be_r = 1.0
        # H9：lock_r 强制 0（2026-12-15 裁定取消锁利段、feed_push 已
        # 拒 >0；执行器侧旧口径显式 >0 仍启用锁利，与现行口径未对齐）。
        # 非零/NaN/inf/bool 一律 SkipPlan 拒单，不静默钳 0 继续下——
        # 计划写错须终局留痕、同 id 不重试
        _lock_raw = o.get("lock_r", 0)
        try:
            if isinstance(_lock_raw, bool):
                raise ValueError
            lock_r = float(_lock_raw)
        except (TypeError, ValueError):
            raise SkipPlan(f"lock_r={_lock_raw!r} 非法（强制 0，锁利段已取消）")
        if not math.isfinite(lock_r) or lock_r != 0:
            raise SkipPlan(f"lock_r={_lock_raw!r} 非 0，拒单（锁利段已取消，强制 0）")
        entry = float(o["entry"])
        market = bool(o.get("market"))  # v2.0.4：市价直下（盘外 ad-hoc 专用）
        event_ioc = bool(o.get("event_ioc"))  # v2.0.47⑦：事件直打 IOC 封顶
        if event_ioc and not market:
            raise SkipPlan("event_ioc 只许与 market 直打同用")
        limit_mode = bool(o.get("limit")) and not market  # v2.0.26：限价挂单（双模式）

        cap = self._max_margin()
        if margin > cap:
            raise SkipPlan(f"保证金 {margin}U 超过工作参数上限 {cap}U")
        ml = order_max_loss({**o, "margin_usdt": margin})
        budget = float(WORKING_DAILY_BUDGET_USDT)
        self._roll_day()
        used = self._budget_used()
        if used + ml > budget:
            raise BudgetWait(f"今日亏损预算 {budget}U 已用 {used:.2f}U（在场风险＋今日已实现亏损），"
                             f"本单需 {ml:.2f}U，超预算")

        # 下单前查可用余额（2026-11-30 教训：不查就下，撞上 51008 还每轮刷屏重试）
        # H8：avail 取不到 fail-closed 暂缓（BudgetWait 下一轮重试），
        # 旧口径跳过资金预检继续下单＝fail-open；dry_run 演练不拦
        avail = self.client.available_usdt()
        if avail is None and not self.client.dry_run:
            raise BudgetWait(f"{o['id']}：可用余额取不到，本轮不下单，下一轮重试")
        if avail is not None and not self.client.dry_run:
            buffer_u = max(1.0, margin * 0.04)  # 手续费/资金费缓冲
            if avail < margin + buffer_u:
                raise InsufficientBalance(o["id"], avail, margin)

        pos_mode = self.client.get_pos_mode()
        is_long = o["direction"] == "long"
        side = "buy" if is_long else "sell"
        pos_side = "net" if pos_mode == "net" else ("long" if is_long else "short")
        # H9：set_leverage 不在此调用——移到全部校验（现价/序关系/偏离/
        # 最小张数/资金/clOrdId 反查）通过后、下单前一刻（见 place_order
        # 前），计划最终 SkipPlan/BudgetWait 时不污染同标的存量仓杠杆

        notional = margin * lever
        ref_entry = entry
        if market:
            live = self.client.last_price(inst)
            # v2.0.17（F7）：拉不到现价绝不用计划 entry 估算张数下市价单
            # （计划价可能已严重偏离市场），本轮暂缓、下一轮重试
            if not live:
                raise BudgetWait(f"市价单 {o['id']}：拉不到现价，本轮不下单，下一轮重试")
            ref_entry = live
            stop_f = float(o["stop"]); tp_f = float(o["take_profit"])
            # 现价已越过计划止损/止盈 → 计划前提已死，永久跳过（等主代理清喂单）
            if is_long and (live <= stop_f or live >= tp_f):
                raise SkipPlan(f"市价单现价 {live} 已越过计划止损/止盈（stop={stop_f} tp={tp_f}），计划已失效")
            if not is_long and (live >= stop_f or live <= tp_f):
                raise SkipPlan(f"市价单现价 {live} 已越过计划止损/止盈（stop={stop_f} tp={tp_f}），计划已失效")
            # v2.0.17（F8）：用市价单的 ref_entry（现价）再验一遍序关系
            if is_long and not (stop_f < live < tp_f):
                raise SkipPlan(f"市价单现价序关系不成立：止损 {stop_f} < 现价 {live} < 止盈 {tp_f} 不满足")
            if not is_long and not (tp_f < live < stop_f):
                raise SkipPlan(f"市价单现价序关系不成立：止盈 {tp_f} < 现价 {live} < 止损 {stop_f} 不满足")
            # 现价相对计划入场偏离 >5%：计划多半已过期，暂缓——等主代理清
            # 喂单或价格回归，不按过期计划硬下
            dev = abs(live - entry) / entry if entry else 0.0
            if dev > 0.05:
                raise BudgetWait(f"市价单现价 {live} 相对计划入场 {entry} 偏离 {dev * 100:.2f}% > 5%，"
                                 f"暂缓下单（等清喂单或价格回归）")
        limit_live = None
        if limit_mode:
            # v2.0.26：限价挂单——现价仅用于判计划生死（已越过止损/止盈），
            # 不做市价单的偏离暂缓：挂着等价格回到入场价正是限价模式的用途；
            # 张数按计划入场价折算（ref_entry 保持 entry），止盈止损随单
            # attach、成交即生效，挂单超时撤单沿用 manage_placed 既有逻辑
            limit_live = self.client.last_price(inst)
            if not limit_live:
                raise BudgetWait(f"限价单 {o['id']}：拉不到现价，本轮不下单，下一轮重试")
            stop_f = float(o["stop"]); tp_f = float(o["take_profit"])
            if is_long and (limit_live <= stop_f or limit_live >= tp_f):
                raise SkipPlan(f"限价单现价 {limit_live} 已越过计划止损/止盈（stop={stop_f} tp={tp_f}），计划已失效")
            if not is_long and (limit_live >= stop_f or limit_live <= tp_f):
                raise SkipPlan(f"限价单现价 {limit_live} 已越过计划止损/止盈（stop={stop_f} tp={tp_f}），计划已失效")
        total_contracts = round_step((notional / ref_entry) / ct_val, lot)
        if total_contracts < min_sz:
            raise SkipPlan(f"名义 {notional}U 折合 {total_contracts} 张 < 最小 {min_sz} 张")
        tp = float(o["take_profit"])
        # v2.0.33（2026-12-06 用户批准，仅实盘出场、只对新计划生效）：
        # 分段止盈——入场仍整单一次下（v1.2 不分仓不变），附带 algo 改
        # 三单拆分：止损单覆盖全仓、TP1 单挂总张数 25%、TP2 单挂余 75%
        # （拆分与退化口径见 split_tp_sizes）。TP2 价读计划 take_profit2；
        # 缺失或序关系不成立（多单须 >TP1、空单须 <TP1）时走 v2.0.35
        # 回退口径（见下方回退分支注释）
        tp1_sz, tp2_sz = split_tp_sizes(total_contracts, lot, min_sz)
        tp2 = None
        try:
            if isinstance(o.get("take_profit2"), bool):
                raise ValueError("bool")
            _t2 = float(o.get("take_profit2"))
            # 低4：tp2=inf/nan 不采纳走回退（旧口径 inf 过序关系
            # 进 fmt_px 抛错逐轮重试）
            if math.isfinite(_t2) and _t2 > 0 and \
                    ((is_long and _t2 > tp) or (not is_long and _t2 < tp)):
                tp2 = _t2
        except (TypeError, ValueError):
            tp2 = None
        if tp2 is None:
            # v2.0.35 回退序关系修复：回退 TP2 取「3R 处价格」与「TP1 再向
            # 外推 1R 处价格」两者中离入场价更远的一个，保证回退 TP2 恒在
            # TP1 外侧（旧口径只取 3R：TP1 的 R＞3 时回退 TP2 反落到 TP1
            # 内侧、序关系破裂）。两候选按方向同侧生成（多单在入场上方、
            # 空单在入场下方），按与入场价的距离取远者，多空同口径。
            # 若回退值仍不在 TP1 外侧（数据异常）→ 退化为不挂 TP2、
            # TP1 全仓出场（tp2 仅留 TP1 价作记录占位，tp2_sz=0 不挂单）。
            _r = abs(entry - float(o["stop"]))
            _sgn = 1.0 if is_long else -1.0
            tp2 = max((entry + _sgn * 3.0 * _r, tp + _sgn * 1.0 * _r),
                      key=lambda p: abs(p - entry))
            if (is_long and not tp2 > tp) or (not is_long and not tp2 < tp):
                tp1_sz, tp2_sz = float(total_contracts), 0.0
                tp2 = tp
        # v2.0.48 锁利段（v2.0.49 起缺省关）：显式 lock_r>0 且锁利价在 TP1 内侧、三段可拆才启用，否则走 TP1 25%/TP2 75% 分段
        lock_sz, lock_px = 0.0, None
        if lock_r > 0 and tp2_sz > 0:
            _dist = abs(entry - float(o["stop"]))
            _lp = entry + lock_r * _dist if is_long else entry - lock_r * _dist
            if (is_long and _lp < tp) or (not is_long and _lp > tp):
                _ls = split_lock_sizes(total_contracts, lot, min_sz)
                if _ls is not None:
                    lock_sz, tp1_sz, tp2_sz = _ls
                    lock_px = _lp
        if market and event_ioc:
            # v2.0.47⑦：IOC 限价封顶 entry 沿事件方向 ±0.5R（见 changelog）
            ord_type = "ioc"
        elif market:
            ord_type = "market"
        elif limit_mode:
            # v2.0.26：现价已到/越过入场价（多：现价≤入场、空：现价≥入场）
            # → 普通限价立即以不劣于入场价成交；仍在等待侧 → post_only 挂着等
            crossed = (limit_live <= entry) if is_long else (limit_live >= entry)
            ord_type = "limit" if crossed else "post_only"
        else:
            ord_type = "post_only"
        # v2.0.33：attachAlgoOrds 三单拆分——每条成交后成为独立 conditional
        # algo 单：止损单（全仓）、TP1 单（25%）、TP2 单（余 75%，退化时不挂）
        # v2.0.47⑤：新单保护单触发价类型 mark（存量仓不迁移，见 changelog）
        attach = [
            {"slTriggerPx": fmt_px(float(o["stop"]), tick), "slOrdPx": "-1",
             "slTriggerPxType": "mark", "sz": fmt_sz(total_contracts)},
        ]
        if lock_sz > 0 and lock_px is not None:
            attach.append({"tpTriggerPx": fmt_px(lock_px, tick), "tpOrdPx": "-1",
                           "tpTriggerPxType": "mark", "sz": fmt_sz(lock_sz)})
        attach.append({"tpTriggerPx": fmt_px(tp, tick), "tpOrdPx": "-1",
                       "tpTriggerPxType": "mark", "sz": fmt_sz(tp1_sz)})
        if tp2_sz > 0:
            attach.append({"tpTriggerPx": fmt_px(tp2, tick), "tpOrdPx": "-1",
                           "tpTriggerPxType": "mark", "sz": fmt_sz(tp2_sz)})
        body = {
            "instId": inst,
            "tdMode": "isolated",
            "side": side,
            "posSide": pos_side,
            "ordType": ord_type,
            "sz": fmt_sz(total_contracts),
            # OKX 的 clOrdId 只许字母数字，连字符会报 51000 Parameter clOrdId error
            "clOrdId": _clordid_for(o["id"]),
            "attachAlgoOrds": attach,
        }
        if event_ioc:
            _cap = entry + (0.5 * (entry - float(o["stop"])) if is_long
                            else -0.5 * (float(o["stop"]) - entry))
            body["px"] = fmt_px(_cap, tick) if is_long else fmt_px_ceil(_cap, tick)
        elif not market:
            body["px"] = fmt_px(entry, tick)

        def _record_placed(ord_id, sz_str, entry_used):
            """把一笔已在 OKX 存在的入场单记入 placed，并（v2.0.17 F2a）在同一次
            落盘里先写好 tick 原本要写的 handled——placed 与 handled 原子落盘，
            防落盘间隙进程被杀后出现“单下了、状态没记”的失忆重下"""
            self.state["placed"].append({
                "plan_id": o["id"], "inst": inst, "ordId": ord_id,
                "placed_at": time.time(), "leg": "tp1", "pos_side": pos_side,
                # M2：实际超时=min(entry_timeout_hours 钳制≤4, expires 剩余)
                "timeout_hours": _placed_timeout_hours(o),
                "expires_at": o.get("expires_at"),
                "risk": ml,
                # v2.0.12 保本移位所需：入场（市价单为折算张数用的现价）/止损/止盈/
                # 方向/张数，以及实际发送的触发价字符串（事后在 algo 列表里对位认单）
                "entry": entry_used, "stop": float(o["stop"]), "take_profit": tp,
                "direction": o["direction"], "sz": sz_str,
                "sl_px": fmt_px(float(o["stop"]), tick), "tp_px": fmt_px(tp, tick),
                # v2.0.33：分段止盈跟踪字段——保本认 SL-only 单（_find_algo
                # 的 split 路径）与 TP1 部分成交后止损张数同步用；
                # sl_sz＝止损 algo 当前覆盖张数（初始＝总张数）
                "split_tp": True, "tp1_sz": fmt_sz(tp1_sz), "tp2_sz": fmt_sz(tp2_sz),
                "tp2_px": fmt_px(tp2, tick), "sl_sz": sz_str,
                "be_trigger_r": be_r, "event_ioc": event_ioc,
                "lock_r": lock_r, "lock_sz": fmt_sz(lock_sz),
                "lock_px": fmt_px(lock_px, tick) if lock_px is not None else None,
            })
            self.state["handled"][o["id"]] = ("placed_after_trigger"
                                              if o.get("kind") == "conditional" else "placed")
            if not self.client.dry_run:
                save_json(STATE_PATH, self.state)

        # v2.0.17（F1）：POST 下单响应可能丢失（请求已达 OKX、响应没回来）——
        # 下单前先按 clOrdId 反查：单已存在（且不是已取消/已拒绝类）就收编进
        # placed、不再重复下单；查单本身异常或 code 非 0 → 本轮不下单（绝不盲下）
        # v2.0.20 例外：code=51603 是 OKX 对从未下过的 clOrdId 的正常回答
        # （Order does not exist），等于「无此单」，须放行走正常下单——见下
        try:
            # H8 显式容忍：下方读 code 裁决（51603=无此单放行、其余
            # 非 0 BudgetWait），统一抛错会把 51603 正常回答当故障
            qr = self.client.request(
                "GET", f"/api/v5/trade/order?instId={inst}&clOrdId={body['clOrdId']}",
                expect_code0=False)
        except Exception as e:
            raise BudgetWait(f"下单前按 clOrdId 反查失败（{e}），本轮不下 {o['id']}，下一轮重试")
        if qr.get("code") == "51603":
            # v2.0.20：51603 = 无此单（新单首查必得此码），视为查无此单、
            # 照常往下走正常下单；v2.0.19 前把任何非 0 code 都当查询失败
            # BudgetWait 无限重试，F1 上线后第一笔新单 R5-EU-SOXL 被永久
            # 卡住（手机日志实锤）。其余非 0 code 仍按查询失败保守处理。
            qr = {"code": "0", "data": []}
        elif qr.get("code") != "0":
            raise BudgetWait(f"下单前反查 {o['id']} 返回 code={qr.get('code')}，本轮不下单，下一轮重试")
        qrows = qr.get("data") or []
        if qrows:
            q = qrows[0]
            if q.get("state") not in ("canceled", "mmp_canceled"):
                try:
                    q_entry = float(q.get("avgPx") or 0)
                except (TypeError, ValueError):
                    q_entry = 0
                _record_placed(q.get("ordId"), str(q.get("sz") or fmt_sz(total_contracts)),
                               q_entry if q_entry > 0 else ref_entry)
                log(f"收编 {o['id']}：clOrdId 反查发现该单已在 OKX（ordId={q.get('ordId')} "
                    f"state={q.get('state')}），不再重复下单，已记入跟踪")
                return True
            # 已取消类：视为不存在，照常往下走正常下单
        # H9：全部校验与 clOrdId 反查均通过、下单前一刻才 set_leverage
        # （判 code，失败抛错不继续下单）；反查收编已有单时不改杠杆
        self.client.set_leverage(inst, lever, pos_side)
        r = self.client.place_order(body)
        d = (r.get("data") or [{}])[0]
        if r.get("code") == "0" and d.get("ordId"):
            log(f"已下单 {o['id']}：{inst} {o['direction']} "
                f"{'IOC封顶' if event_ioc else ('市价' if market else '限价')} 入场 {ref_entry} "
                f"止损 {o['stop']} 止盈 {tp} 张数 {total_contracts} ordId={d['ordId']}"
                f"（v2.0.33 分段：TP1 {tp1_sz:g} 张／TP2 {tp2_sz:g} 张 @ {fmt_px(tp2, tick)}）")
            _record_placed(d["ordId"], fmt_sz(total_contracts), ref_entry)
            return True
        log(f"下单失败 {o['id']}：{json.dumps(r, ensure_ascii=False)[:300]}")
        if d.get("sCode") == "51008":
            # 余额不足：等资金释放，不刷屏、不标已处理
            raise InsufficientBalance(o["id"], avail if avail is not None else 0, margin)
        _smsg = d.get('sMsg') or r.get('msg') or '未知错误'
        if "compliance restrictions" in _smsg:
            # v2.0.52：地区合规限制（PI 案 2026-12-18 实证）——该标的在
            # 本账户不可交易，重试永远不会成功，按 SkipPlan 终局处理、
            # 标记已处理，不许无限重试占住通道
            raise SkipPlan(f"OKX 合规限制不可交易：{_smsg}")
        # 其他 API 层拒绝（参数/权限等）不算计划本身无效：抛错让主循环下一轮重试，不标记已处理
        raise RuntimeError(f"OKX 拒绝下单：{_smsg}")

    # ---- 条件单触发判定：最近一根已收盘 15m K 线 ----
    def trigger_hit(self, o):
        inst = to_inst_id(o["symbol"])
        candles = self.client.candles_15m(inst, 5)
        trig = float(o["trigger_price"])
        for c in candles:
            # OKX K线字段：[ts, o, h, l, c, vol, ..., confirm]，confirm=1 为已收盘
            if len(c) > 8 and c[8] == "1":
                close = float(c[4])
                if o["direction"] == "short" and close < trig:
                    log(f"条件单 {o['id']} 触发：15m 收盘 {close} < 触发线 {trig}")
                    return True
                if o["direction"] == "long" and close > trig:
                    log(f"条件单 {o['id']} 触发：15m 收盘 {close} > 触发线 {trig}")
                    return True
                return False
        return False

    # ---- 主循环一轮 ----
    def _policy_skip(self, o):
        """实盘口径（2026-12-03 用户指令改双模式）：市价即时单（market）与
        限价挂单（limit）都下；条件单与无 market/limit 标记的计划不下实盘"""
        if o.get("kind") == "conditional":
            return "条件单不下实盘（只记试验账）"
        if not o.get("market") and not o.get("limit"):
            return "无 market/limit 标记（实盘只下市价即时单与限价挂单）"
        return None

    def tick(self):
        # v2.0.17（F10）：每轮开头先切日——旧逻辑只靠 place_plan 顺带触发，
        # 长时间没有新单时 day_realized_loss 跨日不归零
        self._roll_day()
        # v2.0.17（F2b）：状态曾损坏 → 每轮记一条错误日志提醒人工处理
        # （place_plan 已停新单，其余流程照常）
        if self.state.get("recovered_corrupt"):
            log("错误：状态文件曾损坏（recovered_corrupt），已停下新单；"
                "manage/reconcile 照常，请人工换上完好状态文件后重启")
        # 演练模式只打印、不落状态：否则演练过的单子会被标记已处理，关掉演练后真下时被跳过
        dry = self.client.dry_run
        if os.path.exists(STOP_PATH):
            log("检测到 STOP 文件：撤销全部未成交挂单并退出")
            self.cancel_all_open()
            save_json(STATE_PATH, self.state)
            sys.exit(0)
        if time.time() - self._last_sync >= FEED_SYNC_SECONDS:
            self._sync_feed()
        # v2.0.19：账户快照上报（内部自带 5 分钟节流与 token 开关，失败不进主循环）
        self._maybe_upload_snapshot()
        orders = load_json(ORDERS_PATH, [])
        # v2.0.29：远程暂停（halt）在位 → 跳过本轮新单遍历：不标 handled、
        # 不动 orders 文件，resume 后排队计划可继续处理；喂单/指令同步、
        # 仓位管理、保本移位、快照上报全部照常（见 _exec_halt_command）
        if self.state.get("halted"):
            self._log_throttled("halted", "已暂停（halt），本轮跳过新单（resume 后自动恢复）", minutes=5)
            # M5：halt 期间 waiting 计划记原因/起始，快照带等待时长
            for _o in orders if isinstance(orders, list) else []:
                if isinstance(_o, dict) and _o.get("id") \
                        and _o["id"] not in self.state.get("handled", {}):
                    self._note_waiting(_o["id"], "halted", "halted 暂停中")
            _pending = []
        else:
            _pending = orders
        for o in _pending:
            # v2.0.17（F15）：逐条校验计划结构——一条畸形数据不许打断整轮；
            # 坏条记日志跳过，有 id 的标 handled 防每轮重复刷屏
            if not isinstance(o, dict):
                log(f"跳过喂单中的畸形条目（不是对象）：{str(o)[:80]}")
                continue
            oid = o.get("id")
            _bad = None
            if not oid or not o.get("symbol") or o.get("direction") not in ("long", "short"):
                _bad = "缺 id/symbol 或 direction 非法"
            else:
                try:
                    self._effective_margin(o)
                except (TypeError, ValueError):
                    _bad = "margin_usdt/margin_final 不可解析或非正"
            if _bad:
                log(f"跳过畸形计划 {oid or '（无 id）'}：{_bad}")
                # M4：skipped_* 进 order_errors（旧口径只记日志不可见）
                self._record_order_error(oid or "（无 id）",
                                         f"skipped_malformed：{_bad}",
                                         kind="skipped_malformed")
                if oid:
                    self.state["handled"][oid] = "skipped_malformed"
                    self._clear_waiting(oid)
                continue
            if oid in self.state["handled"]:
                continue
            _tm = self._target_mismatch(o)
            if _tm:
                log(f"跳过 {oid}：{_tm}，标记已处理")
                self._record_order_error(oid, f"skipped_target：{_tm}",
                                         kind="skipped_target")
                self.state["handled"][oid] = "skipped_target"
                self._clear_waiting(oid)
                continue
            skip = self._policy_skip(o)
            if skip:
                log(f"跳过 {oid}：{skip}，标记已处理")
                self._record_order_error(oid, f"skipped_policy：{skip}",
                                         kind="skipped_policy")
                self.state["handled"][oid] = "skipped_policy"
                self._clear_waiting(oid)
                continue
            # v2.0.47⑨：按生效保证金（放大/margin_final 后）对本实例上限校验
            _eff_m = self._effective_margin(o)
            if _eff_m > self._max_margin():
                log(f"跳过 {oid}：生效保证金 {_eff_m:g}U 超本实例上限 {self._max_margin():g}U，标记已处理（调小保证金后再删 state 中该条）")
                self._record_order_error(
                    oid, f"skipped_margin：生效保证金 {_eff_m:g}U 超本实例"
                         f"上限 {self._max_margin():g}U", kind="skipped_margin")
                self.state["handled"][oid] = "skipped_margin"
                self._clear_waiting(oid)
                continue
            exp = o.get("expires_at")
            if exp:
                # H2 fail-closed：到期或解析失败一律丢弃标 handled 并记
                # order_errors——旧口径解析失败忽略过期检查＝永不过期，
                # waiting 市价单资金释放后隔很久仍按旧结构补下
                try:
                    exp_dt = datetime.fromisoformat(str(exp))
                    if exp_dt.tzinfo is None:
                        exp_dt = exp_dt.astimezone()
                    _expired = datetime.now(timezone.utc) > exp_dt.astimezone(timezone.utc)
                    _exp_reason = f"计划已过期（expires_at={exp}），丢弃不补下"
                except (ValueError, TypeError, OverflowError):
                    _expired = True
                    _exp_reason = f"expires_at 无法解析（{exp}），按已过期丢弃"
                if _expired:
                    log(f"跳过 {oid}：{_exp_reason}，手机关机/脚本停机期间不补下旧单")
                    self._record_order_error(oid, _exp_reason,
                                             kind="expired_plan")
                    self.state["handled"][oid] = "expired_plan"
                    self._clear_waiting(oid)
                    if not dry:
                        save_json(STATE_PATH, self.state)
                    continue
            try:
                # v2.0.35 死代码清理：原 conditional 触发分支已删除——
                # _policy_skip 在上方已前置拦截全部 conditional 计划
                # （标 skipped_policy 并 continue），该分支永不可达；
                # trigger_hit 函数保留（自测直调覆盖其判定逻辑）
                if self.place_plan(o):
                    self.state["handled"][oid] = "placed"
                else:
                    self.state["handled"][oid] = "skipped"
                    self._record_order_error(oid, "skipped：place_plan 返回未下单",
                                             kind="skipped")
                self._clear_waiting(oid)
            except InstrumentMissing as e:
                log(f"跳过 {oid}：OKX 未上架 {e}，该单实盘下不了（只记实验账）")
                # M4：InstrumentMissing 进 order_errors
                self._record_order_error(oid, f"InstrumentMissing：OKX 未上架 {e}",
                                         kind="InstrumentMissing")
                self.state["handled"][oid] = "skipped_no_instrument"
                self._clear_waiting(oid)
            except SkipPlan as e:
                log(f"跳过 {oid}：{e}")
                # M4：SkipPlan 进 order_errors
                self._record_order_error(oid, f"SkipPlan：{e}", kind="SkipPlan")
                self.state["handled"][oid] = "skipped"
                self._clear_waiting(oid)
            except BudgetWait as e:
                # M4/M5：BudgetWait 进 order_errors（节流）＋waiting 原因
                self._record_order_error(oid, f"BudgetWait：{e}", kind="BudgetWait")
                self._note_waiting(oid, "BudgetWait", str(e))
                self._log_throttled(f"bud:{oid}", f"等预算 {oid}：{e}，跨日重置或预算释放后自动重试")
            except InsufficientBalance as e:
                # M4/M5：InsufficientBalance 进 order_errors（节流）＋waiting 原因
                self._record_order_error(oid, f"InsufficientBalance：{e}",
                                         kind="InsufficientBalance")
                self._note_waiting(oid, "InsufficientBalance", str(e))
                self._log_throttled(f"bal:{oid}",
                                    f"等待 {oid}：{e}，资金释放后自动下单，计划过期则作罢")
            except Exception as e:
                # v2.0.51：下单失败原因记入 order_errors 随快照上报，不只进日志
                self._record_order_error(oid, f"{type(e).__name__}: {e}",
                                         kind=type(e).__name__)
                self._note_waiting(oid, type(e).__name__, str(e))
                self._log_throttled(f"err:{oid}", f"处理 {oid} 出错：{e}（下一轮重试）", minutes=5)
            if not dry:
                save_json(STATE_PATH, self.state)
        if not dry:
            self._process_local_watches()
            self._manage_watches()
            self.manage_placed()
            self.reconcile_positions()
            self.backfill_breakeven_fields()
            self.manage_breakeven()
            self._heartbeat(orders)

    def _watch(self, p, risk_override=None):
        """已成交的入场单转入仓位跟踪（去重），了结时由 reconcile_positions 收尾。
        v2.0.25（F14a）：risk_override 非 None 时，记录已存在则更新其 risk、
        不存在则以 override 建记录——部分成交按成交比例切分风险时用。"""
        w = self.state.setdefault("watching", [])
        for x in w:
            if x["plan_id"] == p["plan_id"] and x["inst"] == p["inst"]:
                if risk_override is not None:
                    x["risk"] = risk_override
                return
        nw = {"plan_id": p["plan_id"], "inst": p["inst"],
              "pos_side": p.get("pos_side", "net"), "since": time.time(),
              "risk": risk_override if risk_override is not None else p.get("risk")}
        # v2.0.12：保本移位所需字段随仓位跟踪透传（旧状态没有就不带，移位时自动跳过）
        # v2.0.33：分段止盈字段（split_tp/tp1_sz/tp2_sz/tp2_px/sl_sz）一并透传
        for k in ("entry", "stop", "take_profit", "direction", "sz", "sl_px", "tp_px",
                  "split_tp", "tp1_sz", "tp2_sz", "tp2_px", "sl_sz", "be_trigger_r",
                  "lock_r", "lock_sz", "lock_px"):
            if p.get(k) is not None:
                nw[k] = p[k]
        w.append(nw)

    def manage_placed(self):
        """每轮复查已下入场单：超时未成交撤单；已成交转仓位跟踪；已取消停止跟踪"""
        now = time.time()
        keep = []
        for p in self.state["placed"]:
            if not isinstance(p, dict) or not p.get("inst") or not p.get("ordId"):
                # F37：畸形 placed 条目（非 dict/缺 inst/缺 ordId）
                # 不可管理、永久保留只会每轮跳过——明示进
                # order_errors（快照 placed_bad 同步可见）后清理，
                # 盘口若真有对应挂单须人工核查（条目本身已无从
                # 认领，保留不产生任何保护）
                _bad_id = (p.get("plan_id") if isinstance(p, dict)
                           else None) or "（畸形 placed）"
                self._record_order_error(
                    _bad_id,
                    f"placed 畸形条目已清理（缺 inst/ordId 不可管理，"
                    f"盘口挂单须人工核查）：{str(p)[:160]}",
                    kind="skipped_bad_placed")
                log(f"placed 畸形条目已清理：{str(p)[:120]}")
                continue
            # 低4：placed_at 坏值（字符串/None/NaN/未来值）修复为
            # 当前时刻继续跟踪——旧口径 float()/减法整轮抛错、
            # manage_placed 之后环节全停。修复后超时从现在起算，
            # 不凭坏值误撤挂单。
            try:
                if isinstance(p.get("placed_at"), bool):
                    # F37：placed_at=True 时 float()=1.0（1970 epoch）
                    # 会立即判超时撤单——bool 按坏值修复
                    raise ValueError
                _placed_at = float(p.get("placed_at"))
                # 0/负值是合法旧 epoch（立即超时撤单语义），不修
                if not math.isfinite(_placed_at) \
                        or _placed_at > now + 3600:
                    raise ValueError
            except (TypeError, ValueError):
                self._log_throttled(
                    f"placedat:{p.get('plan_id')}",
                    f"placed {p.get('plan_id')} placed_at 坏值"
                    f"（{p.get('placed_at')!r}），修复为当前时刻继续跟踪",
                    minutes=30)
                p["placed_at"] = now
                _placed_at = now
            try:
                st = self.client.order_status(p["inst"], p["ordId"])
            except Exception as e:
                self._log_throttled(f"rev:{p['plan_id']}", f"复查 {p['plan_id']} 出错：{e}", minutes=5)
                keep.append(p)
                continue
            state = (st or {}).get("state")

            def _split_frac():
                """v2.0.25（F14a）：部分成交的风险切分。首次遇到部分成交时给 p
                补 risk_full＝当时 risk 原值（只补一次，作切分锚）；返回
                (risk_full, frac)，frac＝已成交张数÷总张数。sz 取不到/为 0
                或 frac 越界 → 返回 (None, None)，调用方保持旧行为不切分。"""
                if state != "partially_filled" and not (
                        state not in ("live", "partially_filled", "filled")
                        and float((st or {}).get("accFillSz") or 0) > 0):
                    return None, None
                if p.get("risk_full") is None:
                    p["risk_full"] = p.get("risk")
                try:
                    full = float(p.get("risk_full"))
                    total_sz = float(p.get("sz"))
                    filled_sz = float((st or {}).get("accFillSz") or 0)
                except (TypeError, ValueError):
                    return None, None
                if total_sz <= 0:
                    return None, None
                frac = filled_sz / total_sz
                if not (0.0 < frac <= 1.0):
                    return None, None
                return full, frac

            if state == "live" or state == "partially_filled":
                # M2：存量 placed 记录同样钳制——timeout_hours≤4 且
                # 不越 expires_at（旧记录可带任意大 timeout/无 expires）
                _timeout_h = _placed_timeout_hours(
                    {"entry_timeout_hours": p.get("timeout_hours", 4),
                     "expires_at": p.get("expires_at")},
                    now=_placed_at)
                if now - _placed_at > _timeout_h * 3600:
                    try:
                        cr = self.client.cancel_order(p["inst"], p["ordId"])
                        cd = (cr.get("data") or [{}])[0] if isinstance(cr, dict) else {}
                        # v2.0.17（F13）：撤单响应 sCode 非 0 = 没撤掉，保留
                        # placed 下轮重试，不许凭“发过请求”就摘除跟踪
                        if isinstance(cr, dict) and cr.get("code") == "0" and cd.get("sCode") == "0":
                            log(f"撤单 {p['plan_id']}({p['leg']})：挂单超 {_timeout_h:g}h 未成交")
                            if state == "partially_filled":
                                # v2.0.25（F14a）：只有已成交部分是真实仓位，
                                # watching 只记这部分的风险
                                _full, _frac = _split_frac()
                                if _frac is not None:
                                    self._watch(p, _full * _frac)
                                else:
                                    self._watch(p)
                        else:
                            log(f"撤单 {p['plan_id']} 未成功：code={cr.get('code') if isinstance(cr, dict) else '?'} "
                                f"sCode={cd.get('sCode')} sMsg={cd.get('sMsg') or ''}，保留跟踪下轮重试")
                            keep.append(p)
                    except Exception as e:
                        log(f"撤单 {p['plan_id']} 失败：{e}")
                        keep.append(p)
                else:
                    if state == "partially_filled":
                        # v2.0.25（F14a）：旧逻辑 _watch 记全额 risk 又 keep 留
                        # 全额 risk，_budget_used 把同一笔风险算两遍。现按
                        # 成交比例切分：watching 记已成交部分，placed 的 risk
                        # 改记未成交部分，两边合计恒等于 risk_full
                        _full, _frac = _split_frac()
                        if _frac is not None:
                            self._watch(p, _full * _frac)
                            p["risk"] = _full * (1.0 - _frac)
                        else:
                            self._watch(p)  # 切分不了：保持旧行为
                    keep.append(p)
            elif state == "filled":
                _full = p.get("risk_full")
                self._watch(p, _full if _full is not None else None)
            else:  # canceled / 查不到：停止跟踪；已有成交则仓位转入跟踪（风险占用随之转移）
                try:
                    filled_sz = float((st or {}).get("accFillSz") or 0)
                except (TypeError, ValueError):
                    filled_sz = 0
                if filled_sz > 0:
                    # v2.0.25（F14a）：同超时撤单口径——只把已成交部分的
                    # 风险转入 watching
                    _full, _frac = _split_frac()
                    if _frac is not None:
                        self._watch(p, _full * _frac)
                    else:
                        self._watch(p)
                log(f"{p['plan_id']}({p['leg']})：入场单已结束（{state or '查不到'}），停止跟踪")
        self.state["placed"] = keep
        save_json(STATE_PATH, self.state)

    def reconcile_positions(self):
        """跟踪中的仓位消失（止盈/止损/手动平仓）→ 记一条已了结并停止跟踪"""
        watching = self.state.get("watching", [])
        if not watching or self.client.dry_run:
            return
        try:
            r = self.client.request("GET", "/api/v5/account/positions")
            # v2.0.17（F13）：先查 code——非 0（且非空）时 data 不可信，
            # 抛错让本轮按失败处理，不许用空 data 把在场仓位误判了结
            _code = r.get("code")
            if _code not in (None, "", "0"):
                raise RuntimeError(f"仓位查询返回 code={_code}（{r.get('msg') or '无 msg'}）")
            open_pos = set()
            pos_sz = {}
            for p in r.get("data", []):
                try:
                    if float(p.get("pos", 0) or 0) != 0:
                        open_pos.add((p["instId"], p.get("posSide", "net")))
                        # v2.0.33：仓位张数（绝对值）供分段仓止损张数同步比对
                        pos_sz[(p["instId"], p.get("posSide", "net"))] = abs(float(p.get("pos", 0) or 0))
                except (TypeError, ValueError):
                    continue
        except Exception as e:
            self._log_throttled("posrecon", f"仓位复查失败：{e}", minutes=5)
            return
        keep = []
        closing = []
        for w in watching:
            if (w["inst"], w.get("pos_side", "net")) in open_pos or (w["inst"], "net") in open_pos:
                keep.append(w)
            else:
                closing.append(w)
        # v2.0.33：仍在场的分段止盈仓位若已部分了结（TP1 成交/部分平仓），
        # 把止损单张数同步为余仓张数（详见 _sync_split_sl_sz 的口径说明）
        # H5（取代 v2.0.34 整组跳过守卫）：同 (inst, pos_side) >1 条
        # split_tp 记录（CBRS 双笔六张保护单案）改按 algoId 逐条认领
        # 同步（_sync_split_sl_sz_group，claimed 集合防抢单、合计对齐
        # 聚合余仓）；同步不了进快照 order_errors 告警，不只记日志。
        # 不合并保护单（合并须老板点头）。单条组照常同步。
        split_groups = {}
        for w in keep:
            if w.get("split_tp"):
                # 中13：分组键按实际仓位侧归一——net 仓位在场时
                # 记录 pos_side 无论 net/long/short 都是同一聚合
                # 仓位，旧口径按记录 pos_side 拆两组、每组各对齐
                # cur，合计可达 2×cur 超覆盖。无 net 仓位时按
                # 记录侧分组（双向持仓 long/short 分开）；记录侧
                # 无仓位且只有一侧仓位时归该侧。
                _sides = [sd for sd in ("net", "long", "short")
                          if (w["inst"], sd) in pos_sz]
                if len(_sides) > 1:
                    # F31：net 与 long/short 仓位并存（数据异常/
                    # 双模式残留）时按记录侧分组——旧口径全组归
                    # net 以 net 张数为 cur 对齐，long 仓的止损
                    # 覆盖被一并缩掉。记录侧不在场时退方向侧，
                    # 再不在场按记录侧（cur 取不到整组不动告警）
                    _rs = w.get("pos_side", "net")
                    if _rs not in _sides and w.get("direction") in _sides:
                        _rs = w["direction"]
                    _gkey = (w["inst"], _rs)
                elif "net" in _sides:
                    _gkey = (w["inst"], "net")
                elif w.get("pos_side", "net") in _sides:
                    _gkey = (w["inst"], w.get("pos_side", "net"))
                elif len(_sides) == 1:
                    _gkey = (w["inst"], _sides[0])
                else:
                    _gkey = (w["inst"], w.get("pos_side", "net"))
                split_groups.setdefault(_gkey, []).append(w)
        sync_changed = False
        _grouped = set()
        for (_g_inst, _g_side), g_members in split_groups.items():
            if len(g_members) <= 1:
                continue
            _grouped.update(id(m) for m in g_members)
            _errs_before = len(self.state.get("order_errors", []))
            try:
                if self._sync_split_sl_sz_group(g_members, pos_sz,
                                                group_side=_g_side):
                    sync_changed = True
            except Exception as e:
                _g_ids = "/".join(str(m.get("plan_id", "?")) for m in g_members)
                self._record_order_error(
                    _g_ids, f"双笔止损张数同步出错：{type(e).__name__}: {e}")
                self._log_throttled(f"slsyncgrp:{g_members[0]['inst']}",
                                    f"双笔止损张数同步 {_g_ids} 出错：{e}（下一轮重试）",
                                    minutes=5)
            if len(self.state.get("order_errors", [])) != _errs_before:
                sync_changed = True  # 告警也要落盘随快照上报
        for w in keep:
            if id(w) in _grouped:
                continue
            try:
                if self._sync_split_sl_sz(w, pos_sz):
                    sync_changed = True
            except Exception as e:
                self._log_throttled(f"slsync:{w.get('plan_id')}",
                                    f"止损张数同步 {w.get('plan_id')} 出错：{e}（下一轮重试）", minutes=5)
        # 同标的同方向拆单（如 HYPE 与 HYPE-B）在 OKX 端是聚合仓位、只有一笔已实现盈亏：
        # 了结记账按 (inst, pos_side) 分组、每组只计一次，否则同一笔亏损被逐条重复计入、
        # 虚增 day_realized_loss 误拦后续单（v2.0.10 修复）
        groups = {}
        for w in closing:
            groups.setdefault((w["inst"], w.get("pos_side", "net")), []).append(w)
        for (inst, _side), members in groups.items():
            total_risk = sum(float(w.get("risk") or 0) for w in members)
            ids = "/".join(w["plan_id"] for w in members)
            # v2.0.25（F9）：只认本组开始跟踪之后平仓的历史行，防串账
            _sinces = [w.get("since") for w in members if w.get("since")]
            since_ts = min(_sinces) if _sinces else None
            # v2.0.25（F14b）：每组一律先查实现盈亏——旧逻辑 total_risk==0
            # 的组（保本移位过的仓）直接跳过查询，最终小亏了结（手续费/
            # 滑点/跳空穿过入场价）永远漏记 day_realized_loss
            rp = self._realized_pnl_latest(inst, since_ts)
            if rp is not None:
                loss = max(0.0, -rp)
                log(f"仓位已了结 {ids}（{inst}，同组 {len(members)} 单）：聚合实现盈亏 {rp:+.2f}U，计入今日已实现亏损 {loss:.2f}U（按组只计一次）")
                self.state["day_realized_loss"] = float(self.state.get("day_realized_loss", 0.0)) + loss
            elif total_risk > 0:
                loss = total_risk  # 取不到实现盈亏：按组内各单最大亏损之和计一次（保守）
                log(f"仓位已了结 {ids}（{inst}，同组 {len(members)} 单）：实现盈亏取不到，按最大亏损合计 {total_risk:.2f}U 计入今日已实现亏损")
                self.state["day_realized_loss"] = float(self.state.get("day_realized_loss", 0.0)) + loss
            else:
                for w in members:
                    log(f"仓位已了结 {w['plan_id']}（{w['inst']}）：实现盈亏取不到，risk=0 按 0 计，停止跟踪")
        if len(keep) != len(watching) or sync_changed:
            self.state["watching"] = keep
            save_json(STATE_PATH, self.state)

    def _sync_split_sl_sz(self, w, pos_sz):
        """v2.0.33：分段止盈仓位部分了结后，止损单张数同步为余仓张数。
        触发条件：w 带 split_tp 标记、仓位仍在场、且实际仓位张数 <
        止损单当前覆盖张数（w["sl_sz"]，缺省总张数）。
        【采用口径（自测同注）】不依赖 OKX 在部分成交后自动缩量：主动
        amend-algos（newSz）把止损单张数对齐余仓——无论交易所是否已
        自动缩量，结果都确定。若按原覆盖张数找不到止损单、但按余仓
        张数能找到（交易所已自动缩量），只更新账面 sl_sz、不重复 amend。
        两路都找不到止损单 → 节流日志、下轮重试，绝不凭猜测改单。
        TP2 单张数不做同步：其张数下单时即等于余仓；仓位因手动部分
        平仓等原因缩得比 TP2 张数还小时，TP2 触发按交易所口径至多
        平掉剩余仓位，不会超平。返回 True 表示账面 sl_sz 有更新。"""
        if not w.get("split_tp"):
            return False
        cur = pos_sz.get((w["inst"], w.get("pos_side", "net")))
        if cur is None and not any(
                (w["inst"], sd) in pos_sz for sd in ("long", "short")):
            # F31：net 回退只在 net 为唯一仓位侧时成立——long/
            # short 仓并存时拿 net 张数缩本仓止损是误缩
            cur = pos_sz.get((w["inst"], "net"))
        if cur is None or cur <= 0:
            return False
        try:
            covered = float(w.get("sl_sz") or w.get("sz") or 0)
        except (TypeError, ValueError):
            return False
        if covered <= 0 or cur >= covered - 1e-9:
            return False  # 仓位未缩到止损覆盖之下，无需同步
        try:
            algos = self.client.pending_algos(w["inst"])
        except Exception as e:
            self._log_throttled(f"slsync:{w['plan_id']}",
                                f"止损张数同步 {w['plan_id']}：查 algo 单失败：{e}", minutes=5)
            return False
        aid = self._find_sl_algo_split(w, set(), algos)
        if aid:
            if self.client.amend_algo_sz(w["inst"], aid, fmt_sz(cur)):
                w["sl_sz"] = fmt_sz(cur)
                log(f"分段止盈 {w['plan_id']}：仓位已缩至 {cur:g} 张，"
                    f"止损单张数 {covered:g} → {cur:g}（algoId={aid}）")
                return True
            self._log_throttled(f"slsync:{w['plan_id']}",
                                f"止损张数同步 {w['plan_id']}（{w['inst']}）：amend-algos 改张数未成功，下一轮重试",
                                minutes=5)
            return False
        # 按原覆盖张数没找到 → 探测交易所是否已自动缩量到余仓张数
        aid2 = self._find_sl_algo_split(w, set(), algos, sz_override=cur)
        if aid2:
            w["sl_sz"] = fmt_sz(cur)
            log(f"分段止盈 {w['plan_id']}：止损单已随部分成交自动缩量至 {cur:g} 张，"
                f"账面 sl_sz 同步（algoId={aid2}，未重复 amend）")
            return True
        self._log_throttled(f"slsync:{w['plan_id']}",
                            f"止损张数同步 {w['plan_id']}（{w['inst']}）：仓位 {cur:g} 张 < 止损覆盖 "
                            f"{covered:g} 张，但没找到对应的止损单，下一轮重试",
                            minutes=5)
        return False

    def _sync_split_sl_sz_group(self, members, pos_sz, group_side=None):
        """H5：同 (inst,pos_side) 多条 split_tp 记录的止损张数同步。
        OKX 仓位是聚合值、无法归属单条记录，但止损单合计覆盖必须对齐
        聚合余仓——旧口径整组跳过只记日志，TP1 部分平仓后两张 SL 合计
        可大于余仓且快照无告警。口径：
        ① 聚合余仓 cur ≥ 各条 sl_sz 合计 → 无需同步；
        ② 目标张数按各条当前覆盖占比分配（合计＝cur，lot 步进向下
        取整、余数按小数部分大者补 lot），每条不超自身覆盖；
        ③ 按 algoId 逐条认领（_find_sl_algo_split＋claimed 集合防两条
        记录抢同一张单；按原覆盖找不到时探测交易所已自动缩到目标
        张数）；全部认领成功才逐条 amend，任一认领/分配失败整组不
        动并记 order_errors 告警（不合并保护单、不凭猜测改单）；
        ④ amend 逐条执行、成功才更新该条 sl_sz，失败记 order_errors
        下一轮按新覆盖重算续同步。返回账面是否有更新。"""
        inst = members[0]["inst"]
        side = group_side or members[0].get("pos_side", "net")
        g_ids = "/".join(str(m.get("plan_id", "?")) for m in members)
        cur = pos_sz.get((inst, side))
        if cur is None:
            cur = pos_sz.get((inst, "net"))
        if cur is None or cur <= 0:
            return False
        covered = []
        for w in members:
            try:
                c = float(w.get("sl_sz") or w.get("sz") or 0)
            except (TypeError, ValueError):
                c = 0.0
            if not math.isfinite(c) or c <= 0:
                self._record_order_error(
                    g_ids, f"双笔止损同步无法进行：{w.get('plan_id')} sl_sz/sz "
                           f"不可解析（{w.get('sl_sz') or w.get('sz')!r}），"
                           f"合计覆盖与聚合余仓 {cur:g} 张可能不一致",
                    kind="sl_sync_blocked")
                return False
            covered.append(c)
        total_covered = sum(covered)
        if cur >= total_covered - 1e-9:
            return False  # 聚合仓位未缩到合计覆盖之下，无需同步
        # lot/minSz：取不到时不取整（目标为占比原值），不因此放弃同步
        lot = min_sz = None
        try:
            _info = self.client.instrument(inst)
            lot = float(_info["lotSz"]); min_sz = float(_info["minSz"])
            if not (math.isfinite(lot) and lot > 0):
                lot = None
            if min_sz is not None and not (math.isfinite(min_sz) and min_sz > 0):
                min_sz = None
        except Exception:
            lot = min_sz = None
        targets = [c * cur / total_covered for c in covered]
        if lot:
            floored = [math.floor(t / lot + 1e-9) * lot for t in targets]
            remainder = cur - sum(floored)
            order = sorted(range(len(members)),
                           key=lambda i: targets[i] - floored[i], reverse=True)
            # 中13：余数循环补 lot 至 remainder<lot——旧口径每条
            # 至多补一 lot，cap 绑定时合计可欠覆盖一截。补到
            # 无人可补（各自 covered cap）仍欠 ≥lot 时整组不动
            # 告警待人工，不把止损合计改到欠覆盖。
            while remainder >= lot - 1e-9:
                progressed = False
                for i in order:
                    if remainder < lot - 1e-9:
                        break
                    if floored[i] + lot <= covered[i] + 1e-9:
                        floored[i] += lot
                        remainder -= lot
                        progressed = True
                if not progressed:
                    break
            if remainder >= lot - 1e-9:
                self._record_order_error(
                    g_ids, f"双笔止损同步分配欠覆盖：lot={lot:g} 时目标合计 "
                           f"{sum(floored):g} 张补不到聚合余仓 {cur:g} 张"
                           f"（各条覆盖 {covered}），整组未动待人工处置",
                    kind="sl_sync_blocked")
                return False
            if remainder > 1e-9:
                # F31：remainder<lot 欠覆盖不再静默接受——明示记
                # order_errors（欠额 <1 lot 仍执行同步，超覆盖
                # 不动的风险大于欠一截；每轮同因节流合并刷新）
                self._record_order_error(
                    g_ids, f"双笔止损同步欠覆盖 {remainder:g} 张"
                           f"（<lot {lot:g} 补不上）：目标合计 "
                           f"{sum(floored):g} 张 < 聚合余仓 {cur:g} 张，"
                           f"已按欠覆盖目标同步待人工知悉",
                    kind="sl_sync_undercover")
            targets = floored
        if min_sz is not None:
            # F31：成员分配 <min_sz 先尝试调剂——从目标最大的
            # 成员匀出差额补到 min_sz（捐赠方不低于 min_sz、
            # 受赠方不超自身覆盖、lot 步进对齐）；调剂成功照常
            # 同步，不再一律整组不动超覆盖无限期重试。调剂不了
            # （含 covered 本身 <min_sz）才整组不动明示报错
            for i in range(len(members)):
                if targets[i] >= min_sz - 1e-9:
                    continue
                need = min_sz - targets[i]
                if lot:
                    need = math.ceil(need / lot - 1e-9) * lot
                if targets[i] + need > covered[i] + 1e-9:
                    continue
                donors = sorted(
                    (j for j in range(len(members)) if j != i),
                    key=lambda j: targets[j], reverse=True)
                for j in donors:
                    if targets[j] - need >= min_sz - 1e-9:
                        targets[j] -= need
                        targets[i] += need
                        break
        for w, t in zip(members, targets):
            if t <= 0 or (min_sz is not None and t < min_sz - 1e-9):
                self._record_order_error(
                    g_ids, f"双笔止损同步无法进行：{w.get('plan_id')} 分配目标 "
                           f"{t:g} 张低于最小张数 {min_sz}（调剂补足失败），"
                           f"合计覆盖 {total_covered:g} 张 > 聚合余仓 "
                           f"{cur:g} 张，整组未动待人工处置",
                    kind="sl_sync_blocked")
                return False
        try:
            algos = self.client.pending_algos(inst)
        except Exception as e:
            self._record_order_error(
                g_ids, f"双笔止损同步查 algo 单失败：{e}，合计覆盖 "
                       f"{total_covered:g} 张 > 聚合余仓 {cur:g} 张",
                kind="sl_sync_blocked")
            return False
        # 先逐条认领（claimed 防抢单），全部有着落才动手 amend。
        # 认领三档：①按账面覆盖张数 ②按分配目标张数（交易所已自动
        # 缩到目标）③按 sl_px/algo_id 锚点不限张数（交易所已自动缩
        # 到该笔 TP1 后余量、与占比目标不一致的情形）——③只认纯止损
        # 单＋posSide 一致＋锚点命中，实际张数记入 plan 供合计核对
        claimed = set()
        plan = []  # (w, covered, target, algo_id, actual_sz)
        for w, c, t in zip(members, covered, targets):
            aid = self._find_sl_algo_split(w, claimed, algos)
            actual = c if aid else None
            if not aid and abs(t - c) > 1e-9:
                aid = self._find_sl_algo_split(w, claimed, algos, sz_override=t)
                actual = t if aid else None
            if not aid:
                for a in algos:
                    if a.get("state") not in (None, "", "live"):
                        continue
                    _aid = a.get("algoId")
                    if not _aid or _aid in claimed or a.get("tpTriggerPx"):
                        continue
                    if a.get("posSide") not in (None, "", side, "net"):
                        continue
                    if not (w.get("algo_id") and _aid == w["algo_id"]) \
                            and not px_eq(a.get("slTriggerPx"), w.get("sl_px")):
                        continue
                    try:
                        _sz = float(a.get("sz") or 0)
                    except (TypeError, ValueError):
                        continue
                    if math.isfinite(_sz) and _sz > 0:
                        aid, actual = _aid, _sz
                        break
            if not aid:
                self._record_order_error(
                    g_ids, f"双笔止损同步无法认领 {w.get('plan_id')} 的止损单"
                           f"（覆盖 {c:g} 张、目标 {t:g} 张），整组未动，"
                           f"合计覆盖 {total_covered:g} 张 > 聚合余仓 {cur:g} 张",
                    kind="sl_sync_blocked")
                self._log_throttled(
                    f"slsyncgrp:{inst}:{side}",
                    f"双笔止损同步 {g_ids}（{inst}）：认领不到 "
                    f"{w.get('plan_id')} 的止损单，整组本轮未动（已记 order_errors）",
                    minutes=60)
                return False
            claimed.add(aid)
            plan.append((w, c, t, aid, actual))
        # 盘口实际合计已对齐余仓（交易所自动缩量）→ 只同步账面 sl_sz
        if abs(sum(p[4] for p in plan) - cur) <= 1e-9:
            changed = False
            for w, c, t, aid, actual in plan:
                if abs(actual - c) > 1e-9:
                    w["sl_sz"] = fmt_sz(actual)
                    changed = True
                    log(f"双笔止损同步 {w['plan_id']}：止损单已随部分成交自动"
                        f"缩量至 {actual:g} 张，账面 sl_sz 同步"
                        f"（algoId={aid}，未重复 amend）")
            return changed
        changed = False
        for w, c, t, aid, actual in plan:
            if abs(t - actual) <= 1e-9:
                if abs(actual - c) > 1e-9:
                    w["sl_sz"] = fmt_sz(actual)
                    changed = True
                continue
            if self.client.amend_algo_sz(inst, aid, fmt_sz(t)):
                w["sl_sz"] = fmt_sz(t)
                changed = True
                log(f"双笔止损同步 {w['plan_id']}：聚合余仓 {cur:g} 张，止损单张数 "
                    f"{actual:g} → {t:g}（algoId={aid}，合计覆盖对齐余仓）")
            else:
                self._record_order_error(
                    g_ids, f"双笔止损同步 amend 失败：{w.get('plan_id')} "
                           f"algoId={aid} {actual:g}→{t:g} 张未成功，下一轮重试",
                    kind="sl_sync_blocked")
                self._log_throttled(
                    f"slsync:{w['plan_id']}",
                    f"双笔止损同步 {w['plan_id']}（{inst}）：amend-algos 改张数"
                    "未成功，下一轮重试", minutes=5)
        return changed

    # ---- v2.0.12 保本移位 ----
    def _find_algo(self, w, claimed, algos=None):
        """在 OKX 待生效 algo 单里认领本仓的附带止盈止损单，返回 algoId 或 None。
        按 inst（查询已限定）＋posSide＋张数＋下单时存下的触发价字符串（sl_px/tp_px）匹配；
        claimed 是本轮已被其他仓位认领的 algoId 集合——同标的拆单（如 HYPE/HYPE-B）
        两份 algo 参数完全相同时靠它逐个分配，不会两条仓位抢同一张单。
        认单必须两价（sl＋tp）全对上才算数（主代理审查收紧）：只对上一价一律不认、
        记节流日志后本轮跳过——防把别仓的 algo 单误认成本仓的、把它的止损改错价。
        v2.0.36：algos 可由调用方传入已查到的待生效列表（省一次查询、且调用方
        能区分“查不到”与“接口失败”），缺省 None 时照旧自行查询，语义不变。
        v2.0.42：双价认领失败后加拆分结构兜底——盘口实为 SL-only 全仓单＋
        独立 TP 单、但记录缺 split_tp 标记时按拆分结构认领 SL 单（详见
        下方兜底段注释）。"""
        try:
            algos = algos if algos is not None else self.client.pending_algos(w["inst"])
        except Exception as e:
            self._log_throttled(f"bealgo:{w['plan_id']}", f"保本移位 {w['plan_id']}：查 algo 单失败：{e}", minutes=5)
            return None
        # v2.0.33：分段止盈仓位的止损是独立 SL-only 单（无 tpTriggerPx），
        # 走专用认领路径；存量仓（无 split_tp 标记）仍走下方双价认领，一字不变
        if w.get("split_tp"):
            return self._find_sl_algo_split(w, claimed, algos)
        partial = False
        for a in algos:
            if a.get("state") not in (None, "", "live"):
                continue
            aid = a.get("algoId")
            if not aid or aid in claimed:
                continue
            if a.get("posSide") not in (None, "", w.get("pos_side"), "net"):
                continue
            try:
                if abs(float(a.get("sz") or 0) - float(w.get("sz") or 0)) > 1e-9:
                    continue
            except (TypeError, ValueError):
                continue
            sl_ok = px_eq(a.get("slTriggerPx"), w.get("sl_px"))
            tp_ok = px_eq(a.get("tpTriggerPx"), w.get("tp_px"))
            if sl_ok and tp_ok:
                return aid
            if sl_ok or tp_ok:
                partial = True
        # v2.0.42 兜底：盘口实为拆分结构（SL-only 全仓单＋TP1/TP2 独立单，
        # 如 split_tp 改造未落到记录的存量仓 ALGO）但 watching 记录缺
        # split_tp 标记时，上面的双价认领结构上永不命中（三张独立单没有
        # 一张同时带 sl+tp 两价）。此时按拆分结构认领：posSide 一致、
        # 张数＝记录全仓张数、slTriggerPx 与记录 sl_px 一致、tpTriggerPx
        # 为空的 SL-only 单恰好一张才认领（多于一张视为歧义、拒绝，防
        # 认错单）；认领后由 manage_breakeven 照常 amend 该单止损到保本
        # 价，成功后同步更新记录 sl_px（manage_breakeven 既有口径）。
        if w.get("sl_px"):
            fallback = None
            ambiguous = False
            for a in algos:
                if a.get("state") not in (None, "", "live"):
                    continue
                aid = a.get("algoId")
                if not aid or aid in claimed:
                    continue
                if a.get("posSide") not in (None, "", w.get("pos_side"), "net"):
                    continue
                if a.get("tpTriggerPx"):
                    continue  # 只认纯止损单，带止盈价的不是拆分结构止损单
                try:
                    if abs(float(a.get("sz") or 0) - float(w.get("sz") or 0)) > 1e-9:
                        continue
                except (TypeError, ValueError):
                    continue
                if not px_eq(a.get("slTriggerPx"), w["sl_px"]):
                    continue
                if fallback is not None:
                    ambiguous = True
                    break
                fallback = aid
            if fallback and not ambiguous:
                return fallback
            if ambiguous:
                self._log_throttled(f"beamb:{w['plan_id']}",
                                    f"保本移位 {w['plan_id']}（{w['inst']}）：拆分结构 SL-only 候选多于一张，歧义拒绝认领",
                                    minutes=5)
        if partial:
            self._log_throttled(f"bepartial:{w['plan_id']}",
                                f"保本移位 {w['plan_id']}（{w['inst']}）：有 algo 单只对上一价（两价未全对），跳过移位防认错单",
                                minutes=5)
        return None

    def _find_sl_algo_split(self, w, claimed, algos, sz_override=None):
        """v2.0.33：分段止盈仓位的止损单认领（SL-only algo）。
        认领条件（从严，与 _find_algo 同口径防认错单）：待生效、未被认领、
        posSide 一致、tpTriggerPx 为空（纯止损单）、张数＝目标张数
        （sz_override 优先，否则取 w 的 sl_sz，缺省回总张数 sz），且满足
        任一锚：① 止损触发价字符串＝下单时存下的 sl_px（未移保本时）；
        ② algoId＝manage_breakeven 缓存的 w["algo_id"]（已移保本时止损价
        已改到入场价、sl_px 不再适用，靠 id 锚）。两锚皆不中返回 None。
        sz_override 供 reconcile 的止损张数同步探测「交易所已自动缩量」
        情形（按余仓张数找已缩好的止损单）。"""
        try:
            want_sz = float(sz_override if sz_override is not None
                            else (w.get("sl_sz") or w.get("sz") or 0))
        except (TypeError, ValueError):
            return None
        if want_sz <= 0:
            return None
        for a in algos:
            if a.get("state") not in (None, "", "live"):
                continue
            aid = a.get("algoId")
            if not aid or aid in claimed:
                continue
            if a.get("posSide") not in (None, "", w.get("pos_side"), "net"):
                continue
            if a.get("tpTriggerPx"):
                continue  # 只认纯止损单，带止盈价的不是本仓止损单
            try:
                if abs(float(a.get("sz") or 0) - want_sz) > 1e-9:
                    continue
            except (TypeError, ValueError):
                continue
            if w.get("algo_id") and aid == w["algo_id"]:
                return aid
            if px_eq(a.get("slTriggerPx"), w.get("sl_px")):
                return aid
        return None

    def backfill_breakeven_fields(self):
        """保本补录（v2.0.16）：v2.0.12 上线前已在场的存量仓，watching 条目缺
        entry/stop/direction，manage_breakeven 算不出 R、一直不在保本覆盖内。
        本方法每轮对缺字段条目尝试一次补录：entry 取 OKX 当前仓位 avgPx；
        stop/take_profit 取该 inst＋方向下待生效 algo 单的触发价。
        安全闸（最重要）：候选 algo 的止损触发价必须全部一致、止盈触发价也
        全部一致（无歧义）才补——成对同价双单（两张 algo 同价）属无歧义；
        v2.0.17（F11）再加一道：候选 algo 的张数 sz 也必须恰好一个值，
        同价不同张数的成对单同样拒绝补录（防认错张数）；
        出现多个不同止损价、找不到 algo、或仓位已不存在，一律不补、节流记
        日志一行、下轮再试（防把别仓/残留单的价格补错到本仓头上）。
        补录只写 state 字段：entry/stop/take_profit，及 manage_breakeven 与
        _find_algo 接管所需的 direction/sl_px/tp_px/sz；绝不在补录过程中
        下单、撤单或 amend 任何交易所单。补完该仓即由 manage_breakeven
        正常接管（+1R 才 amend）。dry_run 与 --once（breakeven_enabled=False）
        不补录，与移位开关一致；已补录条目字段齐全，后续轮次自然跳过（幂等）。"""
        if self.client.dry_run or not getattr(self, "breakeven_enabled", True):
            return
        watching = self.state.get("watching", [])
        targets = [w for w in watching
                   if w.get("entry") is None or w.get("stop") is None
                   or not w.get("direction")]
        if not targets:
            return
        # 拉一次全量仓位（与 reconcile_positions 同一路径），按 (inst, posSide) 索引
        try:
            r = self.client.request("GET", "/api/v5/account/positions")
        except Exception as e:
            self._log_throttled("bebf", f"保本补录：拉仓位失败：{e}（下一轮重试）", minutes=5)
            return
        pos_map = {}
        for p in r.get("data", []):
            try:
                if float(p.get("pos", 0) or 0) != 0:
                    pos_map[(p["instId"], p.get("posSide", "net"))] = p
            except (TypeError, ValueError):
                continue
        changed = False
        algo_cache = {}
        for w in targets:
            try:
                inst = w["inst"]
                side = w.get("pos_side", "net")
                pos = pos_map.get((inst, side)) or pos_map.get((inst, "net"))
                if pos is None:
                    self._log_throttled(f"bebf:{w['plan_id']}",
                                        f"保本补录 {w['plan_id']}（{inst}）：OKX 已无此仓位，本轮不补",
                                        minutes=30)
                    continue
                try:
                    entry = float(pos.get("avgPx") or 0)
                except (TypeError, ValueError):
                    entry = 0
                if entry <= 0:
                    self._log_throttled(f"bebf:{w['plan_id']}",
                                        f"保本补录 {w['plan_id']}（{inst}）：仓位均价无效（avgPx={pos.get('avgPx')}），本轮不补",
                                        minutes=30)
                    continue
                # 方向：仓位 posSide 优先（双向持仓），net 模式按持仓量符号定
                direction = pos.get("posSide")
                if direction not in ("long", "short"):
                    try:
                        direction = "long" if float(pos.get("pos") or 0) > 0 else "short"
                    except (TypeError, ValueError):
                        direction = None
                if direction not in ("long", "short"):
                    self._log_throttled(f"bebf:{w['plan_id']}",
                                        f"保本补录 {w['plan_id']}（{inst}）：仓位方向判不出，本轮不补",
                                        minutes=30)
                    continue
                if inst not in algo_cache:
                    try:
                        algo_cache[inst] = self.client.pending_algos(inst)
                    except Exception as e:
                        algo_cache[inst] = None
                        self._log_throttled(f"bebf:algo:{inst}",
                                            f"保本补录：查 {inst} 的 algo 单失败：{e}（下一轮重试）",
                                            minutes=5)
                algos = algo_cache[inst]
                if algos is None:
                    continue
                cands = []
                for a in algos:
                    if a.get("state") not in (None, "", "live"):
                        continue
                    if a.get("posSide") not in (None, "", side, "net", direction):
                        continue
                    if not (a.get("slTriggerPx") or "") or not (a.get("tpTriggerPx") or ""):
                        continue  # 只有止损或只有止盈的单不作数：补录要两价齐全
                    cands.append(a)
                if not cands:
                    self._log_throttled(f"bebf:{w['plan_id']}",
                                        f"保本补录 {w['plan_id']}（{inst}）：找不到附带止盈止损 algo 单，本轮不补",
                                        minutes=30)
                    continue
                sls = {_px_norm(a.get("slTriggerPx")) for a in cands}
                tps = {_px_norm(a.get("tpTriggerPx")) for a in cands}
                if len(sls) != 1 or len(tps) != 1:
                    self._log_throttled(f"bebf:{w['plan_id']}",
                                        f"保本补录 {w['plan_id']}（{inst}）：候选 algo 价格不唯一"
                                        f"（止损 {sorted(sls)}、止盈 {sorted(tps)}），有歧义，本轮不补",
                                        minutes=30)
                    continue
                # v2.0.17（F11）：张数也要唯一——价格相同但张数不同的成对单
                # （如一大一小两笔同价双单）补错张数会让 _find_algo 认错单
                szs = {str(a.get("sz") or "") for a in cands}
                if len(szs) != 1 or not next(iter(szs)):
                    self._log_throttled(f"bebf:{w['plan_id']}",
                                        f"保本补录 {w['plan_id']}（{inst}）：候选 algo 张数不唯一"
                                        f"（{sorted(szs)}），有歧义，本轮不补",
                                        minutes=30)
                    continue
                sl_s = next(iter(sls)); tp_s = next(iter(tps))
                w["entry"] = entry
                w["stop"] = float(sl_s)
                w["take_profit"] = float(tp_s)
                w["direction"] = direction
                w["sl_px"] = sl_s
                w["tp_px"] = tp_s
                if w.get("sz") is None:
                    # 张数取候选 algo 的唯一值（已过 F11 唯一性闸），供 _find_algo 对位认单
                    w["sz"] = next(iter(szs))
                changed = True
                log(f"保本补录 {w['plan_id']}：{inst} {direction} entry={entry} "
                    f"stop={sl_s} take_profit={tp_s}（自 OKX 仓位均价与待生效 algo 单补录，保本移位覆盖生效）")
            except Exception as e:
                self._log_throttled(f"bebf:{w.get('plan_id')}",
                                    f"保本补录 {w.get('plan_id')} 出错：{e}（下一轮重试）", minutes=5)
        if changed:
            save_json(STATE_PATH, self.state)

    def manage_breakeven(self):
        """保本移位（v2.0.12）：已成交仓位（watching）浮盈顺向幅度 ≥ 初始止损距离
        （即 +1R）时，把附带止损单的触发价原子改到入场价（保本位）。
        移位走 amend-algos 原子修改，不撤单不重挂，全程无“无止损”窗口；
        修改失败（cxlOnFail 默认 false）原止损原样保留，只记节流日志、下一轮重试，
        绝不抛错打断主循环；成功才置 breakeven_moved（幂等，后续轮次不再重复改），
        并同步更新记录 sl_px 为新止损价（v2.0.37：原 sl_px 是移位前的计划止损，
        不同步则后续认领路径拿过期价对不上盘口实际止损——split_tp 旧 OCO
        双价认领即因此失败；_find_sl_algo_split 两锚在此改动后仍各自正确）。
        【决策点已结案（v2.0.25 定案）】移位成功后该仓 risk 记 0：预算口径
        保留 risk=0（止损已在入场价，_budget_used 随之释放该仓占用，预算
        风险≈0，未计滑点/跳空）；记账口径独立——reconcile_positions 了结
        时一律先查 positions-history 实现盈亏（F14b），保本仓最终小亏
        了结照样计入 day_realized_loss，查不到才按 risk（=0）回退。
        两条口径互不影响，不再有“删掉置 0 一行恢复原占用”的备选。
        --once 模式（breakeven_enabled=False）与演练模式不触发；缺入场/止损
        字段的存量仓由 backfill_breakeven_fields 每轮先行补录（v2.0.16），
        补录不上（无歧义价格/无仓位）才跳过不处理。"""
        if self.client.dry_run or not getattr(self, "breakeven_enabled", True):
            return
        watching = self.state.get("watching", [])
        if not watching:
            return
        changed = False
        claimed = set()
        last_cache = {}
        tick_cache = {}
        for w in watching:
            try:
                if w.get("breakeven_moved"):
                    if w.get("algo_id"):
                        claimed.add(w["algo_id"])
                    continue
                entry, stop = w.get("entry"), w.get("stop")
                if entry is None or stop is None or not w.get("direction"):
                    continue  # 旧状态无入场/止损字段：算不出 R，跳过
                entry = float(entry); stop = float(stop)
                if entry <= 0:
                    continue
                dist = abs(entry - stop) / entry
                if dist <= 0:
                    continue
                inst = w["inst"]
                if inst not in last_cache:
                    last_cache[inst] = self.client.last_price(inst)
                last = last_cache[inst]
                if not last:
                    continue
                fav = (last - entry) / entry if w["direction"] == "long" else (entry - last) / entry
                # F33：存量仓 be_trigger_r 按原计划（0.5/2/3 等
                # 旧值照原 R 移位并明示，旧口径钳 1.0：be=0.5
                # 已达 +0.5R 未达 +1R 不再移位、be=2/3 提前
                # 移位释放预算）；缺失/非法按现行 1.0
                be_r = self._legacy_be_trigger_r(w.get("be_trigger_r")) or 1.0
                if be_r != 1.0:
                    self._log_throttled(
                        f"belegacy:{w.get('plan_id')}",
                        f"保本移位 {w.get('plan_id')}（{inst}）：存量 "
                        f"be_trigger_r={be_r:g} 按原计划 +{be_r:g}R 移位"
                        f"（现行新单只许 +1R）", minutes=60)
                if fav < dist * be_r - 1e-12:  # 1e-12 容差：防恰在触发边界时二进制浮点误差把达标单误判未达
                    continue
                # 已达 +be_r R：认领本仓的附带 TP/SL algo 单并原子改止损到入场价
                algo_id = w.get("algo_id") or self._find_algo(w, claimed)
                if not algo_id:
                    self._log_throttled(f"be:{w['plan_id']}",
                                        f"保本移位 {w['plan_id']}（{inst}）：已达 +{be_r:g}R 但没找到对应的附带止损单，下一轮重试",
                                        minutes=5)
                    continue
                claimed.add(algo_id)
                w["algo_id"] = algo_id
                if inst not in tick_cache:
                    tick_cache[inst] = float(self.client.instrument(inst)["tickSz"])
                new_sl = fmt_px(entry, tick_cache[inst])
                if self.client.amend_algo_sl(inst, algo_id, new_sl):
                    w["breakeven_moved"] = True
                    w["sl_px"] = new_sl  # v2.0.37：记录止损价同步到盘口实际值（移位后原 sl_px 过期）
                    w["risk"] = 0  # v2.0.25 结案：预算口径保留 risk=0，记账口径独立（见本方法 docstring）
                    changed = True
                    log(f"保本移位 {w['plan_id']}：{inst} {w['direction']} 浮盈达 +{be_r:g}R（现价 {last}），"
                        f"止损 {stop} → 入场价 {new_sl}（algoId={algo_id}）")
                else:
                    # v2.0.17（F12）：走到这里说明 amend 收到了响应但 sCode 非 0
                    # （网络异常是抛错、走不到这里）——缓存的 algo_id 可能已失效
                    # （单已被撤/换），清掉它，下轮重新 _find_algo 认单
                    if w.get("algo_id"):
                        w["algo_id"] = None
                        changed = True
                        log(f"保本移位 {w['plan_id']}（{inst}）：amend-algos 返回 sCode 非 0，"
                            f"已清除缓存的 algo_id，下轮重新认单（原止损保留）")
                    self._log_throttled(f"be:{w['plan_id']}",
                                        f"保本移位 {w['plan_id']}（{inst}）：amend-algos 未成功，原止损保留，下一轮重试",
                                        minutes=5)
            except Exception as e:
                self._log_throttled(f"be:{w.get('plan_id')}",
                                    f"保本移位 {w.get('plan_id')} 出错：{e}（下一轮重试）", minutes=5)
        if changed:
            save_json(STATE_PATH, self.state)

    # ---- v2.0 喂单同步与自我更新 ----
    def _fetch_url(self, url):
        """拉一个 URL 的文本，失败返回 None"""
        try:
            req = urllib.request.Request(url)
            req.add_header("User-Agent", BROWSER_UA)
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.read().decode("utf-8")
        except Exception:
            return None

    def _fetch_text(self, path):
        """按 FEED_BASES 顺序拉取仓库文件文本，全失败返回 None"""
        for base in FEED_BASES:
            txt = self._fetch_url(base + "/" + path)
            if txt is not None:
                return txt
        return None

    def _fetch_seq_pair(self, seq_name, data_name, tag):
        """同源成对拉序号文件与数据文件，返回 (seq 或 None, 数据文本或 None)。

        v2.0.14：CDN 备源会缓存旧文件（2026-12-02 凌晨实测：备源一度吐出旧版
        orders.json 与旧版本号）——序号与数据必须出自同一个源才可比，混源不可信。
        v2.0.17（F5+F6）：序号与内容绑定——序号文件新格式 "N:sha256hex"，
        哈希对象为数据文件的原始文本字节（utf-8）；某源哈希对不上说明该源
        的序号与数据不是同一次推送（多半是 CDN 新旧混搭），该源整对作废；
        双源都有效时取 seq 较大者（更新的那份）。旧格式纯整数 "N" 无哈希，
        照旧接受（视为未校验）。只有数据没序号的对作无序号兜底。
        v2.0.18：orders/feed_seq 与 commands/commands_seq 共用本实现（tag 只
        用于日志节流 key 前缀），两条通道机制完全同构。
        """
        legacy = None
        best = None
        for base in FEED_BASES:
            data_txt = self._fetch_url(base + "/" + data_name)
            if data_txt is None:
                continue
            seq, seq_hash = _parse_feed_seq(self._fetch_url(base + "/" + seq_name))
            if seq is not None:
                if seq_hash is not None:
                    actual = hashlib.sha256(data_txt.encode("utf-8")).hexdigest()
                    if actual != seq_hash:
                        self._log_throttled(f"{tag}hash",
                                            f"同步源 {base} 的 {seq_name} 哈希与 {data_name} 内容不符，整对作废",
                                            minutes=30)
                        continue
                if best is None or seq > best[0]:
                    best = (seq, data_txt)
            elif legacy is None:
                legacy = (None, data_txt)
        if best is not None:
            return best
        return legacy if legacy is not None else (None, None)

    def _fetch_feed_pair(self):
        """同源成对拉 feed_seq.txt 与 orders.json（机制见 _fetch_seq_pair）"""
        return self._fetch_seq_pair("feed_seq.txt", "orders.json", "feed")

    def _fetch_commands_pair(self):
        """同源成对拉 commands_seq.txt 与 commands.json（v2.0.18，与喂单同构）"""
        return self._fetch_seq_pair("commands_seq.txt", "commands.json", "cmd")

    def _sync_feed(self):
        """拉取最新 orders.json（有变化才覆盖）并检查脚本新版本；失败只记日志"""
        self._last_sync = time.time()
        seq, txt = self._fetch_feed_pair()
        if txt is None:
            self._log_throttled("feed", "喂单同步失败：两个源都拉不到 orders.json（不影响在跑的单）", minutes=30)
        else:
            # 中5：seq 复核＋orders 文件写回＋state 序号推进全程
            # 持全局 state 锁——旧口径锁外读 state_seq/覆盖写文件，
            # ntfy 线程窗口内推进新 seq 并落盘新表后，主线程可把
            # 旧内容写回（applied=新、文件=旧，新单/清场被搁置到
            # 下一个 seq）。拉取在锁外，判定与写回在锁内重读 seq。
            with _STATE_LOCK:
                state_seq = self._state_seq("feed_seq")
                # v2.0.35 序号闸收紧：seq 等于已同步值时，仅当内容 sha256 与
                # 上次落盘内容完全一致才幂等接受；内容不同整对拒绝（走下方
                # eseq 分支整轮忽略数据部分，指令同步与版本检查照常进行）
                _feed_eseq_reject = False
                if seq is not None and state_seq is not None and seq == state_seq:
                    _cur_feed = ""
                    if os.path.exists(ORDERS_PATH):
                        with open(ORDERS_PATH, "r", encoding="utf-8") as f:
                            _cur_feed = f.read()
                    _feed_eseq_reject = _content_sha256(txt) != _content_sha256(_cur_feed)
                if seq is not None and state_seq is not None and seq < state_seq:
                    # 序号回退 = 拿到的是缓存里的旧喂单（可能含已清掉的计划），整轮忽略
                    self._log_throttled("feedstale",
                                        f"喂单源数据过期（序号 {seq} < 已同步 {state_seq}），已忽略本轮",
                                        minutes=30)
                elif seq is None and state_seq is not None:
                    # 已启用序号后又碰到无序号的源：无法验新鲜，宁可跳过本轮
                    self._log_throttled("feednoseq",
                                        "喂单源缺序号，无法验新鲜，已忽略本轮", minutes=30)
                elif _feed_eseq_reject:
                    # v2.0.35：同序号异内容——整对拒绝，不覆盖落盘、不推进序号
                    # M4：拒绝进 order_errors（旧口径只记日志，applied 保持
                    # 旧值可假报落地、主代理快照上看不见冲突）
                    if self._record_order_error(
                            f"seq:orders:{seq}",
                            f"同 seq 异内容拒绝：orders seq={seq} 内容与上次"
                            f"落盘不一致，整对拒绝（applied 仍为 {state_seq}）",
                            kind="seq_conflict") and not self.client.dry_run:
                        save_json(STATE_PATH, self.state)
                    self._log_throttled("feedeseq",
                                        f"喂单同序号 {seq} 内容与上次落盘不一致，整对拒绝",
                                        minutes=30)
                else:
                    try:
                        data = json.loads(txt)
                        if not isinstance(data, list):
                            raise ValueError("orders.json 不是数组")
                        cur = ""
                        if os.path.exists(ORDERS_PATH):
                            with open(ORDERS_PATH, "r", encoding="utf-8") as f:
                                cur = f.read()
                        if txt.strip() != cur.strip():
                            tmp = ORDERS_PATH + ".tmp"
                            with open(tmp, "w", encoding="utf-8") as f:
                                f.write(txt)
                            os.replace(tmp, ORDERS_PATH)
                            log(f"已同步最新 orders.json（{len(data)} 条计划）")
                        if seq is not None and seq > (state_seq or -1):
                            # 中5：已在全局锁内，序号与文件同临界区推进
                            self.state["feed_seq"] = seq
                            save_json(STATE_PATH, self.state)
                    except Exception as e:
                        self._log_throttled("feedfmt", f"远端 orders.json 格式不对，已忽略：{e}", minutes=30)
        # v2.0.18：平仓指令与喂单同周期（60 秒）同步＋执行；指令通道自身
        # 失败只记日志，绝不拖垮喂单同步与版本检查
        try:
            self._sync_commands()
        except Exception as e:
            self._log_throttled("cmdex", f"平仓指令同步出错：{e}", minutes=30)
        vtxt = self._fetch_text("executor_version.txt")
        if vtxt and vtxt.strip():
            # L8：版本文件可带 sha256（旧纯版本兼容）；带哈希但格式
            # 非法 fail-closed 不更新
            remote_v, remote_sha = _parse_version_file(vtxt)
            if remote_v is None and remote_sha != "INVALID":
                # F36：版本文件非空但解析不出版本——记日志明示，
                # 旧口径静默跳过、自更新长期停摆无痕
                self._log_throttled(
                    "updparse",
                    f"自更新：版本文件无法解析（{vtxt.strip()[:80]!r}），"
                    f"本轮不更新、保持旧版 v{VERSION}", minutes=30)
            if remote_sha == "INVALID":
                self._log_throttled("updsha",
                                    "自更新：版本文件 sha256 字段格式非法，拒绝更新",
                                    minutes=30)
                remote_v = None
            if remote_v:
                # v2.0.17（F3）：语义版本比较，只接受严格更新——远端版本须同时
                # 大于本机 VERSION 与历史见过的最高版本 max_seen_version（缺省视为
                # 本机版本）；CDN 缓存吐回旧版本号时记日志忽略，绝不降级
                rt = _ver_tuple(remote_v)
                ct = _ver_tuple(VERSION)
                max_seen = self.state.get("max_seen_version") or VERSION
                mt = _ver_tuple(max_seen) or ct
                if rt is None or ct is None or mt is None:
                    self._log_throttled("updver",
                                        f"自更新：版本号无法解析（远端 {remote_v}／本机 {VERSION}），忽略",
                                        minutes=30)
                elif rt > ct and rt > mt:
                    if self._self_update(remote_v, expected_sha256=remote_sha):
                        self.state["max_seen_version"] = remote_v
                        save_json(STATE_PATH, self.state)
                elif remote_v != VERSION:
                    self._log_throttled("upddown",
                                        f"自更新：远端版本 {remote_v} 不高于本机 {VERSION}"
                                        f"／历史最高 {max_seen}，忽略（防降级）",
                                        minutes=30)

    # ---- v2.0.18 平仓指令通道 ----
    def _sync_commands(self):
        """同步 commands.json 并逐条执行未处理的平仓指令；失败只记日志。
        序号闸与喂单同构：序号回退整轮忽略；已启用序号后又碰到无序号的源，
        无法验新鲜、整轮忽略（防 CDN 缓存里的旧指令复活重复平仓）。"""
        seq, txt = self._fetch_commands_pair()
        # 中5：seq 复核＋commands 文件写回＋state 序号推进全程
        # 持全局 state 锁（同 _sync_feed，防 ntfy 新 seq 落盘后
        # 主线程旧内容写回搁置 halt/平仓指令）；指令执行在锁外
        # （网络调用不阻塞 ntfy 线程），判定结果以 _todo 带出。
        def _decide():
            _todo = (None, None)
            if txt is None:
                self._log_throttled("cmdfeed", "平仓指令同步失败：两个源都拉不到 commands.json（不影响在跑的单）", minutes=30)
                _todo = ("local", None)
                return _todo
            state_seq = self._state_seq("commands_seq")
            if seq is not None and state_seq is not None and seq < state_seq:
                # v2.0.30：GitHub 序号落后于本地已同步序号，多为 ntfy 已先行
                # 落盘——本地 commands.json 才是最新指令集，改走本地处理口
                # （ntfy 送达即执行，不再等 GitHub 同序号触发）
                self._log_throttled("cmdstale",
                                    f"指令源序号 {seq} 落后于本地已同步 {state_seq}，改处理本地 commands.json",
                                    minutes=30)
                _todo = ("local", None)
                return _todo
            if seq is None and state_seq is not None:
                self._log_throttled("cmdnoseq",
                                    "指令源缺序号，无法验新鲜，改处理本地 commands.json", minutes=30)
                _todo = ("local", None)
                return _todo
            # v2.0.35 序号闸收紧：seq 等于已同步值时，仅当内容 sha256 与上次
            # 落盘内容完全一致才幂等接受（下方 _process_commands 靠
            # handled_commands 去重、不重复执行）；内容不同不采用远端这份——
            # v2.0.40 口径对齐：与其余分支（序号回退/无序号）同口径，记冲突
            # 日志后回退处理本地落盘 commands（ntfy 已送达并落盘的那份为准），
            # 不再直接 return 搁置（防 ntfy 已送达的平仓指令被无限期搁置）
            if seq is not None and state_seq is not None and seq == state_seq:
                _cur_cmd = ""
                if os.path.exists(COMMANDS_PATH):
                    with open(COMMANDS_PATH, "r", encoding="utf-8") as f:
                        _cur_cmd = f.read()
                if _content_sha256(txt) != _content_sha256(_cur_cmd):
                    # M4：同 seq 异内容拒绝进 order_errors
                    if self._record_order_error(
                            f"seq:commands:{seq}",
                            f"同 seq 异内容拒绝：commands seq={seq} 内容与上次"
                            f"落盘不一致，不采用远端这份（applied 仍为 {state_seq}）",
                            kind="seq_conflict") and not self.client.dry_run:
                        save_json(STATE_PATH, self.state)
                    self._log_throttled("cmdeseq",
                                        f"指令同序号 {seq} 内容与上次落盘不一致，不采用远端这份，改处理本地 commands.json",
                                        minutes=30)
                    _todo = ("local", None)
                    return _todo
            try:
                data = json.loads(txt)
                if not isinstance(data, list):
                    raise ValueError("commands.json 不是数组")
            except Exception as e:
                self._log_throttled("cmdfmt", f"远端 commands.json 格式不对，已忽略：{e}", minutes=30)
                return _todo
            cur = ""
            if os.path.exists(COMMANDS_PATH):
                with open(COMMANDS_PATH, "r", encoding="utf-8") as f:
                    cur = f.read()
            if txt.strip() != cur.strip():
                tmp = COMMANDS_PATH + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(txt)
                os.replace(tmp, COMMANDS_PATH)
                log(f"已同步最新 commands.json（{len(data)} 条指令）")
            if seq is not None and seq > (state_seq or -1):
                # 中5：已在全局锁内，序号与文件同临界区推进
                self.state["commands_seq"] = seq
                save_json(STATE_PATH, self.state)
            _todo = ("data", data)

            return _todo
        with _STATE_LOCK:
            _todo = _decide()
        if _todo[0] == "local":
            self._process_local_commands()
        elif _todo[0] == "data":
            # F32：带上本表 seq，执行途中 ntfy 落盘更新表时
            # _process_commands 逐条核 seq 并 defer 给新表，
            # halt/resume 等指令顺序不被旧表执行打乱
            self._process_commands(_todo[1], expect_seq=seq)

    def _process_local_commands(self):
        """v2.0.30：处理已落盘的本地 commands.json（ntfy 快车道落盘口）。
        F32：文件读取与 commands_seq 捕获在 state 锁内完成（与
        ntfy 落盘串行、读到的表与 seq 同代），指令执行在锁外
        （网络调用不阻塞 ntfy），执行途中 seq 被新表推进时
        _process_commands defer 给新表。文件不存在/格式不对只
        记日志、不抛。GitHub 通道同序号随后到达时去重。"""
        with _STATE_LOCK:
            try:
                if not os.path.exists(COMMANDS_PATH):
                    return
                with open(COMMANDS_PATH, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, list):
                    raise ValueError("commands.json 不是数组")
            except Exception as e:
                self._log_throttled("cmdlocalfmt", f"本地 commands.json 格式不对，已忽略：{e}", minutes=30)
                return
            _seq = self._state_seq("commands_seq")
        if data:
            self._process_commands(data, expect_seq=_seq)


    # ---- v2.0.31 watch 通道：机械型武装线本地盯线 ----
    @staticmethod
    def _watch_plan_bad(w):
        """watch 计划结构校验（同 F15 口径）：关键字段缺失/不可解析返回
        原因字符串，合格返回 None。模糊型线不走 watch、不在此列。
        H4：min_r 必填且钳制 [1.5,2.5]（NaN/inf/缺失/越界拒武装——
        旧口径只查 ≤0，NaN 比较恒 False 可通过、缺失回退 2.0 无警告，
        feed_push 钳制可被手工改 watch.json 绕过）；trigger/void/order
        价格须有限正数、order 序关系成立（开火复算的前提）。"""
        if not isinstance(w, dict) or not w.get("id"):
            return "缺 id"
        if not w.get("symbol") or w.get("direction") not in ("long", "short"):
            return "缺 symbol 或 direction 非法"

        def _pos(v):
            if isinstance(v, bool):
                return None
            try:
                v = float(v)
            except (TypeError, ValueError):
                return None
            return v if math.isfinite(v) and v > 0 else None

        trig = w.get("trigger") or {}
        if trig.get("kind") not in ("close_above", "close_below"):
            return "trigger.kind 非法（只认 close_above/close_below）"
        if _pos(trig.get("price")) is None:
            return "trigger.price 非有限正数"
        void = w.get("void")
        if void is not None:
            if not isinstance(void, dict) or void.get("kind") not in ("close_above", "close_below"):
                return "void.kind 非法"
            if _pos(void.get("price")) is None:
                return "void.price 非有限正数"
        if w.get("min_r") is None:
            return "缺 min_r（须显式写现行门，如 1.9）"
        _mr = w["min_r"]
        try:
            if isinstance(_mr, bool):
                raise ValueError
            _mr = float(_mr)
        except (TypeError, ValueError):
            return "min_r 不可解析"
        if not math.isfinite(_mr) or not (1.5 <= _mr <= 2.5):
            return f"min_r={w['min_r']!r} 不在 [1.5,2.5] 钳制区间"
        od = w.get("order") or {}
        # F33：be_trigger_r 垃圾值（非有限/越 (0,3]/bool）武装
        # 时即拒并明示；0.5 等旧值放行到开火层明示按 1.0 执行
        # （存量已武装线不因新口径整单丢失，见 _fire_watch）
        for _be in (od.get("be_trigger_r"), w.get("be_trigger_r")):
            if _be is not None and Executor._legacy_be_trigger_r(_be) is None:
                return f"be_trigger_r={_be!r} 非法（须有限且在 (0,3]，现行只许 1.0）"
        _px = {}
        for k in ("entry", "stop", "take_profit", "margin_usdt"):
            _px[k] = _pos(od.get(k))
            if _px[k] is None:
                return f"order.{k} 非有限正数"
        if od.get("take_profit2") is not None:
            _px["take_profit2"] = _pos(od.get("take_profit2"))
            if _px["take_profit2"] is None:
                return "order.take_profit2 非有限正数"
        if w["direction"] == "long":
            if not (_px["stop"] < _px["entry"] < _px["take_profit"]):
                return "order 多单序关系不成立（须 stop<entry<take_profit）"
            if "take_profit2" in _px and not _px["take_profit"] < _px["take_profit2"]:
                return "order 多单序关系不成立（须 take_profit<take_profit2）"
        else:
            if not (_px["take_profit"] < _px["entry"] < _px["stop"]):
                return "order 空单序关系不成立（须 take_profit<entry<stop）"
            if "take_profit2" in _px and not _px["take_profit2"] < _px["take_profit"]:
                return "order 空单序关系不成立（须 take_profit2<take_profit）"
        return None

    def _process_local_watches(self):
        """F32：对账全程持 state 锁——读 watch.json＋合并＋落盘
        与 ntfy watch 落盘（_ntfy_apply 持锁写文件/推进 seq）
        串行，不再读到旧表后合并覆盖新表意图（撤线复活/resume
        顺延被覆盖窗口）；对账无网络调用、持锁时长短。"""
        with _STATE_LOCK:
            self._process_local_watches_locked()

    def _process_local_watches_locked(self):
        """读本地 watch.json（ntfy watch 通道落盘口）与 state["watches"]
        对账：文件是主代理维护的全量武装集——文件有、state 无且未终局
        → 新增（文件自带运行字段 pending_fire/trigger_ts 等不采信，
        F16）；两边都有且同计划（armed_at 与计划指纹未变）→ 以文件
        计划字段为准、保留 state 运行字段，expires_at 取两者较晚者
        （F11：resume 顺延值不被文件原值覆盖）；同 id 重武装
        （armed_at 变或指纹变）→ 清旧 pending/trigger 按新计划重新
        评估（F16：新计划不许按旧 pending 未经新触发开火）；state
        有、文件无 → 主代理已撤线，摘除。文件不存在/格式不对只记
        日志、不抛、不动现有 watches。终局 id 记在 watch_done，文件
        残留同 id 不许复活。对账结果有变化才落盘。"""
        try:
            if not os.path.exists(WATCH_PATH):
                return
            with open(WATCH_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, list):
                raise ValueError("watch.json 不是数组")
        except Exception as e:
            self._log_throttled("watchfmt", f"本地 watch.json 格式不对，已忽略：{e}", minutes=30)
            return
        done = self.state.setdefault("watch_done", {})
        cur = {w.get("id"): w for w in self.state.setdefault("watches", [])
               if isinstance(w, dict) and w.get("id")}
        want = {}
        _bad_recorded = False
        for w in data:
            if not isinstance(w, dict) or not w.get("id"):
                # 中13：坏 watch 进 order_errors 快照——旧口径静默
                # 跳过/当撤线摘除，快照无痕主代理无从知晓线已失效
                if self._record_order_error(
                        "（无 id）", f"watch 畸形条目跳过：{str(w)[:120]}",
                        kind="skipped_bad_watch"):
                    _bad_recorded = True
                continue
            if w["id"] in done:
                continue
            if self._target_mismatch(w):
                continue
            bad = self._watch_plan_bad(w)
            if bad:
                log(f"watch 跳过畸形计划 {w.get('id')}：{bad}")
                if self._record_order_error(
                        w["id"], f"watch 畸形计划未武装/已摘除：{bad}",
                        kind="skipped_bad_watch"):
                    _bad_recorded = True
                continue
            want[w["id"]] = w
        _runtime_keys = ("last_eval_ts", "pending_fire", "fire_deadline",
                         "trigger_ts", "last_fire_error")

        def _fingerprint(x):
            return json.dumps(
                {k: x.get(k) for k in ("symbol", "direction", "trigger",
                                       "void", "order", "min_r", "target")},
                ensure_ascii=False, sort_keys=True, default=str)

        merged = []
        for wid, w in want.items():
            old = cur.get(wid)
            nw = dict(w)
            # F16：文件自带运行字段一律不采信（未来 trigger_ts
            # 可让 void 扫描全跳过、pending_fire 可绕过触发）
            for k in _runtime_keys:
                nw.pop(k, None)
            if old is not None:
                _rearmed = (
                    (old.get("armed_at") is not None
                     and w.get("armed_at") is not None
                     and old.get("armed_at") != w.get("armed_at"))
                    or _fingerprint(old) != _fingerprint(w))
                if _rearmed:
                    log(f"watch {wid} 同 id 重武装（armed_at/计划已变），"
                        f"清旧 pending/trigger 按新计划重新评估")
                    nw["_seen_at"] = time.time()
                else:
                    for k in _runtime_keys:
                        if old.get(k) is not None:
                            nw[k] = old[k]
                    if old.get("_seen_at") is not None:
                        nw["_seen_at"] = old["_seen_at"]
                    if nw.get("armed_at") is None \
                            and old.get("armed_at") is not None:
                        nw["armed_at"] = old["armed_at"]
                    # F11：expires 取较晚者——resume 顺延值在
                    # state、文件仍是顺延前原值时不被覆盖；文件
                    # 主动延后同样生效。主动缩短 expires 须换
                    # 新 id 重武装（指纹/armed_at 变走上分支）
                    _old_exp = _parse_expires_ts(old.get("expires_at"))
                    _new_exp = _parse_expires_ts(w.get("expires_at"))
                    if _old_exp is not None and _new_exp is not None \
                            and _old_exp > _new_exp:
                        nw["expires_at"] = old["expires_at"]
                merged.append(nw)
            else:
                nw["_seen_at"] = time.time()
                merged.append(nw)
                log(f"watch 新增武装 {wid}：{w.get('symbol')} {w.get('direction')} "
                    f"触发 {json.dumps(w.get('trigger'), ensure_ascii=False)}")
        for wid in cur:
            if wid not in want:
                log(f"watch {wid} 已被主代理撤线（watch.json 不再包含），摘除")
        if merged != self.state.get("watches"):
            self.state["watches"] = merged
            save_json(STATE_PATH, self.state)
        elif _bad_recorded:
            save_json(STATE_PATH, self.state)  # 坏 watch 告警落盘随快照上报

    def _watch_event(self, w, event, detail=""):
        ev = {"id": w.get("id"), "event": event, "ts": _bj_now_str(), "detail": detail}
        evs = self.state.setdefault("watch_events", [])
        evs.append(ev)
        del evs[:-30]  # M5：watch_events 扩到最近 30 条
        log(f"watch {w.get('id')} 事件 {event}：{detail}")

    def _watch_finish(self, w, status, detail=""):
        """watch 出局：记终局＋事件，并从活动列表摘除（落盘由调用方负责）。
        M4：skipped_*/fire_failed 终局同步进 order_errors，快照双面可见"""
        self.state.setdefault("watch_done", {})[w["id"]] = status
        if status.startswith("skipped_") or status == "fire_failed":
            self._record_order_error(w["id"], f"watch {status}：{detail}",
                                     kind=status)
        self._watch_event(w, status, detail)
        self.state["watches"] = [x for x in self.state.get("watches", [])
                                 if x.get("id") != w["id"]]

    @staticmethod
    def _eval_watch_candles(w, closed, prev_vols=None):
        """纯判定：closed 为待评估的已收盘 15m K 线（时间正序，OKX 原始
        字段数组），prev_vols 为其之前已收盘根的量（供量比垫底）。逐根
        先判作废、再判触发，返回 (结论, 命中根)，结论 ∈ "void"/
        "trigger"/None。量比门槛 vol_ratio_min：触发根量须 ≥ 此前 8 根
        已收盘量均值 × 门槛（无历史量时不拦）；作废不看量比。"""
        trig = w.get("trigger") or {}
        void = w.get("void") or {}
        tp = trig.get("price"); tk = trig.get("kind")
        vp = void.get("price"); vk = void.get("kind")
        try:
            tp = float(tp) if tp is not None else None
            vp = float(vp) if vp is not None else None
        except (TypeError, ValueError):
            return None, None
        vols = []
        for v in (prev_vols or []):
            try:
                vols.append(float(v))
            except (TypeError, ValueError):
                pass
        for c in closed:
            try:
                close = float(c[4]); vol = float(c[5])
            except (TypeError, ValueError, IndexError):
                continue
            if vp is not None and vk in ("close_above", "close_below"):
                if (vk == "close_above" and close > vp) or (vk == "close_below" and close < vp):
                    return "void", c
            if tp is not None and tk in ("close_above", "close_below"):
                hit = (tk == "close_above" and close > tp) or (tk == "close_below" and close < tp)
                if hit:
                    vr = trig.get("vol_ratio_min")
                    if vr:
                        prev = vols[-8:]
                        if prev:
                            avg = sum(prev) / len(prev)
                            if avg > 0 and vol < avg * float(vr):
                                hit = False
                    if hit:
                        return "trigger", c
            vols.append(vol)
        return None, None

    def _manage_watches(self):
        """每轮评估活动 watch（见 _manage_one_watch）；halted 在位整段
        跳过——不推进评估位，resume 后从原根续评。状态有变化才落盘。"""
        if self.client.dry_run or self.state.get("recovered_corrupt"):
            return
        if self.state.get("halted"):
            # M1：记 halt 起始时刻，resume 时 pending_fire deadline
            # 按 halt 时长顺延（旧口径 deadline 不顺延、resume 后
            # 可能直接 fire_failed）；存量 halted 无起始时刻时以
            # 首次观察到为准
            if not self.state.get("halted_since"):
                self.state["halted_since"] = time.time()
                save_json(STATE_PATH, self.state)
            self._log_throttled("watchhalt", "已暂停（halt），watch 盯线暂停评估（resume 后续评）", minutes=5)
            return
        if not self.state.get("watches"):
            return
        before = json.dumps([self.state.get("watches"), self.state.get("watch_done"),
                             self.state.get("watch_events")], ensure_ascii=False, sort_keys=True)
        for w in list(self.state.get("watches", [])):
            try:
                self._manage_one_watch(w)
            except Exception as e:
                self._log_throttled(f"watcherr:{w.get('id')}",
                                    f"watch {w.get('id')} 评估出错：{e}（下一轮重试）", minutes=5)
        after = json.dumps([self.state.get("watches"), self.state.get("watch_done"),
                            self.state.get("watch_events")], ensure_ascii=False, sort_keys=True)
        if after != before:
            save_json(STATE_PATH, self.state)

    def _manage_one_watch(self, w):
        # 过期先判（expires_at 为带时区 ISO）；H2 fail-closed：解析
        # 失败按已过期出局（旧口径忽略过期检查＝永不过期）
        exp = w.get("expires_at")
        if exp:
            try:
                exp_dt = datetime.fromisoformat(str(exp))
                if exp_dt.tzinfo is None:
                    exp_dt = exp_dt.astimezone()
                _expired = datetime.now(timezone.utc) > exp_dt.astimezone(timezone.utc)
            except (ValueError, TypeError, OverflowError):
                _expired = True
            if _expired:
                self._watch_finish(w, "expired",
                                   f"expires_at={exp}（到期或无法解析，fail-closed）")
                return
        # pending_fire：上次触发但下单暂缓，15 分钟窗口内逐轮重试
        if w.get("pending_fire"):
            # F16：未来 trigger_ts（损坏/伪造）拒绝——void 扫描
            # floor 在未来会全跳过照常开火，fail-closed 出局
            try:
                _tts = int(w.get("trigger_ts") or 0)
            except (TypeError, ValueError):
                _tts = -1
            if _tts < 0 or _tts > int(time.time() * 1000) + 900000:
                self._watch_finish(
                    w, "skipped_bad_trigger_ts",
                    f"trigger_ts={w.get('trigger_ts')!r} 为未来/坏值，"
                    f"fail-closed 不开火")
                return
            if time.time() <= float(w.get("fire_deadline") or 0):
                self._fire_watch(w)
            else:
                self._watch_finish(w, "fire_failed", "触发后下单暂缓超过 15 分钟仍未成功")
            return
        inst = to_inst_id(str(w.get("symbol") or ""))
        # F16：评估窗 40→300 根（约 75h，OKX limit 上限）——
        # halt 顺延保活/停机超 10h 后 void/trigger 根不再滚出
        rows = self.client.candles_15m(inst, 300)
        all_closed = []
        for c in rows:
            if len(c) > 8 and c[8] == "1":
                try:
                    int(c[0])
                except (TypeError, ValueError):
                    continue
                all_closed.append(c)
        all_closed.sort(key=lambda c: int(c[0]))
        last_ts = int(w.get("last_eval_ts") or 0)
        # v2.0.32：武装时刻下限——只评估武装后收盘的根（根收盘时刻＝
        # 根 ts＋900000），防新 watch 首轮回看 40 根历史误触发/误作废；
        # armed_at 由 feed_push 发布 watch 时注入（epoch ms），缺失走旧口径
        try:
            _armed_at = int(w.get("armed_at") or 0)
        except (TypeError, ValueError):
            _armed_at = 0
        if _armed_at:
            _floor_ts = _armed_at - 900000
            if _floor_ts > last_ts:
                last_ts = _floor_ts
        # F16：floor（last_eval/armed 下限）与窗内最旧根之间有
        # 根滚出窗口——中间根可能含 void 而后窗内 trigger，
        # 凭残缺窗口开火不安全，fail-closed 出局明示（无
        # floor 的存量线走旧口径只评窗内根）
        if last_ts > 0 and all_closed \
                and int(all_closed[0][0]) > last_ts + 900000:
            self._watch_finish(
                w, "skipped_stale_window",
                f"评估 floor {last_ts} 与 K 线窗最旧根 "
                f"{all_closed[0][0]} 之间有根滚出 300 根窗口，"
                f"void 根不可复核，fail-closed 不开火")
            return
        start = None
        for i, c in enumerate(all_closed):
            if int(c[0]) > last_ts:
                start = i
                break
        if start is None:
            return
        prev_vols = []
        for c in all_closed[max(0, start - 8):start]:
            try:
                prev_vols.append(float(c[5]))
            except (TypeError, ValueError, IndexError):
                pass
        verdict, candle = self._eval_watch_candles(w, all_closed[start:], prev_vols)
        # 高8：last_eval_ts 只推进到命中根（无命中才推进到最新根）。
        # 旧口径无条件推进到同批最新根——停机/halt resume/跨多根
        # 时 trigger 根之后同批已有收盘穿越作废位，pending 复核
        # 以 last_eval_ts 为 floor 把 void 根跳过照常市价开火。
        # 现 trigger 记 trigger_ts，pending 复核 floor 用触发根
        # ts，trigger 后同批 void 根继续扫。
        if verdict in ("void", "trigger") and candle is not None:
            w["last_eval_ts"] = int(candle[0])
        else:
            w["last_eval_ts"] = int(all_closed[-1][0])
        if verdict == "void":
            self._watch_finish(w, "void",
                               f"15m 收盘 {candle[4]} 命中作废 {json.dumps(w.get('void'), ensure_ascii=False)}")
        elif verdict == "trigger":
            # v2.0.58 开火 R 护栏：确认根收盘 overshoot 使实际 R 缩水时
            # 按收盘价复算，R<min_r 不开火记 skipped_r。min_r 为 watch
            # 条目字段（武装时按现行门写入：常规单 1.9、回踩续涨/费率
            # 反转 1.7、强确认续跌 1.5）。
            # H4 fail-closed：复算异常/min_r 缺失或不在 [1.5,2.5]/序
            # 关系不成立（close 已越止损或 TP，绝对值公式仍给正 R 的
            # 旧口径）一律不开火记 skipped_r——旧口径异常时 _r=None
            # 护栏整段跳过照常开火、NaN min_r 任何 R 都开火。
            try:
                _close = float(candle[4]); _od = w.get("order") or {}
                _stop = float(_od.get("stop")); _tp = float(_od.get("take_profit"))
                if isinstance(w.get("min_r"), bool):
                    raise ValueError("min_r 为 bool")
                _min_r = float(w.get("min_r"))
                if not all(math.isfinite(_v) and _v > 0
                           for _v in (_close, _stop, _tp)):
                    raise ValueError("close/stop/take_profit 非有限正数")
                if not math.isfinite(_min_r) or not (1.5 <= _min_r <= 2.5):
                    raise ValueError(f"min_r={w.get('min_r')!r} 不在 [1.5,2.5]")
                if w.get("direction") == "long":
                    _order_ok = _stop < _close < _tp
                elif w.get("direction") == "short":
                    _order_ok = _tp < _close < _stop
                else:
                    _order_ok = False
                if not _order_ok:
                    raise ValueError(
                        f"序关系不成立（direction={w.get('direction')} "
                        f"close={_close:g} stop={_stop:g} tp={_tp:g}）")
                _r = abs(_tp - _close) / abs(_close - _stop)
            except (TypeError, ValueError) as _e:
                self._watch_finish(w, "skipped_r",
                                   f"15m 收盘 {candle[4]} 触发但 R 护栏复算失败"
                                   f"（{_e}），fail-closed 不开火")
                return
            if _r < _min_r:
                self._watch_finish(w, "skipped_r",
                                   f"15m 收盘 {candle[4]} 触发但复算 R={_r:.2f}<min_r {_min_r:g}，不开火")
                return
            self._watch_event(w, "triggered",
                              f"15m 收盘 {candle[4]} 命中触发 {json.dumps(w.get('trigger'), ensure_ascii=False)}")
            w["pending_fire"] = True
            w["trigger_ts"] = int(candle[0])
            w["fire_deadline"] = time.time() + 900
            self._fire_watch(w)

    def _pending_fire_recheck(self, w):
        """M1：pending_fire 开火前复核，返回 True 才许开火。
        ① void 收盘穿越：触发后新收盘的 15m 根（>last_eval_ts）
        任一收盘越过作废位 → 记 void 出局（旧口径重试只调
        _fire_watch、反抽越作废位仍市价开火）；
        ② 现价 R 护栏：按现价复算 R，序关系/min_r 钳制同 H4
        fail-closed，R<min_r → 记 skipped_r 出局；
        ③ 现价/K 线取不到 → 本轮不开火、保持 pending 窗口内重试
        （不 fail-open）。复核通过同步推进 last_eval_ts。"""
        wid = w.get("id")
        inst = to_inst_id(str(w.get("symbol") or ""))
        void = w.get("void")
        # 中12：void 坏值 fail-closed——void 在位但 kind 非法/price
        # 非有限正数/非对象时不开火出局（旧口径 vp 解析失败置
        # None 跳过 void 检查继续开火，作废位形同虚设）。void
        # 缺失/None 是合法无作废位，照常只过现价 R 护栏。
        if void is not None:
            _vp_bad = None
            if not isinstance(void, dict) \
                    or void.get("kind") not in ("close_above", "close_below"):
                _vp_bad = f"void.kind 非法（{void!r}）"
            else:
                try:
                    if isinstance(void.get("price"), bool):
                        raise ValueError
                    _vp = float(void.get("price"))
                    if not math.isfinite(_vp) or _vp <= 0:
                        raise ValueError
                except (TypeError, ValueError):
                    _vp_bad = f"void.price 非有限正数（{void.get('price')!r}）"
            if _vp_bad:
                self._watch_finish(
                    w, "skipped_void_bad",
                    f"pending_fire 复核：{_vp_bad}，fail-closed 不开火")
                return False
        if isinstance(void, dict) and void.get("kind") in ("close_above", "close_below"):
            try:
                # F16：复核窗 40→300 根，halt 顺延保活超 10h 后
                # void 根不滚出窗口
                rows = self.client.candles_15m(inst, 300)
            except Exception as e:
                self._log_throttled(f"pfvoid:{wid}",
                                    f"watch {wid} pending 复核拉 K 线失败（{e}），本轮不开火",
                                    minutes=5)
                return False
            closed = []
            for c in rows or []:
                if len(c) > 8 and c[8] == "1":
                    try:
                        int(c[0]); float(c[4])
                    except (TypeError, ValueError, IndexError):
                        continue
                    closed.append(c)
            closed.sort(key=lambda c: int(c[0]))
            if not closed:
                # 一根已收盘根都取不到＝void 无从复核，本轮不开火
                self._log_throttled(f"pfvoid:{wid}",
                                    f"watch {wid} pending 复核无已收盘 K 线，本轮不开火",
                                    minutes=5)
                return False
            # 高8：floor 用触发根 ts（trigger_ts 优先，其次
            # last_eval_ts——新口径两者同为触发根）；存量 pending
            # 无 trigger_ts 时退回 armed/deadline 反推下限，防拿
            # 触发前旧根误判作废。
            floor_ts = None
            for _k in ("trigger_ts", "last_eval_ts"):
                try:
                    if int(w.get(_k) or 0):
                        floor_ts = int(w[_k])
                        break
                except (TypeError, ValueError):
                    continue
            if floor_ts is None:
                floors = []
                try:
                    if int(w.get("armed_at") or 0):
                        floors.append(int(w["armed_at"]) - 900000)
                except (TypeError, ValueError):
                    pass
                try:
                    if float(w.get("fire_deadline") or 0):
                        floors.append(int((float(w["fire_deadline"]) - 1800) * 1000))
                except (TypeError, ValueError):
                    pass
                floor_ts = floors[0] if floors else 0
            # F16：floor 在未来（trigger_ts 损坏/伪造）→ void
            # 扫描全跳过，fail-closed 出局不开火
            if floor_ts > int(time.time() * 1000) + 900000:
                self._watch_finish(
                    w, "skipped_bad_trigger_ts",
                    f"pending_fire 复核：floor/trigger_ts={floor_ts} "
                    f"为未来值，fail-closed 不开火")
                return False
            # F16：floor 与窗内最旧根之间有根滚出——void 根
            # 可能已滚出不可复核，本轮不开火（pending 窗口内
            # 重试、超时 fire_failed），明示进 order_errors
            if floor_ts > 0 and int(closed[0][0]) > floor_ts + 900000:
                self._record_order_error(
                    wid, f"pending_fire void 复核窗口不足：floor "
                         f"{floor_ts} 与最旧根 {closed[0][0]} 之间有根"
                         f"滚出 300 根窗口，本轮不开火",
                    kind="pending_void_unverifiable")
                self._log_throttled(
                    f"pfvoid:{wid}",
                    f"watch {wid} pending 复核 void 根可能已滚出窗口，"
                    f"本轮不开火", minutes=5)
                return False
            vp = float(void["price"])
            for c in closed:
                if int(c[0]) <= floor_ts:
                    continue
                close = float(c[4])
                if (void["kind"] == "close_above" and close > vp) or \
                        (void["kind"] == "close_below" and close < vp):
                    self._watch_finish(
                        w, "void",
                        f"pending_fire 复核：15m 收盘 {c[4]} 已穿越作废位 "
                        f"{json.dumps(void, ensure_ascii=False)}，不开火")
                    return False
            if int(closed[-1][0]) > floor_ts:
                w["last_eval_ts"] = int(closed[-1][0])
        live = self.client.last_price(inst)
        if not live:
            self._log_throttled(f"pfr:{wid}",
                                f"watch {wid} pending 复核拉不到现价，本轮不开火（窗口内重试）",
                                minutes=5)
            return False
        try:
            _od = w.get("order") or {}
            _stop = float(_od.get("stop")); _tp = float(_od.get("take_profit"))
            if isinstance(w.get("min_r"), bool):
                raise ValueError("min_r 为 bool")
            _min_r = float(w.get("min_r"))
            if not all(math.isfinite(_v) and _v > 0 for _v in (live, _stop, _tp)):
                raise ValueError("现价/stop/take_profit 非有限正数")
            if not math.isfinite(_min_r) or not (1.5 <= _min_r <= 2.5):
                raise ValueError(f"min_r={w.get('min_r')!r} 不在 [1.5,2.5]")
            if w.get("direction") == "long":
                _ok = _stop < live < _tp
            elif w.get("direction") == "short":
                _ok = _tp < live < _stop
            else:
                _ok = False
            if not _ok:
                raise ValueError(f"现价序关系不成立（direction={w.get('direction')} "
                                 f"live={live:g} stop={_stop:g} tp={_tp:g}）")
            _r = abs(_tp - live) / abs(live - _stop)
        except (TypeError, ValueError) as _e:
            self._watch_finish(w, "skipped_r",
                               f"pending_fire 复核：现价 {live:g} R 护栏复算失败"
                               f"（{_e}），fail-closed 不开火")
            return False
        if _r < _min_r:
            self._watch_finish(w, "skipped_r",
                               f"pending_fire 复核：现价 {live:g} 复算 "
                               f"R={_r:.2f}<min_r {_min_r:g}，不开火")
            return False
        return True

    def _fire_watch(self, w):
        """按预批单市价执行（复用 place_plan 全套校验）。成功 → 出局记
        fired；SkipPlan → 出局记 skipped_plan；暂缓类（BudgetWait/
        InsufficientBalance）→ 保持 pending_fire 等下一轮（窗口超时由
        _manage_one_watch 出局）；余额不足目标保证金时先按灵活口径
        下调（下限 10U，再不足出局记 skipped_funds）。"""
        wid = w.get("id")
        od = w.get("order") or {}
        if wid in self.state.get("handled", {}):
            self._watch_finish(w, "fired", "同 id 已处理（handled 在位），不重复下")
            return
        # M1：开火前复核 void 收盘穿越与现价 R（pending 重试与触发
        # 首发同口径；复核出局/暂缓时 _pending_fire_recheck 已处置）
        if not self._pending_fire_recheck(w):
            return
        # v2.0.47⑨：watch order 带 margin_final 按该值定额，否则按 scale 放大
        try:
            margin = self._effective_margin(od)
        except (TypeError, ValueError) as e:
            self._watch_finish(w, "skipped_plan", f"保证金字段非法：{e}")
            return
        avail = self.client.available_usdt()
        if avail is None:
            # H8 fail-closed：可用余额取不到不按全额保证金硬开火，
            # 保持 pending_fire 窗口内逐轮重试（place_plan 同口径）
            log(f"watch {wid} 触发但可用余额取不到，本轮不开火（pending_fire 窗口内逐轮重试）")
            return
        buffer_u = max(1.0, margin * 0.04)
        if avail < margin + buffer_u:
            margin = math.floor((avail - buffer_u) * 100) / 100.0
            if margin < 10:
                self._watch_finish(w, "skipped_funds",
                                   f"可用 {avail:.2f}U 不足，下调后保证金 {margin:.2f}U < 10U 下限")
                return
            log(f"watch {wid}：可用 {avail:.2f}U 不足目标保证金，保证金下调为 {margin:.2f}U（灵活口径）")
        # F33：watch 带 be≠1.0（存量武装线 0.5 等）开火不整单
        # 丢失——明示记 order_errors 后按现行 +1R 执行（新单
        # 保本口径只许 1.0）；垃圾值同样按 1.0 明示
        _be_raw = od.get("be_trigger_r", w.get("be_trigger_r"))
        _be_fire = 1.0
        if _be_raw is not None and self._valid_be_trigger_r(_be_raw) is None:
            self._record_order_error(
                wid, f"watch be_trigger_r={_be_raw!r} 非现行 1.0，"
                     f"已明示并按 +1R 保本开火（不整单丢失）",
                kind="be_trigger_r_coerced")
            log(f"watch {wid} be_trigger_r={_be_raw!r} 非 1.0，按 +1R 开火")
        o = {"id": wid, "symbol": w.get("symbol"), "direction": w.get("direction"),
             "entry": od.get("entry"), "stop": od.get("stop"),
             "take_profit": od.get("take_profit"), "take_profit2": od.get("take_profit2"),
             # leverage 原样透传由 place_plan 钳制恰为 5（H9）——旧口径
             # int() 强转，写错值在此裸崩进 fire_error 无限重试
             "margin_usdt": margin, "leverage": od.get("leverage", 5),
             "market": True, "kind": "formal", "via_watch": True,
             "be_trigger_r": _be_fire,
             "event_ioc": bool(od.get("event_ioc") or w.get("event_ioc"))}
        try:
            # v2.0.47④：已定额（含灵活下调）走内部参数防二次放大/定额覆盖
            placed = self.place_plan(o, _margin_final=True)
        except SkipPlan as e:
            self._watch_finish(w, "skipped_plan", str(e))
            return
        except (BudgetWait, InsufficientBalance) as e:
            # M4：watch 开火暂缓同样进 order_errors（节流去重）
            self._record_order_error(wid, f"{type(e).__name__}（watch 开火暂缓）：{e}",
                                     kind=type(e).__name__)
            log(f"watch {wid} 触发下单暂缓（pending_fire 窗口内逐轮重试）")
            return
        except Exception as e:
            # v2.0.51：开火失败原因必须进 watch_events 快照上报（同因去重），
            # 不许只留在手机日志里让主代理靠猜；pending_fire 窗口内照常重试
            _reason = f"{type(e).__name__}: {e}"[:300]
            if w.get("last_fire_error") != _reason:
                w["last_fire_error"] = _reason
                self._watch_event(w, "fire_error", _reason)
            log(f"watch {wid} 开火失败（pending_fire 窗口内逐轮重试）：{_reason}")
            return
        if placed:
            self._watch_finish(w, "fired", f"已按预批单市价执行（保证金 {margin:.2f}U）")
        else:
            self._watch_finish(w, "skipped_plan", "place_plan 返回未下单")

    # ---- v2.0.23 ntfy 推送通道（快车道；GitHub 轮询保留作备份＋自更新） ----
    def _resolve_ntfy_secret(self):
        """推送通道主密钥来源（与 _resolve_github_token 同构）：
        ① config 的 ntfy_secret 字段（有值即用）；② 同目录纯文本文件
        ntfy_secret.txt，整文件 strip——首选路线同 github_token.txt，
        免手改 config.json 写坏 JSON。两处皆空 → 返回 b""（通道关闭）。
        协议里的 master 就是这 32 字符十六进制串本身的 utf-8 字节。"""
        s = str(self.cfg.get("ntfy_secret") or "").strip()
        if not s:
            try:
                with open(NTFY_SECRET_PATH, encoding="utf-8") as f:
                    s = f.read().strip()
            except OSError:
                s = ""
        return s.encode("utf-8") if s else b""

    def _ntfy_open(self, url):
        """订阅流的打开方式独立成方法：自测以假流替换本方法，全程不联网"""
        req = urllib.request.Request(url)
        req.add_header("User-Agent", BROWSER_UA)
        return urllib.request.urlopen(req, timeout=120)

    def _start_ntfy(self):
        """启动 ntfy 订阅线程（daemon，随进程退出）。无密钥 → 不启线程、
        零请求、返回 False，行为与旧版完全一致。main() 启动时调用一次；
        自更新 execv 重启后新进程会重新调用。返回是否已启动。"""
        master = self._resolve_ntfy_secret()
        if not master:
            return False
        t = threading.Thread(target=self._ntfy_loop, name="ntfy-sub", daemon=True)
        self._ntfy_thread = t
        t.start()
        log(f"ntfy 推送通道已开启：订阅主题 {_ntfy_topic(master)}（密文，GitHub 轮询作备份）")
        return True

    def _ntfy_url(self, master):
        """订阅 URL（v2.0.38）：无回放锚点（首次运行）时与旧版一致；
        有锚点时带 ?since=<消息 id>，请服务端在同一条连接上先回放
        锚点之后的缓存消息、再续推实时消息，补上断线窗口。锚点取
        内存 _ntfy_last_id，缺失时回退 state 持久值（__init__ 已回填
        内存，此处再兜一层，防实例未走 __init__ 的构造路径）"""
        url = f"{NTFY_BASE}/{_ntfy_topic(master)}/json"
        since = getattr(self, "_ntfy_last_id", None) or self.state.get("ntfy_last_msg_id")
        if since:
            url += "?since=" + urllib.parse.quote(str(since), safe="")
        return url

    def _ntfy_loop(self):
        """订阅主循环：流断/超时 → 节流记日志、5 秒后重连。ntfy 服务端
        周期发 keep-alive 行保活，urlopen 120 秒超时只在流真死时触发。
        v2.0.38：每次连接（含重连）都经 _ntfy_url 现拼 URL 带 since
        回放锚点，断线窗口内发布的消息在重连后被补投；补投消息仍过
        _ntfy_apply 序号闸与 handled 去重，不会重复执行"""
        master = self._resolve_ntfy_secret()
        while True:
            try:
                resp = self._ntfy_open(self._ntfy_url(master))
                try:
                    self._ntfy_consume(resp)
                finally:
                    try:
                        resp.close()
                    except Exception:
                        pass
            except Exception as e:
                self._log_throttled("ntfy", f"ntfy 订阅断线：{e}（5 秒后重连）", minutes=30)
            time.sleep(5)

    def _ntfy_consume(self, lines):
        """逐行消费订阅流：只处理 event=="message" 的行（open/keep-alive/
        空行/坏 JSON 一律跳过）；单行处理异常只记节流日志、不打断整条流"""
        for raw in lines:
            try:
                line = raw.decode("utf-8", "ignore") if isinstance(raw, (bytes, bytearray)) else str(raw)
                line = line.strip()
                if not line:
                    continue
                ev = json.loads(line)
                if not isinstance(ev, dict) or ev.get("event") != "message":
                    continue
                msg = ev.get("message")
                if isinstance(msg, str) and msg.strip():
                    self._ntfy_handle_message(msg)
                    # v2.0.38：处理完毕才推进回放锚点——_ntfy_handle_message
                    # 内部全路径吞异常，返回即处理完毕（落盘/幂等接受/
                    # 序号闸丢弃都算）；锚点永不越过未处理消息，锚点滞后
                    # 只会换来补投重发、由序号闸与 handled 去重吸收
                    mid = ev.get("id")
                    if isinstance(mid, str) and mid:
                        self._ntfy_note_msg_id(mid)
            except Exception as e:
                self._log_throttled("ntfyline", f"ntfy 订阅行处理出错（已跳过）：{e}", minutes=30)

    def _ntfy_note_msg_id(self, mid):
        """v2.0.38：推进 ntfy since 回放锚点——内存 _ntfy_last_id 与
        state["ntfy_last_msg_id"] 双写（state 落盘使进程重启/自更新
        execv 后锚点不丢、重连仍可回放断线窗口）。dry_run 只推内存
        锚点、不动 state 文件（演练口径同 _ntfy_apply）。M6：state
        改动与落盘全程持全局 state 锁、走 save_json 深拷贝落盘，与
        主线程整表落盘串行（本方法在 _ntfy_handle_message 返回后才
        被调用、锁已释放，RLock 亦容嵌套）；写失败只记节流
        日志——内存锚点已推进，本进程内重连仍可回放，最坏退化为
        旧版行为，绝不因锚点落盘失败打断订阅流"""
        self._ntfy_last_id = mid
        if self.client.dry_run:
            return
        try:
            with _STATE_LOCK:
                if self.state.get("ntfy_last_msg_id") == mid:
                    return
                self.state["ntfy_last_msg_id"] = mid
                save_json(STATE_PATH, self.state)
        except Exception as e:
            self._log_throttled("ntfyanchor", f"ntfy 回放锚点落盘失败（内存锚点已推进）：{e}", minutes=30)

    def _ntfy_handle_message(self, msg_text):
        """单条推送消息：解密验签 → 解析明文 JSON → 按 kind 路由落盘。
        验签不过/明文格式不对/kind 非法一律丢弃（节流日志），不抛异常"""
        master = self._resolve_ntfy_secret()
        if not master:
            return
        pt = _ntfy_decrypt(master, msg_text)
        if pt is None:
            self._log_throttled("ntfybad", "ntfy 收到验签不过的消息，已丢弃", minutes=30)
            return
        try:
            payload = json.loads(pt.decode("utf-8"))
            kind = payload["kind"]
            data = payload["data"]
            seq = payload.get("seq")
        except Exception:
            self._log_throttled("ntfyfmt", "ntfy 消息明文格式不对，已丢弃", minutes=30)
            return
        if kind not in ("orders", "commands", "watch") or not isinstance(data, list):
            self._log_throttled("ntfyfmt", f"ntfy 消息 kind/data 不合法（kind={kind!r}），已丢弃", minutes=30)
            return
        self._ntfy_apply(kind, seq, data)

    def _ntfy_apply(self, kind, seq, data):
        # M6：全程持全局 state 锁——state_seq 在锁内读、序号闸判定/
        # 数据落盘/state 推进与主线程 save_json 串行，旧口径
        # state_seq 锁外读＋主线程无锁整表落盘可覆盖 seq 推进
        with _STATE_LOCK:
            self._ntfy_apply_locked(kind, seq, data)

    def _ntfy_apply_locked(self, kind, seq, data):
        """序号闸＋落盘（与 _sync_feed/_sync_commands 同口径）：
        seq 为合法整数时——小于已同步序号整条忽略，通过后落盘并推进
        state 序号；等于已同步序号时仅当内容 sha256 与上次落盘完全
        一致才幂等接受、内容不同整条拒绝（v2.0.35）；seq 缺失/异常时——state 已启用序号则整条丢弃，
        未启用按无序号接受（同 GitHub 侧旧格式兼容口径）。
        orders 只落 ORDERS_PATH（下单仍走 tick 既有路径，本方法不下单）；
        commands 只落 COMMANDS_PATH 与序号，绝不在订阅线程里执行平仓——
        执行由主循环完成：v2.0.30 起 _sync_commands 在 GitHub 序号落后
        于本地已同步序号时改读本地落盘文件按 handled_commands 去重执行
        （ntfy 送达即执行，不再等 GitHub 同序号触发；GitHub 同步到同一
        份指令时去重、不重复执行）。
        dry_run 只记日志、不落文件、不动 state。数据文件落盘 tmp 名
        带 .ntfy 后缀与主线程错开；state 落盘走 save_json（M6 全局
        锁＋深拷贝）。本方法只由 _ntfy_apply 持锁调用。"""
        _routes = {"orders": ("feed_seq", ORDERS_PATH, "orders.json"),
                   "commands": ("commands_seq", COMMANDS_PATH, "commands.json"),
                   "watch": ("watch_seq", WATCH_PATH, "watch.json")}  # v2.0.31
        state_key, path, label = _routes[kind]
        state_seq = self._state_seq(state_key)
        seq_ok = isinstance(seq, int) and not isinstance(seq, bool) and seq >= 0
        if seq_ok and state_seq is not None and seq < state_seq:
            self._log_throttled(f"ntfystale:{kind}",
                                f"ntfy {label} 序号回退（{seq} < 已同步 {state_seq}），已忽略",
                                minutes=30)
            return
        if not seq_ok and state_seq is not None:
            self._log_throttled(f"ntfynoseq:{kind}",
                                f"ntfy {label} 序号缺失/异常（{seq!r}）且本地已启用序号，整条丢弃",
                                minutes=30)
            return
        if self.client.dry_run:
            log(f"演练模式：ntfy 收到 {label}（序号 {seq}，{len(data)} 条），只记日志不落文件")
            return
        txt = json.dumps(data, ensure_ascii=False)
        # 以下全程在 _ntfy_apply 的 state 锁内（M6）
        cur = ""
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                cur = f.read()
        # v2.0.35 序号闸收紧：seq 等于已同步值时，仅当内容 sha256 与
        # 上次落盘内容完全一致才幂等接受（下方落盘比对无变化、执行靠
        # handled 去重不重复发生）；内容不同整条拒绝并记日志。
        # orders/commands/watch 三通道共用本函数，此处一改三通道同口径
        if seq_ok and state_seq is not None and seq == state_seq \
                and _content_sha256(txt) != _content_sha256(cur):
            # M4：同 seq 异内容拒绝进 order_errors 并落盘（快照可见，
            # applied 保持旧值不再假报落地无痕）
            if self._record_order_error(
                    f"seq:{kind}:{seq}",
                    f"同 seq 异内容拒绝：ntfy {label} seq={seq} 内容与上次"
                    f"落盘不一致，整条拒绝（applied 仍为 {state_seq}）",
                    kind="seq_conflict"):
                save_json(STATE_PATH, self.state)
            self._log_throttled(f"ntfyeseq:{kind}",
                                f"ntfy {label} 同序号 {seq} 内容与上次落盘不一致，整条拒绝",
                                minutes=30)
            return
        if txt.strip() != cur.strip():
            tmp = path + ".ntfy.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(txt)
            os.replace(tmp, path)
            log(f"ntfy 已同步最新 {label}（{len(data)} 条，序号 {seq}）")
        if seq_ok and seq != state_seq:
            self.state[state_key] = seq
            # M6：走 save_json（持锁深拷贝落盘），不再手写 .ntfy.tmp
            save_json(STATE_PATH, self.state)

    # ---- v2.0.44 双实例（第二账号镜像）参数 ----
    def _margin_scale(self):
        """保证金放大倍数（config margin_scale，默认 1.0；(0, 5] 之外回退 1.0）"""
        try:
            s = float(self.cfg.get("margin_scale") or 1.0)
        except (TypeError, ValueError):
            return 1.0
        return s if 0 < s <= 5 else 1.0

    def _effective_margin(self, o, internal_final=False):
        """生效保证金（v2.0.47⑨/④，place_plan/tick/watch/快照共用一口径）：
        internal_final（仅代码内部 watch 定额路径）→ margin_usdt 原值；
        计划带 margin_final → 按该值、不被 margin_scale 放大；
        否则 margin_usdt × margin_scale。字段缺失/非数/非正抛 ValueError。"""
        if internal_final:
            v = float(o.get("margin_usdt"))
        elif o.get("margin_final") is not None:
            v = float(o.get("margin_final"))
        else:
            v = float(o.get("margin_usdt")) * self._margin_scale()
        if not (v > 0) or v != v or v in (float("inf"), float("-inf")):
            raise ValueError(f"生效保证金非正/非有限：{v!r}")
        return v

    @staticmethod
    def _valid_be_trigger_r(v):
        """be_trigger_r 合法性（低4 收紧）：只许恰 1.0——事件仓
        +0.5R 保本口径已改 +1R、执行器只支持 +1R（v2.0.47⑥ 的
        (0,3] 含 0.5 与现行口径未对齐）。恰 1.0 返回 1.0；缺失/
        非 1.0/非法返回 None（place_plan 显式写非 1.0 时 SkipPlan，
        存量 watching 记录 0.5 经 `or 1.0` 按 1.0 移位）。"""
        if v is None or isinstance(v, bool):
            return None
        try:
            r = float(v)
        except (TypeError, ValueError):
            return None
        return 1.0 if math.isfinite(r) and r == 1.0 else None

    @staticmethod
    def _legacy_be_trigger_r(v):
        """F33：存量仓 be_trigger_r 原计划值——有限且在 (0,3]
        返回原值（0.5/2/3 等旧口径），缺失/非法返回 None。
        watching 存量仓按原计划移位（已达 +0.5R 的仓不再被钳
        1.0 卡住、be=2/3 不提前移位释放预算）；新计划仍只许
        恰 1.0（_valid_be_trigger_r/place_plan 口径不变）。"""
        if v is None or isinstance(v, bool):
            return None
        try:
            r = float(v)
        except (TypeError, ValueError):
            return None
        return r if math.isfinite(r) and 0 < r <= 3 else None

    def _max_margin(self):
        """单笔保证金上限（config max_margin_usdt 优先，默认工作参数 50U）"""
        try:
            m = float(self.cfg.get("max_margin_usdt") or 0)
        except (TypeError, ValueError):
            m = 0.0
        return m if m > 0 else float(WORKING_MAX_MARGIN_USDT)

    def _snapshot_url(self):
        """快照上报 URL（config snapshot_file 只许裸 .json 文件名，非法回退默认）"""
        name = str(self.cfg.get("snapshot_file") or "account_snapshot.json").strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*\.json", name):
            name = "account_snapshot.json"
        return ("https://api.github.com/repos/merlinvoya/okx-feed-7f3k9x"
                "/contents/" + name)

    # ---- v2.0.45 分账户定向（target） ----
    def _instance_id(self):
        """本实例标识：config instance_id 优先（只认 main/acc2，非法值
        继续向下推断）；未配时按 snapshot_file 推断——account_snapshot_2.json
        即第二实例（已装机的二号实例 config 没有 instance_id 字段，靠此
        推断免改手机配置），其余为 main。"""
        v = str(self.cfg.get("instance_id") or "").strip()
        if v in ("main", "acc2"):
            return v
        name = str(self.cfg.get("snapshot_file") or "").strip()
        return "acc2" if name == "account_snapshot_2.json" else "main"

    def _target_mismatch(self, item):
        """计划/指令/watch 带 target 时只许目标实例处理：不匹配返回原因
        字符串，匹配或未带 target（缺省 both）返回 None。"""
        t = str(item.get("target") or "both").strip()
        if t in ("main", "acc2") and t != self._instance_id():
            return f"target={t} 非本实例（{self._instance_id()}）"
        return None

    # ---- v2.0.19 账户快照上报 ----
    def _resolve_github_token(self):
        """快照上报 token 的来源（优先级与回退，两处都空 = 未开启上报）：
        ① config 的 github_token 字段（有值即用，不再看文件）；
        ② 同目录纯文本文件 github_token.txt，整文件 strip 空白即 token
           ——首选路线：用户不必手改 config.json 的 JSON，JSON 一旦被
           手抖写坏（漏逗号/引号）执行器会启动失败，纯文本文件没这个
           风险。文件不存在/读失败/为空一律按未开启处理，不抛异常。"""
        token = str(self.cfg.get("github_token") or "").strip()
        if token:
            return token
        try:
            with open(GH_TOKEN_PATH, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""

    def _maybe_upload_snapshot(self):
        """快照上报节流入口（tick 每轮调用）：token 未配置（config 字段与
        github_token.txt 两处都空，见 _resolve_github_token）→ 整段跳过、
        零额外请求；dry_run 不外发（演练口径，同平仓指令）。
        每 SNAPSHOT_SECONDS 至多一次；先占节流位再执行——上报任一环节
        失败只记日志、跳过本轮，绝不重试、绝不抛进 tick 主循环（防失败
        时每 20 秒刷一轮 GitHub 请求）。重启后首轮可立即报一次。"""
        token = self._resolve_github_token()
        if not token:
            return
        if self.client.dry_run:
            return
        now = time.time()
        if now - getattr(self, "_last_snapshot", 0.0) < SNAPSHOT_SECONDS:
            return
        self._last_snapshot = now
        try:
            self._upload_snapshot(token)
        except Exception as e:
            self._log_throttled("snap", f"账户快照上报失败（跳过本轮）：{e}", minutes=30)

    def _collect_snapshot(self):
        """组装账户快照：余额（USDT 总额/可用）、当前持仓逐仓明细、
        positions-history 最近 20 条。全部走现有已签名 GET 通道，绝不
        新增 OKX POST；任一查询 code 非 0 抛错、由调用方跳过本轮
        （空响应不许当事实，F13 口径）。"""
        def _num(v):
            # 低6：NaN/inf/bool 一律 None——旧口径 float("nan")
            # 原样进快照，json 产出 NaN 字面量作废消费端整帧
            if isinstance(v, bool):
                return None
            try:
                f = float(v)
            except (TypeError, ValueError):
                return None
            return f if math.isfinite(f) else None

        r = self.client.request("GET", "/api/v5/account/balance?ccy=USDT")
        if r.get("code") not in (None, "", "0"):
            raise RuntimeError(f"余额查询返回 code={r.get('code')}")
        det = {}
        if r.get("data"):
            det = (r["data"][0].get("details") or [{}])[0]
        balance = {"ccy": "USDT", "total": _num(det.get("eq")),
                   "available": _num(det.get("availBal"))}
        r = self.client.request("GET", "/api/v5/account/positions")
        if r.get("code") not in (None, "", "0"):
            raise RuntimeError(f"持仓查询返回 code={r.get('code')}")
        positions = []
        for p in r.get("data", []):
            pos = _num(p.get("pos"))
            if not pos:
                continue
            inst = p.get("instId", "")
            side = p.get("posSide", "net")
            direction = side if side in ("long", "short") else ("long" if pos > 0 else "short")
            # v2.0.36：每仓附待生效 algo 汇总（sl/tp 触发价与张数），供远程
            # 核对挂单结构；查 algo 失败不拖垮整份快照（该仓 algos 记空列表）
            try:
                _algos = self.client.pending_algos(inst)
            except Exception:
                _algos = []
            _al = []
            for _a in _algos:
                if _a.get("posSide") not in (None, "", side, "net"):
                    continue
                _al.append({"sl": _num(_a.get("slTriggerPx")),
                            "tp": _num(_a.get("tpTriggerPx")),
                            "sz": _num(_a.get("sz")),
                            # v2.0.47⑤：触发类型（存量 last/新单 mark 对照）
                            "sl_type": _a.get("slTriggerPxType"),
                            "tp_type": _a.get("tpTriggerPxType")})
            # v2.0.47⑧：逐仓保本状态（两实例同帧对照：一号未移/二号已移
            # 这类不一致一帧可判）；无 watching 记录记 None、不猜
            _wm = [x for x in self.state.get("watching", [])
                   if isinstance(x, dict) and x.get("inst") == inst
                   and (x.get("direction") == direction
                        or x.get("pos_side") in (side, "net"))]
            positions.append({
                "be_moved": (all(bool(x.get("breakeven_moved")) for x in _wm)
                             if _wm else None),
                # F33：快照报生效值（存量 0.5 按原计划移位，报 0.5）
                "be_trigger_r": ((self._legacy_be_trigger_r(_wm[0].get("be_trigger_r"))
                                  or 1.0) if _wm else None),
                "symbol": inst.replace("-USDT-SWAP", "USDT"),
                "inst_id": inst,
                "direction": direction,
                "size": abs(pos),
                "avg_px": _num(p.get("avgPx")),
                "upl": _num(p.get("upl")),
                "margin": _num(p.get("margin")),
                "algos": _al,
            })
        r = self.client.request("GET", "/api/v5/account/positions-history?instType=SWAP&limit=20")
        if r.get("code") not in (None, "", "0"):
            raise RuntimeError(f"持仓历史查询返回 code={r.get('code')}")
        history = []
        for h in r.get("data", [])[:20]:
            inst = h.get("instId", "")
            t = None
            try:
                t = datetime.fromtimestamp(float(h.get("uTime")) / 1000,
                                           _BJ_TZ).strftime("%Y-%m-%d %H:%M:%S")
            except (TypeError, ValueError, OSError):
                pass
            history.append({
                "symbol": inst.replace("-USDT-SWAP", "USDT"),
                "inst_id": inst,
                "realized_pnl": _num(h.get("realizedPnl")),
                "close_px": _num(h.get("closeAvgPx")),
                "time": t,
            })
        # v2.0.31：顶层带活动 watch 清单与最近事件，主代理据此对账核覆盖
        active_watches = []
        for w in self.state.get("watches", []):
            if not isinstance(w, dict):
                continue  # 低6：坏条目不拖垮整帧快照
            trig = w.get("trigger") if isinstance(w.get("trigger"), dict) else {}
            void = w.get("void") if isinstance(w.get("void"), dict) else {}
            # H1 配套：带生效保证金 margin，feed_push 发布前扣减武装线
            # 潜在占用（旧快照无此字段时发布端降级仅警告）
            try:
                _w_margin = self._effective_margin(w.get("order") or {})
            except (TypeError, ValueError):
                _w_margin = _num((w.get("order") or {}).get("margin_usdt"))
            # M5：补 min_r/pending_fire/armed_at/fire_deadline——
            # 旧快照判读不出武装线门槛与是否已触发待开火
            active_watches.append({"id": w.get("id"), "symbol": w.get("symbol"),
                                   "direction": w.get("direction"),
                                   "trigger_price": _num(trig.get("price")),
                                   "void_price": _num(void.get("price")),
                                   "margin": _w_margin,
                                   "min_r": _num(w.get("min_r")),
                                   "pending_fire": bool(w.get("pending_fire")),
                                   # F34：pending_reason 只在 pending
                                   # 时报——非 pending 报 stale 的
                                   # last_fire_error 会误读为仍在等
                                   "pending_reason": (
                                       (w.get("last_fire_error")
                                        or "pending_fire 重试中")
                                       if w.get("pending_fire") else None),
                                   "armed_at": _num(w.get("armed_at")),
                                   "fire_deadline": _num(w.get("fire_deadline")),
                                   "last_fire_error": w.get("last_fire_error"),
                                   "expires_at": w.get("expires_at")})
        watch_events = list(self.state.get("watch_events", []))[-30:]  # M5 扩到 30
        # v2.0.41：顶层带已应用喂单序号与等待中计划——orders.json 里尚未
        # handled 的条目即「已消费但还没下单」（多为等资金释放）；带上
        # required_available（资金校验真实门槛），主代理一帧即可判明
        _handled = self.state.get("handled", {})
        waiting_plans = []
        # F34：orders 直接读并区分失败——旧口径 load_json 读
        # 失败回 [] 后 waiting_reasons 被当孤儿全删重计，且
        # load_json 还会把 orders 文件隔离改名 .corrupt（快照
        # 组装不许动喂单文件）。读失败带 waiting_plans_error
        # 明示且不清理 waiting_reasons；文件不存在按空表
        _orders = []
        _orders_error = None
        try:
            if os.path.exists(ORDERS_PATH):
                with open(ORDERS_PATH, "r", encoding="utf-8") as _f:
                    _orders = json.load(_f)
                if not isinstance(_orders, list):
                    raise ValueError("orders.json 不是数组")
        except Exception as _e:
            _orders = []
            _orders_error = f"{type(_e).__name__}: {_e}"[:200]
        if isinstance(_orders, list):
            for _o in _orders:
                if not isinstance(_o, dict):
                    continue
                _oid = _o.get("id")
                if not _oid or _oid in _handled:
                    continue
                _m = _num(_o.get("margin_usdt"))
                # v2.0.47③：required_available 按生效保证金（放大/
                # margin_final 后实值）算，与 place_plan 资金校验同口径
                try:
                    _eff = self._effective_margin(_o)
                except (TypeError, ValueError):
                    _eff = None
                # M5：补 market/limit/expires_at/等待时长/原因——旧
                # 快照判读不出市价还是限价、等了多久、为什么等
                _wr = (self.state.get("waiting_reasons") or {}).get(_oid) or {}
                _since = _wr.get("since_epoch")
                try:
                    _since_f = float(_since) if _since else None
                except (TypeError, ValueError):
                    _since_f = None
                _reason = _wr.get("reason")
                _reason_kind = _wr.get("kind")
                if not _reason:
                    if self.state.get("halted"):
                        _reason, _reason_kind = "halted 暂停中", "halted"
                    elif self.state.get("recovered_corrupt"):
                        _reason, _reason_kind = "状态文件曾损坏停单", "recovered_corrupt"
                    else:
                        _reason, _reason_kind = "待下一轮 tick 处理", "pending_tick"
                waiting_plans.append({
                    "id": _oid, "symbol": _o.get("symbol"),
                    "direction": _o.get("direction"),
                    "market": bool(_o.get("market")),
                    "limit": bool(_o.get("limit")),
                    "expires_at": _o.get("expires_at"),
                    "waiting_sec": (round(max(0.0, time.time() - _since_f), 1)
                                    if _since_f else None),
                    "waiting_since": (datetime.fromtimestamp(_since_f, _BJ_TZ)
                                      .strftime("%Y-%m-%d %H:%M:%S")
                                      if _since_f else None),
                    "reason": _reason, "reason_kind": _reason_kind,
                    "entry": _num(_o.get("entry")), "margin_usdt": _m,
                    "margin_effective": _eff,
                    "required_available": (round(_eff + max(1.0, _eff * 0.04), 4)
                                           if _eff is not None else None)})
        # 低6：waiting_reasons 孤儿清理——只保留当前 waiting
        # 计划的条目（旧口径永不清理，state 无界膨胀且快照
        # reason 可能串到同 id 新计划）。落盘随下一次 save_json。
        _wr_all = self.state.get("waiting_reasons")
        if isinstance(_wr_all, dict) and _orders_error is None:
            _waiting_ids = {x.get("id") for x in waiting_plans}
            for _k in [k for k in _wr_all if k not in _waiting_ids]:
                _wr_all.pop(_k, None)
        applied_seqs = {"feed": self._state_seq("feed_seq"),
                        "commands": self._state_seq("commands_seq"),
                        "watch": self._state_seq("watch_seq")}
        # F37：畸形 placed 条目进快照 placed_bad 明示（manage_
        # placed 清理前可见；清理后 order_errors 留痕）
        placed_bad = []
        for _pi, _pp in enumerate(self.state.get("placed", []) or []):
            if not isinstance(_pp, dict) or not _pp.get("inst") \
                    or not _pp.get("ordId"):
                placed_bad.append({
                    "index": _pi,
                    "plan_id": (_pp.get("plan_id")
                                if isinstance(_pp, dict) else None),
                    "entry": str(_pp)[:160]})
        # v2.0.29：顶层带 halted 远程开关状态，主代理读快照即可确认
        # v2.0.36：顶层加 version（执行器版本号），供远程核对自更新是否落地
        # M5/L6：commands 终局失败进快照——command_errors 流水
        # （含时间/动作）＋ handled_commands_failed 终局映射（覆盖
        # 升级前已失败、流水里还没有的存量），最近 30 条
        _hc = self.state.get("handled_commands") or {}
        _hc_failed = {k: v for k, v in _hc.items()
                      if self._command_note_failed(v)}
        _hc_failed = dict(list(_hc_failed.items())[-30:])
        def _clean(obj, _depth=0):
            # 低6：整帧递归清洗非有限浮点→None，json 不再产出
            # NaN/Infinity 字面量（消费端整帧作废的根源）
            # F34：深度保护——深嵌套/自引用结构超 20 层截断为
            # None，不再 RecursionError 整帧快照失败
            if _depth > 20:
                return None
            if isinstance(obj, float):
                return obj if math.isfinite(obj) else None
            if isinstance(obj, dict):
                return {k: _clean(v, _depth + 1) for k, v in obj.items()}
            if isinstance(obj, (list, tuple)):
                return [_clean(v, _depth + 1) for v in obj]
            return obj
        return _clean({"ts": _bj_now_str(), "version": VERSION,
                "halted": bool(self.state.get("halted")),
                "halted_since": _num(self.state.get("halted_since")),
                "balance": balance, "positions": positions,
                "recent_history": history,
                "active_watches": active_watches, "watch_events": watch_events,
                "applied_seqs": applied_seqs, "waiting_plans": waiting_plans,
                "waiting_plans_error": _orders_error,
                "placed_bad": placed_bad,
                "command_errors": list(self.state.get("command_errors", []))[-30:],
                "handled_commands_failed": _hc_failed,
                "order_errors": list(self.state.get("order_errors", []))[-30:]})

    def _gh_http(self, method, url, token, body_obj=None):
        """GitHub API 请求（快照上报专用）：返回 (status, 解析后的 JSON 或
        None)。HTTP 错误状态码不抛（交调用方按状态分支处理）；传输层错误
        抛 RuntimeError。token 只出现在 Authorization 头，绝不进日志与
        快照内容。"""
        data = json.dumps(body_obj).encode("utf-8") if body_obj is not None else None
        req = urllib.request.Request(url, method=method, data=data)
        req.add_header("Authorization", f"Bearer {token}")
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("User-Agent", BROWSER_UA)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "ignore")
            try:
                return e.code, (json.loads(raw) if raw else None)
            except ValueError:
                return e.code, None
        except (urllib.error.URLError, OSError) as e:
            raise RuntimeError(f"GitHub 请求网络错误 {method}: {e}")

    def _upload_snapshot(self, token):
        """把账户快照 PUT 到喂单仓库的 account_snapshot.json（GitHub
        contents API）：先 GET 取 sha（404 = 文件还不存在、走创建分支），
        再 PUT（带 sha 更新、无 sha 创建）。token 只许碰 _snapshot_url()
        组装的这一个路径（默认 account_snapshot.json，第二实例可配
        account_snapshot_2.json），不得用于仓库内任何其他文件。失败抛错，
        由 _maybe_upload_snapshot 兜底记日志跳过。"""
        snap = self._collect_snapshot()
        if snap["balance"]["total"] is None:
            # v2.0.21：余额没取到（total=None）说明 OKX 侧数据不全，组装出的
            # 是空壳快照——绝不 PUT 覆盖仓库里上一份好快照，只记节流日志跳过本轮
            self._log_throttled("snapempty",
                                "账户快照余额为空（balance.total=None），本轮跳过不上报，防空数据覆盖好快照",
                                minutes=30)
            return
        url = self._snapshot_url()
        _snap_name = url.rsplit("/", 1)[-1]
        status, payload = self._gh_http("GET", url, token)
        sha = None
        if status == 200 and isinstance(payload, dict):
            sha = payload.get("sha")
        elif status != 404:
            raise RuntimeError(f"GitHub 取 {_snap_name} 返回 {status}")
        body = {"message": f"account snapshot {snap['ts']}",
                "content": base64.b64encode(
                    json.dumps(snap, ensure_ascii=False, indent=1,
                               allow_nan=False).encode("utf-8")).decode()}
        if sha:
            body["sha"] = sha
        status, _ = self._gh_http("PUT", url, token, body)
        if status not in (200, 201):
            raise RuntimeError(f"GitHub 写 {_snap_name} 返回 {status}")
        log(f"账户快照已上报：{snap['ts']}（持仓 {len(snap['positions'])} 条、"
            f"历史 {len(snap['recent_history'])} 条）")

    def _find_positions(self, inst):
        """查该标的全部非零持仓行；无持仓返回 []。查询 code 非 0 抛错
        （v2.0.17 F13 口径：空响应不许当“无持仓”用，防误判后重复下平仓单）"""
        r = self.client.request("GET", f"/api/v5/account/positions?instType=SWAP&instId={inst}")
        code = r.get("code")
        if code not in (None, "", "0"):
            raise RuntimeError(f"持仓查询返回 code={code}（{r.get('msg') or '无 msg'}）")
        rows = []
        for p in r.get("data", []):
            if p.get("instId") != inst:
                continue
            try:
                if float(p.get("pos", 0) or 0) != 0:
                    rows.append(p)
            except (TypeError, ValueError):
                continue
        return rows

    def _process_commands(self, cmds, expect_seq=None):
        """逐条执行平仓指令。每条有了确定结果（已平/跳过）即把 id 记入
        state["handled_commands"] 并立刻 save_json 原子落盘（与 placed 同
        标准），防进程中途死掉、状态丢失后把同一条指令重复执行。
        单条执行抛异常（网络/接口错误）→ 不标 handled，下一轮同步重试：
        全平本身幂等（已平则下轮查无持仓跳过），部分平靠 clOrdId 兜底。
        dry_run 只记日志、不执行不落 handled（同 tick 演练口径）；
        recovered_corrupt 在位时不执行（同 F2b 停单口径：状态记忆不可信时
        不动真钱，尤其部分平重复执行会多平）。
        v2.0.29 起兼管 halt/resume 远程开关指令（无 symbol 字段，见
        _exec_halt_command / _exec_resume_command）。"""
        handled = self.state.setdefault("handled_commands", {})
        for c in cmds:
            # F32：执行途中 commands_seq 已被更新的表推进（ntfy
            # 落盘新指令集）→ 本表剩余指令 defer，下一轮按新表
            # 执行（handled 去重保已执行不重复）；旧口径旧表与
            # 新表指令交错执行，halt/resume 顺序可被打乱
            if expect_seq is not None:
                _cur_seq = self._state_seq("commands_seq")
                if _cur_seq is not None and _cur_seq > expect_seq:
                    log(f"commands 已推进到 seq={_cur_seq}（本表 "
                        f"seq={expect_seq}），剩余指令 defer 给新表")
                    return
            # 畸形指令逐条校验、不堵整轮（同 F15 口径）
            if not isinstance(c, dict):
                log(f"跳过畸形平仓指令（不是对象）：{str(c)[:80]}")
                continue
            cid = c.get("id")
            # v2.0.29：halt/resume 无 symbol 字段，在 id+symbol 校验前
            # 先分流（只要求 id）；其余口径（去重、dry_run 不执行、
            # recovered_corrupt 不执行）与 close/cancel 完全一致
            if c.get("action") in ("halt", "resume", "cancel_watch"):
                if not cid:
                    log(f"跳过畸形指令（action={c.get('action')}）：缺 id")
                    continue
            elif not cid or not c.get("symbol"):
                log(f"跳过畸形平仓指令 {cid or '（无 id）'}：缺 id/symbol")
                continue
            if cid in handled:
                continue
            if self.client.dry_run:
                self._log_throttled("cmddry", f"演练模式：平仓指令 {cid} 不执行、不落状态", minutes=30)
                continue
            if self.state.get("recovered_corrupt"):
                self._log_throttled("cmdrc", "状态文件曾损坏（recovered_corrupt），平仓指令暂不执行，等待人工处理", minutes=30)
                return
            _tm = self._target_mismatch(c)
            if _tm:
                log(f"跳过指令 {cid}：{_tm}，标记已处理")
                handled[cid] = "skipped_target"
                save_json(STATE_PATH, self.state)
                continue
            try:
                if c.get("action") == "halt":
                    note = self._exec_halt_command(c)
                elif c.get("action") == "resume":
                    note = self._exec_resume_command(c)
                elif c.get("action") == "cancel_watch":
                    note = self._exec_cancel_watch_command(c)
                elif c.get("action") == "cancel":
                    note = self._exec_cancel_command(c)
                elif c.get("action") == "split_tp":
                    note = self._exec_split_tp_command(c)
                elif c.get("action") == "relayout_tp":
                    note = self._exec_relayout_tp_command(c)
                elif c.get("action") == "adopt_protect":
                    note = self._exec_adopt_protect_command(c)
                else:
                    note = self._exec_close_command(c)
            except Exception as e:
                # L6：执行异常（下轮重试、非终局）也记 command_errors
                # 可见化，同 id 同因去重防刷
                self._record_command_error(cid, c.get("action"),
                                           f"exception（重试中）：{type(e).__name__}: {e}")
                self._log_throttled(f"cmderr:{cid}", f"平仓指令 {cid} 执行出错：{e}（下一轮重试）", minutes=5)
                if not self.client.dry_run:
                    save_json(STATE_PATH, self.state)
                continue
            handled[cid] = note
            # L6：终局失败（*_failed/skipped_*）记 command_errors 进
            # 快照——旧口径只进 handled_commands、主代理不可见
            if self._command_note_failed(note):
                self._record_command_error(cid, c.get("action"), note)
            save_json(STATE_PATH, self.state)

    def _exec_close_command(self, c):
        """执行一条平仓指令，返回 handled 备注。抛异常 = 本轮失败（调用方
        不标 handled、下轮重试）。指令：{"id", "action": "close", "symbol",
        "fraction"（可选，默认 1.0，范围 (0,1]）}"""
        cid = c["id"]
        if c.get("action") != "close":
            log(f"跳过平仓指令 {cid}：action={c.get('action')!r} 不认识（只认 close），标记已处理")
            return "skipped_action"
        try:
            frac = float(c.get("fraction", 1.0))
        except (TypeError, ValueError):
            frac = None
        if frac is None or not (0 < frac <= 1):
            log(f"跳过平仓指令 {cid}：fraction={c.get('fraction')!r} 非法（须在 (0,1]），标记已处理")
            return "skipped_bad_fraction"
        inst = to_inst_id(str(c["symbol"]))
        rows = self._find_positions(inst)
        if not rows:
            log(f"平仓指令 {cid}：{inst} 无持仓，跳过（标记已处理）")
            return "skipped_no_position"
        if frac >= 1.0:
            # 全平：逐个持仓行各发一次 close-position（双向持仓多空两侧都在
            # 时逐侧平）；任一行 code 非 0 抛错、不标 handled，下轮重试时
            # 已平掉的行查无持仓自然跳过，未平的行再平
            for p in rows:
                r = self.client.close_position(inst, p.get("posSide", "net"))
                if not (isinstance(r, dict) and r.get("code") == "0"):
                    raise RuntimeError(f"close-position 返回异常：{json.dumps(r, ensure_ascii=False)[:200]}")
                log(f"已全平 {cid}：{inst} posSide={p.get('posSide', 'net')} "
                    f"原持仓 {p.get('pos')} 张（close-position 已发出、code=0）")
            return "closed_full"
        # 部分平：取张数最大的持仓行，按 lotSz 向下取整算平仓张数，
        # 下 reduce-only 市价单（只减仓不开仓）
        p = max(rows, key=lambda x: abs(float(x.get("pos") or 0)))
        info = self.client.instrument(inst)
        lot = float(info["lotSz"]); min_sz = float(info["minSz"])
        total = abs(float(p.get("pos") or 0))
        close_sz = round_step(total * frac, lot)
        if close_sz < min_sz or close_sz <= 0:
            log(f"跳过平仓指令 {cid}：{inst} 持仓 {total} 张 × {frac} 向下取整 {close_sz} 张 "
                f"< 最小 {min_sz} 张，标记已处理")
            return "skipped_sz_too_small"
        pos_side = p.get("posSide", "net")
        direction = pos_side
        if direction not in ("long", "short"):
            direction = "long" if float(p.get("pos") or 0) > 0 else "short"
        body = {
            "instId": inst, "tdMode": "isolated",
            "side": "sell" if direction == "long" else "buy",
            "posSide": pos_side,
            "ordType": "market", "sz": fmt_sz(close_sz),
            "reduceOnly": True,
            # clOrdId 由指令 id 派生、只许字母数字（OKX 51000 口径，同 _clordid_for）
            "clOrdId": re.sub(r"[^A-Za-z0-9]", "", str(cid))[:32],
        }
        r = self.client.place_order(body)
        d = (r.get("data") or [{}])[0] if isinstance(r, dict) else {}
        if isinstance(r, dict) and r.get("code") == "0" and d.get("ordId"):
            log(f"已部分平 {cid}：{inst} {direction} 平 {close_sz}/{total} 张"
                f"（fraction={frac}）ordId={d['ordId']}")
            return "closed_partial"
        raise RuntimeError(f"部分平下单被拒：{json.dumps(r, ensure_ascii=False)[:200]}")

    def _exec_cancel_watch_command(self, c):
        """远程撤线（v2.0.31）：{"id", "action": "cancel_watch",
        "watch_id"}——把该 watch 从活动列表摘除并记终局 canceled
        （watch_done 在位，落盘文件残留同 id 不复活）；不在活动列表
        返回 skipped_no_watch（幂等）。状态落盘沿用 _process_commands
        的既有 save 时机，本方法不另存。"""
        wid = c.get("watch_id")
        if not wid:
            log(f"跳过撤线指令 {c.get('id')}：缺 watch_id，标记已处理")
            return "skipped_no_watch_id"
        for w in list(self.state.get("watches", [])):
            if w.get("id") == wid:
                self._watch_finish(w, "canceled", f"远程撤线指令 {c.get('id')}")
                return "watch_canceled"
        log(f"撤线指令 {c.get('id')}：watch {wid} 不在活动列表，跳过（标记已处理）")
        return "skipped_no_watch"

    def _exec_cancel_command(self, c):
        """执行一条撤单指令（v2.0.27），返回 handled 备注。抛异常 = 本轮
        失败（调用方不标 handled、下轮重试）。指令：{"id", "action":
        "cancel", "plan_id", "symbol"}——撤该计划尚未成交的限价入场单、
        释放被占资金（结构已坏时主代理提前撤，不必等 4 小时超时）。
        成功口径与 manage_placed 超时撤单一致（code=0 且
        data[0].sCode=0）；撤前先查 accFillSz（取不到按 0）：部分成交
        的条目保留 placed，下一轮 manage_placed 按 canceled 分支把
        已成交部分转 watching（复用 F14a 切分逻辑）；零成交的条目
        当场摘除。缺 plan_id/无在挂单返回跳过备注（已处理、幂等）。
        v2.0.28：撤前先判订单 state——filled 不撤、保留条目交
        manage_placed 转 watching、备注 already_filled；
        canceled/mmp_canceled 不撤（零成交当场摘除、部分成交保留
        条目）；仅 live/partially_filled 或查不到 state 时才真撤，
        避免对已成交/已取消的单强撤必失败、指令永久重试。
        状态落盘沿用 _process_commands 的既有 save 时机，本方法不另存。"""
        cid = c["id"]
        plan_id = c.get("plan_id")
        if not plan_id:
            log(f"跳过撤单指令 {cid}：缺 plan_id，标记已处理")
            return "skipped_no_plan_id"
        targets = [p for p in self.state.get("placed", [])
                   if p.get("plan_id") == plan_id]
        if not targets:
            # v2.0.47②：无在挂单 ≠ 已撤——按计划真实状态如实回报，
            # 绝不假报「已处理/已撤」让主代理误判资金已释放
            _handled = self.state.get("handled", {})
            if plan_id in _handled:
                log(f"撤单指令 {cid}：计划 {plan_id} 已处理完毕"
                    f"（handled={_handled[plan_id]}），无在挂单可撤")
                return f"skipped_already_handled:{_handled[plan_id]}"
            for _w in list(self.state.get("watches", [])):
                if _w.get("id") == plan_id:
                    self._watch_finish(_w, "canceled", f"远程撤单指令 {cid}（未触发）")
                    _handled[plan_id] = "cancelled_watch_not_fired"
                    log(f"撤单指令 {cid}：计划 {plan_id} 是未触发 watch，已撤线、不会下单")
                    return "cancelled_watch_not_fired"
            try:
                _orders = load_json(ORDERS_PATH, [])
            except Exception:
                _orders = []
            if isinstance(_orders, list) and any(
                    isinstance(_o, dict) and _o.get("id") == plan_id
                    for _o in _orders):
                # 等待中计划（等资金/halted 等）：写 handled 封死后续补下，
                # 否则 cancel 标 handled 后计划仍会在资金释放时被下掉
                _handled[plan_id] = "cancelled_waiting"
                log(f"撤单指令 {cid}：计划 {plan_id} 尚未下单（等待中），"
                    f"已封死后续执行、不会补下")
                return "cancelled_waiting_not_placed"
            log(f"撤单指令 {cid}：计划 {plan_id} 无在挂单、非等待中、"
                f"非 watch、未 handled——未知计划，未撤任何单")
            return "skipped_unknown_plan_not_placed"
        kept_partial = False
        all_filled = True
        for p in targets:
            st = self.client.order_status(p["inst"], p["ordId"])
            try:
                filled = float((st or {}).get("accFillSz") or 0)
            except (TypeError, ValueError):
                filled = 0
            ostate = (st or {}).get("state")
            # v2.0.28：先判订单状态再决定是否真撤——已成交/已被撤的单
            # 强撤必然 sCode 非 0，旧版会抛错致指令永远标不了 handled、
            # 每轮同步反复重试报错
            if ostate == "filled":
                log(f"撤单指令 {cid}：{plan_id}（{p.get('leg')}）订单已成交，"
                    f"无需撤单，保留 placed 交下一轮 manage_placed 转 watching")
                continue
            all_filled = False
            if ostate in ("canceled", "mmp_canceled"):
                if filled > 0:
                    kept_partial = True
                    log(f"撤单指令 {cid}：{plan_id}（{p.get('leg')}）订单已取消"
                        f"且部分成交 {filled} 张，保留 placed 交下一轮 "
                        f"manage_placed 按 canceled 分支转 watching")
                else:
                    self.state["placed"] = [x for x in self.state.get("placed", [])
                                            if x is not p]
                    log(f"撤单指令 {cid}：{plan_id}（{p.get('leg')}）订单已取消"
                        f"且零成交，摘除跟踪")
                continue
            cr = self.client.cancel_order(p["inst"], p["ordId"])
            if not (isinstance(cr, dict) and cr.get("code") == "0"
                    and (cr.get("data") or [{}])[0].get("sCode") == "0"):
                raise RuntimeError(
                    f"撤单 {plan_id}（{p.get('leg')}）未成功："
                    f"{json.dumps(cr, ensure_ascii=False)[:200]}")
            if filled > 0:
                kept_partial = True
                log(f"已撤单 {cid}：{plan_id}（{p.get('leg')}）已部分成交 "
                    f"{filled} 张，部分成交保留跟踪（保留 placed，下一轮 "
                    f"manage_placed 把已成交部分转仓位跟踪）")
            else:
                self.state["placed"] = [x for x in self.state.get("placed", [])
                                        if x is not p]
                log(f"已撤单 {cid}：{plan_id}（{p.get('leg')}）未成交挂单已撤销，摘除跟踪")
        if all_filled:
            return "already_filled"
        return "cancelled_partial_kept" if kept_partial else "cancelled"


    @staticmethod
    def _cancel_algos_ok(resp):
        """cancel-algos 响应是否全撤成功：code=0 且 data 非空且
        全部行 sCode=0（中11：旧口径回滚不查返回值、主撤只查
        data[0]，多行时第二行失败被漏判）。"""
        if not isinstance(resp, dict) or resp.get("code") != "0":
            return False
        rows = resp.get("data")
        return isinstance(rows, list) and bool(rows) and all(
            isinstance(r, dict) and r.get("sCode") == "0" for r in rows)

    def _rollback_cancel_algos(self, cid, label, inst, algo_ids):
        """中11：回滚撤单逐条判 code＋全部 sCode；失败/异常记
        order_errors 告警孤儿 algo（旧口径不查返回值，孤儿单留
        盘口且无日志无快照痕）。返回是否全部撤净。"""
        ok_all = True
        for aid in algo_ids:
            try:
                cr = self.client.cancel_algos(inst, [aid])
            except Exception as e:
                ok_all = False
                log(f"{label} {cid}：回滚撤 algo {aid} 异常：{e}（须人工核查盘口）")
                self._record_order_error(
                    cid, f"{label}回滚撤单异常：algo {aid} 未撤净"
                         f"（{type(e).__name__}: {e}），孤儿 algo 可能留盘口须人工核查",
                    kind="rollback_cancel_failed")
                continue
            if not self._cancel_algos_ok(cr):
                ok_all = False
                log(f"{label} {cid}：回滚撤 algo {aid} 未成功"
                    f"（{json.dumps(cr, ensure_ascii=False)[:200]}，须人工核查盘口）")
                self._record_order_error(
                    cid, f"{label}回滚撤单未成功：algo {aid} 未撤净"
                         f"（{json.dumps(cr, ensure_ascii=False)[:160]}），"
                         f"孤儿 algo 可能留盘口须人工核查",
                    kind="rollback_cancel_failed")
        return ok_all

    def _exec_split_tp_command(self, c):
        """执行一条存量仓补二段止盈指令（v2.0.36），返回 handled 备注。
        指令：{"id", "action": "split_tp", "symbol", "tp2"}——把存量仓
        的双价 OCO algo（止损＋TP1，全仓）改造成 v2.0.33 分段布局：
        SL-only 全仓＋TP1-only 25%＋TP2-only 余 75%，并给 watching 记录
        补 split_tp 字段，使 _sync_split_sl_sz 与分段保本路径生效。
        安全顺序：先挂三张新 algo → 再撤旧 OCO → 最后更新 watching 记录。
        任一挂单被拒：立即撤掉本轮已挂的新 algo 回滚，旧 OCO 保留、
        watching 不动，备注 split_tp_failed（已处理、不记成功；主代理
        换新 id 重发重试）。撤旧 OCO 失败：大声记日志、watching 不更新，
        备注 cancel_old_failed（便于换新 id 重发：重入时已存在的目标
        algo 跳过挂单、直接走撤旧＋更新记录）。tp2 必须在 TP1 外侧
        （空单 tp2 < tp1、多单 tp2 > tp1），否则拒绝、零改动。
        无 watching 记录／无仓位／找不到旧 OCO／张数拆不开二段时同样
        拒绝记日志。旧 OCO 认领复用 _find_algo 的 legacy 双价路径
        （posSide＋张数＋sl_px/tp_px 两价全对）；v2.0.37 补 algo_id 锚点
        回退：保本移位后记录 sl_px 过期、双价认领对不上时，若记录缓存的
        algo_id 在盘口且 tpTriggerPx／张数／posSide 与记录一致，即接受
        为旧 OCO（其 slTriggerPx 即盘口实际止损价）；无缓存或任一不符
        仍拒绝。新三单的止损／TP1 价以旧 OCO 的实际触发价为准（不信任
        watching 字段的过期值）。
        抛异常 = 本轮失败（调用方不标 handled、下轮重试），只用于传输层
        错误等未定结果；API 层拒绝走上述失败备注。"""
        cid = c["id"]
        try:
            tp2 = float(c.get("tp2"))
        except (TypeError, ValueError):
            log(f"跳过补二段止盈指令 {cid}：tp2={c.get('tp2')!r} 非法，标记已处理")
            return "skipped_bad_tp2"
        inst = to_inst_id(str(c["symbol"]))
        rows = self._find_positions(inst)
        if not rows:
            log(f"补二段止盈指令 {cid}：{inst} 无持仓，跳过（标记已处理）")
            return "skipped_no_position"
        # 同标的双向持仓时只补张数最大的一侧（另一侧须另发指令）
        p = max(rows, key=lambda x: abs(float(x.get("pos") or 0)))
        try:
            total = abs(float(p.get("pos") or 0))
        except (TypeError, ValueError):
            total = 0
        if total <= 0:
            log(f"补二段止盈指令 {cid}：{inst} 持仓张数为 0，跳过（标记已处理）")
            return "skipped_no_position"
        pos_side = p.get("posSide", "net")
        direction = pos_side if pos_side in ("long", "short") else \
            ("long" if float(p.get("pos") or 0) > 0 else "short")
        w = None
        for x in self.state.get("watching", []):
            if x.get("inst") != inst:
                continue
            if x.get("pos_side") == pos_side or x.get("direction") == direction:
                w = x
                break
        if w is None:
            log(f"补二段止盈指令 {cid}：{inst} {direction} 无 watching 记录，跳过（标记已处理）")
            return "skipped_no_watching"
        if w.get("split_tp"):
            log(f"补二段止盈指令 {cid}：{inst} 已是分段仓（split_tp 在位），幂等跳过")
            return "already_split"
        # 待生效 algo 查一次复用：接口失败抛错（调用方不标 handled、下轮重试），
        # 查到列表后 legacy 认领与幂等比对都用同一份，不再重复查询
        algos = self.client.pending_algos(inst)
        old_aid = self._find_algo(w, set(), algos)
        if not old_aid:
            # v2.0.37：保本移位后记录 sl_px 过期（盘口止损已改到入场价），
            # 双价认领对不上——回退到保本移位时缓存的 algo_id 锚点：该 algo
            # 须在盘口、双价齐全（sl＋tp 触发价皆有）、tpTriggerPx 与记录
            # tp_px 一致、张数与记录 sz 一致、posSide 一致，才接受为旧 OCO；
            # 无缓存或任一不符仍拒绝，防认错别仓的单
            _cached = w.get("algo_id")
            if _cached:
                for a in algos:
                    if a.get("algoId") != _cached:
                        continue
                    if a.get("state") not in (None, "", "live"):
                        break
                    if not a.get("slTriggerPx") or not a.get("tpTriggerPx"):
                        break
                    if a.get("posSide") not in (None, "", w.get("pos_side"), "net"):
                        break
                    try:
                        _sz_ok = abs(float(a.get("sz") or 0) - float(w.get("sz") or 0)) <= 1e-9
                    except (TypeError, ValueError):
                        _sz_ok = False
                    if not _sz_ok:
                        break
                    if px_eq(a.get("tpTriggerPx"), w.get("tp_px")):  # v2.0.47①
                        old_aid = _cached
                        log(f"补二段止盈指令 {cid}：{inst} 双价认领未对上（保本已移位、"
                            f"记录 sl_px 过期），改用缓存 algo_id {_cached} 锚定旧 OCO")
                    break
        if not old_aid:
            log(f"补二段止盈指令 {cid}：{inst} 找不到该仓的双价 OCO algo（两价未全对或已不在盘口），"
                f"跳过（标记已处理）")
            return "skipped_no_legacy_algo"
        old = None
        for a in algos:
            if a.get("algoId") == old_aid:
                old = a
                break
        if old is None:
            log(f"补二段止盈指令 {cid}：{inst} 旧 OCO algo {old_aid} 不在查询结果中，跳过（标记已处理）")
            return "skipped_no_legacy_algo"
        try:
            sl_px = float(old.get("slTriggerPx") or 0)
            tp1_px = float(old.get("tpTriggerPx") or 0)
        except (TypeError, ValueError):
            sl_px = tp1_px = 0
        if sl_px <= 0 or tp1_px <= 0:
            log(f"补二段止盈指令 {cid}：{inst} 旧 OCO 触发价缺失（sl={old.get('slTriggerPx')!r} "
                f"tp={old.get('tpTriggerPx')!r}），跳过（标记已处理）")
            return "skipped_bad_legacy_algo"
        is_long = direction == "long"
        if is_long and not tp2 > tp1_px:
            log(f"跳过补二段止盈指令 {cid}：多单 tp2={tp2} 不在 TP1 {tp1_px} 外侧，零改动")
            return "skipped_bad_tp2"
        if not is_long and not tp2 < tp1_px:
            log(f"跳过补二段止盈指令 {cid}：空单 tp2={tp2} 不在 TP1 {tp1_px} 外侧，零改动")
            return "skipped_bad_tp2"
        info = self.client.instrument(inst)
        lot = float(info["lotSz"]); min_sz = float(info["minSz"]); tick = float(info["tickSz"])
        tp1_sz, tp2_sz = split_tp_sizes(total, lot, min_sz)
        if tp2_sz <= 0:
            log(f"跳过补二段止盈指令 {cid}：{inst} {total:g} 张拆不开二段"
                f"（TP2 余仓不足 minSz {min_sz:g}），零改动")
            return "skipped_cannot_split"
        sl_px_str = fmt_px(sl_px, tick)
        tp1_px_str = fmt_px(tp1_px, tick)
        tp2_px_str = fmt_px(tp2, tick)
        # 注意：这是平仓方向（与 place_plan 的入场 side 相反）——多仓平仓卖、空仓平仓买
        side = "sell" if is_long else "buy"

        def _existing(kind, px_str, sz):
            """已在盘口的目标 algo（价＋张数一致）：SL-only 认纯止损单、
            TP-only 认纯止盈单；旧 OCO 双价单天然被排除（两价皆有）。"""
            for a in algos:
                if a.get("state") not in (None, "", "live"):
                    continue
                if a.get("posSide") not in (None, "", pos_side, "net"):
                    continue
                try:
                    if abs(float(a.get("sz") or 0) - sz) > 1e-9:
                        continue
                except (TypeError, ValueError):
                    continue
                if kind == "sl":
                    if not a.get("tpTriggerPx") and px_eq(a.get("slTriggerPx"), px_str):
                        return a.get("algoId")
                else:
                    if not a.get("slTriggerPx") and px_eq(a.get("tpTriggerPx"), px_str):
                        return a.get("algoId")
            return None

        targets = [
            ("sl", sl_px_str, total,
             {"slTriggerPx": sl_px_str, "slOrdPx": "-1", "slTriggerPxType": "mark"}),
            ("tp1", tp1_px_str, tp1_sz,
             {"tpTriggerPx": tp1_px_str, "tpOrdPx": "-1", "tpTriggerPxType": "mark"}),
            ("tp2", tp2_px_str, tp2_sz,
             {"tpTriggerPx": tp2_px_str, "tpOrdPx": "-1", "tpTriggerPxType": "mark"}),
        ]
        placed_ids = {}
        existing_ids = {}
        for kind, px_str, sz, trig in targets:
            aid = _existing(kind, px_str, sz)
            if aid:
                existing_ids[kind] = aid
                continue
            body = {"instId": inst, "tdMode": "isolated", "side": side,
                    "posSide": pos_side, "ordType": "conditional",
                    "sz": fmt_sz(sz), "reduceOnly": True}
            body.update(trig)
            r = self.client.place_algo_order(body)
            d = (r.get("data") or [{}])[0] if isinstance(r, dict) else {}
            if not (isinstance(r, dict) and r.get("code") == "0"
                    and d.get("sCode") == "0" and d.get("algoId")):
                # 回滚：撤掉本轮已挂的新 algo，旧 OCO 保留，watching 不动
                # 中11：逐条判 sCode，失败进 order_errors
                _rb_ok = self._rollback_cancel_algos(
                    cid, "补二段止盈", inst, list(placed_ids.values()))
                log(f"补二段止盈指令 {cid}：挂 {kind} 单被拒"
                    f"（{json.dumps(r, ensure_ascii=False)[:200]}），"
                    f"{'已回滚本轮新挂单' if _rb_ok else '回滚未撤净、孤儿 algo 须人工核查盘口'}、"
                    f"旧 OCO 保留，标记失败")
                return "split_tp_failed"
            placed_ids[kind] = d["algoId"]
            log(f"补二段止盈 {cid}：已挂 {kind} algo（{px_str} × {sz:g} 张，algoId={d['algoId']}）")
        # 撤旧 OCO：失败不更新 watching（便于换新 id 重发；新三单已在盘口，重入跳过挂单）
        cr = self.client.cancel_algos(inst, [old_aid])
        if not self._cancel_algos_ok(cr):
            log(f"补二段止盈指令 {cid}：撤旧 OCO algo {old_aid} 未成功"
                f"（{json.dumps(cr, ensure_ascii=False)[:200]}），watching 记录未更新——"
                f"换新 id 重发重试（新三单已在盘口，幂等跳过挂单）")
            return "cancel_old_failed"
        sl_aid = placed_ids.get("sl") or existing_ids.get("sl")
        w["split_tp"] = True
        w["tp1_sz"] = fmt_sz(tp1_sz)
        w["tp2_sz"] = fmt_sz(tp2_sz)
        w["tp2_px"] = tp2_px_str
        w["sl_sz"] = fmt_sz(total)
        w["sl_px"] = sl_px_str
        w["tp_px"] = tp1_px_str
        if sl_aid:
            w["algo_id"] = sl_aid
        log(f"补二段止盈 {cid}：{inst} {direction} 已改分段布局（SL {total:g} 张 @ {sl_px_str}／"
            f"TP1 {tp1_sz:g} 张 @ {tp1_px_str}／TP2 {tp2_sz:g} 张 @ {tp2_px_str}），旧 OCO 已撤")
        return "split_tp_done"

    def _exec_adopt_protect_command(self, c):
        """v2.0.57：给无保护单的手动仓补挂止盈止损并接管跟踪。
        指令 {"id","action":"adopt_protect","symbol","stop","tp1","tp2"}：
        SL 全仓＋TP1 25%＋TP2 75%（reduceOnly/mark 触发），成功后建
        watching 记录（split_tp 口径，保本移位照常）。已有任一待生效
        algo 保护单即拒绝（防双挂）；价位方向不合法拒绝；挂单任一被拒
        回滚本轮已挂单。抛异常=未定结果，下轮重试。"""
        cid = c["id"]
        try:
            stop = float(c.get("stop")); tp1 = float(c.get("tp1")); tp2 = float(c.get("tp2"))
        except (TypeError, ValueError):
            log(f"跳过补保护单指令 {cid}：stop/tp1/tp2 非法，标记已处理")
            return "skipped_bad_prices"
        inst = to_inst_id(str(c["symbol"]))
        rows = self._find_positions(inst)
        if not rows:
            log(f"补保护单指令 {cid}：{inst} 无持仓，跳过（标记已处理）")
            return "skipped_no_position"
        p = max(rows, key=lambda x: abs(float(x.get("pos") or 0)))
        total = abs(float(p.get("pos") or 0))
        entry = float(p.get("avgPx") or 0)
        if total <= 0 or entry <= 0:
            return "skipped_no_position"
        pos_side = p.get("posSide", "net")
        direction = pos_side if pos_side in ("long", "short") else \
            ("long" if float(p.get("pos") or 0) > 0 else "short")
        is_long = direction == "long"
        ok = (stop < entry < tp1 < tp2) if is_long else (stop > entry > tp1 > tp2)
        if not ok:
            log(f"跳过补保护单指令 {cid}：{inst} {direction} 价位方向不合法"
                f"（entry={entry} stop={stop} tp1={tp1} tp2={tp2}），零改动")
            return "skipped_bad_prices"
        algos = self.client.pending_algos(inst)
        live = [a for a in algos if a.get("state") in (None, "", "live")
                and (a.get("slTriggerPx") or a.get("tpTriggerPx"))]
        if live:
            log(f"补保护单指令 {cid}：{inst} 已有 {len(live)} 张 algo 保护单，拒绝双挂")
            return "skipped_already_protected"
        info = self.client.instrument(inst)
        lot = float(info["lotSz"]); min_sz = float(info["minSz"]); tick = float(info["tickSz"])
        tp1_sz, tp2_sz = split_tp_sizes(total, lot, min_sz)
        if tp2_sz <= 0:
            tp1_sz, tp2_sz = total, 0
        side = "sell" if is_long else "buy"
        targets = [("sl", fmt_px(stop, tick), total,
                    {"slTriggerPx": fmt_px(stop, tick), "slOrdPx": "-1", "slTriggerPxType": "mark"}),
                   ("tp1", fmt_px(tp1, tick), tp1_sz,
                    {"tpTriggerPx": fmt_px(tp1, tick), "tpOrdPx": "-1", "tpTriggerPxType": "mark"})]
        if tp2_sz > 0:
            targets.append(("tp2", fmt_px(tp2, tick), tp2_sz,
                            {"tpTriggerPx": fmt_px(tp2, tick), "tpOrdPx": "-1", "tpTriggerPxType": "mark"}))
        placed = {}
        for kind, px_str, sz, trig in targets:
            body = {"instId": inst, "tdMode": "isolated", "side": side,
                    "posSide": pos_side, "ordType": "conditional",
                    "sz": fmt_sz(sz), "reduceOnly": True}
            body.update(trig)
            r = self.client.place_algo_order(body)
            d = (r.get("data") or [{}])[0] if isinstance(r, dict) else {}
            if not (isinstance(r, dict) and r.get("code") == "0"
                    and d.get("sCode") == "0" and d.get("algoId")):
                _rb_ok = self._rollback_cancel_algos(
                    cid, "补保护单", inst, list(placed.values()))
                log(f"补保护单指令 {cid}：挂 {kind} 被拒"
                    f"（{json.dumps(r, ensure_ascii=False)[:200]}），"
                    f"{'已回滚' if _rb_ok else '回滚未撤净、孤儿 algo 须人工核查盘口'}")
                return "adopt_protect_failed"
            placed[kind] = d["algoId"]
            log(f"补保护单 {cid}：已挂 {kind} algo（{px_str} × {sz:g} 张，algoId={d['algoId']}）")
        rec = {"plan_id": cid, "inst": inst, "pos_side": pos_side,
               "risk": None, "entry": entry, "stop": stop, "take_profit": tp1,
               "direction": direction, "sz": fmt_sz(total),
               "sl_px": fmt_px(stop, tick), "tp_px": fmt_px(tp1, tick),
               "split_tp": True, "tp1_sz": fmt_sz(tp1_sz), "tp2_sz": fmt_sz(tp2_sz),
               "tp2_px": fmt_px(tp2, tick), "sl_sz": fmt_sz(total),
               "be_trigger_r": 1.0, "lock_r": 0, "lock_sz": "0", "lock_px": None,
               "algo_id": placed.get("sl")}
        self._watch(rec)
        log(f"补保护单 {cid}：{inst} {direction} 已接管（SL {total:g}张@{fmt_px(stop,tick)}／"
            f"TP1 {tp1_sz:g}张@{fmt_px(tp1,tick)}／TP2 {tp2_sz:g}张@{fmt_px(tp2,tick)}）")
        return "adopt_protect_done"

    def _exec_relayout_tp_command(self, c):
        """v2.0.50：在场仓按新出场口径重设（用户令「在场单按新规重设」）。
        指令 {"id","action":"relayout_tp","symbol"}：认领该仓 algo 单，
        SL 全仓保留不动；先挂新 TP2（总张数−TP1 张数，reduceOnly/mark），
        再撤锁利单（watching lock_px 对应）与旧 TP2，最后更新 watching
        （lock_sz="0"/lock_px=None/lock_r=0/tp2_sz 新值）。挂新 TP2 被拒或
        撤旧失败：回滚本轮新挂单、watching 不动、备注 relayout_failed，
        SL 全程不动、不留裸仓。无锁利单且 TP2 已是余仓张数 → 幂等
        already_relayout。认领按 watching 记录价 px_eq 数值比对。"""
        cid = c["id"]
        inst = to_inst_id(str(c["symbol"]))
        rows = self._find_positions(inst)
        if not rows:
            log(f"重设出场指令 {cid}：{inst} 无持仓，跳过（标记已处理）")
            return "skipped_no_position"
        p = max(rows, key=lambda x: abs(float(x.get("pos") or 0)))
        total = abs(float(p.get("pos") or 0))
        if total <= 0:
            return "skipped_no_position"
        pos_side = p.get("posSide", "net")
        direction = pos_side if pos_side in ("long", "short") else \
            ("long" if float(p.get("pos") or 0) > 0 else "short")
        w = None
        for x in self.state.get("watching", []):
            if x.get("inst") == inst and (x.get("pos_side") == pos_side
                                          or x.get("direction") == direction):
                w = x; break
        if w is None:
            log(f"重设出场指令 {cid}：{inst} 无 watching 记录，跳过")
            return "skipped_no_watching"
        algos = self.client.pending_algos(inst)
        def _live(a):
            return a.get("state") in (None, "", "live") and \
                a.get("posSide") in (None, "", pos_side, "net")
        sl = [a for a in algos if _live(a) and a.get("slTriggerPx") and not a.get("tpTriggerPx")]
        tps = [a for a in algos if _live(a) and a.get("tpTriggerPx") and not a.get("slTriggerPx")]
        if not sl:
            log(f"重设出场指令 {cid}：{inst} 找不到 SL 单，拒绝零改动")
            return "relayout_failed"
        lock_a = next((a for a in tps if w.get("lock_px") and px_eq(a.get("tpTriggerPx"), w["lock_px"])), None)
        tp1_a = next((a for a in tps if px_eq(a.get("tpTriggerPx"), w.get("tp_px"))), None)
        tp2_a = next((a for a in tps if w.get("tp2_px") and px_eq(a.get("tpTriggerPx"), w["tp2_px"])), None)
        if tp1_a is None or tp2_a is None:
            log(f"重设出场指令 {cid}：{inst} TP1/TP2 单认领不全"
                f"（tp1={bool(tp1_a)} tp2={bool(tp2_a)}），拒绝零改动")
            return "relayout_failed"
        tp1_sz = float(tp1_a.get("sz") or 0)
        new_tp2_sz = total - tp1_sz
        if new_tp2_sz <= 0:
            log(f"重设出场指令 {cid}：{inst} 余仓张数 {new_tp2_sz:g} 非正，拒绝")
            return "relayout_failed"
        if lock_a is None and abs(float(tp2_a.get("sz") or 0) - new_tp2_sz) <= 1e-9:
            w["lock_sz"] = "0"; w["lock_px"] = None; w["lock_r"] = 0
            w["tp2_sz"] = fmt_sz(new_tp2_sz)
            log(f"重设出场指令 {cid}：{inst} 已是新口径，幂等跳过")
            return "already_relayout"
        info = self.client.instrument(inst)
        tick = float(info["tickSz"])
        tp2_px_str = fmt_px(float(w["tp2_px"]), tick)
        side = "sell" if direction == "long" else "buy"
        # 若新 TP2 已在盘口（上轮撤旧失败重入），不重复挂
        existing_new = None
        if abs(float(tp2_a.get("sz") or 0) - new_tp2_sz) <= 1e-9:
            existing_new = tp2_a
        placed_id = None
        if existing_new is None:
            body = {"instId": inst, "tdMode": "isolated", "side": side,
                    "posSide": pos_side, "ordType": "conditional",
                    "sz": fmt_sz(new_tp2_sz), "reduceOnly": True,
                    "tpTriggerPx": tp2_px_str, "tpOrdPx": "-1",
                    "tpTriggerPxType": "mark"}
            r = self.client.place_algo_order(body)
            d = (r.get("data") or [{}])[0] if isinstance(r, dict) else {}
            if not (isinstance(r, dict) and r.get("code") == "0"
                    and d.get("sCode") == "0" and d.get("algoId")):
                log(f"重设出场指令 {cid}：挂新 TP2 被拒"
                    f"（{json.dumps(r, ensure_ascii=False)[:200]}），零改动标记失败")
                return "relayout_failed"
            placed_id = d["algoId"]
            log(f"重设出场 {cid}：已挂新 TP2（{tp2_px_str} × {new_tp2_sz:g} 张）")
        cancel_ids = [a["algoId"] for a in (lock_a, tp2_a)
                      if a is not None and a is not existing_new]
        if cancel_ids:
            cr = self.client.cancel_algos(inst, cancel_ids)
            if not self._cancel_algos_ok(cr):
                _rb_ok = True
                if placed_id:
                    _rb_ok = self._rollback_cancel_algos(
                        cid, "重设出场", inst, [placed_id])
                log(f"重设出场指令 {cid}：撤锁利/旧 TP2 未成功"
                    f"（{json.dumps(cr, ensure_ascii=False)[:200]}），"
                    f"{'已回滚' if _rb_ok else '回滚未撤净、孤儿 algo 须人工核查盘口'}、watching 不动")
                return "relayout_failed"
        w["lock_sz"] = "0"; w["lock_px"] = None; w["lock_r"] = 0
        w["tp2_sz"] = fmt_sz(new_tp2_sz); w["tp1_sz"] = fmt_sz(tp1_sz)
        log(f"重设出场 {cid}：{inst} {direction} 已按新规重设（SL 不动／"
            f"TP1 {tp1_sz:g} 张／TP2 {new_tp2_sz:g} 张 @ {tp2_px_str}，锁利单已撤）")
        return "relayout_done"

    def _exec_halt_command(self, c):
        """执行一条远程暂停指令（v2.0.29），返回 handled 备注 "halted"。
        指令：{"id", "action": "halt"}（无 symbol）。语义：先置
        state["halted"]=True 并立即 save_json 落盘（标志落盘为准、
        进程不退出），随后 cancel_all_open 撤销全部未成交挂单释放
        资金——撤单失败只记日志不抛（cancel_all_open 内部已逐单
        兜底，这里再兜一层），不许打断暂停生效。tick 见 halted 只
        跳过新单遍历（不标 handled、不动作废）；在场仓位、已挂
        TP/SL、保本移位、快照上报全部不受影响。与 STOP 文件的区别：
        STOP 是本机急停（撤单＋退出进程）；halt 不退出、可远程 resume。"""
        cid = c["id"]
        if not self.state.get("halted"):
            # M1：记 halt 起始，resume 时 pending deadline 顺延
            self.state["halted_since"] = time.time()
        elif not isinstance(self.state.get("halted_since"), (int, float)) \
                or isinstance(self.state.get("halted_since"), bool):
            # F37：已 halt 但起始时刻缺失/损坏——以本次观察为
            # 起始明示（顺延只算此后时长，不凭空复活过期条目）
            self.state["halted_since"] = time.time()
            log(f"halt {cid}：halted_since 缺失/损坏，以当前时刻为起始")
        self.state["halted"] = True
        save_json(STATE_PATH, self.state)
        log(f"远程暂停（halt）{cid}：已停止新单，正在撤销全部未成交挂单"
            f"（在场仓位与止盈止损照常，进程不退出）")
        try:
            self.cancel_all_open()
        except Exception as e:
            log(f"halt 撤单环节出错（暂停标志已落盘、继续运行）：{e}")
        return "halted"

    def _exec_resume_command(self, c):
        """执行一条远程恢复指令（v2.0.29），返回 handled 备注 "resumed"。
        指令：{"id", "action": "resume"}（无 symbol）。清
        state["halted"] 并立即落盘；tick 下一轮起恢复处理 orders
        新单——halt 期间跳过的计划未标 handled、未被作废，会按原样
        继续处理。
        M1＋低5＋F37 顺延口径：pending fire_deadline 与 watch
        expires_at 按 halt 时长顺延，但——
          ① 顺延上限 7 天（halted_since 损坏/极旧时不把条目
             推到数年后）；
          ② halt 期间新武装的 watch 只顺延武装后时长（armed_at
             /首次对账 _seen_at 晚于 halt 起始时以武装时刻起算，
             不全程顺延白送寿命）；
          ③ halted_since 缺失/损坏/未来值时不顺延、不复活已
             过期条目（取代 v2.0.62 低5 给满 15 分钟窗：起始
             不可知时复活过期线风险大于丢一条线，过期条目按
             原 expires/deadline 自然出局并留痕）。
        非 halted 时 resume 不顺延、只清残留 halted_since。"""
        cid = c["id"]
        _was_halted = bool(self.state.get("halted"))
        _since = self.state.pop("halted_since", None)
        if _was_halted:
            _now = time.time()
            _since_f = None
            if isinstance(_since, (int, float)) \
                    and not isinstance(_since, bool) \
                    and math.isfinite(float(_since)) \
                    and float(_since) <= _now + 300:
                _since_f = min(float(_since), _now)
            _cap = 7 * 86400.0
            _capped = False
            for _w in self.state.get("watches", []):
                if not isinstance(_w, dict):
                    continue
                if _since_f is None:
                    continue  # ③ 起始不可知：不顺延不复活
                # ② 武装时刻（armed_at ms 优先、首次对账 _seen_at
                # 兜底）晚于 halt 起始 → 只顺延武装后时长
                _armed_epoch = None
                try:
                    if int(_w.get("armed_at") or 0) > 0:
                        _armed_epoch = int(_w["armed_at"]) / 1000.0
                except (TypeError, ValueError):
                    pass
                if _armed_epoch is None:
                    try:
                        if float(_w.get("_seen_at") or 0) > 0:
                            _armed_epoch = float(_w["_seen_at"])
                    except (TypeError, ValueError):
                        pass
                _start = _since_f
                if _armed_epoch is not None and _armed_epoch > _start:
                    _start = min(_armed_epoch, _now)
                _shift = _now - _start
                if _shift > _cap:
                    _shift = _cap
                    _capped = True
                if _shift <= 0:
                    continue
                if _w.get("pending_fire"):
                    try:
                        _dl = float(_w.get("fire_deadline") or 0)
                    except (TypeError, ValueError):
                        _dl = 0.0
                    if _dl > 0:
                        _w["fire_deadline"] = _dl + _shift
                _exp_ts = _parse_expires_ts(_w.get("expires_at"))
                if _exp_ts is not None:
                    _w["expires_at"] = datetime.fromtimestamp(
                        _exp_ts + _shift, timezone.utc).isoformat()
            if _since_f is None:
                log("resume：halted_since 缺失/损坏/未来值，不顺延、"
                    "不复活已过期 watch（按原 expires/deadline 出局）")
            else:
                log(f"resume：watch deadline/expires 按 halt 时长顺延"
                    f"（上限 7 天{'，本次已截断' if _capped else ''}；"
                    f"halt 期间新武装只顺延武装后时长）")
        self.state["halted"] = False
        save_json(STATE_PATH, self.state)
        log(f"远程恢复（resume）{cid}：暂停已解除，新单处理恢复")
        return "resumed"

    def _self_update(self, new_version, expected_sha256=None):
        """下载新版脚本 → （L8 带哈希时先验 sha256）→ 编译＋自测校验
        → 换文件（不留旧版）→ 重启生效；不过校验继续跑旧版。
        expected_sha256 为 None＝旧纯版本格式、跳过哈希校验（兼容）；
        给了哈希则拉到的代码字节 sha256 不符直接拒绝、不写文件不重启
        （防版本文件与代码分两 commit 推送中间窗拉到错配代码）。"""
        new_path = SELF_PATH + ".new"
        try:
            code = self._fetch_text("okx_executor.py")
            if expected_sha256:
                actual = hashlib.sha256((code or "").encode("utf-8")).hexdigest()
                if not code or actual != str(expected_sha256).lower():
                    self._log_throttled(
                        "updsha",
                        f"自更新：新版 v{new_version} 代码 sha256 不符"
                        f"（期望 {str(expected_sha256)[:12]}… 实际 {actual[:12]}…），"
                        f"拒绝更新、保持旧版 v{VERSION}", minutes=30)
                    return False
            m = re.search(r'^VERSION\s*=\s*"([^"]+)"', code or "", re.M)
            if not code or not m:
                self._log_throttled("upd", "自更新：新版脚本拉取失败或内容不对，保持旧版", minutes=30)
                return False
            if m.group(1) != new_version:
                # 版本文件与代码里的 VERSION 对不上：拒绝更新，防版本错位时每 1 分钟重启一轮的死循环
                self._log_throttled("upd", f"自更新：版本文件写 {new_version} 但代码内是 {m.group(1)}，对不上，已拒绝更新", minutes=30)
                return False
            with open(new_path, "w", encoding="utf-8") as f:
                f.write(code)
            py_compile.compile(new_path, doraise=True)
            env = dict(os.environ, OKX_EXECUTOR_VALIDATING="1")
            r = subprocess.run([sys.executable, new_path, "--selftest"],
                               capture_output=True, timeout=120, env=env)
            if r.returncode != 0:
                self._log_throttled("upd", f"自更新：新版 v{new_version} 自测未过，保持旧版 v{VERSION}", minutes=30)
                return False
            os.replace(new_path, SELF_PATH)
            bak = SELF_PATH + ".bak"
            if os.path.exists(bak):
                try:
                    os.remove(bak)
                except OSError:
                    pass
            log(f"执行器已自动更新 v{VERSION} → v{new_version}，重启生效（不留旧版备份）")
            if self._no_exec:
                return True
            args = [a for a in sys.argv[1:] if a != "--once"]
            os.execv(sys.executable, [sys.executable, SELF_PATH] + args)
        except Exception as e:
            self._log_throttled("upd", f"自更新出错，保持旧版：{e}", minutes=30)
            try:
                if os.path.exists(new_path):
                    os.remove(new_path)
            except OSError:
                pass
            return False

    def _heartbeat(self, orders):
        now = time.time()
        if now - self._last_beat < 1800:
            return
        self._last_beat = now
        bal = self.client.available_usdt()
        pending_cond = sum(1 for o in orders
                           if o.get("kind") == "conditional" and o.get("id") not in self.state["handled"])
        log(f"心跳：可用余额 {bal if bal is not None else '未知'}U｜"
            f"跟踪中仓位 {len(self.state.get('watching', []))} 个｜待触发条件单 {pending_cond} 个")

    def cancel_all_open(self):
        for p in self.state["placed"]:
            try:
                st = self.client.order_status(p["inst"], p["ordId"])
                # v2.0.17（F4）：partially_filled（部分成交、余量还挂着）也要撤，
                # 旧逻辑只撤 live 会把部分成交单的剩余挂单漏在盘口上
                if st and st.get("state") in ("live", "partially_filled"):
                    cr = self.client.cancel_order(p["inst"], p["ordId"])
                    cd = (cr.get("data") or [{}])[0] if isinstance(cr, dict) else {}
                    if isinstance(cr, dict) and cr.get("code") == "0" and cd.get("sCode") == "0":
                        log(f"急停撤单 {p['plan_id']}({p['leg']})")
                    else:
                        log(f"错误：急停撤单 {p['plan_id']} 未成功："
                            f"code={cr.get('code') if isinstance(cr, dict) else '?'} "
                            f"sCode={cd.get('sCode')} sMsg={cd.get('sMsg') or ''}")
            except Exception as e:
                log(f"急停复查 {p['plan_id']} 出错：{e}")


# ---------------- 入口 ----------------

def check(cfg):
    c = OkxClient(cfg)
    if c.dry_run:
        log("当前 dry_run=true：--check 只验证签名请求能否构造（演练模式不发 POST，GET 会真实发送）")
    r = c.request("GET", "/api/v5/account/config")
    d = r["data"][0]
    log(f"账户模式：posMode={d.get('posMode')} acctLv={d.get('acctLv')}")
    b = c.request("GET", "/api/v5/account/balance?ccy=USDT")
    det = (b["data"][0].get("details") or [{}])[0] if b.get("data") else {}
    log(f"USDT 可用余额（交易账户）：{det.get('availBal')}；总权益：{b['data'][0].get('totalEq') if b.get('data') else '无'}")
    log("密钥可用，账户可读。demo=" + str(c.demo) + " dry_run=" + str(c.dry_run))


def selftest():
    """离线自测入口：全程把 STATE/LOG 路径重定向到临时目录，绝不碰真实文件，
    并断言真实状态文件在自测前后逐字不变（v2.0.2 事故回归防线）"""
    import tempfile
    saved_state, saved_log = globals()["STATE_PATH"], globals()["LOG_PATH"]
    before = None
    if os.path.exists(saved_state):
        with open(saved_state, "rb") as f:
            before = f.read()
    with tempfile.TemporaryDirectory() as td:
        globals()["STATE_PATH"] = os.path.join(td, "executor_state.json")
        globals()["LOG_PATH"] = os.path.join(td, "executor.log")
        try:
            _selftest_inner()
        finally:
            globals()["STATE_PATH"], globals()["LOG_PATH"] = saved_state, saved_log
    if before is not None:
        with open(saved_state, "rb") as f:
            assert f.read() == before, "自测改动了真实状态文件！"
    else:
        assert not os.path.exists(saved_state), "自测凭空生成了真实状态文件！"


def _selftest_inner():
    """离线自测：假传输捕获请求，验证签名/下单体/触发逻辑，不联网"""
    cfg = {"api_key": "k", "api_secret": "s", "passphrase": "p",
           "demo": True, "dry_run": False,
           "max_margin_per_order_usdt": 50, "daily_max_loss_budget_usdt": 60}
    ex = Executor.__new__(Executor)
    ex.cfg = cfg
    ex.state = {"handled": {}, "placed": [], "day": datetime.now().strftime("%Y-%m-%d"), "day_maxloss": 0.0, "day_realized_loss": 0.0}
    calls = []

    class Fake(OkxClient):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            calls.append((method, path, body_obj))
            if "instruments" in path:
                return {"code": "0", "data": [{"ctVal": "1", "lotSz": "1", "minSz": "1", "tickSz": "0.0001"}]}
            if "account/config" in path:
                return {"code": "0", "data": [{"posMode": "long_short_mode"}]}
            if "account/balance" in path:
                # H8 后 avail 取不到 fail-closed 暂缓，假传输须回真实余额形态
                return {"code": "0", "data": [{"details": [
                    {"availBal": "10000", "eq": "10000"}]}]}
            if "candles" in path:
                return {"code": "0", "data": [["0", "0.02", "0.021", "0.016", "0.0165", "1", "1", "1", "1"]]}
            if "market/ticker" in path:
                return {"code": "0", "data": [{"last": "0.30"}]}
            if method == "GET" and "trade/order?" in path:
                # v2.0.17（F1）：下单前 clOrdId 反查的默认响应——无已存在单
                return {"code": "0", "data": []}
            return {"code": "0", "data": [{"ordId": "X1"}]}

    ex.client = Fake(cfg)
    plan = {"id": "T1", "symbol": "NESUSDT", "direction": "long", "kind": "formal",
            "entry": 0.30, "stop": 0.2795, "take_profit": 0.3415, "take_profit2": 0.3615,
            "margin_usdt": 25, "leverage": 5}
    assert ex.place_plan(plan), "正式单自测失败"
    assert ex.state["handled"].get("T1") == "placed", "F2a：place 成功时 handled 应与 placed 同步就位"
    posts = [c for c in calls if c[0] == "POST" and "trade/order" in c[1]]
    assert len(posts) == 1, f"v1.2 应整单一次下，实际 {len(posts)}"
    b0 = posts[0][2]
    # v2.0.33：attach 改三单拆分，止损价断言改为跨条目查（原 [0] 单条目双价
    # 断言随格式变更适配，断言事实不变：止损价 0.2795 恰挂一条、全仓覆盖）
    _sl0 = [a for a in b0["attachAlgoOrds"] if a.get("slTriggerPx")]
    assert b0["ordType"] == "post_only" and len(_sl0) == 1 and _sl0[0]["slTriggerPx"] == "0.2795", b0
    # v2.0.49 分段结构：总 416 张（名义 125U÷入场 0.30）→ SL 全仓 416／
    # TP1 104（25%）／TP2 312（余 75%，价取计划 take_profit2=0.3615），
    # 缺省无锁利段（无 0.3102 锁利单）
    _tp0 = {a.get("tpTriggerPx"): a for a in b0["attachAlgoOrds"] if a.get("tpTriggerPx")}
    assert _sl0[0]["sz"] == "416" and "0.3102" not in _tp0 \
        and _tp0["0.3415"]["sz"] == "104" and _tp0["0.3615"]["sz"] == "312", b0
    _rec1 = [p for p in ex.state["placed"] if p["plan_id"] == "T1"][0]
    assert _rec1["split_tp"] is True and _rec1["lock_sz"] == "0" and _rec1["tp1_sz"] == "104" and _rec1["tp2_sz"] == "312" \
        and _rec1["tp2_px"] == "0.3615" and _rec1["sl_sz"] == "416", _rec1
    # H9：lock_r 强制 0——显式 lock_r=0.5（v2.0.49 旧兼容启用锁利段）
    # 现 SkipPlan 拒单、零下单请求；NaN 同样拒
    calls.clear()
    for _lr in (0.5, float("nan")):
        try:
            ex.place_plan(dict(plan, id="T1LOCK", lock_r=_lr))
            raise AssertionError(f"lock_r={_lr} 应 SkipPlan 拒单（H9）")
        except SkipPlan:
            pass
    assert not [c for c in calls if c[0] == "POST" and "trade/order" in c[1]], \
        "lock_r 非 0 不应发出下单请求"
    assert not [c for c in calls if "set-leverage" in c[1]], \
        "H9：计划被拒时 set_leverage 不应被调用（不污染存量仓杠杆）"
    # v2.0.4 市价直下：ordType=market、不带 px、止盈止损仍按计划绝对价挂
    calls.clear()
    mplan = dict(plan, id="T1M", market=True)
    assert ex.place_plan(mplan), "市价单自测失败"
    mposts = [c for c in calls if c[0] == "POST" and "trade/order" in c[1]]
    assert len(mposts) == 1, f"市价应整单一次下，实际 {len(mposts)}"
    mb = mposts[0][2]
    assert mb["ordType"] == "market" and "px" not in mb, mb
    _tp1m = [a for a in mb["attachAlgoOrds"] if a.get("tpTriggerPx") == "0.3415"]
    assert len(_tp1m) == 1, mb  # v2.0.33：TP1 价断言改为跨条目查（格式变更适配）
    # v2.0.46：net_mode 账户回归——config 原值 "net_mode" 须归一化为
    # "net"：set-leverage 不带 posSide、下单体 posSide="net"（旧版拿
    # "net" 与原值直比永不命中、二号首单被 51000 卡死，见 changelog）
    class FakeNet(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "account/config" in path:
                calls.append((method, path, body_obj))
                return {"code": "0", "data": [{"posMode": "net_mode"}]}
            return super().request(method, path, body_obj, signed)

    ex_net = Executor.__new__(Executor)
    ex_net.cfg = cfg
    ex_net.state = {"handled": {}, "placed": [], "day": datetime.now().strftime("%Y-%m-%d"),
                    "day_maxloss": 0.0, "day_realized_loss": 0.0}
    ex_net.client = FakeNet(cfg)
    calls.clear()
    nplan = dict(plan, id="T1N", market=True, direction="short", entry=0.30,
                 stop=0.3205, take_profit=0.2585, take_profit2=0.2385)
    assert ex_net.place_plan(nplan), "net_mode 市价空单自测失败"
    assert ex_net.client.get_pos_mode() == "net", ex_net.client.pos_mode
    _lev = [c for c in calls if c[0] == "POST" and "set-leverage" in c[1]]
    assert len(_lev) == 1 and "posSide" not in (_lev[0][2] or {}), _lev
    _nposts = [c for c in calls if c[0] == "POST" and "trade/order" in c[1]]
    assert len(_nposts) == 1 and _nposts[0][2].get("posSide") == "net", _nposts
    # 2026-12-23 审计：set_leverage 判 code——_check_code 非 "0" 抛错、
    # "0" 放行；set_leverage 必须带 expect_code0=True（失败不继续下单）
    assert OkxClient._check_code({"code": "0"}, "POST", "/x") == {"code": "0"}
    try:
        OkxClient._check_code({"code": "51000", "msg": "posSide error"},
                              "POST", "/api/v5/account/set-leverage")
        raise AssertionError("code 非 0 必须抛错")
    except RuntimeError as _e:
        assert "51000" in str(_e)
    _kw = {}
    _c0 = OkxClient.__new__(OkxClient)
    _c0.request = lambda m, p, b=None, signed=True, expect_code0=False: \
        _kw.update(expect_code0=expect_code0) or {"code": "0"}
    _c0.set_leverage("BTC-USDT-SWAP", 5, "net")
    assert _kw.get("expect_code0") is True, _kw
    # v2.0.26 双模式：限价挂单（假现价 0.30 在入场 0.28 的等待侧）→
    # post_only 带 px、止盈止损随单挂、placed 带 timeout_hours
    calls.clear()
    lplan = dict(plan, id="T1L", limit=True, entry=0.28, stop=0.26,
                 take_profit=0.32, take_profit2=0.34)
    assert ex.place_plan(lplan), "限价单（等待侧）自测失败"
    lposts = [c for c in calls if c[0] == "POST" and "trade/order" in c[1]]
    assert len(lposts) == 1, f"限价应整单一次下，实际 {len(lposts)}"
    lb = lposts[0][2]
    assert lb["ordType"] == "post_only" and lb["px"] == "0.2800", lb
    _sll = [a for a in lb["attachAlgoOrds"] if a.get("slTriggerPx")]
    assert len(_sll) == 1 and _sll[0]["slTriggerPx"] == "0.2600", lb  # v2.0.33 格式适配
    lrec = [p for p in ex.state["placed"] if p["plan_id"] == "T1L"]
    assert lrec and lrec[0]["timeout_hours"] == 4, lrec
    # v2.0.26：限价单现价已到/越过入场价（多单入场 0.32、假现价 0.30
    # 在其下且未越止损 0.29）→ ordType=limit 立即以不劣于入场价成交
    calls.clear()
    lplan2 = dict(plan, id="T1L2", limit=True, entry=0.32, stop=0.29,
                  take_profit=0.37, take_profit2=0.39)
    assert ex.place_plan(lplan2), "限价单（已到价）自测失败"
    lposts2 = [c for c in calls if c[0] == "POST" and "trade/order" in c[1]]
    assert len(lposts2) == 1
    lb2 = lposts2[0][2]
    assert lb2["ordType"] == "limit" and lb2["px"] == "0.3200", lb2
    # v2.0.26：限价单现价已跌穿止损（入场 0.32/止损 0.305/假现价 0.30）
    # → SkipPlan 永久跳过、不发下单请求
    calls.clear()
    try:
        ex.place_plan(dict(plan, id="T1L3", limit=True, entry=0.32, stop=0.305,
                           take_profit=0.37, take_profit2=0.39))
        raise AssertionError("限价单现价越止损应 SkipPlan")
    except SkipPlan:
        pass
    assert not [c for c in calls if c[0] == "POST" and "trade/order" in c[1]], \
        "计划已死的限价单不应发出下单请求"
    # v2.0.26：_policy_skip 双模式口径——无标记拦、market/limit 放行、
    # 条件单带 limit 也拦
    assert ex._policy_skip(dict(plan, id="P1")) is not None
    assert ex._policy_skip(dict(plan, id="P2", market=True)) is None
    assert ex._policy_skip(dict(plan, id="P3", limit=True)) is None
    assert ex._policy_skip(dict(plan, id="P4", limit=True, kind="conditional")) is not None
    # v2.0.33 分段止盈：split_tp_sizes 纯函数矩阵——偶数/奇数/单张/
    # minSz 边界/lot 步进
    assert split_lock_sizes(416, 1, 1) == (104, 104, 208)
    assert split_lock_sizes(4, 1, 1) == (1, 1, 2)
    assert split_lock_sizes(3, 1, 1) == (1, 1, 1)
    assert split_lock_sizes(2, 1, 1) is None, "三段拆不出退回旧分段"
    assert split_lock_sizes(10, 1, 5) is None, "minSz 边界拆不出三段"
    assert split_tp_sizes(100, 1, 1) == (25, 75)
    assert split_tp_sizes(101, 1, 1) == (25, 76), "TP1 25% 四舍五入、余数归 TP2"
    assert split_tp_sizes(416, 1, 1) == (104, 312)
    assert split_tp_sizes(2, 1, 1) == (1, 1)
    assert split_tp_sizes(3, 1, 1) == (1, 2)
    assert split_tp_sizes(1, 1, 1) == (1, 0), "单张退化为 TP1 全仓、无 TP2"
    assert split_tp_sizes(8, 1, 5) == (8, 0), "TP1 补到 minSz 5 后余仓 3 < 5 → 退化全仓"
    assert split_tp_sizes(9, 1, 5) == (9, 0), "TP1 补到 minSz 5 后余仓 4 < 5 → 退化全仓"
    assert split_tp_sizes(10, 1, 5) == (5, 5), "minSz 边界恰好可拆"
    _sa, _sb = split_tp_sizes(0.3, 0.1, 0.1)
    assert abs(_sa - 0.1) < 1e-9 and abs(_sb - 0.2) < 1e-9, "lot=0.1 步进拆分"
    assert split_tp_sizes(10, 2, 2) == (2, 8), "lot=2 步进拆分"
    # v2.0.33 缺 TP2 回退用例，期望值按 v2.0.35 新口径更新：回退 TP2 取
    # 「3R 处」与「TP1 外推 1R 处」的远者——entry 0.30、stop 0.2795
    # （R=0.0205）、TP1 0.3415：3R 处＝0.3615、TP1＋1R＝0.3620，后者更远
    calls.clear()
    _p_no2 = dict(plan, id="T1N2")
    _p_no2.pop("take_profit2", None)
    assert ex.place_plan(_p_no2), "缺 TP2 计划应照常下单"
    _posts = [c for c in calls if c[0] == "POST" and "trade/order" in c[1]]
    _tpn = {a.get("tpTriggerPx"): a for a in _posts[0][2]["attachAlgoOrds"] if a.get("tpTriggerPx")}
    assert "0.3620" in _tpn and _tpn["0.3620"]["sz"] == "312", _posts[0][2]
    # take_profit2 序关系不成立（多单 TP2 0.32 < TP1 0.3415）→ 同样走新回退
    calls.clear()
    assert ex.place_plan(dict(plan, id="T1B2", take_profit2=0.32)), "坏 TP2 计划应回退下单"
    _posts = [c for c in calls if c[0] == "POST" and "trade/order" in c[1]]
    _tpb = {a.get("tpTriggerPx") for a in _posts[0][2]["attachAlgoOrds"] if a.get("tpTriggerPx")}
    assert _tpb == {"0.3415", "0.3620"}, _posts[0][2]
    # v2.0.33：单张仓（名义 5U÷入场 5.0＝1 张）→ attach 只剩 SL＋TP1 两单、无 TP2 单
    calls.clear()
    assert ex.place_plan(dict(plan, id="T1ONE", entry=5.0, stop=4.8,
                              take_profit=5.4, take_profit2=5.6, margin_usdt=1)), "单张计划应下单"
    _posts = [c for c in calls if c[0] == "POST" and "trade/order" in c[1]]
    _att1 = _posts[0][2]["attachAlgoOrds"]
    assert len(_att1) == 2 and all(a["sz"] == "1" for a in _att1), _att1
    _rec_one = [p for p in ex.state["placed"] if p["plan_id"] == "T1ONE"][0]
    assert _rec_one["tp2_sz"] == "0" and _rec_one["sl_sz"] == "1", _rec_one
    cond = dict(plan, id="T2", kind="conditional", direction="short",
                entry=0.01687, stop=0.01885, take_profit=0.01285, take_profit2=0.01093,
                trigger_price=0.01687)
    assert ex.trigger_hit(cond), "条件单触发自测失败（15m 收盘 0.0165 < 0.01687 应触发）"
    assert abs(order_max_loss(plan) - 25 * 5 * abs(0.30 - 0.2795) / 0.30) < 1e-9
    # fmt_px：tick 小数位数（v2.0.1 回归用例，旧 log10 写法在 0.5/0.05 会算错）
    assert fmt_px(95.5, 0.5) == "95.5", fmt_px(95.5, 0.5)
    assert fmt_px(95.5, 0.05) == "95.50", fmt_px(95.5, 0.05)
    assert fmt_px(0.000835, 0.000001) == "0.000835"
    assert fmt_px(38.9, 0.1) == "38.9"
    assert fmt_px(95.0, 1) == "95"
    assert fmt_px(0.30005, 0.0001) == "0.3000"
    sig = OkxClient._sign(ex.client, "2026-01-01T00:00:00.000Z", "GET", "/api/v5/account/config", "")
    assert len(base64.b64decode(sig)) == 32

    def fresh_exec(client):
        e = Executor.__new__(Executor)
        e.cfg = cfg
        e.client = client
        e.state = {"handled": {}, "placed": [], "day": datetime.now().strftime("%Y-%m-%d"), "day_maxloss": 0.0, "day_realized_loss": 0.0}
        e._throttle = {}
        return e

    # 余额不足：可用 10U < 全单 25U＋缓冲 → InsufficientBalance，且不发出任何下单
    class FakeLowBal(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "account/balance" in path:
                return {"code": "0", "data": [{"details": [{"availBal": "10"}]}]}
            return super().request(method, path, body_obj, signed)
    calls_before = len([c for c in calls if c[0] == "POST" and "trade/order" in c[1]])
    try:
        fresh_exec(FakeLowBal(cfg)).place_plan(dict(plan, id="T3"))
        raise AssertionError("余额不足应抛 InsufficientBalance")
    except InsufficientBalance:
        pass
    calls_after = len([c for c in calls if c[0] == "POST" and "trade/order" in c[1]])
    assert calls_after == calls_before, "余额不足时不应发出下单请求"

    # 预算暂时不够 → BudgetWait（不标已处理）；保证金超上限 → SkipPlan（永久跳过）
    # 单日预算已撤除（常量为极大值），本节临时把上限调小验机制，验完恢复
    _saved_budget = globals()["WORKING_DAILY_BUDGET_USDT"]
    globals()["WORKING_DAILY_BUDGET_USDT"] = 60
    e8 = fresh_exec(Fake(cfg))
    e8.state["day_realized_loss"] = 55.0
    try:
        e8.place_plan(dict(plan, id="T6"))
        raise AssertionError("预算不足应抛 BudgetWait")
    except BudgetWait:
        pass
    try:
        fresh_exec(Fake(cfg)).place_plan(dict(plan, id="T7", margin_usdt=60))
        raise AssertionError("保证金超上限应抛 SkipPlan")
    except SkipPlan:
        pass

    # 在场风险口径：挂单占用 55U 风险时新单超预算被拦；占用释放后可下
    e9 = fresh_exec(Fake(cfg))
    e9.state["placed"] = [{"plan_id": "X", "inst": "NES-USDT-SWAP", "ordId": "1",
                           "placed_at": 0, "leg": "tp1", "pos_side": "long",
                           "timeout_hours": 4, "risk": 55.0}]
    assert abs(e9._budget_used() - 55.0) < 1e-9
    try:
        e9.place_plan(dict(plan, id="T8"))
        raise AssertionError("在场风险+本单超预算应抛 BudgetWait")
    except BudgetWait:
        pass
    e9.state["placed"] = []
    assert e9.place_plan(dict(plan, id="T8")), "占用释放后应可下单"
    assert e9.state["placed"] and e9.state["placed"][0].get("risk") is not None, "新挂单应带 risk"
    globals()["WORKING_DAILY_BUDGET_USDT"] = _saved_budget

    # 了结记账：持仓历史有实现盈亏 -3.5 → 今日已实现亏损 += 3.5；取不到 → 按 risk 全额计
    class FakeHist(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "positions-history" in path:
                return {"code": "0", "data": [{"instId": "NES-USDT-SWAP", "realizedPnl": "-3.5"}]}
            if "account/positions" in path:
                return {"code": "0", "data": []}
            return super().request(method, path, body_obj, signed)
    e10 = fresh_exec(FakeHist(cfg))
    e10.state["watching"] = [{"plan_id": "T10", "inst": "NES-USDT-SWAP", "pos_side": "long", "risk": 8.0}]
    e10.reconcile_positions()
    assert e10.state["watching"] == [] and abs(e10.state["day_realized_loss"] - 3.5) < 1e-9, e10.state

    class FakeNoHist(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "positions-history" in path:
                return {"code": "0", "data": []}
            if "account/positions" in path:
                return {"code": "0", "data": []}
            return super().request(method, path, body_obj, signed)
    e11 = fresh_exec(FakeNoHist(cfg))
    e11.state["watching"] = [{"plan_id": "T11", "inst": "NES-USDT-SWAP", "pos_side": "long", "risk": 8.0}]
    e11.reconcile_positions()
    assert abs(e11.state["day_realized_loss"] - 8.0) < 1e-9, e11.state

    # v2.0.10 回归：同标的同方向双单同时了结 → 聚合实现盈亏只计一次（rp=-10 只 +10，不是 +20）
    class FakeHistPair(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "positions-history" in path:
                return {"code": "0", "data": [{"instId": "HYPE-USDT-SWAP", "realizedPnl": "-10"}]}
            if "account/positions" in path:
                return {"code": "0", "data": []}
            return super().request(method, path, body_obj, signed)
    e14 = fresh_exec(FakeHistPair(cfg))
    e14.state["watching"] = [
        {"plan_id": "T14A", "inst": "HYPE-USDT-SWAP", "pos_side": "long", "risk": 7.0},
        {"plan_id": "T14B", "inst": "HYPE-USDT-SWAP", "pos_side": "long", "risk": 7.0},
    ]
    e14.reconcile_positions()
    assert e14.state["watching"] == [] and abs(e14.state["day_realized_loss"] - 10.0) < 1e-9, e14.state

    # v2.0.10 回归：双单了结且实现盈亏取不到 → 按组内 risk 之和只计一次（7.0+6.5=13.5）
    class FakeNoHistPair(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "positions-history" in path:
                return {"code": "0", "data": []}
            if "account/positions" in path:
                return {"code": "0", "data": []}
            return super().request(method, path, body_obj, signed)
    e15 = fresh_exec(FakeNoHistPair(cfg))
    e15.state["watching"] = [
        {"plan_id": "T15A", "inst": "HYPE-USDT-SWAP", "pos_side": "long", "risk": 7.0},
        {"plan_id": "T15B", "inst": "HYPE-USDT-SWAP", "pos_side": "long", "risk": 6.5},
    ]
    e15.reconcile_positions()
    assert e15.state["watching"] == [] and abs(e15.state["day_realized_loss"] - 13.5) < 1e-9, e15.state

    # v2.0.25 回归（F9）：history 两行（旧集在前、新集在后，接口新→旧序），
    # since 落在两行之间 → 只取新集盈亏；since 晚于两行 → None（不串账）
    _t_old, _t_new = 1_700_000_000_000, 1_700_003_600_000  # 毫秒，相隔 1h
    class FakeHistTwo(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "positions-history" in path:
                return {"code": "0", "data": [
                    {"instId": "NES-USDT-SWAP", "realizedPnl": "-7.0", "uTime": str(_t_new)},
                    {"instId": "NES-USDT-SWAP", "realizedPnl": "-99.0", "uTime": str(_t_old)},
                ]}
            return super().request(method, path, body_obj, signed)
    eF9 = fresh_exec(FakeHistTwo(cfg))
    _mid = (_t_old + _t_new) / 2 / 1000.0  # epoch 秒，落在两行之间
    assert eF9._realized_pnl_latest("NES-USDT-SWAP", _mid) == -7.0, \
        "F9：since 在两行之间应取新集盈亏 -7.0"
    assert eF9._realized_pnl_latest("NES-USDT-SWAP", _t_new / 1000.0 + 3600) is None, \
        "F9：since 晚于全部历史行应返回 None，不许串上一集的账"
    assert eF9._realized_pnl_latest("NES-USDT-SWAP") == -7.0, \
        "F9：since_ts=None 保持旧行为（取第一行）"

    # v2.0.25 回归（F14a）：部分成交按比例切分风险——placed 与 watching
    # 两边 risk 合计恒等于原 risk，不再双计
    class FakePartial(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if method == "GET" and "trade/order?" in path:
                return {"code": "0", "data": [{"state": "partially_filled", "accFillSz": "5"}]}
            return super().request(method, path, body_obj, signed)
    eP = fresh_exec(FakePartial(cfg))
    eP.state["placed"] = [{"plan_id": "PF1", "inst": "NES-USDT-SWAP", "ordId": "OP1",
                           "placed_at": time.time(), "leg": "tp1", "pos_side": "long",
                           "timeout_hours": 4, "risk": 10.0, "sz": "10"}]
    eP.manage_placed()
    _pr = float(eP.state["placed"][0]["risk"])
    _wr = float(eP.state["watching"][0]["risk"])
    assert abs(_pr - 5.0) < 1e-9 and abs(_wr - 5.0) < 1e-9 and abs(_pr + _wr - 10.0) < 1e-9, \
        f"F14a：部分成交切分后 placed.risk={_pr} watching.risk={_wr}，应各 5、合计 10"
    assert float(eP.state["placed"][0]["risk_full"]) == 10.0, "F14a：risk_full 应锚定原值 10"

    # v2.0.25 回归（F14b）：保本仓 risk=0 了结也先查实现盈亏——history
    # 返回 -1.5 → day_realized_loss 增加 1.5（旧逻辑直接跳过、永远漏记）
    class FakeHistBE(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "positions-history" in path:
                return {"code": "0", "data": [{"instId": "NES-USDT-SWAP", "realizedPnl": "-1.5"}]}
            if "account/positions" in path:
                return {"code": "0", "data": []}
            return super().request(method, path, body_obj, signed)
    eBE = fresh_exec(FakeHistBE(cfg))
    eBE.state["watching"] = [{"plan_id": "BE1", "inst": "NES-USDT-SWAP", "pos_side": "long",
                              "risk": 0, "breakeven_moved": True}]
    eBE.reconcile_positions()
    assert eBE.state["watching"] == [] and abs(eBE.state["day_realized_loss"] - 1.5) < 1e-9, \
        f"F14b：risk=0 保本仓小亏了结应记 1.5，实际 {eBE.state['day_realized_loss']}"


    # 未上架：instruments 返回空 → InstrumentMissing
    class FakeNoInst(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "instruments" in path:
                return {"code": "0", "data": []}
            return super().request(method, path, body_obj, signed)
    try:
        fresh_exec(FakeNoInst(cfg)).place_plan(dict(plan, id="T5"))
        raise AssertionError("未上架应抛 InstrumentMissing")
    except InstrumentMissing:
        pass

    # 仓位了结侦测：跟踪中的仓位在持仓接口里消失 → 停止跟踪；还在 → 继续跟踪
    class FakeNoPos(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "account/positions" in path:
                return {"code": "0", "data": []}
            return super().request(method, path, body_obj, signed)
    e3 = fresh_exec(FakeNoPos(cfg))
    e3.state["watching"] = [{"plan_id": "T9", "inst": "NES-USDT-SWAP", "pos_side": "long"}]
    e3.reconcile_positions()
    assert e3.state["watching"] == [], "仓位已了结应停止跟踪"

    class FakeHasPos(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "account/positions" in path:
                return {"code": "0", "data": [{"instId": "NES-USDT-SWAP", "posSide": "long", "pos": "10", "notionalUsd": "125"}]}
            return super().request(method, path, body_obj, signed)
    e4 = fresh_exec(FakeHasPos(cfg))
    e4.state["watching"] = [{"plan_id": "T9", "inst": "NES-USDT-SWAP", "pos_side": "long"}]
    e4.reconcile_positions()
    assert len(e4.state["watching"]) == 1, "仓位还在应继续跟踪"

    # 并发闸已撤除（v2.0.5）：有跟踪仓位在场，新单照常下单（多单并行）
    e5 = fresh_exec(FakeNoPos(cfg))
    e5.state["watching"] = [{"plan_id": "T9", "inst": "NES-USDT-SWAP", "pos_side": "long"}]
    assert e5.place_plan(dict(plan, id="T12")), "撤除并发闸后，有仓在场也应能下新单"

    # 实盘口径拦截（v2.0.6）：条件单与非市价单被拦，市价正式单放行
    e13 = fresh_exec(Fake(cfg))
    assert e13._policy_skip(dict(plan, id="T13C", kind="conditional")) is not None, "条件单应被拦"
    assert e13._policy_skip(dict(plan, id="T13L")) is not None, "限价正式单应被拦"
    assert e13._policy_skip(dict(plan, id="T13M", market=True)) is None, "市价正式单应放行"

    # 喂单同步：远端 orders 与本地不同 → 覆盖；版本更高且远端代码校验通过 → 换文件并留备份（不真重启）
    import tempfile
    saved_orders, saved_self = globals()["ORDERS_PATH"], globals()["SELF_PATH"]
    try:
        with tempfile.TemporaryDirectory() as td:
            op = os.path.join(td, "orders.json")
            sp = os.path.join(td, "okx_executor.py")
            globals()["ORDERS_PATH"] = op
            globals()["SELF_PATH"] = sp
            cur_code = open(saved_self, encoding="utf-8").read()
            with open(sp, "w", encoding="utf-8") as f:
                f.write(cur_code)
            e7 = fresh_exec(FakeNoPos(cfg))
            e7._no_exec = True
            remote_orders = json.dumps([{"id": "FEED1"}])
            feed_map = {"orders.json": remote_orders, "executor_version.txt": VERSION}
            e7._fetch_url = lambda url: next((v for k, v in feed_map.items()
                                              if url.endswith("/" + k)), None)
            e7._sync_feed()
            assert open(op, encoding="utf-8").read() == remote_orders, "喂单同步应覆盖本地 orders"
            if not os.environ.get("OKX_EXECUTOR_VALIDATING"):
                code99 = re.sub(r'^VERSION\s*=\s*"[^"]+"', 'VERSION = "9.9"', cur_code, count=1, flags=re.M)
                feed_map = {"orders.json": remote_orders,
                            "executor_version.txt": "9.9",
                            "okx_executor.py": code99}
                e7._sync_feed()
                assert not os.path.exists(sp + ".bak"), "自更新成功后不留旧版备份（只留最新版）"
            # v2.0.14 喂单序号闸：序号回退的旧喂单整轮忽略；新序号正常同步并记下；
            # 已启用序号后，无序号的源不再采信
            e7.state["feed_seq"] = 5
            feed_map = {"orders.json": json.dumps([{"id": "STALE1"}]),
                        "feed_seq.txt": "3", "executor_version.txt": VERSION}
            e7._sync_feed()
            assert open(op, encoding="utf-8").read() == remote_orders, "序号回退的旧喂单应被忽略"
            assert e7.state["feed_seq"] == 5, "旧序号不得覆盖已同步序号"
            feed_map = {"orders.json": json.dumps([{"id": "FRESH1"}]),
                        "feed_seq.txt": "6", "executor_version.txt": VERSION}
            e7._sync_feed()
            assert json.loads(open(op, encoding="utf-8").read())[0]["id"] == "FRESH1", "新序号喂单应同步"
            assert e7.state["feed_seq"] == 6, "新序号应记入状态"
            feed_map = {"orders.json": json.dumps([{"id": "NOSEQ1"}]),
                        "executor_version.txt": VERSION}
            e7._sync_feed()
            assert json.loads(open(op, encoding="utf-8").read())[0]["id"] == "FRESH1", "无序号喂单在启用序号后应被忽略"
    finally:
        globals()["ORDERS_PATH"], globals()["SELF_PATH"] = saved_orders, saved_self
    # v2.0.12 保本移位：达 +1R → amend-algos 以入场价恰调用一次；已移位不重复；
    # 未达 1R 不调用；空单镜像；amend 失败不置位、不抛错、状态完好；移位后 risk 记 0
    class FakeBE(Fake):
        def __init__(self, cfg, last="0.33", amend_ok=True, algos=None):
            super().__init__(cfg)
            self._be_last = last
            self._be_amend_ok = amend_ok
            self._be_algos = algos
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "orders-algo-pending" in path:
                calls.append((method, path, body_obj))
                if self._be_algos is not None:
                    return {"code": "0", "data": self._be_algos}
                return {"code": "0", "data": [{"algoId": "A1", "instId": "NES-USDT-SWAP",
                        "ordType": "oco", "state": "live", "posSide": "long", "sz": "100",
                        "slTriggerPx": "0.2795", "tpTriggerPx": "0.3415"}]}
            if "amend-algos" in path:
                calls.append((method, path, body_obj))
                return {"code": "0", "data": [{"algoId": "A1",
                        "sCode": "0" if self._be_amend_ok else "51000",
                        "sMsg": "" if self._be_amend_ok else "amend rejected"}]}
            if "market/ticker" in path:
                calls.append((method, path, body_obj))
                return {"code": "0", "data": [{"last": self._be_last}]}
            return super().request(method, path, body_obj, signed)

    def be_exec(client, watching):
        e = fresh_exec(client)
        e.breakeven_enabled = True
        e.state["watching"] = watching
        return e

    def amend_calls():
        return [c for c in calls if "amend-algos" in c[1]]

    w_long = {"plan_id": "BE1", "inst": "NES-USDT-SWAP", "pos_side": "long", "risk": 8.0,
              "entry": 0.30, "stop": 0.2795, "take_profit": 0.3415, "direction": "long",
              "sz": "100", "sl_px": "0.2795", "tp_px": "0.3415"}
    # 多单达 +1R（现价 0.33，顺向 10% ≥ 止损距离 6.83%）→ amend 恰一次、新止损=入场价
    calls.clear()
    eB1 = be_exec(FakeBE(cfg, last="0.33"), [dict(w_long)])
    eB1.manage_breakeven()
    ac = amend_calls()
    assert len(ac) == 1 and ac[0][2]["algoId"] == "A1" and ac[0][2]["newSlTriggerPx"] == "0.3000", ac
    assert "posSide" not in ac[0][2] and "cxlOnFail" not in ac[0][2], ac[0][2]
    assert eB1.state["watching"][0]["breakeven_moved"] is True, eB1.state["watching"]
    assert eB1.state["watching"][0]["risk"] == 0, "移位后 risk 应记 0（v2.0.25 结案口径）"
    assert abs(eB1._budget_used()) < 1e-9, "移位后该仓预算占用应释放为 0"
    eB1.manage_breakeven()
    assert len(amend_calls()) == 1, "已移位仓位不得重复 amend"
    # 空单镜像：入场 0.30、止损 0.3205，现价 0.2795 恰达 +1R → amend 一次
    w_short = {"plan_id": "BE2", "inst": "NES-USDT-SWAP", "pos_side": "short", "risk": 8.0,
               "entry": 0.30, "stop": 0.3205, "take_profit": 0.2585, "direction": "short",
               "sz": "100", "sl_px": "0.3205", "tp_px": "0.2585"}
    algo_short = [{"algoId": "A2", "instId": "NES-USDT-SWAP", "ordType": "oco",
                   "state": "live", "posSide": "short", "sz": "100",
                   "slTriggerPx": "0.3205", "tpTriggerPx": "0.2585"}]
    calls.clear()
    eB2 = be_exec(FakeBE(cfg, last="0.2795", algos=algo_short), [dict(w_short)])
    eB2.manage_breakeven()
    ac = amend_calls()
    assert len(ac) == 1 and ac[0][2]["algoId"] == "A2" and ac[0][2]["newSlTriggerPx"] == "0.3000", ac
    assert eB2.state["watching"][0]["breakeven_moved"] is True
    # 未达 1R（现价 0.31，顺向 3.3% < 6.83%）→ 不调用、不置位
    calls.clear()
    eB3 = be_exec(FakeBE(cfg, last="0.31"), [dict(w_long)])
    eB3.manage_breakeven()
    assert amend_calls() == [] and not eB3.state["watching"][0].get("breakeven_moved"), eB3.state["watching"]
    # amend 返回失败 → 不置位、不抛异常、risk 与状态不损坏，下一轮可重试
    calls.clear()
    eB4 = be_exec(FakeBE(cfg, last="0.33", amend_ok=False), [dict(w_long)])
    eB4.manage_breakeven()
    assert len(amend_calls()) == 1, "失败情形也应恰尝试一次"
    w4 = eB4.state["watching"][0]
    assert not w4.get("breakeven_moved") and w4["risk"] == 8.0 and w4["stop"] == 0.2795, w4
    # 找不到对应的 algo 单 → 不置位、不抛错
    calls.clear()
    eB5 = be_exec(FakeBE(cfg, last="0.33", algos=[]), [dict(w_long)])
    eB5.manage_breakeven()
    assert amend_calls() == [] and not eB5.state["watching"][0].get("breakeven_moved")
    # 只对上一价（sl 对、tp 不对）→ 不认单：不 amend、不置位（防认错别仓的单）
    algo_partial = [{"algoId": "A9", "instId": "NES-USDT-SWAP", "ordType": "oco",
                     "state": "live", "posSide": "long", "sz": "100",
                     "slTriggerPx": "0.2795", "tpTriggerPx": "0.3500"}]
    calls.clear()
    eB5b = be_exec(FakeBE(cfg, last="0.33", algos=algo_partial), [dict(w_long)])
    eB5b.manage_breakeven()
    assert amend_calls() == [] and not eB5b.state["watching"][0].get("breakeven_moved"), \
        "两价未全对的 algo 不得认单移位"
    # 旧状态无入场/止损字段（存量仓）→ 跳过，不查价不改单
    calls.clear()
    eB6 = be_exec(FakeBE(cfg, last="0.33"),
                  [{"plan_id": "BE6", "inst": "NES-USDT-SWAP", "pos_side": "long", "risk": 8.0}])
    eB6.manage_breakeven()
    assert amend_calls() == [], "无字段的存量仓不应触发 amend"
    # breakeven_enabled=False（--once 模式）→ 即使达 1R 也不移位
    calls.clear()
    eB7 = be_exec(FakeBE(cfg, last="0.33"), [dict(w_long)])
    eB7.breakeven_enabled = False
    eB7.manage_breakeven()
    assert amend_calls() == [] and not eB7.state["watching"][0].get("breakeven_moved")
    # v2.0.33：分段仓保本移位——认 SL-only 单（tpTriggerPx 为空、sz＝总张数），
    # amend 只改止损价、不带 newSz；TP 单（带 tpTriggerPx）不被认领
    algo_split = [
        {"algoId": "S1", "instId": "NES-USDT-SWAP", "ordType": "conditional",
         "state": "live", "posSide": "long", "sz": "416",
         "slTriggerPx": "0.2795", "tpTriggerPx": ""},
        {"algoId": "S2", "instId": "NES-USDT-SWAP", "ordType": "conditional",
         "state": "live", "posSide": "long", "sz": "208",
         "slTriggerPx": "", "tpTriggerPx": "0.3415"},
    ]
    w_split = {"plan_id": "BE8", "inst": "NES-USDT-SWAP", "pos_side": "long", "risk": 8.0,
               "entry": 0.30, "stop": 0.2795, "take_profit": 0.3415, "direction": "long",
               "sz": "416", "sl_px": "0.2795", "tp_px": "0.3415",
               "split_tp": True, "tp1_sz": "208", "tp2_sz": "208",
               "tp2_px": "0.3615", "sl_sz": "416"}
    calls.clear()
    eB8 = be_exec(FakeBE(cfg, last="0.33", algos=algo_split), [dict(w_split)])
    eB8.manage_breakeven()
    ac = amend_calls()
    assert len(ac) == 1 and ac[0][2]["algoId"] == "S1" and ac[0][2]["newSlTriggerPx"] == "0.3000" \
        and "newSz" not in ac[0][2], ac
    assert eB8.state["watching"][0]["breakeven_moved"] is True
    # SL-only 单张数对不上（sz 999）→ 不认、不 amend、不置位
    algo_split_bad = [dict(algo_split[0], sz="999"), algo_split[1]]
    calls.clear()
    eB9 = be_exec(FakeBE(cfg, last="0.33", algos=algo_split_bad), [dict(w_split)])
    eB9.manage_breakeven()
    assert amend_calls() == [] and not eB9.state["watching"][0].get("breakeven_moved")
    # v2.0.33：TP1 部分成交后止损张数同步（reconcile 见仓位 416→208）。
    # 【采用口径】不依赖 OKX 自动缩量：主动 amend newSz 对齐余仓；
    # 若止损单已缩到余仓张数（自动缩量），只更新账面 sl_sz、不重复 amend
    class FakeSync(Fake):
        def __init__(self, cfg, positions=None, algos=None):
            super().__init__(cfg)
            self._sy_pos = positions
            self._sy_algos = algos
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "account/positions" in path and "positions-history" not in path:
                calls.append((method, path, body_obj))
                return {"code": "0", "data": self._sy_pos or []}
            if "orders-algo-pending" in path:
                calls.append((method, path, body_obj))
                return {"code": "0", "data": self._sy_algos or []}
            if "amend-algos" in path:
                calls.append((method, path, body_obj))
                return {"code": "0", "data": [{"algoId": "S1", "sCode": "0", "sMsg": ""}]}
            return super().request(method, path, body_obj, signed)

    _pos_half = [{"instId": "NES-USDT-SWAP", "posSide": "long", "pos": "208", "avgPx": "0.30"}]
    _algo_sl416 = [{"algoId": "S1", "instId": "NES-USDT-SWAP", "ordType": "conditional",
                    "state": "live", "posSide": "long", "sz": "416",
                    "slTriggerPx": "0.2795", "tpTriggerPx": ""}]
    # ① 止损单仍挂 416 → amend newSz=208、账面 sl_sz 更新、仓位保留跟踪；再跑一轮幂等
    calls.clear()
    eS1 = fresh_exec(FakeSync(cfg, positions=_pos_half, algos=_algo_sl416))
    eS1.state["watching"] = [dict(w_split)]
    eS1.reconcile_positions()
    _sz_amends = [c for c in amend_calls() if "newSz" in (c[2] or {})]
    assert len(_sz_amends) == 1 and _sz_amends[0][2]["newSz"] == "208" \
        and _sz_amends[0][2]["algoId"] == "S1", amend_calls()
    assert eS1.state["watching"] and eS1.state["watching"][0]["sl_sz"] == "208", eS1.state["watching"]
    eS1.reconcile_positions()
    assert len([c for c in amend_calls() if "newSz" in (c[2] or {})]) == 1, "同步后应幂等、不再 amend"
    # ② 止损单已自动缩到 208 → 零 amend、只更新账面 sl_sz
    _algo_sl208 = [dict(_algo_sl416[0], sz="208")]
    calls.clear()
    eS2 = fresh_exec(FakeSync(cfg, positions=_pos_half, algos=_algo_sl208))
    eS2.state["watching"] = [dict(w_split)]
    eS2.reconcile_positions()
    assert amend_calls() == [], amend_calls()
    assert eS2.state["watching"][0]["sl_sz"] == "208", eS2.state["watching"]
    # ③ 存量仓（无 split_tp）同样缩量 → 零 amend、watching 不带 sl_sz（存量行为不变）
    calls.clear()
    eS3 = fresh_exec(FakeSync(cfg, positions=_pos_half, algos=_algo_sl416))
    eS3.state["watching"] = [dict(w_long)]
    eS3.reconcile_positions()
    assert amend_calls() == [] and "sl_sz" not in eS3.state["watching"][0], eS3.state["watching"]
    # H5（取代 v2.0.34 整组跳过）：同标的同向两条分段仓——两单合计
    # 616 张、聚合仓位 408。① 盘口只有第一条的 SL 单、第二条认领
    # 不到 → 整组未动（零 amend、sl_sz 不变）且进 order_errors 告警
    # （旧口径只记日志、快照无痕）
    w_split2 = dict(w_split, plan_id="BE8B", sz="200", sl_sz="200",
                    tp1_sz="100", tp2_sz="100", sl_px="0.2850")
    _pos_agg = [{"instId": "NES-USDT-SWAP", "posSide": "long", "pos": "408", "avgPx": "0.30"}]
    calls.clear()
    eS4 = fresh_exec(FakeSync(cfg, positions=_pos_agg, algos=_algo_sl416))
    eS4.state["watching"] = [dict(w_split), dict(w_split2)]
    eS4.reconcile_positions()
    assert [c for c in amend_calls() if "newSz" in (c[2] or {})] == [], amend_calls()
    _s4 = {w["plan_id"]: w for w in eS4.state["watching"]}
    assert len(_s4) == 2 and _s4["BE8"]["sl_sz"] == "416" and _s4["BE8B"]["sl_sz"] == "200", _s4
    assert any("双笔止损同步" in e.get("error", "")
               for e in eS4.state.get("order_errors", [])), eS4.state.get("order_errors")
    # ② 两条 SL 单都在盘口 → 逐条认领 amend、按覆盖占比分配合计＝408
    # （416×408/616=275.53→276、200×408/616=132.47→132，lot=1 取整
    # 余数补小数大者）；再跑一轮幂等零 amend
    _algo_sl_both = _algo_sl416 + [
        {"algoId": "S1B", "instId": "NES-USDT-SWAP", "ordType": "conditional",
         "state": "live", "posSide": "long", "sz": "200",
         "slTriggerPx": "0.2850", "tpTriggerPx": ""}]
    calls.clear()
    eS4b = fresh_exec(FakeSync(cfg, positions=_pos_agg, algos=_algo_sl_both))
    eS4b.state["watching"] = [dict(w_split), dict(w_split2)]
    eS4b.reconcile_positions()
    _sz4b = sorted((c[2].get("algoId"), c[2].get("newSz"))
                   for c in amend_calls() if "newSz" in (c[2] or {}))
    assert _sz4b == [("S1", "276"), ("S1B", "132")], amend_calls()
    _s4b = {w["plan_id"]: w for w in eS4b.state["watching"]}
    assert _s4b["BE8"]["sl_sz"] == "276" and _s4b["BE8B"]["sl_sz"] == "132", _s4b
    eS4b.reconcile_positions()
    assert len([c for c in amend_calls() if "newSz" in (c[2] or {})]) == 2, \
        "双笔同步后合计＝余仓，应幂等不再 amend"
    # ③ 交易所已自动缩量（第一条 SL 416→208、第二条 200 不变，合计
    # 恰＝聚合余仓 408）→ 锚点认领后只同步账面 sl_sz、零 amend
    _algo_sl_auto = [dict(_algo_sl416[0], sz="208"), _algo_sl_both[1]]
    calls.clear()
    eS4c = fresh_exec(FakeSync(cfg, positions=_pos_agg, algos=_algo_sl_auto))
    eS4c.state["watching"] = [dict(w_split), dict(w_split2)]
    eS4c.reconcile_positions()
    assert [c for c in amend_calls() if "newSz" in (c[2] or {})] == [], amend_calls()
    _s4c = {w["plan_id"]: w for w in eS4c.state["watching"]}
    assert _s4c["BE8"]["sl_sz"] == "208" and _s4c["BE8B"]["sl_sz"] == "200", _s4c
    # v2.0.34：单条分段仓（无并发组）→ 同步行为与 v2.0.33 一致（amend 对齐余仓）
    calls.clear()
    eS5 = fresh_exec(FakeSync(cfg, positions=_pos_half, algos=_algo_sl416))
    eS5.state["watching"] = [dict(w_split)]
    eS5.reconcile_positions()
    _sz5 = [c for c in amend_calls() if "newSz" in (c[2] or {})]
    assert len(_sz5) == 1 and _sz5[0][2]["newSz"] == "208", amend_calls()
    assert eS5.state["watching"][0]["sl_sz"] == "208", eS5.state["watching"]
    # v2.0.34：两条分段仓分属不同 inst → 不成组、各自正常同步
    w_mu_split = {"plan_id": "MU1", "inst": "MU-USDT-SWAP", "pos_side": "long", "risk": 5.0,
                  "entry": 700.0, "stop": 672.0, "take_profit": 750.0, "direction": "long",
                  "sz": "100", "sl_px": "672", "tp_px": "750",
                  "split_tp": True, "tp1_sz": "50", "tp2_sz": "50",
                  "tp2_px": "784", "sl_sz": "100"}
    _algo_mu_sl = [{"algoId": "M1", "instId": "MU-USDT-SWAP", "ordType": "conditional",
                    "state": "live", "posSide": "long", "sz": "100",
                    "slTriggerPx": "672", "tpTriggerPx": ""}]
    _pos_two_inst = _pos_half + [{"instId": "MU-USDT-SWAP", "posSide": "long", "pos": "50", "avgPx": "700"}]
    calls.clear()
    eS6 = fresh_exec(FakeSync(cfg, positions=_pos_two_inst, algos=_algo_sl416 + _algo_mu_sl))
    eS6.state["watching"] = [dict(w_split), dict(w_mu_split)]
    eS6.reconcile_positions()
    _sz6 = sorted((c[2].get("algoId"), c[2].get("newSz")) for c in amend_calls() if "newSz" in (c[2] or {}))
    assert _sz6 == [("M1", "50"), ("S1", "208")], amend_calls()
    _s6 = {w["plan_id"]: w for w in eS6.state["watching"]}
    assert _s6["BE8"]["sl_sz"] == "208" and _s6["MU1"]["sl_sz"] == "50", _s6
    # v2.0.16 保本补录：存量仓缺字段 → 自仓位 avgPx＋待生效 algo 触发价补录；
    # 成对同价双单可补；止损价不唯一拒绝；无 algo 不补；仓位不存在不补；
    # 补录全程绝不发出任何 POST（不下单/不撤单/不 amend）；--once 不补录
    class FakeBF(Fake):
        def __init__(self, cfg, positions=None, algos=None):
            super().__init__(cfg)
            self._bf_pos = positions
            self._bf_algos = algos
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "account/positions" in path and "positions-history" not in path:
                calls.append((method, path, body_obj))
                return {"code": "0", "data": self._bf_pos or []}
            if "orders-algo-pending" in path:
                calls.append((method, path, body_obj))
                return {"code": "0", "data": self._bf_algos or []}
            return super().request(method, path, body_obj, signed)

    def bf_exec(client, watching):
        e = fresh_exec(client)
        e.breakeven_enabled = True
        e.state["watching"] = watching
        return e

    pos_mu = [{"instId": "MU-USDT-SWAP", "posSide": "long", "pos": "0.17", "avgPx": "708.24"}]
    algo_mu = [{"algoId": "AM1", "instId": "MU-USDT-SWAP", "ordType": "oco", "state": "live",
                "posSide": "long", "sz": "0.17", "slTriggerPx": "672", "tpTriggerPx": "781.5"}]
    w_old = {"plan_id": "OLD1", "inst": "MU-USDT-SWAP", "pos_side": "long", "risk": 6.2}
    # ① 无歧义单仓 → 补录成功（entry=avgPx、stop/tp=algo 触发价），且不发出任何 POST
    calls.clear()
    eF1 = bf_exec(FakeBF(cfg, positions=pos_mu, algos=algo_mu), [dict(w_old)])
    eF1.backfill_breakeven_fields()
    w1 = eF1.state["watching"][0]
    assert w1["entry"] == 708.24 and w1["stop"] == 672.0 and w1["take_profit"] == 781.5, w1
    assert w1["direction"] == "long" and w1["sl_px"] == "672" and w1["tp_px"] == "781.5", w1
    assert [c for c in calls if c[0] == "POST"] == [], "补录绝不发出 POST（下单/撤单/amend）"
    # 幂等：字段齐全后再跑一轮，值不变
    eF1.backfill_breakeven_fields()
    assert eF1.state["watching"][0]["entry"] == 708.24 and eF1.state["watching"][0]["stop"] == 672.0
    # ② 成对同价双单（聚合仓位一笔、algo 两张同价）→ 两条 watching 都补上同一组价
    pos_pair = [{"instId": "HYPE-USDT-SWAP", "posSide": "long", "pos": "3.4", "avgPx": "69.482"}]
    algo_pair = [
        {"algoId": "AH1", "instId": "HYPE-USDT-SWAP", "ordType": "oco", "state": "live",
         "posSide": "long", "sz": "1.7", "slTriggerPx": "65.7", "tpTriggerPx": "75"},
        {"algoId": "AH2", "instId": "HYPE-USDT-SWAP", "ordType": "oco", "state": "live",
         "posSide": "long", "sz": "1.7", "slTriggerPx": "65.7", "tpTriggerPx": "75"},
    ]
    eF2 = bf_exec(FakeBF(cfg, positions=pos_pair, algos=algo_pair), [
        {"plan_id": "OLD2A", "inst": "HYPE-USDT-SWAP", "pos_side": "long", "risk": 6.45},
        {"plan_id": "OLD2B", "inst": "HYPE-USDT-SWAP", "pos_side": "long", "risk": 6.45},
    ])
    eF2.backfill_breakeven_fields()
    for w in eF2.state["watching"]:
        assert w["entry"] == 69.482 and w["stop"] == 65.7 and w["take_profit"] == 75.0, w
    # ③ 两个不同止损价 → 有歧义，拒绝补录
    algo_amb = [dict(algo_pair[0]), dict(algo_pair[1], algoId="AH3", slTriggerPx="64.0")]
    eF3 = bf_exec(FakeBF(cfg, positions=pos_pair, algos=algo_amb),
                  [{"plan_id": "OLD3", "inst": "HYPE-USDT-SWAP", "pos_side": "long", "risk": 6.45}])
    eF3.backfill_breakeven_fields()
    assert "entry" not in eF3.state["watching"][0] and "stop" not in eF3.state["watching"][0], \
        eF3.state["watching"]
    # ④ 找不到 algo → 不补
    eF4 = bf_exec(FakeBF(cfg, positions=pos_mu, algos=[]), [dict(w_old)])
    eF4.backfill_breakeven_fields()
    assert "entry" not in eF4.state["watching"][0] and "stop" not in eF4.state["watching"][0], \
        eF4.state["watching"]
    # ⑤ 仓位不存在 → 不补
    eF5 = bf_exec(FakeBF(cfg, positions=[], algos=algo_mu), [dict(w_old)])
    eF5.backfill_breakeven_fields()
    assert "entry" not in eF5.state["watching"][0] and "stop" not in eF5.state["watching"][0], \
        eF5.state["watching"]
    # breakeven_enabled=False（--once 模式）→ 不补录
    eF6 = bf_exec(FakeBF(cfg, positions=pos_mu, algos=algo_mu), [dict(w_old)])
    eF6.breakeven_enabled = False
    eF6.backfill_breakeven_fields()
    assert "entry" not in eF6.state["watching"][0], eF6.state["watching"]
    # v2.0.13 请求重试：GET 传输错误（SSL EOF）重试至 3 次尝试；POST 绝不重试
    class _Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{"code":"0","data":[]}'
    _orig_open, _orig_sleep = urllib.request.urlopen, time.sleep
    time.sleep = lambda s: None
    try:
        _n = {"c": 0}
        def _flaky(req, timeout=20):
            _n["c"] += 1
            if _n["c"] < 3:
                raise urllib.error.URLError("SSL: UNEXPECTED_EOF_WHILE_READING")
            return _Resp()
        urllib.request.urlopen = _flaky
        rc = OkxClient({**cfg, "dry_run": False, "demo": False})
        assert rc.request("GET", "/api/v5/account/positions")["code"] == "0" and _n["c"] == 3, _n
        _n["c"] = 0
        def _dead(req, timeout=20):
            _n["c"] += 1
            raise urllib.error.URLError("SSL: UNEXPECTED_EOF_WHILE_READING")
        urllib.request.urlopen = _dead
        try:
            rc.request("GET", "/api/v5/account/positions")
            raise AssertionError("GET 恒失败应抛 RuntimeError")
        except RuntimeError:
            pass
        assert _n["c"] == 3, _n
        _n["c"] = 0
        try:
            rc.request("POST", "/api/v5/trade/order", {"x": 1})
            raise AssertionError("POST 失败应立即抛 RuntimeError")
        except RuntimeError:
            pass
        assert _n["c"] == 1, "POST 不许重试（防重复下单）"
    finally:
        urllib.request.urlopen, time.sleep = _orig_open, _orig_sleep

    # ================= v2.0.17 回归 =================
    # F1 下单前 clOrdId 反查：单已存在 → 收编进 placed、不发下单 POST；
    # 查单异常 → BudgetWait 绝不盲下；已取消 → 照常下单
    class FakeDup(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if method == "GET" and "trade/order?" in path:
                calls.append((method, path, body_obj))
                return {"code": "0", "data": [{"ordId": "EXIST1", "state": "live",
                        "sz": "416", "avgPx": "0.30", "clOrdId": _clordid_for("TDUP")}]}
            return super().request(method, path, body_obj, signed)
    calls.clear()
    eD = fresh_exec(FakeDup(cfg))
    assert eD.place_plan(dict(plan, id="TDUP")), "反查到已存在单应收编并返回 True"
    assert [c for c in calls if c[0] == "POST" and "trade/order" in c[1]] == [], \
        "收编时不许再发下单 POST"
    assert eD.state["placed"] and eD.state["placed"][0]["ordId"] == "EXIST1", eD.state["placed"]
    assert eD.state["handled"].get("TDUP") == "placed", "收编也应与 placed 一起写 handled（F2a）"

    class FakeLookupFail(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if method == "GET" and "trade/order?" in path:
                raise RuntimeError("网络错误 GET /api/v5/trade/order: boom")
            return super().request(method, path, body_obj, signed)
    calls.clear()
    try:
        fresh_exec(FakeLookupFail(cfg)).place_plan(dict(plan, id="TLF"))
        raise AssertionError("查单异常应抛 BudgetWait")
    except BudgetWait:
        pass
    assert [c for c in calls if c[0] == "POST" and "trade/order" in c[1]] == [], \
        "查单异常绝不许盲下"

    class FakeCanceled(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if method == "GET" and "trade/order?" in path:
                calls.append((method, path, body_obj))
                return {"code": "0", "data": [{"ordId": "OLD1", "state": "canceled", "sz": "416"}]}
            return super().request(method, path, body_obj, signed)
    calls.clear()
    assert fresh_exec(FakeCanceled(cfg)).place_plan(dict(plan, id="TCAN")), \
        "已取消的旧单不应挡住正常下单"
    assert len([c for c in calls if c[0] == "POST" and "trade/order" in c[1]]) == 1

    # v2.0.20 回归：反查 code=51603（Order does not exist）= 无此单的正常
    # 回答，须放行走正常下单并记 placed（v2.0.19 前被当查询失败无限
    # BudgetWait，第一笔新单 R5-EU-SOXL 被永久卡住）
    class FakeNoOrder(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if method == "GET" and "trade/order?" in path:
                calls.append((method, path, body_obj))
                return {"code": "51603", "data": []}
            return super().request(method, path, body_obj, signed)
    calls.clear()
    eNO = fresh_exec(FakeNoOrder(cfg))
    assert eNO.place_plan(dict(plan, id="T51603")), "反查 51603 应视为无此单、照常下单"
    assert len([c for c in calls if c[0] == "POST" and "trade/order" in c[1]]) == 1, \
        "反查 51603 后应发出下单 POST"
    assert eNO.state["handled"].get("T51603") == "placed" and eNO.state["placed"], eNO.state

    # v2.0.20 回归：反查返回其他非 0 code（如 50011）仍按查询失败
    # BudgetWait、本轮绝不下单
    class FakeLookupOtherCode(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if method == "GET" and "trade/order?" in path:
                calls.append((method, path, body_obj))
                return {"code": "50011", "data": []}
            return super().request(method, path, body_obj, signed)
    calls.clear()
    try:
        fresh_exec(FakeLookupOtherCode(cfg)).place_plan(dict(plan, id="T50011"))
        raise AssertionError("反查其他非 0 code 应抛 BudgetWait")
    except BudgetWait:
        pass
    assert [c for c in calls if c[0] == "POST" and "trade/order" in c[1]] == [], \
        "反查其他非 0 code 绝不许下单"

    # F2a：正常下单成功后 handled 与 placed 同步就位
    eA = fresh_exec(Fake(cfg))
    assert eA.place_plan(dict(plan, id="TA2"))
    assert eA.state["handled"].get("TA2") == "placed" and eA.state["placed"], eA.state

    # F2b：load_json 损坏 → 默认状态带 recovered_corrupt 且坏文件被隔离；
    # 带标记时 place_plan 停单、不发出任何 POST
    import tempfile as _tfv
    with _tfv.TemporaryDirectory() as _td:
        _bad = os.path.join(_td, "state.json")
        with open(_bad, "w", encoding="utf-8") as f:
            f.write("{损坏的 json")
        _d = load_json(_bad, {"handled": {}, "placed": []})
        assert _d.get("recovered_corrupt") is True and os.path.exists(_bad + ".corrupt"), _d
    calls.clear()
    eRC = fresh_exec(Fake(cfg))
    eRC.state["recovered_corrupt"] = True
    try:
        eRC.place_plan(dict(plan, id="TRC"))
        raise AssertionError("recovered_corrupt 在位应停单（BudgetWait）")
    except BudgetWait:
        pass
    assert [c for c in calls if c[0] == "POST"] == [], "状态损坏停单时不许发出任何 POST"

    # F8 序关系：多单 stop≥entry、空单 tp≥entry → SkipPlan 且不下单
    calls.clear()
    try:
        fresh_exec(Fake(cfg)).place_plan(dict(plan, id="TBAD1", stop=0.31))
        raise AssertionError("多单 stop>entry 应 SkipPlan")
    except SkipPlan:
        pass
    try:
        fresh_exec(Fake(cfg)).place_plan(dict(plan, id="TBAD2", direction="short",
                                              stop=0.3205, take_profit=0.31))
        raise AssertionError("空单 tp>entry 应 SkipPlan")
    except SkipPlan:
        pass
    assert [c for c in calls if c[0] == "POST" and "trade/order" in c[1]] == [], \
        "序关系不过不许下单"

    # F7 市价单回退闸：拉不到现价 → BudgetWait 不下单；现价越 TP → SkipPlan；
    # 现价未越线但相对计划入场偏离 >5% → BudgetWait
    class FakeNoTick(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "market/ticker" in path:
                return {"code": "0", "data": []}
            return super().request(method, path, body_obj, signed)
    calls.clear()
    try:
        fresh_exec(FakeNoTick(cfg)).place_plan(dict(plan, id="TNT", market=True))
        raise AssertionError("市价单拉不到现价应 BudgetWait")
    except BudgetWait:
        pass
    assert [c for c in calls if c[0] == "POST" and "trade/order" in c[1]] == [], \
        "无现价不许用计划价估算张数下单"

    class FakeTickPx(Fake):
        def __init__(self, cfg, last):
            super().__init__(cfg)
            self._tk = last
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "market/ticker" in path:
                return {"code": "0", "data": [{"last": self._tk}]}
            return super().request(method, path, body_obj, signed)
    try:
        fresh_exec(FakeTickPx(cfg, "0.35")).place_plan(dict(plan, id="TOB", market=True))
        raise AssertionError("现价 0.35 ≥ TP 0.3415 应 SkipPlan")
    except SkipPlan:
        pass
    try:
        fresh_exec(FakeTickPx(cfg, "0.32")).place_plan(dict(plan, id="TDV", market=True))
        raise AssertionError("现价 0.32 相对入场 0.30 偏离 6.7% 应 BudgetWait")
    except BudgetWait:
        pass

    # F5+F6 喂单序号哈希绑定：哈希符接受、哈希不符整对作废、双源取大、旧格式兼容
    _ordA = json.dumps([{"id": "HA"}])
    _ordB = json.dumps([{"id": "HB"}])
    _hA = hashlib.sha256(_ordA.encode("utf-8")).hexdigest()
    _hB = hashlib.sha256(_ordB.encode("utf-8")).hexdigest()

    def _pair_exec(table):
        e = fresh_exec(Fake(cfg))
        def _fu(url):
            src = "raw" if "raw.githubusercontent" in url else "jsd"
            for k, v in table.get(src, {}).items():
                if url.endswith("/" + k):
                    return v
            return None
        e._fetch_url = _fu
        return e

    assert _pair_exec({"raw": {"orders.json": _ordA, "feed_seq.txt": f"7:{_hA}"},
                       "jsd": {"orders.json": _ordA, "feed_seq.txt": f"7:{_hA}"}}
                      )._fetch_feed_pair() == (7, _ordA), "哈希相符应接受"
    assert _pair_exec({"raw": {"orders.json": _ordA, "feed_seq.txt": "7:deadbeef"},
                       "jsd": {"orders.json": _ordB, "feed_seq.txt": f"5:{_hB}"}}
                      )._fetch_feed_pair() == (5, _ordB), "哈希不符的源应整对作废、落到另一有效源"
    assert _pair_exec({"raw": {"orders.json": _ordA, "feed_seq.txt": f"9:{_hA}"},
                       "jsd": {"orders.json": _ordB, "feed_seq.txt": f"7:{_hB}"}}
                      )._fetch_feed_pair() == (9, _ordA), "双源都有效应取 seq 较大者"
    assert _pair_exec({"raw": {"orders.json": _ordA, "feed_seq.txt": "3"},
                       "jsd": {"orders.json": _ordA, "feed_seq.txt": "3"}}
                      )._fetch_feed_pair() == (3, _ordA), "旧格式纯整数序号应兼容接受"
    assert _pair_exec({"raw": {"orders.json": _ordA, "feed_seq.txt": "7:deadbeef"},
                       "jsd": {"orders.json": _ordB, "feed_seq.txt": "5:deadbeef"}}
                      )._fetch_feed_pair() == (None, None), "双源哈希都不符应整轮无有效对"

    # F3 版本防降级：远端 ≤ 本机或 ≤ max_seen 不更新；严格更大才更新并抬高 max_seen
    _saved_op, _saved_sp = globals()["ORDERS_PATH"], globals()["SELF_PATH"]
    try:
        with _tfv.TemporaryDirectory() as _td:
            globals()["ORDERS_PATH"] = os.path.join(_td, "orders.json")
            globals()["SELF_PATH"] = os.path.join(_td, "okx_executor.py")
            eV = fresh_exec(Fake(cfg))
            eV._no_exec = True
            _upd = []
            eV._self_update = lambda v, **_kw: _upd.append(v) or True
            _vmap = {"orders.json": "[]", "feed_seq.txt": "1", "executor_version.txt": "1.0"}
            eV._fetch_url = lambda url: next((v for k, v in _vmap.items()
                                              if url.endswith("/" + k)), None)
            eV._sync_feed()
            assert _upd == [], "远端旧版本 1.0 不许触发更新（防降级）"
            _vmap["executor_version.txt"] = "9.9"
            eV._sync_feed()
            assert _upd == ["9.9"] and eV.state.get("max_seen_version") == "9.9", eV.state
            _vmap["executor_version.txt"] = "9.8"
            eV._sync_feed()
            assert _upd == ["9.9"], "9.8 虽大于本机但 ≤ 历史最高 9.9，应拒绝"
    finally:
        globals()["ORDERS_PATH"], globals()["SELF_PATH"] = _saved_op, _saved_sp

    # F15 畸形计划堵轮：坏条跳过并标 handled、好条照常下单、整轮不中断
    _saved_op2 = globals()["ORDERS_PATH"]
    try:
        with _tfv.TemporaryDirectory() as _td:
            _op = os.path.join(_td, "orders.json")
            globals()["ORDERS_PATH"] = _op
            with open(_op, "w", encoding="utf-8") as f:
                json.dump([{"id": "BAD1"}, "垃圾字符串",
                           {"id": "BAD2", "symbol": "NESUSDT", "direction": "long",
                            "margin_usdt": "abc"},
                           dict(plan, id="GOOD1", market=True)], f)
            eT = fresh_exec(Fake(cfg))
            eT._last_sync = time.time()
            eT._last_beat = time.time()
            eT.breakeven_enabled = False
            eT.tick()
            assert eT.state["handled"].get("BAD1") == "skipped_malformed", eT.state["handled"]
            assert eT.state["handled"].get("BAD2") == "skipped_malformed", eT.state["handled"]
            assert eT.state["handled"].get("GOOD1") == "placed", "畸形条不许堵住后面的好单"
    finally:
        globals()["ORDERS_PATH"] = _saved_op2

    # F4 急停撤单覆盖 partially_filled
    class FakeStop(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if method == "GET" and "trade/order?" in path:
                calls.append((method, path, body_obj))
                return {"code": "0", "data": [{"state": "partially_filled", "accFillSz": "10"}]}
            if "cancel-order" in path:
                calls.append((method, path, body_obj))
                return {"code": "0", "data": [{"sCode": "0", "sMsg": ""}]}
            return super().request(method, path, body_obj, signed)
    eS = fresh_exec(FakeStop(cfg))
    eS.state["placed"] = [{"plan_id": "SP1", "inst": "NES-USDT-SWAP", "ordId": "O1",
                           "placed_at": 0, "leg": "tp1", "pos_side": "long",
                           "timeout_hours": 4, "risk": 5.0}]
    calls.clear()
    eS.cancel_all_open()
    assert len([c for c in calls if "cancel-order" in c[1]]) == 1, \
        "partially_filled 急停也必须撤单"

    # F13 查询 code 非 0 不当事实：reconcile 不得了结；order_status 抛错；
    # manage_placed 撤单 sCode 非 0 保留 placed、为 0 才摘除
    class FakeBadCode(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "account/positions" in path and "positions-history" not in path:
                return {"code": "51000", "data": [], "msg": "boom"}
            return super().request(method, path, body_obj, signed)
    eR = fresh_exec(FakeBadCode(cfg))
    eR.state["watching"] = [{"plan_id": "R1", "inst": "NES-USDT-SWAP",
                             "pos_side": "long", "risk": 8.0}]
    eR.reconcile_positions()
    assert len(eR.state["watching"]) == 1, "positions 返回 code 非 0 时不许判了结"

    class FakeBadOrd(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if method == "GET" and "trade/order?" in path:
                return {"code": "51000", "data": [], "msg": "boom"}
            return super().request(method, path, body_obj, signed)
    try:
        FakeBadOrd(cfg).order_status("NES-USDT-SWAP", "O1")
        raise AssertionError("order_status code 非 0 应抛 RuntimeError")
    except RuntimeError:
        pass

    class FakeCancel(Fake):
        def __init__(self, cfg, scode):
            super().__init__(cfg)
            self._scode = scode
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if method == "GET" and "trade/order?" in path:
                calls.append((method, path, body_obj))
                return {"code": "0", "data": [{"state": "live", "accFillSz": "0"}]}
            if "cancel-order" in path:
                calls.append((method, path, body_obj))
                return {"code": "0", "data": [{"sCode": self._scode, "sMsg": ""}]}
            return super().request(method, path, body_obj, signed)
    _pold = {"plan_id": "MP1", "inst": "NES-USDT-SWAP", "ordId": "O9",
             "placed_at": 0, "leg": "tp1", "pos_side": "long",
             "timeout_hours": 4, "risk": 5.0}
    eM = fresh_exec(FakeCancel(cfg, "51000"))
    eM.state["placed"] = [dict(_pold)]
    eM.manage_placed()
    assert len(eM.state["placed"]) == 1, "撤单 sCode 非 0 应保留 placed"
    eM2 = fresh_exec(FakeCancel(cfg, "0"))
    eM2.state["placed"] = [dict(_pold)]
    eM2.manage_placed()
    assert eM2.state["placed"] == [], "撤单 sCode=0 才摘除 placed"

    # F12 保本 amend 返回 sCode 非 0 → 清除缓存 algo_id，下轮重新认单
    calls.clear()
    eB8 = be_exec(FakeBE(cfg, last="0.33", amend_ok=False), [dict(w_long)])
    eB8.manage_breakeven()
    assert not eB8.state["watching"][0].get("algo_id"), \
        "amend sCode 非 0 应清除缓存的 algo_id（F12）"
    assert not eB8.state["watching"][0].get("breakeven_moved")

    # F11 保本补录张数唯一性：同价不同张数的候选 algo → 拒绝补录
    algo_diff_sz = [dict(algo_pair[0]), dict(algo_pair[1], algoId="AH4", sz="3.4")]
    eF7 = bf_exec(FakeBF(cfg, positions=pos_pair, algos=algo_diff_sz),
                  [{"plan_id": "OLD7", "inst": "HYPE-USDT-SWAP", "pos_side": "long",
                    "risk": 6.45}])
    eF7.backfill_breakeven_fields()
    assert "entry" not in eF7.state["watching"][0] \
        and "stop" not in eF7.state["watching"][0], eF7.state["watching"]

    # F16 save_json 落盘：写后可读回、无 .tmp 残留
    save_json(STATE_PATH, {"fsync_probe": 1})
    assert load_json(STATE_PATH, {}).get("fsync_probe") == 1
    assert not os.path.exists(STATE_PATH + ".tmp")

    # ================= v2.0.18 平仓指令通道 =================
    # commands_seq 解析：新格式带哈希、旧格式纯整数、垃圾值/空值
    assert _parse_feed_seq("3:" + "ab" * 32) == (3, "ab" * 32)
    assert _parse_feed_seq("3") == (3, None)
    assert _parse_feed_seq("垃圾") == (None, None)
    assert _parse_feed_seq(None) == (None, None)

    # commands 对拉取（与 feed 同构）：哈希符接受、哈希不符整对作废、双源取大、旧格式兼容
    _cmdA = json.dumps([{"id": "CLOSE-A", "action": "close", "symbol": "PIEVERSEUSDT"}])
    _cmdB = json.dumps([{"id": "CLOSE-B", "action": "close", "symbol": "PIEVERSEUSDT"}])
    _chA = hashlib.sha256(_cmdA.encode("utf-8")).hexdigest()
    _chB = hashlib.sha256(_cmdB.encode("utf-8")).hexdigest()

    def _cmdpair_exec(table):
        e = fresh_exec(Fake(cfg))
        def _fu(url):
            src = "raw" if "raw.githubusercontent" in url else "jsd"
            for k, v in table.get(src, {}).items():
                if url.endswith("/" + k):
                    return v
            return None
        e._fetch_url = _fu
        return e
    assert _cmdpair_exec({"raw": {"commands.json": _cmdA, "commands_seq.txt": f"7:{_chA}"},
                          "jsd": {"commands.json": _cmdA, "commands_seq.txt": f"7:{_chA}"}}
                         )._fetch_commands_pair() == (7, _cmdA), "指令哈希相符应接受"
    assert _cmdpair_exec({"raw": {"commands.json": _cmdA, "commands_seq.txt": "7:deadbeef"},
                          "jsd": {"commands.json": _cmdB, "commands_seq.txt": f"5:{_chB}"}}
                         )._fetch_commands_pair() == (5, _cmdB), "指令哈希不符的源应整对作废"
    assert _cmdpair_exec({"raw": {"commands.json": _cmdA, "commands_seq.txt": f"9:{_chA}"},
                          "jsd": {"commands.json": _cmdB, "commands_seq.txt": f"7:{_chB}"}}
                         )._fetch_commands_pair() == (9, _cmdA), "指令双源都有效应取 seq 较大者"
    assert _cmdpair_exec({"raw": {"commands.json": _cmdA, "commands_seq.txt": "3"},
                          "jsd": {"commands.json": _cmdA, "commands_seq.txt": "3"}}
                         )._fetch_commands_pair() == (3, _cmdA), "指令旧格式纯整数序号应兼容接受"

    # close 指令分发（mock 网络层）：全平走 close-position、部分平走 reduce-only
    _pos_pv = [{"instId": "PIEVERSE-USDT-SWAP", "posSide": "long", "pos": "8.6", "avgPx": "2.8801"}]

    class FakeCmd(Fake):
        def __init__(self, cfg, positions=None):
            super().__init__(cfg)
            self._cmd_pos = positions
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "close-position" in path:
                calls.append((method, path, body_obj))
                return {"code": "0", "data": [{"instId": "PIEVERSE-USDT-SWAP", "posSide": "long"}]}
            if "account/positions" in path and "positions-history" not in path:
                calls.append((method, path, body_obj))
                return {"code": "0", "data": self._cmd_pos or []}
            return super().request(method, path, body_obj, signed)

    def close_posts():
        return [c for c in calls if c[0] == "POST" and "close-position" in c[1]]

    def reduce_posts():
        return [c for c in calls if c[0] == "POST" and "trade/order" in c[1]
                and (c[2] or {}).get("reduceOnly")]

    # 全平：fraction=1.0 走 close-position（isolated＋posSide）；缺省 fraction 同样全平
    calls.clear()
    eC1 = fresh_exec(FakeCmd(cfg, positions=_pos_pv))
    eC1._process_commands([{"id": "CLOSE-F1", "action": "close", "symbol": "PIEVERSEUSDT", "fraction": 1.0}])
    cp = close_posts()
    assert len(cp) == 1 and cp[0][2]["instId"] == "PIEVERSE-USDT-SWAP" \
        and cp[0][2]["mgnMode"] == "isolated" and cp[0][2]["posSide"] == "long", cp
    assert eC1.state["handled_commands"].get("CLOSE-F1") == "closed_full", eC1.state["handled_commands"]
    eC1._process_commands([{"id": "CLOSE-F2", "action": "close", "symbol": "PIEVERSEUSDT"}])
    assert eC1.state["handled_commands"].get("CLOSE-F2") == "closed_full", "缺省 fraction 应按 1.0 全平"
    assert len(close_posts()) == 2
    # 重复 id 不重复执行
    eC1._process_commands([{"id": "CLOSE-F1", "action": "close", "symbol": "PIEVERSEUSDT", "fraction": 1.0}])
    assert len(close_posts()) == 2, "已 handled 的指令 id 不许重复执行"
    # 部分平 fraction=0.5：8.6 张 × 0.5 按 lot=1 向下取整 = 4 张 reduce-only 市价卖单
    calls.clear()
    eC2 = fresh_exec(FakeCmd(cfg, positions=_pos_pv))
    eC2._process_commands([{"id": "CLOSE-P1", "action": "close", "symbol": "PIEVERSEUSDT", "fraction": 0.5}])
    rp = reduce_posts()
    assert len(rp) == 1 and rp[0][2]["sz"] == "4" and rp[0][2]["side"] == "sell" \
        and rp[0][2]["ordType"] == "market" and rp[0][2]["reduceOnly"] is True, rp
    assert rp[0][2]["clOrdId"] == "CLOSEP1", rp[0][2]
    assert close_posts() == [], "部分平不许走 close-position"
    assert eC2.state["handled_commands"].get("CLOSE-P1") == "closed_partial"
    # 无持仓：跳过标 handled、不发任何 POST、不报错
    calls.clear()
    eC3 = fresh_exec(FakeCmd(cfg, positions=[]))
    eC3._process_commands([{"id": "CLOSE-N1", "action": "close", "symbol": "PIEVERSEUSDT"}])
    assert eC3.state["handled_commands"].get("CLOSE-N1") == "skipped_no_position"
    assert [c for c in calls if c[0] == "POST"] == [], "无持仓不许发任何 POST"
    # 畸形指令与未知 action：逐条跳过不堵轮，后面的好指令照常执行
    calls.clear()
    eC4 = fresh_exec(FakeCmd(cfg, positions=_pos_pv))
    eC4._process_commands(["垃圾字符串", {"action": "close"}, {"id": "CLOSE-X", "symbol": "PIEVERSEUSDT"},
                           {"id": "CLOSE-U1", "action": "open", "symbol": "PIEVERSEUSDT"},
                           {"id": "CLOSE-G1", "action": "close", "symbol": "PIEVERSEUSDT"}])
    assert eC4.state["handled_commands"].get("CLOSE-U1") == "skipped_action"
    assert eC4.state["handled_commands"].get("CLOSE-G1") == "closed_full", "畸形条不许堵住后面的好指令"
    assert len(close_posts()) == 1
    # 指令同步全链：序号回退整轮忽略；新序号同步落盘并立即执行；启用序号后无序号源忽略
    _saved_cp = globals()["COMMANDS_PATH"]
    try:
        with _tfv.TemporaryDirectory() as _td:
            _cp = os.path.join(_td, "commands.json")
            globals()["COMMANDS_PATH"] = _cp
            eC5 = fresh_exec(FakeCmd(cfg, positions=_pos_pv))
            eC5.state["commands_seq"] = 5
            _cmap = {"commands.json": _cmdA, "commands_seq.txt": "3"}
            eC5._fetch_url = lambda url: next((v for k, v in _cmap.items()
                                               if url.endswith("/" + k)), None)
            eC5._sync_commands()
            assert not os.path.exists(_cp), "序号回退的旧指令应整轮忽略、不落盘"
            assert "CLOSE-A" not in eC5.state.get("handled_commands", {})
            _cmap = {"commands.json": _cmdA, "commands_seq.txt": f"6:{_chA}"}
            eC5._sync_commands()
            assert json.loads(open(_cp, encoding="utf-8").read())[0]["id"] == "CLOSE-A", "新序号指令应同步落盘"
            assert eC5.state["handled_commands"].get("CLOSE-A") == "closed_full", "同步后应立即执行平仓指令"
            assert eC5.state["commands_seq"] == 6
            _cmap = {"commands.json": _cmdB}
            eC5._sync_commands()
            assert "CLOSE-B" not in eC5.state["handled_commands"], "无序号指令在启用序号后应被忽略"
    finally:
        globals()["COMMANDS_PATH"] = _saved_cp

    # ================= v2.0.30 commands ntfy 送达即执行 =================
    # GitHub 序号落后于本地已同步序号（ntfy 已先行落盘）时，
    # _sync_commands 改处理本地 commands.json：本地新指令照常执行、
    # GitHub 侧的旧序号指令不被执行、close-position 恰好发一次
    _saved_cp2 = globals()["COMMANDS_PATH"]
    try:
        with _tfv.TemporaryDirectory() as _td:
            _cp = os.path.join(_td, "commands.json")
            globals()["COMMANDS_PATH"] = _cp
            _cmdL = json.dumps([{"id": "CLOSE-L1", "action": "close", "symbol": "PIEVERSEUSDT"}])
            with open(_cp, "w", encoding="utf-8") as f:
                f.write(_cmdL)
            calls.clear()
            eC6 = fresh_exec(FakeCmd(cfg, positions=_pos_pv))
            eC6.state["commands_seq"] = 7
            _cmap = {"commands.json": _cmdA, "commands_seq.txt": "5"}
            eC6._fetch_url = lambda url: next((v for k, v in _cmap.items()
                                               if url.endswith("/" + k)), None)
            eC6._sync_commands()
            assert eC6.state["handled_commands"].get("CLOSE-L1") == "closed_full", \
                eC6.state.get("handled_commands")
            assert "CLOSE-A" not in eC6.state["handled_commands"], "GitHub 旧序号指令不许被执行"
            assert len(close_posts()) == 1, close_posts()
    finally:
        globals()["COMMANDS_PATH"] = _saved_cp2

    # ================= v2.0.27 cancel 撤单指令 =================
    # 假客户端：order_status 报可控 accFillSz、cancel_order 报可控 sCode
    # 并计数撤单调用（密封口径同全段：假传输＋临时状态路径）
    class FakeCancelCmd(Fake):
        def __init__(self, cfg, fill="0", scode="0", ostate="live"):
            super().__init__(cfg)
            self._fill = fill
            self._scode = scode
            self._ostate = ostate
            self.cancel_calls = 0
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if method == "GET" and "trade/order?" in path:
                calls.append((method, path, body_obj))
                return {"code": "0", "data": [{"state": self._ostate, "accFillSz": self._fill}]}
            if "cancel-order" in path:
                calls.append((method, path, body_obj))
                self.cancel_calls += 1
                return {"code": "0", "data": [{"sCode": self._scode, "sMsg": ""}]}
            return super().request(method, path, body_obj, signed)

    _pcxl = {"plan_id": "PCXL1", "inst": "NES-USDT-SWAP", "ordId": "OC1",
             "placed_at": 0, "leg": "tp1", "pos_side": "long",
             "timeout_hours": 4, "risk": 5.0}
    # (a) 在挂未成交单：撤成 → placed 摘除、标 handled、cancel_order 恰好 1 次
    fc1 = FakeCancelCmd(cfg, fill="0", scode="0")
    eX1 = fresh_exec(fc1)
    eX1.state["placed"] = [dict(_pcxl)]
    eX1._process_commands([{"id": "CXL-1", "action": "cancel",
                            "plan_id": "PCXL1", "symbol": "NESUSDT"}])
    assert eX1.state["placed"] == [], eX1.state["placed"]
    assert eX1.state["handled_commands"].get("CXL-1") == "cancelled", \
        eX1.state["handled_commands"]
    assert fc1.cancel_calls == 1, fc1.cancel_calls
    # (b) 未知 plan_id：如实标 skipped_unknown（不假报已撤）、零撤单、原条目不动
    fc2 = FakeCancelCmd(cfg)
    eX2 = fresh_exec(fc2)
    eX2.state["placed"] = [dict(_pcxl)]
    eX2._process_commands([{"id": "CXL-2", "action": "cancel",
                            "plan_id": "NOPE", "symbol": "NESUSDT"}])
    assert eX2.state["handled_commands"].get("CXL-2") == "skipped_unknown_plan_not_placed"  # v2.0.47② 如实回报
    assert fc2.cancel_calls == 0
    assert len(eX2.state["placed"]) == 1
    # (c) 部分成交（accFillSz>0）：撤成、标 handled，条目保留交 manage_placed 转 watching
    fc3 = FakeCancelCmd(cfg, fill="3", scode="0")
    eX3 = fresh_exec(fc3)
    eX3.state["placed"] = [dict(_pcxl)]
    eX3._process_commands([{"id": "CXL-3", "action": "cancel",
                            "plan_id": "PCXL1", "symbol": "NESUSDT"}])
    assert eX3.state["handled_commands"].get("CXL-3") == "cancelled_partial_kept", \
        eX3.state["handled_commands"]
    assert len(eX3.state["placed"]) == 1, "部分成交条目须保留跟踪"
    assert fc3.cancel_calls == 1
    # (d) 撤单 sCode 非 0：异常路径 → 不标 handled、条目保留，下轮重试
    fc4 = FakeCancelCmd(cfg, fill="0", scode="51400")
    eX4 = fresh_exec(fc4)
    eX4.state["placed"] = [dict(_pcxl)]
    eX4._process_commands([{"id": "CXL-4", "action": "cancel",
                            "plan_id": "PCXL1", "symbol": "NESUSDT"}])
    assert "CXL-4" not in eX4.state["handled_commands"], eX4.state["handled_commands"]
    assert len(eX4.state["placed"]) == 1
    # 缺 plan_id：跳过标 handled、不发撤单
    fc5 = FakeCancelCmd(cfg)
    eX5 = fresh_exec(fc5)
    eX5._process_commands([{"id": "CXL-5", "action": "cancel", "symbol": "NESUSDT"}])
    assert eX5.state["handled_commands"].get("CXL-5") == "skipped_no_plan_id"
    assert fc5.cancel_calls == 0
    # (f) v2.0.28：订单已成交（state=filled）→ 不强撤、标 handled
    # （备注 already_filled）、条目保留交 manage_placed 转 watching
    fc6 = FakeCancelCmd(cfg, fill="5", ostate="filled")
    eX6 = fresh_exec(fc6)
    eX6.state["placed"] = [dict(_pcxl)]
    eX6._process_commands([{"id": "CXL-6", "action": "cancel",
                            "plan_id": "PCXL1", "symbol": "NESUSDT"}])
    assert eX6.state["handled_commands"].get("CXL-6") == "already_filled", \
        eX6.state["handled_commands"]
    assert fc6.cancel_calls == 0, fc6.cancel_calls
    assert len(eX6.state["placed"]) == 1, "已成交条目须保留跟踪"
    # (g) v2.0.28：订单已被撤（state=canceled）且零成交 → 不强撤、
    # 标 handled、条目当场摘除
    fc7 = FakeCancelCmd(cfg, fill="0", ostate="canceled")
    eX7 = fresh_exec(fc7)
    eX7.state["placed"] = [dict(_pcxl)]
    eX7._process_commands([{"id": "CXL-7", "action": "cancel",
                            "plan_id": "PCXL1", "symbol": "NESUSDT"}])
    assert eX7.state["handled_commands"].get("CXL-7") == "cancelled", \
        eX7.state["handled_commands"]
    assert fc7.cancel_calls == 0, fc7.cancel_calls
    assert eX7.state["placed"] == [], eX7.state["placed"]

    # ---- v2.0.19 账户快照上报（mock HTTP 层：FakeSnap 管 OKX、_gh_http 替身管 GitHub）----
    class FakeSnap(Fake):
        def __init__(self, cfg):
            super().__init__(cfg)
            self.reqs = []
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            self.reqs.append(path)
            if "positions-history" in path:
                return {"code": "0", "data": [{"instId": "SOXL-USDT-SWAP",
                        "realizedPnl": "10.4884", "closeAvgPx": "42.73",
                        "uTime": "1764569287000"}]}
            if "account/balance" in path:
                return {"code": "0", "data": [{"details": [
                    {"ccy": "USDT", "eq": "330.50", "availBal": "110.25"}]}]}
            if "account/positions" in path:
                return {"code": "0", "data": [
                    {"instId": "PIEVERSE-USDT-SWAP", "posSide": "long", "pos": "8.6",
                     "avgPx": "2.8801", "upl": "1.23", "margin": "49.52"},
                    {"instId": "NES-USDT-SWAP", "posSide": "net", "pos": "0",
                     "avgPx": "0", "upl": "0", "margin": "0"}]}
            if "orders-algo-pending" in path:
                # v2.0.36：快照逐仓 algos 汇总的假数据（PIEVERSE 在场仓的 OCO 单）
                return {"code": "0", "data": [{"algoId": "A9", "instId": "PIEVERSE-USDT-SWAP",
                        "ordType": "oco", "state": "live", "posSide": "long", "sz": "8.6",
                        "slTriggerPx": "2.7", "tpTriggerPx": "3.1"}]}
            return super().request(method, path, body_obj, signed)

    def _snap_exec(token, gh):
        e = fresh_exec(FakeSnap(cfg))
        e.cfg = dict(cfg, github_token=token)
        e._gh_http = gh
        return e

    # v2.0.21 密封：整段快照测试期间把 GH_TOKEN_PATH 指向临时目录里一个不存在的
    # 文件——手机上 HERE 旁就放着快照通道的真实 github_token.txt，不密封则排在前面
    # 的「token 为空」例会经 _resolve_github_token 回退拿到真 token、发出真实请求
    # （v2.0.20 手机自测在此断言必挂，真请求还会把仓库快照覆盖成测试形状的空数据）；
    # txt 回退例在段内把该路径写成它自己的临时文件、用完删除。save/restore 只此一处：
    # 段末 finally 恢复原值并清理临时目录。
    # 场景说明：脚本同目录放有真实 github_token.txt 时跑 --selftest 必须全过且零真实
    # 请求——该场景已于 v2.0.21 人工模拟验证（运行时自测无法自创同目录文件场景，
    # 故不在自测内自动复现，只留此注释备查）。
    import tempfile as _tfs
    _saved_gtp = globals()["GH_TOKEN_PATH"]
    _snap_td = _tfs.TemporaryDirectory()
    globals()["GH_TOKEN_PATH"] = os.path.join(_snap_td.name, "github_token.txt")
    try:
        # token 为空：不上报，且 OKX 与 GitHub 两侧都零请求
        _gh0 = []
        eS0 = _snap_exec("", lambda m, u, t, b=None: _gh0.append((m, u)) or (200, None))
        eS0._maybe_upload_snapshot()
        assert _gh0 == [] and eS0.client.reqs == [], "token 为空必须整段跳过、零请求"
        # token 有值＋仓库还没有快照文件（GET 404 → 创建分支，PUT 不带 sha）
        _gh1 = []
        def _gh_create(method, url, token, body_obj=None):
            _gh1.append((method, url, body_obj))
            if method == "GET":
                return 404, None
            return 201, {"content": {"name": "account_snapshot.json"}}
        eS1 = _snap_exec("tok-test", _gh_create)
        eS1._maybe_upload_snapshot()
        _puts1 = [c for c in _gh1 if c[0] == "PUT"]
        assert len(_puts1) == 1 and "sha" not in _puts1[0][2], _gh1
        assert all(c[1].endswith("/repos/merlinvoya/okx-feed-7f3k9x/contents/account_snapshot.json")
                   for c in _gh1), "token 只许碰 account_snapshot.json 一个路径"
        _snap = json.loads(base64.b64decode(_puts1[0][2]["content"]).decode("utf-8"))
        assert _snap["balance"]["total"] == 330.50 and _snap["balance"]["available"] == 110.25, _snap
        assert len(_snap["positions"]) == 1 and _snap["positions"][0]["symbol"] == "PIEVERSEUSDT" \
            and _snap["positions"][0]["direction"] == "long" \
            and _snap["positions"][0]["size"] == 8.6, _snap["positions"]
        # v2.0.36：快照顶层 version 与逐仓 algos 汇总（sl/tp 触发价与张数）
        assert _snap["version"] == VERSION, _snap.get("version")
        # v2.0.41：快照顶层 applied_seqs 与 waiting_plans 字段在位
        assert set(_snap["applied_seqs"]) == {"feed", "commands", "watch"}, _snap.get("applied_seqs")
        assert isinstance(_snap["waiting_plans"], list), _snap.get("waiting_plans")
        assert all(set(w) >= {"id", "symbol", "direction", "entry", "margin_usdt",
                              "required_available"} for w in _snap["waiting_plans"]), \
            _snap["waiting_plans"]
        assert _snap["positions"][0]["algos"] == [{"sl": 2.7, "tp": 3.1, "sz": 8.6, "sl_type": None, "tp_type": None}], \
            _snap["positions"]
        assert _snap["recent_history"][0]["realized_pnl"] == 10.4884 \
            and _snap["recent_history"][0]["close_px"] == 42.73, _snap["recent_history"]
        assert "tok-test" not in json.dumps(_snap), "快照内容不许含 token"
        # 节流：5 分钟内再调不许发新请求
        eS1._maybe_upload_snapshot()
        assert len([c for c in _gh1 if c[0] == "PUT"]) == 1, "节流期内不许重复上报"
        # 已有文件（GET 200 带 sha → 更新分支，sha 原样传递）
        _gh2 = []
        def _gh_update(method, url, token, body_obj=None):
            _gh2.append((method, url, body_obj))
            if method == "GET":
                return 200, {"sha": "abc123sha"}
            return 200, {}
        eS1._gh_http = _gh_update
        eS1._last_snapshot = 0.0
        eS1._maybe_upload_snapshot()
        _puts2 = [c for c in _gh2 if c[0] == "PUT"]
        assert len(_puts2) == 1 and _puts2[0][2].get("sha") == "abc123sha", _gh2
        # PUT 失败：不抛异常、不影响后续，且失败后不许立刻重试（节流位已占）
        _gh3 = []
        def _gh_fail(method, url, token, body_obj=None):
            _gh3.append(method)
            if method == "GET":
                return 404, None
            return 500, None
        eS3 = _snap_exec("tok-test", _gh_fail)
        eS3._maybe_upload_snapshot()
        eS3._maybe_upload_snapshot()
        assert _gh3.count("PUT") == 1, "PUT 失败只记日志、不许重试"
        # v2.0.21：余额取不到（balance.total=None）→ 整段跳过、GitHub 零请求，防空快照覆盖好快照
        class FakeSnapNoBal(FakeSnap):
            def request(self, method, path, body_obj=None, signed=True, **_kw):
                if "account/balance" in path:
                    self.reqs.append(path)
                    return {"code": "0", "data": []}
                return super().request(method, path, body_obj, signed)
        _gh7 = []
        eS7 = fresh_exec(FakeSnapNoBal(cfg))
        eS7.cfg = dict(cfg, github_token="tok-test")
        eS7._gh_http = lambda m, u, t, b=None: _gh7.append(m) or (200, None)
        eS7._maybe_upload_snapshot()
        assert _gh7 == [], "balance.total 为 None 必须跳过上报、GitHub 零请求"
        # token 回退路线：config 字段为空、临时目录 github_token.txt 有值 → 正常上报且用的就是文件里的 token；
        # 两处都有值时 config 优先；文件不存在时按未开启处理、零请求
        _gtp = globals()["GH_TOKEN_PATH"]  # 段级密封路径，此刻文件尚不存在，txt 例自己写入、用完删除
        with open(_gtp, "w", encoding="utf-8") as f:
            f.write("  tok-from-txt\n")
        _gh4 = []
        def _gh_txt(method, url, token, body_obj=None):
            _gh4.append((method, url, token))
            if method == "GET":
                return 404, None
            return 201, {}
        eS4 = _snap_exec("", _gh_txt)
        eS4._maybe_upload_snapshot()
        _puts4 = [c for c in _gh4 if c[0] == "PUT"]
        assert len(_puts4) == 1 and _puts4[0][2] == "tok-from-txt", _gh4
        _gh5 = []
        def _gh_txt2(method, url, token, body_obj=None):
            _gh5.append((method, url, token))
            if method == "GET":
                return 404, None
            return 201, {}
        eS5 = _snap_exec("tok-from-config", _gh_txt2)
        eS5._maybe_upload_snapshot()
        _puts5 = [c for c in _gh5 if c[0] == "PUT"]
        assert len(_puts5) == 1 and _puts5[0][2] == "tok-from-config", _gh5
        os.remove(_gtp)
        _gh6 = []
        eS6 = _snap_exec("", lambda m, u, t, b=None: _gh6.append(m) or (200, None))
        eS6._maybe_upload_snapshot()
        assert _gh6 == [] and eS6.client.reqs == [], "txt 文件不存在必须按未开启处理、零请求"
    finally:
        globals()["GH_TOKEN_PATH"] = _saved_gtp
        _snap_td.cleanup()

    # ---- v2.0.23 ntfy 推送通道（_ntfy_open 假流注入＋直调消息处理，全程不联网）----
    _master = b"0123456789abcdef0123456789abcdef"
    _pt = json.dumps({"kind": "orders", "seq": 3, "data": [{"id": "N1"}]}).encode("utf-8")
    _ct = _ntfy_encrypt(_master, _pt)
    assert _ntfy_decrypt(_master, _ct) == _pt, "ntfy 加解密往返应一致"
    assert _ntfy_topic(_master).startswith("okxfd-") and len(_ntfy_topic(_master)) == 30
    _raw = bytearray(base64.b64decode(_ct)); _raw[-1] ^= 1
    assert _ntfy_decrypt(_master, base64.b64encode(bytes(_raw)).decode()) is None, "tag 被篡改必须丢弃"
    _raw2 = bytearray(base64.b64decode(_ct)); _raw2[20] ^= 1
    assert _ntfy_decrypt(_master, base64.b64encode(bytes(_raw2)).decode()) is None, "密文被篡改必须丢弃"
    assert _ntfy_decrypt(b"fedcba9876543210fedcba9876543210", _ct) is None, "错误 master 必须解不开"
    assert _ntfy_decrypt(_master, "不是base64!!") is None, "非 base64 必须丢弃"

    def _ntfy_msg(obj):
        return _ntfy_encrypt(_master, json.dumps(obj).encode("utf-8"))

    _saved_op3, _saved_cp3 = globals()["ORDERS_PATH"], globals()["COMMANDS_PATH"]
    _saved_nsp = globals()["NTFY_SECRET_PATH"]
    try:
        with _tfv.TemporaryDirectory() as _td:
            globals()["ORDERS_PATH"] = os.path.join(_td, "orders.json")
            globals()["COMMANDS_PATH"] = os.path.join(_td, "commands.json")
            globals()["NTFY_SECRET_PATH"] = os.path.join(_td, "ntfy_secret.txt")  # 故意不存在
            _ncfg = dict(cfg, ntfy_secret=_master.decode())
            # orders 路由：落盘＋state 序号推进；旧序号忽略；已启用序号时缺序号整条丢
            eN1 = fresh_exec(Fake(_ncfg)); eN1.cfg = _ncfg
            eN1.state["feed_seq"] = 2
            _odata = [{"id": "R-NTFY-1", "symbol": "NESUSDT", "direction": "long",
                       "market": True, "margin_usdt": 25}]
            eN1._ntfy_handle_message(_ntfy_msg({"kind": "orders", "seq": 3, "data": _odata}))
            assert json.loads(open(globals()["ORDERS_PATH"], encoding="utf-8").read()) == _odata, \
                "ntfy orders 应落盘"
            assert eN1.state["feed_seq"] == 3, "ntfy orders 应推进 state 序号"
            eN1._ntfy_handle_message(_ntfy_msg({"kind": "orders", "seq": 2, "data": [{"id": "OLD"}]}))
            assert json.loads(open(globals()["ORDERS_PATH"], encoding="utf-8").read()) == _odata, \
                "旧序号 ntfy 消息应忽略"
            assert eN1.state["feed_seq"] == 3
            eN1._ntfy_handle_message(_ntfy_msg({"kind": "orders", "data": [{"id": "NOSEQ"}]}))
            assert json.loads(open(globals()["ORDERS_PATH"], encoding="utf-8").read()) == _odata, \
                "已启用序号时缺序号应整条丢弃"
            # commands 路由：只落盘＋推进序号，订阅侧绝不执行平仓、不发任何请求
            calls.clear()
            eN1.state["commands_seq"] = 1
            _cdata = [{"id": "CLOSE-N1", "action": "close", "symbol": "PIEVERSEUSDT", "fraction": 1.0}]
            eN1._ntfy_handle_message(_ntfy_msg({"kind": "commands", "seq": 2, "data": _cdata}))
            assert json.loads(open(globals()["COMMANDS_PATH"], encoding="utf-8").read()) == _cdata, \
                "ntfy commands 应落盘"
            assert eN1.state["commands_seq"] == 2, "ntfy commands 应推进 state 序号"
            assert "CLOSE-N1" not in eN1.state.get("handled_commands", {}), "订阅侧不许执行平仓指令"
            assert [c for c in calls if c[0] == "POST"] == [], "订阅侧不许发出任何下单/平仓请求"
            # 假流消费：open/keep-alive/空行/坏行跳过，message 行被处理
            _lines = [b'{"event":"open"}', b'', b'not json',
                      json.dumps({"event": "message",
                                  "message": _ntfy_msg({"kind": "orders", "seq": 4, "data": []})}).encode(),
                      b'{"event":"keep-alive"}']
            eN1._ntfy_consume(iter(_lines))
            assert eN1.state["feed_seq"] == 4, "假流里的 message 行应被消费处理"
            assert json.loads(open(globals()["ORDERS_PATH"], encoding="utf-8").read()) == []
            # dry_run：只记日志不落文件、序号不动
            _dcfg = dict(_ncfg, dry_run=True)
            eN2 = fresh_exec(Fake(_dcfg)); eN2.cfg = _dcfg
            eN2.state["feed_seq"] = 4
            os.remove(globals()["ORDERS_PATH"])
            eN2._ntfy_handle_message(_ntfy_msg({"kind": "orders", "seq": 5, "data": _odata}))
            assert not os.path.exists(globals()["ORDERS_PATH"]), "dry_run 不许落文件"
            assert eN2.state["feed_seq"] == 4, "dry_run 不许推进序号"
            # 无密钥（config 无字段＋txt 不存在）：不启线程、零请求
            eN3 = fresh_exec(Fake(cfg)); eN3.cfg = dict(cfg)
            _opened = []
            eN3._ntfy_open = lambda url: _opened.append(url) or iter([])
            assert eN3._start_ntfy() is False and getattr(eN3, "_ntfy_thread", None) is None, \
                "无密钥不许启订阅线程"
            assert _opened == [], "无密钥必须零请求"
            # 有密钥：订阅线程启动（假流立即结束、线程进重连睡眠，daemon 不拦退出）
            eN4 = fresh_exec(Fake(_ncfg)); eN4.cfg = _ncfg
            eN4._ntfy_open = lambda url: iter([])
            assert eN4._start_ntfy() is True and eN4._ntfy_thread is not None \
                and eN4._ntfy_thread.is_alive(), "有密钥应启动订阅线程"
            # txt 回退：config 无字段、ntfy_secret.txt 有值 → 解析到同一 master
            with open(globals()["NTFY_SECRET_PATH"], "w", encoding="utf-8") as f:
                f.write(_master.decode() + "\n")
            eN5 = fresh_exec(Fake(cfg)); eN5.cfg = dict(cfg)
            assert eN5._resolve_ntfy_secret() == _master, "ntfy_secret.txt 回退应生效"
            os.remove(globals()["NTFY_SECRET_PATH"])
    finally:
        globals()["ORDERS_PATH"], globals()["COMMANDS_PATH"] = _saved_op3, _saved_cp3
        globals()["NTFY_SECRET_PATH"] = _saved_nsp

    # ================= v2.0.29 halt/resume 远程开关 =================
    # halt 指令无 symbol 字段：经 _process_commands 应置 halted、标
    # handled="halted"，并调 cancel_all_open 撤掉在挂未成交单；
    # 重复投递不重复执行；resume 清标志、标 handled="resumed"
    fcH = FakeCancelCmd(cfg, fill="0", scode="0")
    eH1 = fresh_exec(fcH)
    eH1.state["placed"] = [dict(_pcxl)]
    eH1._process_commands([{"id": "HALT-1", "action": "halt"}])
    assert eH1.state.get("halted") is True, eH1.state
    assert eH1.state["handled_commands"].get("HALT-1") == "halted", \
        eH1.state["handled_commands"]
    assert fcH.cancel_calls == 1, "halt 应撤销未成交挂单（cancel_all_open）"
    eH1._process_commands([{"id": "HALT-1", "action": "halt"}])
    assert fcH.cancel_calls == 1, "已 handled 的 halt 指令不许重复执行"
    eH1._process_commands([{"id": "RESUME-1", "action": "resume"}])
    assert eH1.state.get("halted") is False, eH1.state
    assert eH1.state["handled_commands"].get("RESUME-1") == "resumed", \
        eH1.state["handled_commands"]
    # halted 在位时 tick 跳过新单遍历：零下单、计划不标 handled；
    # resume 后同一计划照常被处理（halt 不动 orders 文件、不标已处理）
    _saved_opH = globals()["ORDERS_PATH"]
    try:
        with _tfv.TemporaryDirectory() as _td:
            _opH = os.path.join(_td, "orders.json")
            globals()["ORDERS_PATH"] = _opH
            with open(_opH, "w", encoding="utf-8") as f:
                json.dump([dict(plan, id="HALT-T1", market=True)], f)
            eH2 = fresh_exec(Fake(cfg))
            eH2._last_sync = time.time()
            eH2._last_beat = time.time()
            eH2.breakeven_enabled = False
            eH2.state["halted"] = True
            calls.clear()
            eH2.tick()
            assert not [c for c in calls if c[0] == "POST" and "trade/order" in c[1]], \
                "halted 时 tick 不许发出任何下单请求"
            assert "HALT-T1" not in eH2.state["handled"], "halt 期间计划不许标 handled"
            eH2._process_commands([{"id": "RESUME-2", "action": "resume"}])
            assert eH2.state.get("halted") is False
            eH2.tick()
            assert eH2.state["handled"].get("HALT-T1") == "placed", \
                "resume 后 halt 期间跳过的计划应照常下单"
    finally:
        globals()["ORDERS_PATH"] = _saved_opH
    # 快照 halted 字段：与 state 一致（未置位 False、置位 True）
    eH3 = fresh_exec(FakeSnap(cfg))
    assert eH3._collect_snapshot().get("halted") is False
    eH3.state["halted"] = True
    assert eH3._collect_snapshot().get("halted") is True

    # ================= v2.0.31 watch 机械型武装线 =================
    def _wc(ts, close, vol="10", confirm="1"):
        return [str(ts), str(close), str(close), str(close), str(close),
                str(vol), "0", "0", confirm]
    _w = {"id": "W0", "symbol": "NESUSDT", "direction": "short", "min_r": 1.9,
          "trigger": {"kind": "close_below", "price": 0.30},
          "void": {"kind": "close_above", "price": 0.32},
          "order": {"entry": 0.30, "stop": 0.32, "take_profit": 0.22,
                    "take_profit2": 0.20, "margin_usdt": 25, "leverage": 5}}
    # 纯判定：收盘跌破触发线 → trigger；作废根在前 → void 优先；
    # 量比门槛未达不触发、达标才触发
    _v, _c = Executor._eval_watch_candles(_w, [_wc(1, 0.31), _wc(2, 0.29)])
    assert _v == "trigger" and _c[4] == "0.29", (_v, _c)
    _v, _c = Executor._eval_watch_candles(_w, [_wc(1, 0.33), _wc(2, 0.29)])
    assert _v == "void", _v
    _wv = dict(_w, trigger={"kind": "close_below", "price": 0.30, "vol_ratio_min": 1.5})
    _v, _c = Executor._eval_watch_candles(_wv, [_wc(1, 0.31, "10"), _wc(2, 0.29, "10")])
    assert _v is None, _v
    _v, _c = Executor._eval_watch_candles(_wv, [_wc(1, 0.31, "10"), _wc(2, 0.29, "20")])
    assert _v == "trigger", _v
    # 结构校验：合格放行、trigger.kind 非法拦下
    assert Executor._watch_plan_bad(_w) is None
    assert Executor._watch_plan_bad(dict(_w, trigger={"kind": "touch", "price": 0.3})) is not None

    class FakeWatch(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "candles" in path:
                # 最新在前：一根在途根 + 两根已收盘（触发根收 0.29 < 0.30、量 20）
                return {"code": "0", "data": [
                    _wc(3000, 0.295, "10", "0"),
                    _wc(2000, 0.29, "20"),
                    _wc(1000, 0.31, "10"),
                ]}
            if "market/ticker" in path:
                return {"code": "0", "data": [{"last": "0.29"}]}
            return super().request(method, path, body_obj, signed)
    eW = fresh_exec(FakeWatch(cfg))
    eW.state["watches"] = [dict(_w, id="W1")]
    calls.clear()
    eW._manage_watches()
    assert eW.state["watch_done"].get("W1") == "fired", eW.state.get("watch_done")
    assert eW.state["handled"].get("W1") == "placed", eW.state["handled"]
    _posts = [c for c in calls if c[0] == "POST" and "trade/order" in c[1]]
    assert len(_posts) == 1 and _posts[0][2]["ordType"] == "market", _posts
    assert eW.state["watches"] == [], "触发后 watch 应出局"
    # v2.0.32 武装时刻下限：触发根收盘时刻早于 armed_at 不许凭旧根开火，
    # 晚于 armed_at 才照常开火（根 ts 用真实 epoch ms，收盘＝ts＋900000）
    class FakeWatch2(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "candles" in path:
                return {"code": "0", "data": [
                    _wc(1700002700000, 0.295, "10", "0"),
                    _wc(1700001800000, 0.29, "20"),
                    _wc(1700000900000, 0.31, "10"),
                ]}
            if "market/ticker" in path:
                return {"code": "0", "data": [{"last": "0.29"}]}
            return super().request(method, path, body_obj, signed)
    eW4 = fresh_exec(FakeWatch2(cfg))
    eW4.state["watches"] = [dict(_w, id="W6", armed_at=1700002700001)]
    calls.clear()
    eW4._manage_watches()
    assert "W6" not in eW4.state.get("watch_done", {}), eW4.state.get("watch_done")
    assert not [c for c in calls if c[0] == "POST" and "trade/order" in c[1]], calls
    eW5 = fresh_exec(FakeWatch2(cfg))
    eW5.state["watches"] = [dict(_w, id="W7", armed_at=1700002699999)]
    calls.clear()
    eW5._manage_watches()
    assert eW5.state["watch_done"].get("W7") == "fired", eW5.state.get("watch_done")
    # v2.0.58 护栏：收盘0.29/stop0.32/tp0.2375 复算R=1.75，min_r=2.0
    # 不开火记 skipped_r；min_r=1.5（强确认续跌）照常开火（H4 后
    # min_r 无缺省、须显式写）
    _w175 = dict(_w, id="W8", min_r=2.0,
                 order=dict(_w["order"], take_profit=0.2375,
                            take_profit2=0.22))
    eW6 = fresh_exec(FakeWatch(cfg))
    eW6.state["watches"] = [_w175]
    calls.clear()
    eW6._manage_watches()
    assert eW6.state["watch_done"].get("W8") == "skipped_r", eW6.state.get("watch_done")
    assert not [c for c in calls if c[0] == "POST" and "trade/order" in c[1]], calls
    eW7 = fresh_exec(FakeWatch(cfg))
    eW7.state["watches"] = [dict(_w175, id="W9", min_r=1.5, last_eval_ts=0)]
    calls.clear()
    eW7._manage_watches()
    assert eW7.state["watch_done"].get("W9") == "fired", eW7.state.get("watch_done")
    assert Executor._watch_plan_bad(dict(_w, min_r="x")) is not None
    assert Executor._watch_plan_bad(dict(_w, min_r=1.5)) is None
    # 本地对账：新增、撤线摘除、终局防复活；cancel_watch 无 symbol 分流撤线
    _saved_wp = globals()["WATCH_PATH"]
    try:
        with _tfv.TemporaryDirectory() as _tdw:
            _wp = os.path.join(_tdw, "watch.json")
            globals()["WATCH_PATH"] = _wp
            with open(_wp, "w", encoding="utf-8") as f:
                json.dump([dict(_w, id="W2")], f)
            eW2 = fresh_exec(Fake(cfg))
            eW2._process_local_watches()
            assert [x["id"] for x in eW2.state["watches"]] == ["W2"], eW2.state["watches"]
            with open(_wp, "w", encoding="utf-8") as f:
                json.dump([], f)
            eW2._process_local_watches()
            assert eW2.state["watches"] == [], eW2.state["watches"]
            eW2.state["watch_done"]["W3"] = "fired"
            with open(_wp, "w", encoding="utf-8") as f:
                json.dump([dict(_w, id="W3")], f)
            eW2._process_local_watches()
            assert eW2.state["watches"] == [], "终局 watch 不许被文件残留复活"
            with open(_wp, "w", encoding="utf-8") as f:
                json.dump([dict(_w, id="W4")], f)
            eW2._process_local_watches()
            assert [x["id"] for x in eW2.state["watches"]] == ["W4"]
            eW2._process_commands([{"id": "CW-1", "action": "cancel_watch", "watch_id": "W4"}])
            assert eW2.state["watches"] == [] and eW2.state["watch_done"].get("W4") == "canceled", eW2.state
            assert eW2.state["handled_commands"].get("CW-1") == "watch_canceled", eW2.state["handled_commands"]
            eW2._process_commands([{"id": "CW-2", "action": "cancel_watch", "watch_id": "NOPE"}])
            assert eW2.state["handled_commands"].get("CW-2") == "skipped_no_watch"
    finally:
        globals()["WATCH_PATH"] = _saved_wp
    # 快照带 active_watches 与 watch_events
    eW3 = fresh_exec(FakeSnap(cfg))
    eW3.state["watches"] = [dict(_w, id="W5")]
    _snap = eW3._collect_snapshot()
    assert _snap["active_watches"] and _snap["active_watches"][0]["id"] == "W5", _snap.get("active_watches")
    assert _snap["active_watches"][0]["trigger_price"] == 0.30
    assert "watch_events" in _snap
    # v2.0.51：开火失败记 fire_error 事件（同因去重），快照带 order_errors
    eW4 = fresh_exec(FakeSnap(cfg))
    _wf = dict(_w, id="W6", pending_fire=True)
    eW4.state["watches"] = [_wf]
    def _boom(o, _margin_final=False):
        raise RuntimeError("OKX 拒绝下单：测试原因")
    eW4.place_plan = _boom
    eW4._fire_watch(_wf)
    eW4._fire_watch(_wf)
    _fe = [e for e in eW4.state.get("watch_events", []) if e["event"] == "fire_error"]
    assert len(_fe) == 1 and "测试原因" in _fe[0]["detail"], _fe
    assert _wf in eW4.state["watches"]  # 失败不摘除，窗口内重试
    eW4.state["order_errors"] = [{"id": "X", "ts": "t", "error": "e"}]
    assert eW4._collect_snapshot()["order_errors"][0]["id"] == "X"
    # v2.0.52：合规限制拒绝 → SkipPlan 终局，不无限重试
    class FakeCompliance(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if method == "POST" and "trade/order" in path:
                return {"code": "1", "data": [{"sCode": "51155", "sMsg":
                        "You can't trade this pair or borrow this crypto due to local compliance restrictions. "}]}
            return super().request(method, path, body_obj, signed)
    eW5 = fresh_exec(FakeCompliance(cfg))
    try:
        eW5.place_plan(dict(plan, id="T-COMP"))
        raise AssertionError("合规限制应抛 SkipPlan")
    except SkipPlan:
        pass


    # ================= v2.0.35 TP2 回退序关系＋序号闸收紧 =================
    # 场景①：TP1 的 R＞3 且计划缺 TP2 → 回退 TP2 必须落在 TP1 外侧
    # （多：entry 0.30/stop 0.2795，R=0.0205；TP1=0.3820 在 4R 处；
    # 旧 3R 回退 0.3615 落在 TP1 内侧，新口径取 TP1 外推 1R＝0.4025）
    calls.clear()
    _p_r4 = dict(plan, id="T1R4", take_profit=0.3820)
    _p_r4.pop("take_profit2", None)
    assert ex.place_plan(_p_r4), "TP1 为 4R、缺 TP2 的计划应照常下单"
    _posts = [c for c in calls if c[0] == "POST" and "trade/order" in c[1]]
    _tpr4 = {a.get("tpTriggerPx"): a for a in _posts[0][2]["attachAlgoOrds"] if a.get("tpTriggerPx")}
    assert "0.4025" in _tpr4 and _tpr4["0.4025"]["sz"] == "312", _posts[0][2]
    assert "0.3615" not in _tpr4, "旧 3R 回退值落在 TP1 内侧，不许再出现"
    # 场景①空单镜像：entry 0.30/stop 0.3205（R=0.0205）、TP1=0.2180（4R 处）
    # → 回退取 TP1 外推 1R＝0.1975（3R 处 0.2385 在 TP1 内侧）
    calls.clear()
    _p_r4s = dict(plan, id="T1R4S", direction="short", entry=0.30, stop=0.3205,
                  take_profit=0.2180)
    _p_r4s.pop("take_profit2", None)
    assert ex.place_plan(_p_r4s), "空单 TP1 为 4R、缺 TP2 的计划应照常下单"
    _posts = [c for c in calls if c[0] == "POST" and "trade/order" in c[1]]
    _tpr4s = {a.get("tpTriggerPx") for a in _posts[0][2]["attachAlgoOrds"] if a.get("tpTriggerPx")}
    assert _tpr4s == {"0.2180", "0.1975"}, _posts[0][2]
    # 场景②③：同序号同内容幂等接受不重复执行／同序号异内容整对拒绝
    # （走三通道共用的 _ntfy_apply 落盘口，再经本地处理口验证执行去重）
    _saved_op35, _saved_cp35 = globals()["ORDERS_PATH"], globals()["COMMANDS_PATH"]
    try:
        with _tfv.TemporaryDirectory() as _td:
            globals()["ORDERS_PATH"] = os.path.join(_td, "orders.json")
            globals()["COMMANDS_PATH"] = os.path.join(_td, "commands.json")
            eQ = fresh_exec(FakeCmd(cfg, positions=_pos_pv))
            _cmdS = [{"id": "CLOSE-S1", "action": "close", "symbol": "PIEVERSEUSDT", "fraction": 1.0}]
            eQ._ntfy_apply("commands", 3, _cmdS)
            assert eQ.state["commands_seq"] == 3
            assert json.loads(open(globals()["COMMANDS_PATH"], encoding="utf-8").read()) == _cmdS
            calls.clear()
            eQ._process_local_commands()
            assert eQ.state["handled_commands"].get("CLOSE-S1") == "closed_full"
            assert len(close_posts()) == 1, close_posts()
            # ②同序号同内容重送：幂等接受——落盘不变、序号不动，
            # 再走本地处理口也不重复执行（handled 去重）
            eQ._ntfy_apply("commands", 3, [dict(_cmdS[0])])
            assert json.loads(open(globals()["COMMANDS_PATH"], encoding="utf-8").read()) == _cmdS, \
                "同序号同内容重送后落盘内容不许变"
            assert eQ.state["commands_seq"] == 3
            eQ._process_local_commands()
            assert len(close_posts()) == 1, "同序号同内容重送不许重复执行"
            # ③同序号异内容：整对拒绝——落盘不变、新指令不被执行
            _cmdDiff = [{"id": "CLOSE-S2", "action": "close", "symbol": "PIEVERSEUSDT", "fraction": 1.0}]
            eQ._ntfy_apply("commands", 3, _cmdDiff)
            assert json.loads(open(globals()["COMMANDS_PATH"], encoding="utf-8").read()) == _cmdS, \
                "同序号异内容应整对拒绝、落盘保持旧内容"
            assert eQ.state["commands_seq"] == 3
            eQ._process_local_commands()
            assert "CLOSE-S2" not in eQ.state["handled_commands"], "被拒绝的新指令不许被执行"
            assert len(close_posts()) == 1, close_posts()
            # orders 通道同口径：seq 9 落盘后，同序号同内容幂等接受、
            # 同序号异内容整对拒绝
            _ordS = [{"id": "SEQ-O1"}]
            eQ._ntfy_apply("orders", 9, _ordS)
            assert eQ.state["feed_seq"] == 9
            eQ._ntfy_apply("orders", 9, [dict(_ordS[0])])
            assert json.loads(open(globals()["ORDERS_PATH"], encoding="utf-8").read()) == _ordS
            assert eQ.state["feed_seq"] == 9
            eQ._ntfy_apply("orders", 9, [{"id": "SEQ-O2"}])
            assert json.loads(open(globals()["ORDERS_PATH"], encoding="utf-8").read()) == _ordS, \
                "orders 同序号异内容应整对拒绝"
    finally:
        globals()["ORDERS_PATH"], globals()["COMMANDS_PATH"] = _saved_op35, _saved_cp35

    # ================= v2.0.36 存量仓补二段止盈 =================
    # 假 CRV 存量仓：1896 张空仓、双价 OCO algo（SL 0.1394／TP1 0.1135），
    # watching 记录无 split_tp；tp2=0.1086 → 应挂 SL 全仓＋TP1 948／TP2 948
    _pos_crv = [{"instId": "CRV-USDT-SWAP", "posSide": "short", "pos": "-1896", "avgPx": "0.1317"}]
    _algo_crv_oco = [{"algoId": "OCO1", "instId": "CRV-USDT-SWAP", "ordType": "oco",
                      "state": "live", "posSide": "short", "sz": "1896",
                      "slTriggerPx": "0.1394", "tpTriggerPx": "0.1135"}]
    _w_crv = {"plan_id": "PTL-CRV-1800", "inst": "CRV-USDT-SWAP", "pos_side": "short",
              "risk": 23.10, "entry": 0.1317, "stop": 0.1394, "take_profit": 0.1135,
              "direction": "short", "sz": "1896", "sl_px": "0.1394", "tp_px": "0.1135"}

    class FakeSplit(Fake):
        def __init__(self, cfg, positions=None, algos=None, fail_tp2=False):
            super().__init__(cfg)
            self._sp_pos = positions
            self._sp_algos = list(algos or [])
            self._fail_tp2 = fail_tp2
            self.algo_posts = []
            self.cancel_algo_calls = []
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "account/positions" in path and "positions-history" not in path:
                calls.append((method, path, body_obj))
                return {"code": "0", "data": self._sp_pos or []}
            if "orders-algo-pending" in path:
                calls.append((method, path, body_obj))
                return {"code": "0", "data": list(self._sp_algos)}
            if method == "POST" and "trade/order-algo" in path:
                calls.append((method, path, body_obj))
                self.algo_posts.append(body_obj)
                # 失败注入：TP2 下单时被拒（sCode 非 0、无 algoId）
                if self._fail_tp2 and (body_obj or {}).get("tpTriggerPx") == "0.1086":
                    return {"code": "0", "data": [{"algoId": "", "sCode": "51000", "sMsg": "Parameter error"}]}
                _aid = f"AL{len(self.algo_posts)}"
                # 模拟挂单成功后该 algo 出现在待生效列表（供幂等重发认领）
                self._sp_algos.append({"algoId": _aid, "instId": (body_obj or {}).get("instId"),
                        "ordType": "conditional", "state": "live",
                        "posSide": (body_obj or {}).get("posSide"),
                        "sz": (body_obj or {}).get("sz"),
                        "slTriggerPx": (body_obj or {}).get("slTriggerPx", ""),
                        "tpTriggerPx": (body_obj or {}).get("tpTriggerPx", "")})
                return {"code": "0", "data": [{"algoId": _aid, "sCode": "0", "sMsg": ""}]}
            if method == "POST" and "trade/cancel-algos" in path:
                calls.append((method, path, body_obj))
                self.cancel_algo_calls.append(body_obj)
                # 模拟撤单成功：从待生效列表摘除对应 algo
                _ids = {(x or {}).get("algoId") for x in (body_obj or [])}
                self._sp_algos = [a for a in self._sp_algos if a.get("algoId") not in _ids]
                return {"code": "0", "data": [{"algoId": (body_obj or [{}])[0].get("algoId"),
                        "sCode": "0", "sMsg": ""}]}
            return super().request(method, path, body_obj, signed)

    def _split_bodies(fs):
        return fs.algo_posts

    # (a) happy path：三张新 algo 参数（价、张数 1896/474/1422、reduceOnly）
    # 与 watching 记录字段全对，旧 OCO 被撤
    calls.clear()
    _fs_a = FakeSplit(cfg, positions=_pos_crv, algos=_algo_crv_oco)
    eSPa = fresh_exec(_fs_a)
    eSPa.state["watching"] = [dict(_w_crv)]
    eSPa._process_commands([{"id": "SP-A", "action": "split_tp", "symbol": "CRVUSDT", "tp2": 0.1086}])
    assert eSPa.state["handled_commands"].get("SP-A") == "split_tp_done", eSPa.state["handled_commands"]
    _ap = _split_bodies(_fs_a)
    assert len(_ap) == 3, _ap
    _by = {}
    for _b in _ap:
        if _b.get("slTriggerPx"):
            _by["sl"] = _b
        elif _b.get("tpTriggerPx") == "0.1135":
            _by["tp1"] = _b
        elif _b.get("tpTriggerPx") == "0.1086":
            _by["tp2"] = _b
    assert _by["sl"]["sz"] == "1896" and _by["tp1"]["sz"] == "474" and _by["tp2"]["sz"] == "1422", _ap
    assert all(_b.get("reduceOnly") is True and _b.get("ordType") == "conditional"
               and _b.get("posSide") == "short" and _b.get("side") == "buy"
               and _b.get("tdMode") == "isolated" for _b in _ap), _ap
    assert _by["sl"]["slTriggerPx"] == "0.1394" and _by["sl"]["slOrdPx"] == "-1", _by["sl"]
    assert _fs_a.cancel_algo_calls == [[{"instId": "CRV-USDT-SWAP", "algoId": "OCO1"}]], \
        _fs_a.cancel_algo_calls
    assert "OCO1" not in {a.get("algoId") for a in _fs_a._sp_algos}, "旧 OCO 应已撤出待生效列表"
    _w1 = eSPa.state["watching"][0]
    assert _w1["split_tp"] is True and _w1["tp1_sz"] == "474" and _w1["tp2_sz"] == "1422" \
        and _w1["tp2_px"] == "0.1086" and _w1["sl_sz"] == "1896", _w1
    assert _w1.get("algo_id") == "AL1", _w1  # 新 SL-only 单的 algoId 存入 watching，供保本移位锚定
    # (b) 挂单失败回滚：TP2 被拒 → 已挂 SL/TP1 被撤、旧 OCO 保留、watching 不动
    calls.clear()
    _fs_b = FakeSplit(cfg, positions=_pos_crv, algos=_algo_crv_oco, fail_tp2=True)
    eSPb = fresh_exec(_fs_b)
    eSPb.state["watching"] = [dict(_w_crv)]
    eSPb._process_commands([{"id": "SP-B", "action": "split_tp", "symbol": "CRVUSDT", "tp2": 0.1086}])
    assert eSPb.state["handled_commands"].get("SP-B") == "split_tp_failed", eSPb.state["handled_commands"]
    assert len(_fs_b.algo_posts) == 3, "TP2 被拒前三张都应已发出请求"
    _rolled = [x.get("algoId") for _c in _fs_b.cancel_algo_calls for x in _c]
    assert sorted(_rolled) == ["AL1", "AL2"], f"回滚应撤掉已挂的 SL/TP1，实际 {_rolled}"
    assert "OCO1" in {a.get("algoId") for a in _fs_b._sp_algos}, "旧 OCO 必须保留"
    assert "split_tp" not in eSPb.state["watching"][0], eSPb.state["watching"]
    # (c) 幂等重发：三张目标 algo 已在盘口 → 不重复挂单，撤旧成功后记录更新；
    # 随后同仓再发新 id → 已带 split_tp，幂等跳过
    _split3 = [
        {"algoId": "SL9", "instId": "CRV-USDT-SWAP", "ordType": "conditional",
         "state": "live", "posSide": "short", "sz": "1896",
         "slTriggerPx": "0.1394", "tpTriggerPx": ""},
        {"algoId": "T19", "instId": "CRV-USDT-SWAP", "ordType": "conditional",
         "state": "live", "posSide": "short", "sz": "474",
         "slTriggerPx": "", "tpTriggerPx": "0.1135"},
        {"algoId": "T29", "instId": "CRV-USDT-SWAP", "ordType": "conditional",
         "state": "live", "posSide": "short", "sz": "1422",
         "slTriggerPx": "", "tpTriggerPx": "0.1086"},
    ]
    calls.clear()
    _fs_c = FakeSplit(cfg, positions=_pos_crv, algos=_algo_crv_oco + _split3)
    eSPc = fresh_exec(_fs_c)
    eSPc.state["watching"] = [dict(_w_crv)]
    eSPc._process_commands([{"id": "SP-C", "action": "split_tp", "symbol": "CRVUSDT", "tp2": 0.1086}])
    assert eSPc.state["handled_commands"].get("SP-C") == "split_tp_done", eSPc.state["handled_commands"]
    assert _fs_c.algo_posts == [], "目标 algo 已存在时不许重复挂单"
    assert _fs_c.cancel_algo_calls == [[{"instId": "CRV-USDT-SWAP", "algoId": "OCO1"}]], \
        _fs_c.cancel_algo_calls
    assert eSPc.state["watching"][0]["split_tp"] is True, eSPc.state["watching"]
    calls.clear()
    eSPc._process_commands([{"id": "SP-C2", "action": "split_tp", "symbol": "CRVUSDT", "tp2": 0.1086}])
    assert eSPc.state["handled_commands"].get("SP-C2") == "already_split", eSPc.state["handled_commands"]
    assert _fs_c.algo_posts == [] and _fs_c.cancel_algo_calls == [[{"instId": "CRV-USDT-SWAP", "algoId": "OCO1"}]], \
        "已分段仓重发不许再动盘口"
    # (d) tp2 非法（空单 tp2 0.1200 ≥ TP1 0.1135）→ 拒绝、零改动、零请求
    calls.clear()
    _fs_d = FakeSplit(cfg, positions=_pos_crv, algos=_algo_crv_oco)
    eSPd = fresh_exec(_fs_d)
    eSPd.state["watching"] = [dict(_w_crv)]
    eSPd._process_commands([{"id": "SP-D", "action": "split_tp", "symbol": "CRVUSDT", "tp2": 0.1200}])
    assert eSPd.state["handled_commands"].get("SP-D") == "skipped_bad_tp2", eSPd.state["handled_commands"]
    assert _fs_d.algo_posts == [] and _fs_d.cancel_algo_calls == [], "非法 tp2 不许发任何请求"
    assert "split_tp" not in eSPd.state["watching"][0] \
        and {a.get("algoId") for a in _fs_d._sp_algos} == {"OCO1"}, "非法 tp2 必须零改动"
    # 无仓位／无 watching 记录同样拒绝（各记 handled，不发请求）
    calls.clear()
    _fs_e = FakeSplit(cfg, positions=[], algos=[])
    eSPe = fresh_exec(_fs_e)
    eSPe.state["watching"] = [dict(_w_crv)]
    eSPe._process_commands([{"id": "SP-E", "action": "split_tp", "symbol": "CRVUSDT", "tp2": 0.1086}])
    assert eSPe.state["handled_commands"].get("SP-E") == "skipped_no_position"
    assert [c for c in calls if c[0] == "POST"] == [], "无仓位不许发任何 POST"


    # ================= v2.0.57 adopt_protect 手动仓补保护单 =================
    _pos_eden = [{"instId": "EDEN-USDT-SWAP", "posSide": "net", "pos": "-11053", "avgPx": "0.06434"}]
    calls.clear()
    _fs_e = FakeSplit(cfg, positions=_pos_eden, algos=[])
    eAD = fresh_exec(_fs_e)
    eAD._process_commands([{"id": "AD-1", "action": "adopt_protect", "symbol": "EDENUSDT",
                            "stop": 0.06662, "tp1": 0.05734, "tp2": 0.05403}])
    assert eAD.state["handled_commands"].get("AD-1") == "adopt_protect_done", eAD.state["handled_commands"]
    assert len(_fs_e.algo_posts) == 3, _fs_e.algo_posts
    assert all(_b.get("reduceOnly") is True and _b.get("side") == "buy" for _b in _fs_e.algo_posts)
    _wad = [w for w in eAD.state["watching"] if w["plan_id"] == "AD-1"]
    assert _wad and _wad[0]["split_tp"] is True and _wad[0]["direction"] == "short", eAD.state["watching"]
    # 已有保护单拒绝双挂
    _fs_e2 = FakeSplit(cfg, positions=_pos_eden, algos=[
        {"algoId": "X1", "instId": "EDEN-USDT-SWAP", "state": "live", "posSide": "net",
         "sz": "11053", "slTriggerPx": "0.06662", "tpTriggerPx": ""}])
    eAD2 = fresh_exec(_fs_e2)
    eAD2._process_commands([{"id": "AD-2", "action": "adopt_protect", "symbol": "EDENUSDT",
                             "stop": 0.06662, "tp1": 0.05734, "tp2": 0.05403}])
    assert eAD2.state["handled_commands"].get("AD-2") == "skipped_already_protected"
    assert _fs_e2.algo_posts == []

    # ================= v2.0.37 保本已移位仓 split_tp 认领 =================
    # (e) 保本已移位场景：记录 sl_px 仍是原始 0.1394，盘口旧 OCO 止损已改到
    # 入场价 0.1318（algo_id 已缓存）→ 双价认领对不上时改用 algo_id 锚点，
    # split 成功且新 SL 取盘口实际价 0.1318（不是记录的 0.1394）
    _algo_crv_oco_be = [{"algoId": "OCO1", "instId": "CRV-USDT-SWAP", "ordType": "oco",
                         "state": "live", "posSide": "short", "sz": "1896",
                         "slTriggerPx": "0.1318", "tpTriggerPx": "0.1135"}]
    _w_crv_be = dict(_w_crv, algo_id="OCO1", breakeven_moved=True)
    calls.clear()
    _fs_f = FakeSplit(cfg, positions=_pos_crv, algos=_algo_crv_oco_be)
    eSPf = fresh_exec(_fs_f)
    eSPf.state["watching"] = [dict(_w_crv_be)]
    eSPf._process_commands([{"id": "SP-F", "action": "split_tp", "symbol": "CRVUSDT", "tp2": 0.1086}])
    assert eSPf.state["handled_commands"].get("SP-F") == "split_tp_done", eSPf.state["handled_commands"]
    _apf = _split_bodies(_fs_f)
    assert len(_apf) == 3, _apf
    _byf = {}
    for _b in _apf:
        if _b.get("slTriggerPx"):
            _byf["sl"] = _b
        elif _b.get("tpTriggerPx") == "0.1135":
            _byf["tp1"] = _b
        elif _b.get("tpTriggerPx") == "0.1086":
            _byf["tp2"] = _b
    assert _byf["sl"]["slTriggerPx"] == "0.1318" and _byf["sl"]["sz"] == "1896", _apf
    assert _byf["tp1"]["sz"] == "474" and _byf["tp2"]["sz"] == "1422", _apf
    assert _fs_f.cancel_algo_calls == [[{"instId": "CRV-USDT-SWAP", "algoId": "OCO1"}]], \
        _fs_f.cancel_algo_calls
    _wf = eSPf.state["watching"][0]
    assert _wf["split_tp"] is True and _wf["tp1_sz"] == "474" and _wf["tp2_sz"] == "1422" \
        and _wf["tp2_px"] == "0.1086" and _wf["sl_sz"] == "1896", _wf
    # (e2) 负向对照：同样保本已移位、但无缓存 algo_id → 仍拒绝、零改动、零请求
    calls.clear()
    _fs_g = FakeSplit(cfg, positions=_pos_crv, algos=_algo_crv_oco_be)
    eSPg = fresh_exec(_fs_g)
    eSPg.state["watching"] = [dict(_w_crv, breakeven_moved=True)]
    eSPg._process_commands([{"id": "SP-G", "action": "split_tp", "symbol": "CRVUSDT", "tp2": 0.1086}])
    assert eSPg.state["handled_commands"].get("SP-G") == "skipped_no_legacy_algo", \
        eSPg.state["handled_commands"]
    assert _fs_g.algo_posts == [] and _fs_g.cancel_algo_calls == [], "无缓存时不许动盘口"
    assert "split_tp" not in eSPg.state["watching"][0], eSPg.state["watching"]
    # ================= v2.0.50 relayout_tp 在场仓重设 =================
    _algos_lock = [
        {"algoId": "SL1", "instId": "CRV-USDT-SWAP", "ordType": "conditional",
         "state": "live", "posSide": "short", "sz": "1896",
         "slTriggerPx": "0.1394", "tpTriggerPx": ""},
        {"algoId": "LK1", "instId": "CRV-USDT-SWAP", "ordType": "conditional",
         "state": "live", "posSide": "short", "sz": "474",
         "slTriggerPx": "", "tpTriggerPx": "0.1278"},
        {"algoId": "T11", "instId": "CRV-USDT-SWAP", "ordType": "conditional",
         "state": "live", "posSide": "short", "sz": "474",
         "slTriggerPx": "", "tpTriggerPx": "0.1135"},
        {"algoId": "T21", "instId": "CRV-USDT-SWAP", "ordType": "conditional",
         "state": "live", "posSide": "short", "sz": "948",
         "slTriggerPx": "", "tpTriggerPx": "0.1086"},
    ]
    _w_lock = dict(_w_crv, split_tp=True, tp1_sz="474", tp2_sz="948",
                   tp2_px="0.1086", sl_sz="1896", lock_r=0.5,
                   lock_sz="474", lock_px="0.1278")
    calls.clear()
    _fs_r = FakeSplit(cfg, positions=_pos_crv, algos=[dict(a) for a in _algos_lock])
    eRL = fresh_exec(_fs_r)
    eRL.state["watching"] = [dict(_w_lock)]
    eRL._process_commands([{"id": "RL-A", "action": "relayout_tp", "symbol": "CRVUSDT"}])
    assert eRL.state["handled_commands"].get("RL-A") == "relayout_done", eRL.state["handled_commands"]
    assert len(_fs_r.algo_posts) == 1 and _fs_r.algo_posts[0]["sz"] == "1422" \
        and _fs_r.algo_posts[0]["tpTriggerPx"] == "0.1086" \
        and _fs_r.algo_posts[0]["reduceOnly"] is True, _fs_r.algo_posts
    _ids_r = {a.get("algoId") for a in _fs_r._sp_algos}
    assert "LK1" not in _ids_r and "T21" not in _ids_r and "SL1" in _ids_r and "T11" in _ids_r, _ids_r
    _wr = eRL.state["watching"][0]
    assert _wr["lock_sz"] == "0" and _wr["lock_px"] is None and _wr["tp2_sz"] == "1422", _wr
    # 幂等重发
    eRL._process_commands([{"id": "RL-B", "action": "relayout_tp", "symbol": "CRVUSDT"}])
    assert eRL.state["handled_commands"].get("RL-B") == "already_relayout", eRL.state["handled_commands"]
    assert len(_fs_r.algo_posts) == 1, "幂等重发不许再挂单"
    # 挂新 TP2 被拒 → relayout_failed、盘口零改动
    calls.clear()
    _fs_r2 = FakeSplit(cfg, positions=_pos_crv, algos=[dict(a) for a in _algos_lock], fail_tp2=True)
    eRL2 = fresh_exec(_fs_r2)
    eRL2.state["watching"] = [dict(_w_lock)]
    eRL2._process_commands([{"id": "RL-C", "action": "relayout_tp", "symbol": "CRVUSDT"}])
    assert eRL2.state["handled_commands"].get("RL-C") == "relayout_failed", eRL2.state["handled_commands"]
    assert {a.get("algoId") for a in _fs_r2._sp_algos} == {"SL1", "LK1", "T11", "T21"}, _fs_r2._sp_algos
    assert eRL2.state["watching"][0]["lock_sz"] == "474", eRL2.state["watching"]
    # (f) 保本移位成功后记录 sl_px 同步为新止损价（入场价 0.3000）
    calls.clear()
    eB37 = be_exec(FakeBE(cfg, last="0.33"), [dict(w_long)])
    eB37.manage_breakeven()
    assert eB37.state["watching"][0]["breakeven_moved"] is True
    assert eB37.state["watching"][0]["sl_px"] == "0.3000", eB37.state["watching"]

    # ================= v2.0.43 触发价去尾零认领 =================
    # TRUST 实盘案：fmt_px(0.066, tick=0.0001) 写进记录的是 "0.0660"，
    # OKX 返回的 slTriggerPx 是去尾零的 "0.066"，字符串直比认不上单，
    # TP1 部分成交后止损张数同步与保本移位双双空转。px_eq 按数值比应认上。
    assert px_eq("0.0660", "0.066") is True
    assert px_eq("2.0800", "2.08") is True
    assert px_eq("85.60", "85.6") is True
    assert px_eq("49390.0", "49390") is True
    assert px_eq("0.0660", "0.0661") is False
    assert px_eq("", "") is True
    assert px_eq("0.066", None) is False
    assert _px_norm("0.0660") == "0.066" and _px_norm("2.0800") == "2.08"
    _e43 = fresh_exec(FakeBE(cfg, last="0.08"))
    _w_trust = {"plan_id": "TRUST-LPB-1331", "inst": "TRUST-USDT-SWAP",
                "pos_side": "long", "split_tp": True,
                "sl_px": fmt_px(0.066, 0.0001), "sl_sz": "310", "sz": "310"}
    _algos_trust = [{"algoId": "SL1", "state": "live", "posSide": "long",
                     "tpTriggerPx": "", "sz": "310", "slTriggerPx": "0.066"}]
    assert _e43._find_sl_algo_split(_w_trust, set(), _algos_trust) == "SL1"
    # 双价 OCO 路径同理：tp 尾零亦须认上；价不同仍拒绝
    _w_dual = {"plan_id": "D1", "inst": "X-USDT-SWAP", "pos_side": "long",
               "sz": "10", "sl_px": "85.60", "tp_px": "100.30"}
    _algos_dual = [{"algoId": "O1", "state": "live", "posSide": "long", "sz": "10",
                    "slTriggerPx": "85.6", "tpTriggerPx": "100.3"}]
    assert _e43._find_algo(_w_dual, set(), _algos_dual) == "O1"
    _algos_dual_bad = [{"algoId": "O1", "state": "live", "posSide": "long", "sz": "10",
                        "slTriggerPx": "85.7", "tpTriggerPx": "100.3"}]
    assert _e43._find_algo(_w_dual, set(), _algos_dual_bad) is None

    # ================= v2.0.44 双实例同步放大 =================
    # margin_scale=2：25U 计划按 50U 下单——名义 250U÷0.30 → 833 张
    def _exec44(cfgx, client):
        e = Executor.__new__(Executor)
        e.cfg = cfgx
        e.client = client
        e.state = {"handled": {}, "placed": [], "day": datetime.now().strftime("%Y-%m-%d"),
                   "day_maxloss": 0.0, "day_realized_loss": 0.0}
        e._throttle = {}
        return e
    calls.clear()
    _cfg44 = dict(cfg, margin_scale=2, max_margin_usdt=120)
    _e44 = _exec44(_cfg44, Fake(_cfg44))
    assert _e44._margin_scale() == 2.0 and _e44._max_margin() == 120.0
    assert _e44.place_plan(dict(plan, id="T44A")), "放大实例下单失败"
    _p44 = [c for c in calls if c[0] == "POST" and "trade/order" in c[1]]
    assert len(_p44) == 1, _p44
    _sl44 = [a for a in _p44[0][2]["attachAlgoOrds"] if a.get("slTriggerPx")]
    assert _sl44 and _sl44[0]["sz"] == "833", _p44[0][2]
    # 默认上限 50U 时：30U 计划放大到 60U → SkipPlan；配 max_margin_usdt=120 后可下
    _cfg44b = dict(cfg, margin_scale=2)
    _e44b = _exec44(_cfg44b, Fake(_cfg44b))
    assert _e44b._max_margin() == 50.0
    try:
        _e44b.place_plan(dict(plan, id="T44B", margin_usdt=30))
        raise AssertionError("放大后超默认上限应抛 SkipPlan")
    except SkipPlan:
        pass
    assert _exec44(_cfg44, Fake(_cfg44)).place_plan(dict(plan, id="T44C", margin_usdt=30)), \
        "max_margin_usdt=120 时 60U 应可下"
    # 非法 scale 回退 1.0；v2.0.47④ 外部计划自带 _margin_final 一律忽略
    # （照常放大 25→50U/833 张），内部参数 _margin_final=True 才不二次放大
    _cfg44c = dict(cfg, margin_scale=99)
    _e44c = _exec44(_cfg44c, Fake(_cfg44c))
    assert _e44c._margin_scale() == 1.0
    calls.clear()
    assert _exec44(_cfg44, Fake(_cfg44)).place_plan(
        dict(plan, id="T44D", _margin_final=True)), "外部 _margin_final 单应可下（按放大口径）"
    _p44d = [c for c in calls if c[0] == "POST" and "trade/order" in c[1]]
    _sl44d = [a for a in _p44d[0][2]["attachAlgoOrds"] if a.get("slTriggerPx")]
    assert _sl44d and _sl44d[0]["sz"] == "833", _p44d[0][2]
    calls.clear()
    assert _exec44(_cfg44, Fake(_cfg44)).place_plan(
        dict(plan, id="T44E"), _margin_final=True), "内部定额单应可下"
    _p44e = [c for c in calls if c[0] == "POST" and "trade/order" in c[1]]
    _sl44e = [a for a in _p44e[0][2]["attachAlgoOrds"] if a.get("slTriggerPx")]
    assert _sl44e and _sl44e[0]["sz"] == "416", _p44e[0][2]
    # snapshot_file：默认/合法/非法三态
    assert _exec44(dict(cfg), Fake(cfg))._snapshot_url().endswith("/account_snapshot.json")
    assert _exec44(dict(cfg, snapshot_file="account_snapshot_2.json"),
                   Fake(cfg))._snapshot_url().endswith("/account_snapshot_2.json")
    assert _exec44(dict(cfg, snapshot_file="a/b.json"),
                   Fake(cfg))._snapshot_url().endswith("/account_snapshot.json")
    assert _exec44(dict(cfg, snapshot_file="../evil.json"),
                   Fake(cfg))._snapshot_url().endswith("/account_snapshot.json")

    # ================= v2.0.45 分账户定向（target） =================
    _e45m = _exec44(dict(cfg), Fake(cfg))
    _e45a = _exec44(dict(cfg, instance_id="acc2"), Fake(cfg))
    _e45x = _exec44(dict(cfg, instance_id="bogus"), Fake(cfg))
    assert _e45m._instance_id() == "main" and _e45a._instance_id() == "acc2"
    assert _e45x._instance_id() == "main", "非法 instance_id 应回退 main"
    # 存量二号实例 config 无 instance_id：靠 snapshot_file 推断为 acc2
    assert _exec44(dict(cfg, snapshot_file="account_snapshot_2.json"),
                   Fake(cfg))._instance_id() == "acc2"
    assert _exec44(dict(cfg, instance_id="main",
                        snapshot_file="account_snapshot_2.json"),
                   Fake(cfg))._instance_id() == "main", "显式 instance_id 优先于推断"
    assert _e45m._target_mismatch(dict(plan)) is None
    assert _e45m._target_mismatch(dict(plan, target="both")) is None
    assert _e45m._target_mismatch(dict(plan, target="main")) is None
    assert _e45m._target_mismatch(dict(plan, target="acc2")) is not None
    assert _e45a._target_mismatch(dict(plan, target="acc2")) is None
    assert _e45a._target_mismatch(dict(plan, target="main")) is not None
    # 指令通道：一号实例遇 target=acc2 的 close → 标 skipped_target、零请求；
    # 无 target 的 close 照常执行（无持仓 → skipped_no_position）
    _e45m.state["handled_commands"] = {}
    calls.clear()
    _e45m._process_commands([{"id": "C45A", "action": "close",
                              "symbol": "BTCUSDT", "target": "acc2"}])
    assert _e45m.state["handled_commands"].get("C45A") == "skipped_target", \
        _e45m.state["handled_commands"]
    assert not [c for c in calls if "close-position" in c[1]], calls
    _e45m._process_commands([{"id": "C45B", "action": "close", "symbol": "BTCUSDT"}])
    assert _e45m.state["handled_commands"].get("C45B") == "skipped_no_position", \
        _e45m.state["handled_commands"]
    # 二号实例遇 target=acc2 的 close 照常执行
    _e45a.state["handled_commands"] = {}
    _e45a._process_commands([{"id": "C45C", "action": "close",
                              "symbol": "BTCUSDT", "target": "acc2"}])
    assert _e45a.state["handled_commands"].get("C45C") == "skipped_no_position", \
        _e45a.state["handled_commands"]

    # ================= v2.0.47 CPI 后批次九项 =================
    # ⑤ 新单 attach 触发类型 mark；⑦ 事件 IOC 封顶（多 entry0.30/stop0.2795
    # → cap=0.30+0.5*0.0205=0.31025→fmt 0.3102；空镜像 cap 向上取整）
    calls.clear()
    assert ex.place_plan(dict(plan, id="T47IOC", market=True, event_ioc=True,
                              be_trigger_r=1.0)), "事件 IOC 单应可下"
    _pi = [c for c in calls if c[0] == "POST" and "trade/order" in c[1]][0][2]
    assert _pi["ordType"] == "ioc" and _pi["px"] == "0.3102", _pi
    assert all(a.get("slTriggerPxType") == "mark" for a in _pi["attachAlgoOrds"]
               if a.get("slTriggerPx")), _pi
    assert all(a.get("tpTriggerPxType") == "mark" for a in _pi["attachAlgoOrds"]
               if a.get("tpTriggerPx")), _pi
    _reci = [x for x in ex.state["placed"] if x["plan_id"] == "T47IOC"][0]
    assert _reci["be_trigger_r"] == 1.0 and _reci["event_ioc"] is True, _reci
    calls.clear()
    assert ex.place_plan(dict(plan, id="T47IOCS", market=True, event_ioc=True,
                              direction="short", entry=0.30, stop=0.3205,
                              take_profit=0.2585, take_profit2=0.2385)), "空事件 IOC 应可下"
    _pis = [c for c in calls if c[0] == "POST" and "trade/order" in c[1]][0][2]
    assert _pis["ordType"] == "ioc" and _pis["px"] == "0.2898", _pis  # 0.28975 向上取整
    # event_ioc 无 market / be_trigger_r 非法 → SkipPlan 零下单
    for _bad47 in (dict(plan, id="T47B1", event_ioc=True),
                   dict(plan, id="T47B2", market=True, be_trigger_r=0),
                   dict(plan, id="T47B3", market=True, be_trigger_r="x"),
                   # 低4：be_trigger_r=0.5 旧兼容现 SkipPlan（只许 1.0）
                   dict(plan, id="T47B4", market=True, be_trigger_r=0.5)):
        calls.clear()
        try:
            ex.place_plan(_bad47)
            raise AssertionError(f"非法计划应 SkipPlan：{_bad47['id']}")
        except SkipPlan:
            pass
        assert not [c for c in calls if c[0] == "POST" and "trade/order" in c[1]]
    # ⑨ margin_final 独立定额：scale=2 实例带 margin_final=100 不放大
    # （名义 500U÷0.30→1666 张）；tick 闸口径：acc2 上限 120 放行、
    # 一号上限 50 拦截（_effective_margin/_max_margin 同口径断言）
    calls.clear()
    _e47a = _exec44(_cfg44, Fake(_cfg44))
    assert _e47a._effective_margin(dict(plan, margin_final=100)) == 100
    assert _e47a._effective_margin(dict(plan)) == 50  # 25×2 放大口径不变
    assert _e47a.place_plan(dict(plan, id="T47MF", margin_usdt=100,
                                 margin_final=100, target="acc2")), "margin_final 单应可下"
    _pmf = [c for c in calls if c[0] == "POST" and "trade/order" in c[1]][0][2]
    _slmf = [a for a in _pmf["attachAlgoOrds"] if a.get("slTriggerPx")]
    assert _slmf[0]["sz"] == "1666", _pmf
    assert _exec44(dict(cfg), Fake(cfg))._max_margin() == 50
    try:
        _exec44(dict(cfg), Fake(cfg)).place_plan(
            dict(plan, id="T47MF2", margin_usdt=100, margin_final=100))
        raise AssertionError("一号 margin_final=100 应超上限 SkipPlan")
    except SkipPlan:
        pass
    # ⑥→F33：存量 be_trigger_r=0.5 按原计划移位——现价 0.315
    # （+0.73R）已达 +0.5R 移位（v2.0.62 低4 钳 1.0 口径已
    # 被 F33 取代）；普通仓缺省 1.0 同价不移（下例）；⑧ 不变
    calls.clear()
    e47be = be_exec(FakeBE(cfg, last="0.315"), [dict(w_long, be_trigger_r=0.5)])
    e47be.manage_breakeven()
    assert e47be.state["watching"][0].get("breakeven_moved"), \
        "存量 be=0.5 须按原计划 +0.5R 移位（F33）"
    assert amend_calls() != []
    calls.clear()
    e47be2 = be_exec(FakeBE(cfg, last="0.315"), [dict(w_long)])
    e47be2.manage_breakeven()
    assert not e47be2.state["watching"][0].get("breakeven_moved"), "普通仓 +0.73R 不许移位"
    assert amend_calls() == []
    _moved47 = []
    for _inst47 in ("main", "acc2"):
        calls.clear()
        _e47i = be_exec(FakeBE(cfg, last="0.33"), [dict(w_long)])
        _e47i.cfg = dict(cfg, instance_id=_inst47)
        _e47i.manage_breakeven()
        _moved47.append(bool(_e47i.state["watching"][0].get("breakeven_moved")))
    assert _moved47 == [True, True], f"两实例同帧保本对照不一致：{_moved47}"
    # ① split_tp 幂等认领尾零：盘口已有三单价格去尾零（0.13940→"0.1394"
    # 等）须认领跳过挂单、只撤旧 OCO；新挂单类型 mark（_by 为 SP-A 实挂体）
    assert _by["sl"]["slTriggerPxType"] == "mark" and _by["tp1"]["tpTriggerPxType"] == "mark" \
        and _by["tp2"]["tpTriggerPxType"] == "mark", _by
    _algos47 = list(_algo_crv_oco) + [
        {"algoId": "EXSL", "state": "live", "posSide": "short", "sz": "1896",
         "slTriggerPx": "0.13940", "tpTriggerPx": ""},
        {"algoId": "EXT1", "state": "live", "posSide": "short", "sz": "474",
         "slTriggerPx": "", "tpTriggerPx": "0.11350"},
        {"algoId": "EXT2", "state": "live", "posSide": "short", "sz": "1422",
         "slTriggerPx": "", "tpTriggerPx": "0.10860"}]
    _fs47 = FakeSplit(cfg, positions=_pos_crv, algos=_algos47)
    e47sp = fresh_exec(_fs47)
    e47sp.state["watching"] = [dict(_w_crv, tp_px="0.11350")]
    e47sp._process_commands([{"id": "SP-47", "action": "split_tp",
                              "symbol": "CRVUSDT", "tp2": 0.1086}])
    assert e47sp.state["handled_commands"].get("SP-47") == "split_tp_done", \
        e47sp.state["handled_commands"]
    assert _fs47.algo_posts == [], f"尾零已有单须认领跳过挂单：{_fs47.algo_posts}"
    # ②③ cancel 等待中计划封死补下＋快照 waiting 生效口径（临时 orders 文件）
    _saved_op47 = globals()["ORDERS_PATH"]
    try:
        with _tfv.TemporaryDirectory() as _td47:
            globals()["ORDERS_PATH"] = os.path.join(_td47, "orders.json")
            with open(globals()["ORDERS_PATH"], "w", encoding="utf-8") as f:
                json.dump([dict(plan, id="WAIT47", market=True),
                           dict(plan, id="WAIT47B", market=True, margin_final=100)], f)
            e47c = fresh_exec(FakeCancelCmd(cfg))
            e47c.state["placed"] = []
            e47c._process_commands([{"id": "CXL-47", "action": "cancel",
                                     "plan_id": "WAIT47", "symbol": "NESUSDT"}])
            assert e47c.state["handled_commands"].get("CXL-47") == \
                "cancelled_waiting_not_placed", e47c.state["handled_commands"]
            assert e47c.state["handled"].get("WAIT47") == "cancelled_waiting", \
                "等待中计划 cancel 后必须封死、不得资金释放后补下"
            e47c._process_commands([{"id": "CXL-47B", "action": "cancel",
                                     "plan_id": "WAIT47", "symbol": "NESUSDT"}])
            assert e47c.state["handled_commands"].get("CXL-47B") == \
                "skipped_already_handled:cancelled_waiting", e47c.state["handled_commands"]
            # watch 未触发 cancel
            e47c.state["watches"] = [dict(_w, id="W47")]
            e47c.state["watch_done"] = {}
            e47c.state["watch_events"] = []
            e47c._process_commands([{"id": "CXL-47C", "action": "cancel",
                                     "plan_id": "W47", "symbol": "NESUSDT"}])
            assert e47c.state["handled_commands"].get("CXL-47C") == \
                "cancelled_watch_not_fired", e47c.state["handled_commands"]
            assert e47c.state["watches"] == []
            # ③ scale=2 实例快照：WAIT47B margin_final=100 → required 104；
            # WAIT47 已 handled 不进 waiting；另加未 handled 放大单核 25→50/52
            with open(globals()["ORDERS_PATH"], "w", encoding="utf-8") as f:
                json.dump([dict(plan, id="WAIT47B", market=True, margin_final=100),
                           dict(plan, id="WAIT47C", market=True)], f)
            e47s = fresh_exec(FakeSnap(cfg))
            e47s.cfg = dict(cfg, margin_scale=2, max_margin_usdt=120)
            e47s.state["watching"] = [{"plan_id": "PV1", "inst": "PIEVERSE-USDT-SWAP",
                                       "direction": "long", "pos_side": "long",
                                       "breakeven_moved": True, "be_trigger_r": 0.5}]
            _snap47 = e47s._collect_snapshot()
            _wp47 = {x["id"]: x for x in _snap47["waiting_plans"]}
            assert _wp47["WAIT47B"]["margin_effective"] == 100
            assert _wp47["WAIT47B"]["required_available"] == 104, _wp47
            assert _wp47["WAIT47C"]["margin_effective"] == 50
            assert _wp47["WAIT47C"]["required_available"] == 52, _wp47
            # ⑧⑤ 快照逐仓 be 状态＋algo 触发类型字段在位
            _pv47 = [x for x in _snap47["positions"]
                     if x["symbol"] == "PIEVERSEUSDT"][0]
            assert _pv47["be_moved"] is True and _pv47["be_trigger_r"] == 0.5, _pv47  # F33 存量报原计划值
            assert "sl_type" in _pv47["algos"][0] and "tp_type" in _pv47["algos"][0], _pv47
    finally:
        globals()["ORDERS_PATH"] = _saved_op47

    # ===== v2.0.60 执行链审计 H1/H2/H4/H5/H8/H9 专项 =====
    import inspect as _inspect
    assert _inspect.signature(OkxClient.request).parameters[
        "expect_code0"].default is True, "H8：request 默认须判 code"
    # H9 leverage 恰为 5：20/NaN/inf/非数值一律 SkipPlan 且零 set-leverage
    for _lev in (20, float("nan"), float("inf"), "x"):
        calls.clear()
        try:
            ex.place_plan(dict(plan, id="T60LEV", leverage=_lev))
            raise AssertionError(f"leverage={_lev} 应 SkipPlan（H9）")
        except SkipPlan:
            pass
        assert not [c for c in calls if "set-leverage" in c[1]], calls
    # H9 set_leverage 时序：偏离暂缓（BudgetWait）时不调用；成功下单时
    # 在 trade/order 之前调用恰一次
    calls.clear()
    try:
        ex.place_plan(dict(plan, id="T60DEV", market=True, entry=0.27,
                           stop=0.25, take_profit=0.34, take_profit2=0.36))
        raise AssertionError("偏离 >5% 应 BudgetWait")
    except BudgetWait:
        pass
    assert not [c for c in calls if "set-leverage" in c[1]], \
        "H9：暂缓计划不得先改杠杆"
    calls.clear()
    assert ex.place_plan(dict(plan, id="T60OK", market=True))
    _paths60 = [c[1] for c in calls if c[0] == "POST"]
    _lev_i = [i for i, x in enumerate(_paths60) if "set-leverage" in x]
    _ord_i = [i for i, x in enumerate(_paths60) if "trade/order" in x]
    assert len(_lev_i) == 1 and len(_ord_i) == 1 and _lev_i[0] < _ord_i[0], _paths60
    # H8 avail 取不到 → BudgetWait 暂缓、零 POST
    class FakeNoBal(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "account/balance" in path:
                calls.append((method, path, body_obj))
                return {"code": "50001", "msg": "boom", "data": []}
            return super().request(method, path, body_obj, signed)
    calls.clear()
    e60nb = fresh_exec(FakeNoBal(cfg))
    try:
        e60nb.place_plan(dict(plan, id="T60NB", market=True))
        raise AssertionError("avail 取不到应 BudgetWait（H8）")
    except BudgetWait:
        pass
    assert not [c for c in calls if c[0] == "POST"], calls
    # H4 min_r 钳制：缺失/NaN/inf/0.1/99 拒武装，1.5/1.9/2.5 放行
    _w_no_mr = dict(_w); del _w_no_mr["min_r"]
    assert Executor._watch_plan_bad(_w_no_mr) is not None, "缺 min_r 拒武装"
    for _mr in (float("nan"), float("inf"), 0.1, 99, "x", True):
        assert Executor._watch_plan_bad(dict(_w, min_r=_mr)) is not None, _mr
    for _mr in (1.5, 1.9, 2.5):
        assert Executor._watch_plan_bad(dict(_w, min_r=_mr)) is None, _mr
    # H4 开火复算 fail-closed：state 里混入 min_r=NaN 的线触发也不开火
    e60w = fresh_exec(FakeWatch(cfg))
    e60w.state["watches"] = [dict(_w, id="W60NAN", min_r=float("nan"))]
    e60w.state["watch_done"] = {}; e60w.state["watch_events"] = []
    calls.clear()
    e60w._manage_watches()
    assert e60w.state["watch_done"].get("W60NAN") == "skipped_r", e60w.state
    assert not [c for c in calls if c[0] == "POST" and "trade/order" in c[1]], calls
    # H2 watch expires 解析失败按已过期出局
    e60x = fresh_exec(FakeWatch(cfg))
    e60x.state["watches"] = [dict(_w, id="W60EXP", expires_at="垃圾时间")]
    e60x.state["watch_done"] = {}; e60x.state["watch_events"] = []
    e60x._manage_watches()
    assert e60x.state["watch_done"].get("W60EXP") == "expired", e60x.state
    # H2 tick：expires 解析失败/已到期 → handled=expired_plan＋order_errors
    _saved_op60, _saved_wp60 = globals()["ORDERS_PATH"], globals()["WATCH_PATH"]
    try:
        with _tfv.TemporaryDirectory() as _td60:
            globals()["ORDERS_PATH"] = os.path.join(_td60, "orders.json")
            globals()["WATCH_PATH"] = os.path.join(_td60, "watch.json")
            with open(globals()["WATCH_PATH"], "w", encoding="utf-8") as f:
                json.dump([], f)
            with open(globals()["ORDERS_PATH"], "w", encoding="utf-8") as f:
                json.dump([dict(plan, id="T60EXP1", market=True,
                                expires_at="垃圾"),
                           dict(plan, id="T60EXP2", market=True,
                                expires_at="2020-01-01T00:00:00+08:00")], f)
            e60t = fresh_exec(Fake(cfg))
            e60t.state["placed"] = []; e60t.state["watching"] = []
            e60t.state["watches"] = []; e60t.state["watch_done"] = {}
            e60t._last_sync = time.time(); e60t._last_snapshot = time.time()
            e60t._last_beat = time.time(); e60t.breakeven_enabled = False
            calls.clear()
            e60t.tick()
            assert e60t.state["handled"].get("T60EXP1") == "expired_plan", e60t.state
            assert e60t.state["handled"].get("T60EXP2") == "expired_plan", e60t.state
            _err_ids60 = {e.get("id") for e in e60t.state.get("order_errors", [])}
            assert {"T60EXP1", "T60EXP2"} <= _err_ids60, e60t.state.get("order_errors")
            assert not [c for c in calls if c[0] == "POST" and "trade/order" in c[1]], calls
    finally:
        globals()["ORDERS_PATH"] = _saved_op60
        globals()["WATCH_PATH"] = _saved_wp60
    # H1 配套：快照 active_watches 带 margin（生效保证金）
    e60s = fresh_exec(FakeSnap(cfg))
    e60s.state["watches"] = [dict(_w, id="W60SNAP")]
    _snap60 = e60s._collect_snapshot()
    _aw60 = [x for x in _snap60["active_watches"] if x["id"] == "W60SNAP"]
    assert _aw60 and _aw60[0].get("margin") == 25, _snap60["active_watches"]

    # ===== v2.0.61 M1/M2/M4/M5/M6/L6/L8 专项 =====
    # M1 pending 复核 void：触发后新收盘根越作废位 → void 出局零下单
    class FakePendVoid(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "candles" in path:
                return {"code": "0", "data": [_wc(3000, 0.33), _wc(2000, 0.29)]}
            if "market/ticker" in path:
                return {"code": "0", "data": [{"last": "0.29"}]}
            return super().request(method, path, body_obj, signed)
    e61v = fresh_exec(FakePendVoid(cfg))
    e61v.state["watches"] = [dict(_w, id="W61V", pending_fire=True,
                                  last_eval_ts=2000,
                                  fire_deadline=time.time() + 600)]
    e61v.state["watch_done"] = {}; e61v.state["watch_events"] = []
    calls.clear()
    e61v._manage_watches()
    assert e61v.state["watch_done"].get("W61V") == "void", e61v.state
    assert not [c for c in calls if c[0] == "POST" and "trade/order" in c[1]], calls
    # M1 pending 复核现价 R：现价 0.24 复算 R=0.25<1.9 → skipped_r
    class FakePendR(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "candles" in path:
                return {"code": "0", "data": [_wc(3000, 0.25), _wc(2000, 0.29)]}
            if "market/ticker" in path:
                return {"code": "0", "data": [{"last": "0.24"}]}
            return super().request(method, path, body_obj, signed)
    e61r = fresh_exec(FakePendR(cfg))
    e61r.state["watches"] = [dict(_w, id="W61R", pending_fire=True,
                                  last_eval_ts=2000,
                                  fire_deadline=time.time() + 600)]
    e61r.state["watch_done"] = {}; e61r.state["watch_events"] = []
    calls.clear()
    e61r._manage_watches()
    assert e61r.state["watch_done"].get("W61R") == "skipped_r", e61r.state
    assert not [c for c in calls if c[0] == "POST" and "trade/order" in c[1]], calls
    assert any(e.get("id") == "W61R" and e.get("kind") == "skipped_r"
               for e in e61r.state.get("order_errors", [])), e61r.state.get("order_errors")
    # M1 pending 复核通过照常开火
    e61ok = fresh_exec(FakeWatch(cfg))
    e61ok.state["watches"] = [dict(_w, id="W61OK", pending_fire=True,
                                   last_eval_ts=2000,
                                   fire_deadline=time.time() + 600)]
    e61ok.state["watch_done"] = {}; e61ok.state["watch_events"] = []
    calls.clear()
    e61ok._manage_watches()
    assert e61ok.state["watch_done"].get("W61OK") == "fired", e61ok.state
    # M1 halt 顺延：halt 600 秒，resume 后 deadline 平移约 600 秒
    e61h = fresh_exec(Fake(cfg))
    _dl61 = time.time() + 60
    e61h.state["watches"] = [dict(_w, id="W61H", pending_fire=True,
                                  fire_deadline=_dl61)]
    e61h.state["halted"] = True
    e61h.state["halted_since"] = time.time() - 600
    e61h._process_commands([{"id": "RESUME-61", "action": "resume"}])
    assert e61h.state["watches"][0]["fire_deadline"] >= _dl61 + 590, e61h.state["watches"]
    assert not e61h.state.get("halted_since"), e61h.state
    # M2 超时口径：钳制 ≤4、expires 剩余取小、坏 expires=0
    assert _placed_timeout_hours({"entry_timeout_hours": 100}) == 4
    assert _placed_timeout_hours({"entry_timeout_hours": 2}) == 2
    _exp61 = datetime.fromtimestamp(time.time() + 3600, timezone.utc).isoformat()
    assert 0.98 < _placed_timeout_hours(
        {"entry_timeout_hours": 100, "expires_at": _exp61}) <= 1.0
    assert _placed_timeout_hours({"expires_at": "垃圾"}) == 0
    e61l = fresh_exec(Fake(cfg))
    assert e61l.place_plan(dict(plan, id="T61L", limit=True, entry=0.28,
                                stop=0.26, take_profit=0.32, take_profit2=0.34,
                                entry_timeout_hours=100, expires_at=_exp61))
    _rec61 = [x for x in e61l.state["placed"] if x["plan_id"] == "T61L"][0]
    assert _rec61["timeout_hours"] <= 1.0 and _rec61["expires_at"] == _exp61, _rec61
    # M2 存量 placed timeout=100、placed 5 小时前 → manage 钳制 4h 撤单
    class FakePlacedLive(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            calls.append((method, path, body_obj))
            if "cancel-order" in path:
                return {"code": "0", "data": [{"sCode": "0"}]}
            if "trade/order?" in path:
                return {"code": "0", "data": [{"state": "live", "accFillSz": "0"}]}
            return {"code": "0", "data": [{"ordId": "X1"}]}
    e61m = fresh_exec(FakePlacedLive(cfg))
    e61m.state["placed"] = [{"plan_id": "P61", "inst": "NES-USDT-SWAP",
                             "ordId": "O61", "leg": "tp1", "pos_side": "long",
                             "placed_at": time.time() - 5 * 3600,
                             "timeout_hours": 100, "risk": 5.0}]
    calls.clear()
    e61m.manage_placed()
    assert e61m.state["placed"] == [], e61m.state["placed"]
    assert [c for c in calls if "cancel-order" in c[1]], calls
    # M4 去重/节流：同因不重复、BudgetWait 同 kind 30 分钟节流、保留 30
    e61e = fresh_exec(Fake(cfg))
    assert e61e._record_order_error("E61", "SkipPlan：x", kind="SkipPlan")
    assert not e61e._record_order_error("E61", "SkipPlan：x", kind="SkipPlan")
    assert e61e._record_order_error("E61", "BudgetWait：avail 1", kind="BudgetWait")
    assert not e61e._record_order_error("E61", "BudgetWait：avail 2", kind="BudgetWait")
    for _i in range(40):
        e61e._record_order_error(f"E61-{_i}", f"SkipPlan：{_i}", kind="SkipPlan")
    assert len(e61e.state["order_errors"]) == 30, e61e.state["order_errors"]
    # M4 tick skipped_policy 进 order_errors
    _saved_op61, _saved_wp61 = globals()["ORDERS_PATH"], globals()["WATCH_PATH"]
    try:
        with _tfv.TemporaryDirectory() as _td61:
            globals()["ORDERS_PATH"] = os.path.join(_td61, "orders.json")
            globals()["WATCH_PATH"] = os.path.join(_td61, "watch.json")
            with open(globals()["WATCH_PATH"], "w", encoding="utf-8") as f:
                json.dump([], f)
            with open(globals()["ORDERS_PATH"], "w", encoding="utf-8") as f:
                json.dump([dict(plan, id="T61POL"),
                           dict(plan, id="T61SKIP", market=True, stop=0.31)], f)
            e61t = fresh_exec(Fake(cfg))
            e61t.state["placed"] = []; e61t.state["watching"] = []
            e61t.state["watches"] = []; e61t.state["watch_done"] = {}
            e61t._last_sync = time.time(); e61t._last_snapshot = time.time()
            e61t._last_beat = time.time(); e61t.breakeven_enabled = False
            e61t.tick()
            _kinds61 = {(e.get("id"), e.get("kind"))
                        for e in e61t.state.get("order_errors", [])}
            assert ("T61POL", "skipped_policy") in _kinds61, _kinds61
            assert ("T61SKIP", "SkipPlan") in _kinds61, _kinds61
            # M4 同 seq 异内容（ntfy）：拒绝进 order_errors、文件不覆盖
            with open(globals()["ORDERS_PATH"], "w", encoding="utf-8") as f:
                f.write(json.dumps([{"id": "OLD61"}]))
            e61t.state["feed_seq"] = 5
            e61t._ntfy_apply("orders", 5, [{"id": "NEW61"}])
            assert any(e.get("id") == "seq:orders:5"
                       and e.get("kind") == "seq_conflict"
                       for e in e61t.state.get("order_errors", [])), \
                e61t.state.get("order_errors")
            with open(globals()["ORDERS_PATH"], encoding="utf-8") as f:
                assert "OLD61" in f.read(), "同 seq 异内容不许覆盖落盘"
            # M5 快照 waiting/active/watch_events/command 字段
            with open(globals()["ORDERS_PATH"], "w", encoding="utf-8") as f:
                json.dump([dict(plan, id="WAIT61", limit=True,
                                expires_at=_exp61)], f)
            e61s = fresh_exec(FakeSnap(cfg))
            e61s.state["waiting_reasons"] = {
                "WAIT61": {"kind": "InsufficientBalance",
                           "reason": "可用不足", "since_epoch": time.time() - 120}}
            e61s.state["watches"] = [dict(_w, id="W61S", pending_fire=True,
                                          armed_at=1700000000000,
                                          fire_deadline=time.time() + 300)]
            e61s.state["watch_events"] = [
                {"id": f"W{i}", "event": "triggered", "ts": "t", "detail": ""}
                for i in range(35)]
            e61s.state["handled_commands"] = {"C61F": "split_tp_failed",
                                             "C61T": "skipped_target",
                                             "C61OK": "closed_full"}
            _snap61 = e61s._collect_snapshot()
            _wp61 = [x for x in _snap61["waiting_plans"] if x["id"] == "WAIT61"][0]
            assert _wp61["limit"] is True and _wp61["market"] is False, _wp61
            assert _wp61["expires_at"] == _exp61 and _wp61["waiting_sec"] >= 119, _wp61
            assert _wp61["reason_kind"] == "InsufficientBalance", _wp61
            _aw61 = _snap61["active_watches"][0]
            assert _aw61["min_r"] == 1.9 and _aw61["margin"] == 25, _aw61
            assert _aw61["pending_fire"] is True
            assert _aw61["armed_at"] == 1700000000000, _aw61
            assert len(_snap61["watch_events"]) == 30, len(_snap61["watch_events"])
            assert _snap61["handled_commands_failed"] == {"C61F": "split_tp_failed"}, \
                _snap61["handled_commands_failed"]
    finally:
        globals()["ORDERS_PATH"] = _saved_op61
        globals()["WATCH_PATH"] = _saved_wp61
    # L6 commands 终局失败进 command_errors
    e61c = fresh_exec(Fake(cfg))
    e61c._process_commands([{"id": "CMD61", "action": "bogus",
                             "symbol": "NESUSDT"}])
    assert e61c.state["handled_commands"].get("CMD61") == "skipped_action"
    assert any(e.get("id") == "CMD61"
               for e in e61c.state.get("command_errors", [])), e61c.state
    # M6 save_json 深拷贝隔离＋并发落盘不崩、文件恒为合法 JSON
    with _tfv.TemporaryDirectory() as _td61b:
        _sp61 = os.path.join(_td61b, "state.json")
        _data61 = {"a": [1], "seq": 1}
        save_json(_sp61, _data61)
        _data61["a"].append(2); _data61["seq"] = 99
        with open(_sp61, encoding="utf-8") as f:
            assert json.load(f) == {"a": [1], "seq": 1}, "深拷贝后落盘须与源隔离"
        import threading as _th61
        _errs61 = []
        def _hammer61(n):
            try:
                for i in range(30):
                    save_json(_sp61, {"n": n, "i": i, "x": list(range(20))})
            except Exception as _e:  # noqa
                _errs61.append(_e)
        _ths61 = [_th61.Thread(target=_hammer61, args=(n,)) for n in range(4)]
        [t.start() for t in _ths61]; [t.join() for t in _ths61]
        assert not _errs61, _errs61
        with open(_sp61, encoding="utf-8") as f:
            json.load(f)
    # L8 版本文件解析：纯版本兼容、带 sha 三格式、坏 sha fail-closed
    _sha61 = "a" * 64
    assert _parse_version_file("2.0.61") == ("2.0.61", None)
    assert _parse_version_file(f"2.0.62 {_sha61}") == ("2.0.62", _sha61)
    assert _parse_version_file(f"2.0.62\nsha256={_sha61}") == ("2.0.62", _sha61)
    assert _parse_version_file(f"2.0.62:sha256:{_sha61}") == ("2.0.62", _sha61)
    assert _parse_version_file("2.0.62 sha256:xyz")[1] == "INVALID"
    # L8 哈希不符不换文件、相符才换（_no_exec 不真重启）
    _saved_sp61 = globals()["SELF_PATH"]
    try:
        with _tfv.TemporaryDirectory() as _td61c:
            globals()["SELF_PATH"] = os.path.join(_td61c, "okx_executor.py")
            with open(globals()["SELF_PATH"], "w", encoding="utf-8") as f:
                f.write('VERSION = "2.0.61"\n')
            e61u = fresh_exec(Fake(cfg))
            e61u._no_exec = True
            _code61 = 'VERSION = "9.9"\n'
            e61u._fetch_text = lambda path: _code61
            assert e61u._self_update("9.9", expected_sha256="b" * 64) is False
            with open(globals()["SELF_PATH"], encoding="utf-8") as f:
                assert "2.0.61" in f.read(), "哈希不符不许换文件"
            _good61 = hashlib.sha256(_code61.encode("utf-8")).hexdigest()
            assert e61u._self_update("9.9", expected_sha256=_good61) is True
            with open(globals()["SELF_PATH"], encoding="utf-8") as f:
                assert "9.9" in f.read(), "哈希相符应换文件"
    finally:
        globals()["SELF_PATH"] = _saved_sp61

    # ===== v2.0.62 审计第五轮 executor 侧专项 =====
    # 高8 同批 void：trigger 根 2000 收 0.29、同批后续根 3000
    # 收 0.33 穿作废位 0.32 → void 出局零下单（旧口径 last_eval
    # 推进到 3000 跳过 void 根照常开火）
    class FakeSameBatchVoid(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "candles" in path:
                return {"code": "0", "data": [_wc(3000, 0.33), _wc(2000, 0.29),
                                              _wc(1000, 0.31)]}
            if "market/ticker" in path:
                return {"code": "0", "data": [{"last": "0.29"}]}
            return super().request(method, path, body_obj, signed)
    e62v = fresh_exec(FakeSameBatchVoid(cfg))
    e62v.state["watches"] = [dict(_w, id="W62V")]
    e62v.state["watch_done"] = {}; e62v.state["watch_events"] = []
    calls.clear()
    e62v._manage_watches()
    assert e62v.state["watch_done"].get("W62V") == "void", e62v.state
    assert not [c for c in calls if c[0] == "POST" and "trade/order" in c[1]], calls
    # 中12 void 坏值 fail-closed：pending + void.price=nan → 出局不开火
    e62b = fresh_exec(FakeWatch(cfg))
    e62b.state["watches"] = [dict(_w, id="W62B", pending_fire=True,
                                  trigger_ts=2000, last_eval_ts=2000,
                                  fire_deadline=time.time() + 600,
                                  void={"kind": "close_above",
                                        "price": float("nan")})]
    e62b.state["watch_done"] = {}; e62b.state["watch_events"] = []
    calls.clear()
    e62b._manage_watches()
    assert e62b.state["watch_done"].get("W62B") == "skipped_void_bad", e62b.state
    assert not [c for c in calls if c[0] == "POST" and "trade/order" in c[1]], calls
    # 中12 异常类节流＋去重刷新：RuntimeError 同 id 同 kind 带变动
    # 数字只记一条、原因/ts 刷新；终局类不同原因照记
    e62e = fresh_exec(Fake(cfg))
    assert e62e._record_order_error("E62", "RuntimeError: avail 1",
                                    kind="RuntimeError")
    e62e.state["order_errors"][0]["ts_epoch"] = time.time() - 100
    assert not e62e._record_order_error("E62", "RuntimeError: avail 2",
                                        kind="RuntimeError")
    _e62 = [e for e in e62e.state["order_errors"] if e["id"] == "E62"]
    assert len(_e62) == 1 and _e62[0]["error"].endswith("avail 2"), _e62
    assert time.time() - _e62[0]["ts_epoch"] < 10, "节流命中须刷新 ts"
    assert e62e._record_order_error("E62", "SkipPlan：a", kind="SkipPlan")
    assert e62e._record_order_error("E62", "SkipPlan：b", kind="SkipPlan")
    # 中13 fmt_sz 全精度
    assert fmt_sz(1234567) == "1234567" and fmt_sz(0.000123456) == "0.000123456"
    assert fmt_sz(416.0) == "416" and fmt_sz(2.5) == "2.5"
    # 中13 组同步：net 仓位 + 记录侧 long/short 同组对齐 cur；
    # 余数补不到（lot=6、覆盖 10/10、cur=19）整组不动告警
    e62g = fresh_exec(Fake(cfg))
    _amends62 = []
    e62g.client.pending_algos = lambda inst: [
        {"algoId": "G1", "state": "live", "posSide": "net", "sz": "100",
         "slTriggerPx": "0.32", "tpTriggerPx": ""},
        {"algoId": "G2", "state": "live", "posSide": "net", "sz": "100",
         "slTriggerPx": "0.33", "tpTriggerPx": ""}]
    e62g.client.amend_algo_sz = lambda inst, aid, sz: \
        _amends62.append((aid, sz)) or True
    _m62 = [{"plan_id": "G62A", "inst": "NES-USDT-SWAP", "pos_side": "long",
             "split_tp": True, "sl_sz": "100", "sz": "100", "sl_px": "0.32"},
            {"plan_id": "G62B", "inst": "NES-USDT-SWAP", "pos_side": "short",
             "split_tp": True, "sl_sz": "100", "sz": "100", "sl_px": "0.33"}]
    assert e62g._sync_split_sl_sz_group(
        _m62, {("NES-USDT-SWAP", "net"): 150.0}, group_side="net")
    assert sorted(_amends62) == [("G1", "75"), ("G2", "75")], _amends62
    assert [m["sl_sz"] for m in _m62] == ["75", "75"], _m62
    e62g.client.instrument = lambda inst: {"lotSz": "6", "minSz": "1",
                                           "tickSz": "0.0001", "ctVal": "1"}
    _m62b = [dict(_m62[0], plan_id="G62C", sl_sz="10", sz="10"),
             dict(_m62[1], plan_id="G62D", sl_sz="10", sz="10")]
    e62g.client.pending_algos = lambda inst: [
        {"algoId": "G1", "state": "live", "posSide": "net", "sz": "10",
         "slTriggerPx": "0.32", "tpTriggerPx": ""},
        {"algoId": "G2", "state": "live", "posSide": "net", "sz": "10",
         "slTriggerPx": "0.33", "tpTriggerPx": ""}]
    _amends62.clear()
    # lot=6、覆盖 10/10、cur=19：目标各 floor 6、补 lot 受
    # covered cap 挡（6+6>10）remainder>=lot 补不到 → 整组
    # 不动明示（F31：kind=sl_sync_blocked；remainder<lot 的
    # 欠覆盖照常同步例见 v2.0.63 专项）
    assert not e62g._sync_split_sl_sz_group(
        _m62b, {("NES-USDT-SWAP", "net"): 19.0}, group_side="net")
    assert _amends62 == [], "欠覆盖>=lot 分配整组不许 amend"
    assert any(e.get("kind") == "sl_sync_blocked"
               and "欠覆盖" in e.get("error", "")
               for e in e62g.state.get("order_errors", [])), e62g.state
    # 中11 回滚撤单判 sCode：sCode 非 0 / 异常均进 order_errors
    e62r = fresh_exec(Fake(cfg))
    e62r.client.cancel_algos = lambda inst, aids: {
        "code": "0", "data": [{"sCode": "51000", "sMsg": "no"}]}
    assert not e62r._rollback_cancel_algos("RB62", "补二段止盈",
                                           "NES-USDT-SWAP", ["A1"])
    assert any(e.get("id") == "RB62"
               and e.get("kind") == "rollback_cancel_failed"
               for e in e62r.state.get("order_errors", [])), e62r.state
    assert Executor._cancel_algos_ok(
        {"code": "0", "data": [{"sCode": "0"}, {"sCode": "0"}]})
    assert not Executor._cancel_algos_ok(
        {"code": "0", "data": [{"sCode": "0"}, {"sCode": "1"}]})
    assert not Executor._cancel_algos_ok({"code": "0", "data": []})
    # 低4 tp=inf SkipPlan 零下单；placed_at 坏值容错不抛
    calls.clear()
    try:
        ex.place_plan(dict(plan, id="T62INF", market=True,
                           take_profit=float("inf")))
        raise AssertionError("tp=inf 应 SkipPlan（低4）")
    except SkipPlan:
        pass
    assert not [c for c in calls if c[0] == "POST" and "trade/order" in c[1]]
    e62p = fresh_exec(FakePlacedLive(cfg))
    e62p.state["placed"] = [{"plan_id": "P62", "inst": "NES-USDT-SWAP",
                             "ordId": "O62", "leg": "tp1", "pos_side": "long",
                             "placed_at": "垃圾", "timeout_hours": 4,
                             "risk": 5.0}]
    e62p.manage_placed()  # 不抛错、修复 placed_at 后继续跟踪（live 未超时）
    assert len(e62p.state["placed"]) == 1, e62p.state["placed"]
    assert isinstance(e62p.state["placed"][0]["placed_at"], float)
    # 低5 resume 顺延：expires 与 deadline 同顺延；halted_since
    # 缺失给满窗；非 halted resume 不顺延
    e62h = fresh_exec(Fake(cfg))
    _exp62 = datetime.fromtimestamp(time.time() + 3600, timezone.utc)
    e62h.state["watches"] = [dict(_w, id="W62H", pending_fire=True,
                                  fire_deadline=time.time() + 60,
                                  expires_at=_exp62.isoformat())]
    e62h.state["halted"] = True
    e62h.state["halted_since"] = time.time() - 600
    e62h._process_commands([{"id": "RESUME-62", "action": "resume"}])
    _w62h = e62h.state["watches"][0]
    assert datetime.fromisoformat(_w62h["expires_at"]) >= \
        _exp62 + timedelta(seconds=590), _w62h
    e62h2 = fresh_exec(Fake(cfg))
    e62h2.state["watches"] = [dict(_w, id="W62H2", pending_fire=True,
                                   fire_deadline=time.time() - 10,
                                   expires_at=datetime.fromtimestamp(
                                       time.time() - 10, timezone.utc).isoformat())]
    e62h2.state["halted"] = True  # 无 halted_since（重启先 resume）
    _dl62h2 = e62h2.state["watches"][0]["fire_deadline"]
    _exp62h2 = e62h2.state["watches"][0]["expires_at"]
    e62h2._process_commands([{"id": "RESUME-62B", "action": "resume"}])
    _w62h2 = e62h2.state["watches"][0]
    # F37：halted_since 缺失不复活已过期条目（取代低5 给满窗）
    assert _w62h2["fire_deadline"] == _dl62h2, _w62h2
    assert _w62h2["expires_at"] == _exp62h2, _w62h2
    # 低6 快照 NaN 清洗＋waiting_reasons 孤儿清理＋坏 watch 条目
    e62s = fresh_exec(FakeSnap(cfg))
    e62s.state["watches"] = ["坏条目", dict(_w, id="W62S", pending_fire=True,
                                           trigger={"kind": "close_below",
                                                    "price": float("nan")})]
    e62s.state["waiting_reasons"] = {"GHOST62": {"kind": "x", "reason": "y",
                                                 "since_epoch": time.time()}}
    _snap62 = e62s._collect_snapshot()
    json.dumps(_snap62, allow_nan=False)  # 不抛＝无 NaN 字面量
    assert _snap62["active_watches"][0]["trigger_price"] is None, _snap62
    assert _snap62["active_watches"][0]["pending_reason"], _snap62
    assert "GHOST62" not in e62s.state["waiting_reasons"], e62s.state
    # 中13 坏 watch 进 order_errors（临时 watch 文件）
    _saved_wp62 = globals()["WATCH_PATH"]
    try:
        with _tfv.TemporaryDirectory() as _td62:
            globals()["WATCH_PATH"] = os.path.join(_td62, "watch.json")
            with open(globals()["WATCH_PATH"], "w", encoding="utf-8") as f:
                json.dump([dict(_w, id="WBAD62", min_r=9.9), "垃圾"], f)
            e62w = fresh_exec(Fake(cfg))
            e62w.state["watches"] = []; e62w.state["watch_done"] = {}
            e62w._process_local_watches()
            assert e62w.state["watches"] == []
            assert any(e.get("id") == "WBAD62"
                       and e.get("kind") == "skipped_bad_watch"
                       for e in e62w.state.get("order_errors", [])), e62w.state
    finally:
        globals()["WATCH_PATH"] = _saved_wp62
    # 低7 版本文件严格：garbage/双 sha/坏混好一律 INVALID
    assert _parse_version_file("2.0.62 garbage")[1] == "INVALID"
    assert _parse_version_file(f"2.0.62 {_sha61} {_sha61}")[1] == "INVALID"
    assert _parse_version_file(f"2.0.62 sha256:xyz {_sha61}")[1] == "INVALID"
    assert _parse_version_file(f"2.0.62 {_sha61} garbage")[1] == "INVALID"
    assert _parse_version_file("2.0.62") == ("2.0.62", None)


    # ===== v2.0.63 第五轮全修 executor 侧专项 =====
    # F30 fmt_sz 细 lot 与大张数
    assert fmt_sz(1e-11) == "0.00000000001", fmt_sz(1e-11)
    assert fmt_sz(5e-12) == "0.000000000005"
    assert fmt_sz(1234567.0) == "1234567" and fmt_sz(0) == "0"
    # F36 版本文件 BOM/v 前缀/sha 空格
    assert _parse_version_file("\ufeffv2.0.63") == ("2.0.63", None)
    assert _parse_version_file(f"V2.0.63 sha256: {_sha61}") == ("2.0.63", _sha61)
    _sha_sp = _sha61[:32] + " " + _sha61[32:]
    assert _parse_version_file(f"2.0.63 {_sha_sp}") == ("2.0.63", _sha61)
    assert _parse_version_file("garbage") == (None, None)
    # F12 same_reason 看 kind＋回滚逐条留痕不节流合并
    e63e = fresh_exec(Fake(cfg))
    assert e63e._record_order_error("E63", "同文", kind="SkipPlan")
    assert e63e._record_order_error("E63", "同文", kind="fire_failed")
    assert not e63e._record_order_error("E63", "同文", kind="SkipPlan")
    e63e.client.cancel_algos = lambda inst, aids: {
        "code": "0", "data": [{"sCode": "51000", "sMsg": "no"}]}
    assert not e63e._rollback_cancel_algos("RB63", "补保护单",
                                           "NES-USDT-SWAP", ["A1", "A2"])
    _rb63 = [e for e in e63e.state["order_errors"]
             if e.get("kind") == "rollback_cancel_failed"]
    assert len(_rb63) == 2, _rb63
    # F32 seq 损坏归一＋commands expect_seq defer
    assert _valid_seq(3) == 3 and _valid_seq("3") is None
    assert _valid_seq(True) is None and _valid_seq(3.0) is None
    assert _valid_seq(-1) is None and _valid_seq([3]) is None
    e63q = fresh_exec(Fake(cfg))
    e63q.state["feed_seq"] = "损坏"
    assert e63q._state_seq("feed_seq") is None
    e63q.state["commands_seq"] = 10
    e63q._process_commands([{"id": "HALT-63", "action": "halt"}],
                           expect_seq=9)
    assert not e63q.state.get("halted"), "旧表指令须 defer 给新表"
    assert "HALT-63" not in e63q.state.get("handled_commands", {})
    # F32 save_json 锁外 fsync 代次：连续保存内容正确、无 tmp 残留
    with _tfv.TemporaryDirectory() as _td63s:
        _sp63 = os.path.join(_td63s, "state.json")
        save_json(_sp63, {"v": 1})
        save_json(_sp63, {"v": 2})
        with open(_sp63, encoding="utf-8") as _f:
            assert json.load(_f) == {"v": 2}
        assert os.listdir(_td63s) == ["state.json"], os.listdir(_td63s)
    # F37 set_leverage 判 sCode
    class FakeLevBad(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "set-leverage" in path:
                return {"code": "0", "data": [{"sCode": "51000",
                                               "sMsg": "posSide error"}]}
            return super().request(method, path, body_obj, signed)
    try:
        FakeLevBad(cfg).set_leverage("NES-USDT-SWAP", 5, "long")
        raise AssertionError("set_leverage sCode 非 0 应抛错（F37）")
    except RuntimeError:
        pass
    # F37 placed_at bool 修复＋畸形 placed 清理明示
    e63p = fresh_exec(FakePlacedLive(cfg))
    e63p.state["placed"] = [
        {"plan_id": "P63", "inst": "NES-USDT-SWAP", "ordId": "O63",
         "leg": "tp1", "pos_side": "long", "placed_at": True,
         "timeout_hours": 4, "risk": 5.0},
        {"plan_id": "PBAD63"}, "垃圾条目"]
    _snap63p = e63p._collect_snapshot()
    assert len(_snap63p["placed_bad"]) == 2, _snap63p["placed_bad"]
    e63p.manage_placed()
    assert len(e63p.state["placed"]) == 1, e63p.state["placed"]
    assert isinstance(e63p.state["placed"][0]["placed_at"], float)
    assert any(e.get("kind") == "skipped_bad_placed"
               for e in e63p.state.get("order_errors", [])), e63p.state
    # F11/F16 watch 对账：顺延 expires 保留、重武装清 pending、
    # 文件自带运行字段不采信
    _saved_wp63 = globals()["WATCH_PATH"]
    try:
        with _tfv.TemporaryDirectory() as _td63:
            globals()["WATCH_PATH"] = os.path.join(_td63, "watch.json")
            _exp_file63 = datetime.fromtimestamp(
                time.time() + 600, timezone.utc).isoformat()
            _exp_shift63 = datetime.fromtimestamp(
                time.time() + 7200, timezone.utc).isoformat()
            with open(globals()["WATCH_PATH"], "w", encoding="utf-8") as f:
                json.dump([dict(_w, id="W63A", expires_at=_exp_file63),
                           dict(_w, id="W63B", pending_fire=True,
                                trigger_ts=99999999999999)], f)
            e63w = fresh_exec(Fake(cfg))
            e63w.state["watches"] = [dict(
                _w, id="W63A", expires_at=_exp_shift63, armed_at=111,
                pending_fire=True, trigger_ts=2000,
                fire_deadline=time.time() + 600)]
            e63w.state["watch_done"] = {}
            e63w._process_local_watches()
            _w63a = [w for w in e63w.state["watches"]
                     if w["id"] == "W63A"][0]
            assert _w63a["expires_at"] == _exp_shift63, _w63a
            assert _w63a.get("pending_fire"), _w63a
            _w63b = [w for w in e63w.state["watches"]
                     if w["id"] == "W63B"][0]
            assert not _w63b.get("pending_fire"), _w63b
            assert not _w63b.get("trigger_ts"), _w63b
            # 同 id 重武装：armed_at 变 → 清旧 pending
            with open(globals()["WATCH_PATH"], "w", encoding="utf-8") as f:
                json.dump([dict(_w, id="W63A", expires_at=_exp_file63,
                                armed_at=int(time.time() * 1000))], f)
            e63w._process_local_watches()
            _w63a2 = e63w.state["watches"][0]
            assert not _w63a2.get("pending_fire"), _w63a2
            assert _w63a2["expires_at"] == _exp_file63, _w63a2
    finally:
        globals()["WATCH_PATH"] = _saved_wp63
    # F16 未来 trigger_ts 拒绝＋void 根滚出窗口不开火
    e63f = fresh_exec(FakeWatch(cfg))
    e63f.state["watches"] = [dict(
        _w, id="W63F", pending_fire=True,
        trigger_ts=int(time.time() * 1000) + 3600000,
        fire_deadline=time.time() + 600)]
    e63f.state["watch_done"] = {}; e63f.state["watch_events"] = []
    calls.clear()
    e63f._manage_watches()
    assert e63f.state["watch_done"].get("W63F") == \
        "skipped_bad_trigger_ts", e63f.state
    assert not [c for c in calls if c[0] == "POST" and "trade/order" in c[1]]
    class FakeGap63(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "candles" in path:
                return {"code": "0", "data": [_wc(2800000, 0.29, "20")]}
            if "market/ticker" in path:
                return {"code": "0", "data": [{"last": "0.29"}]}
            return super().request(method, path, body_obj, signed)
    e63g = fresh_exec(FakeGap63(cfg))
    e63g.state["watches"] = [dict(
        _w, id="W63G", pending_fire=True, trigger_ts=1000000,
        last_eval_ts=1000000, fire_deadline=time.time() + 600)]
    e63g.state["watch_done"] = {}; e63g.state["watch_events"] = []
    calls.clear()
    e63g._manage_watches()
    assert "W63G" not in e63g.state["watch_done"], e63g.state
    assert e63g.state["watches"][0].get("pending_fire"), e63g.state
    assert any(e.get("kind") == "pending_void_unverifiable"
               for e in e63g.state.get("order_errors", [])), e63g.state
    assert not [c for c in calls if c[0] == "POST" and "trade/order" in c[1]]
    e63g2 = fresh_exec(FakeGap63(cfg))
    e63g2.state["watches"] = [dict(_w, id="W63G2", last_eval_ts=1000)]
    e63g2.state["watch_done"] = {}; e63g2.state["watch_events"] = []
    e63g2._manage_watches()
    assert e63g2.state["watch_done"].get("W63G2") == \
        "skipped_stale_window", e63g2.state
    # F33 watch be=0.5 开火明示按 1R、不整单丢失
    e63b = fresh_exec(FakeWatch(cfg))
    e63b.state["watches"] = [dict(
        _w, id="W63BE", pending_fire=True, trigger_ts=2000,
        last_eval_ts=2000, fire_deadline=time.time() + 600,
        order=dict(_w["order"], be_trigger_r=0.5))]
    e63b.state["watch_done"] = {}; e63b.state["watch_events"] = []
    calls.clear()
    e63b._manage_watches()
    assert e63b.state["watch_done"].get("W63BE") == "fired", e63b.state
    assert any(e.get("kind") == "be_trigger_r_coerced"
               for e in e63b.state.get("order_errors", [])), e63b.state
    assert e63b.state["placed"][0]["be_trigger_r"] == 1.0, e63b.state
    assert Executor._watch_plan_bad(
        dict(_w, order=dict(_w["order"], be_trigger_r="x"))) is not None
    # F31 分配 <min_sz 调剂补足
    e63m = fresh_exec(Fake(cfg))
    _am63 = []
    e63m.client.instrument = lambda inst: {"lotSz": "1", "minSz": "10",
                                           "tickSz": "0.0001", "ctVal": "1"}
    e63m.client.pending_algos = lambda inst: [
        {"algoId": "M1", "state": "live", "posSide": "net", "sz": "100",
         "slTriggerPx": "0.32", "tpTriggerPx": ""},
        {"algoId": "M2", "state": "live", "posSide": "net", "sz": "20",
         "slTriggerPx": "0.33", "tpTriggerPx": ""}]
    e63m.client.amend_algo_sz = lambda inst, aid, sz: \
        _am63.append((aid, sz)) or True
    _m63 = [{"plan_id": "M63A", "inst": "NES-USDT-SWAP", "pos_side": "net",
             "split_tp": True, "sl_sz": "100", "sz": "100", "sl_px": "0.32"},
            {"plan_id": "M63B", "inst": "NES-USDT-SWAP", "pos_side": "net",
             "split_tp": True, "sl_sz": "20", "sz": "20", "sl_px": "0.33"}]
    assert e63m._sync_split_sl_sz_group(
        _m63, {("NES-USDT-SWAP", "net"): 30.0}, group_side="net")
    assert sorted(_am63) == [("M1", "20"), ("M2", "10")], _am63
    # F31 remainder<lot 欠覆盖明示后照常同步：lot=6、覆盖
    # 100/100、cur=151 → 目标 78/72 合计 150 欠 1<lot
    e63u = fresh_exec(Fake(cfg))
    _am63u = []
    e63u.client.instrument = lambda inst: {"lotSz": "6", "minSz": "1",
                                           "tickSz": "0.0001", "ctVal": "1"}
    e63u.client.pending_algos = lambda inst: [
        {"algoId": "U1", "state": "live", "posSide": "net", "sz": "100",
         "slTriggerPx": "0.32", "tpTriggerPx": ""},
        {"algoId": "U2", "state": "live", "posSide": "net", "sz": "100",
         "slTriggerPx": "0.33", "tpTriggerPx": ""}]
    e63u.client.amend_algo_sz = lambda inst, aid, sz: \
        _am63u.append((aid, sz)) or True
    _m63u = [dict(_m63[0], plan_id="U63A", sl_sz="100", sz="100"),
             dict(_m63[1], plan_id="U63B", sl_sz="100", sz="100")]
    assert e63u._sync_split_sl_sz_group(
        _m63u, {("NES-USDT-SWAP", "net"): 151.0}, group_side="net")
    assert sorted(_am63u) == [("U1", "78"), ("U2", "72")], _am63u
    assert any(e.get("kind") == "sl_sync_undercover"
               for e in e63u.state.get("order_errors", [])), e63u.state
    # F31 net 与 long 并存按记录侧分组不误缩
    class FakeMix63(Fake):
        def request(self, method, path, body_obj=None, signed=True, **_kw):
            if "account/positions" in path:
                return {"code": "0", "data": [
                    {"instId": "NES-USDT-SWAP", "posSide": "net",
                     "pos": "50"},
                    {"instId": "NES-USDT-SWAP", "posSide": "long",
                     "pos": "80"}]}
            return super().request(method, path, body_obj, signed)
    e63x = fresh_exec(FakeMix63(cfg))
    _am63x = []
    e63x.client.pending_algos = lambda inst: [
        {"algoId": "X1", "state": "live", "posSide": "net", "sz": "100",
         "slTriggerPx": "0.32", "tpTriggerPx": ""},
        {"algoId": "X2", "state": "live", "posSide": "long", "sz": "100",
         "slTriggerPx": "0.33", "tpTriggerPx": ""}]
    e63x.client.amend_algo_sz = lambda inst, aid, sz: \
        _am63x.append((aid, sz)) or True
    e63x.state["watching"] = [
        {"plan_id": "X63N", "inst": "NES-USDT-SWAP", "pos_side": "net",
         "direction": "short", "split_tp": True, "sl_sz": "100",
         "sz": "100", "sl_px": "0.32", "risk": 1.0, "since": time.time()},
        {"plan_id": "X63L", "inst": "NES-USDT-SWAP", "pos_side": "long",
         "direction": "long", "split_tp": True, "sl_sz": "100",
         "sz": "100", "sl_px": "0.33", "risk": 1.0, "since": time.time()}]
    e63x.reconcile_positions()
    assert sorted(_am63x) == [("X1", "50"), ("X2", "80")], _am63x
    # F34 快照 orders 读失败不删 waiting_reasons＋深度保护＋
    # pending_reason 不 stale
    _saved_op63 = globals()["ORDERS_PATH"]
    try:
        with _tfv.TemporaryDirectory() as _td63o:
            globals()["ORDERS_PATH"] = os.path.join(_td63o, "orders.json")
            with open(globals()["ORDERS_PATH"], "w", encoding="utf-8") as f:
                f.write("{垃圾")
            e63s = fresh_exec(FakeSnap(cfg))
            e63s.state["waiting_reasons"] = {
                "KEEP63": {"kind": "x", "reason": "y",
                           "since_epoch": time.time()}}
            _deep63 = cur63 = []
            for _i63 in range(30):
                _n63 = []
                cur63.append(_n63)
                cur63 = _n63
            e63s.state["watch_events"] = [{"id": "D63", "detail": _deep63}]
            e63s.state["watches"] = [dict(
                _w, id="W63S", pending_fire=False,
                last_fire_error="旧错误")]
            _snap63 = e63s._collect_snapshot()
            json.dumps(_snap63, allow_nan=False)
            assert _snap63["waiting_plans_error"], _snap63
            assert "KEEP63" in e63s.state["waiting_reasons"], e63s.state
            assert _snap63["active_watches"][0]["pending_reason"] is None
            with open(globals()["ORDERS_PATH"], encoding="utf-8") as f:
                assert f.read() == "{垃圾", "快照不许隔离改名 orders 文件"
    finally:
        globals()["ORDERS_PATH"] = _saved_op63
    # F37 resume 顺延上限 7 天＋halt 期间新武装只顺延武装后
    e63r = fresh_exec(Fake(cfg))
    _exp63 = datetime.fromtimestamp(time.time() + 3600, timezone.utc)
    e63r.state["watches"] = [dict(_w, id="W63R",
                                  expires_at=_exp63.isoformat())]
    e63r.state["halted"] = True
    e63r.state["halted_since"] = time.time() - 30 * 86400
    e63r._process_commands([{"id": "RESUME-63A", "action": "resume"}])
    _shift63 = (datetime.fromisoformat(
        e63r.state["watches"][0]["expires_at"]) - _exp63).total_seconds()
    assert 7 * 86400 - 60 <= _shift63 <= 7 * 86400 + 60, _shift63
    e63r2 = fresh_exec(Fake(cfg))
    e63r2.state["watches"] = [dict(
        _w, id="W63R2", expires_at=_exp63.isoformat(),
        armed_at=int((time.time() - 60) * 1000))]
    e63r2.state["halted"] = True
    e63r2.state["halted_since"] = time.time() - 3600
    e63r2._process_commands([{"id": "RESUME-63B", "action": "resume"}])
    _shift63b = (datetime.fromisoformat(
        e63r2.state["watches"][0]["expires_at"]) - _exp63).total_seconds()
    assert 0 <= _shift63b <= 180, _shift63b

    print("SELFTEST OK：签名、整单下单、TP/SL 挂载、条件触发、最大亏损计算、余额预检、未上架跳过、仓位了结侦测、多单并行、实盘口径拦截、喂单同步、自更新校验、保本移位（多/空达 1R 原子改止损、未达不改、失败不置位、幂等、存量仓跳过、--once 不触发、两价未全对不认单）、保本补录（无歧义单仓与成对同价双单可补、止损价不唯一/无 algo/无仓位拒绝、补录不发单、--once 不补）、请求重试（GET 传输错误 3 次尝试、POST 不重试）、v2.0.17 修复回归（版本防降级、急停撤部分成交单、序号哈希绑定双源取大、clOrdId 反查收编、handled 原子落盘、状态损坏停单、市价无价暂缓/越线跳过/偏离暂缓、序关系拦截、查询 code 非 0 不当事实、撤单 sCode 校验、amend 失败清 algo_id、补录张数唯一性、畸形计划跳过、save_json 落盘回读）、v2.0.18 平仓指令通道（commands_seq 解析与哈希绑定双源取大、全平走 close-position、部分平 reduce-only 市价单、无持仓跳过标 handled、重复 id 不重复执行、畸形指令跳过、序号回退整轮忽略）、v2.0.19 账户快照上报（token 两处为空零请求、txt 文件回退与 config 优先、快照组装与余额/持仓/历史口径、contents API 404 创建与 sha 更新分支、token 只碰单一路径且不入快照、5 分钟节流、PUT 失败不抛不重试）、v2.0.20 修复回归（clOrdId 反查 51603 视为无此单照常下单并记 placed、反查其他非 0 code 仍 BudgetWait 不下单）、v2.0.21 修复回归（快照自测段 GH_TOKEN_PATH 密封、同目录有真实 token 文件时零逃逸请求；balance.total 为 None 跳过上报不 PUT）、v2.0.23 ntfy 推送通道（加解密往返一致、tag/密文篡改与错误 master 丢弃、orders 落盘与序号推进/旧序号忽略/缺序号丢弃、commands 只落盘不执行、假流消费跳过非 message 行、dry_run 不落文件、无密钥零请求不启线程、txt 回退解析）、v2.0.27 cancel 撤单指令（未成交撤单摘除并标 handled 且只撤一次、未知 plan_id 幂等跳过、部分成交保留跟踪、sCode 非 0 不标 handled 下轮重试、缺 plan_id 跳过）、v2.0.28 撤单竞态修复（已成交不强撤、保留条目记 already_filled；已取消零成交不强撤、当场摘除条目；两例均标 handled 且 cancel_order 零调用）、v2.0.29 远程开关 halt/resume（halt 指令无 symbol 经分流置位并标 handled 且触发未成交挂单撤销、重复投递不重复执行、halted 时 tick 零下单且计划不标 handled、resume 后清标志且跳过的计划照常下单、快照 halted 字段与状态一致）、v2.0.31 watch 机械型武装线（纯判定触发/量比门槛/作废优先、结构校验、本地对账新增/撤线/终局防复活、触发即市价执行且 handled 同步、cancel_watch 无 symbol 分流撤线、快照 active_watches 与 watch_events）、v2.0.32 watch 武装时刻下限（只评估武装后收盘的根、触发根收盘早于武装时刻不开火）、v2.0.33 分段止盈（张数拆分偶数/奇数/单张/minSz 边界/lot 步进、SL 全仓＋TP1 50%＋TP2 余仓三单拆分、缺 TP2 与坏 TP2 回退（口径见 v2.0.35）、split 仓保本认 SL-only 单且只改价不带 newSz、TP1 部分成交后止损张数 amend 同步与交易所已自动缩量的账面同步及幂等、存量仓零影响）、v2.0.35（TP2 回退序关系：TP1 超 3R 且缺 TP2 时回退 TP2 取 3R 处与 TP1 外推 1R 处的远者、多空镜像各一例、旧两例回退期望值按新口径更新；序号闸收紧：同序号同内容幂等接受且不重复执行、同序号异内容整对拒绝，commands 与 orders 两通道各验；tick 内 conditional 死分支删除后实盘口径拦截用例照旧通过）、v2.0.36 存量仓补二段止盈（split_tp 指令：happy path 三单价/张数/reduceOnly 与 watching 字段全对且旧 OCO 已撤、TP2 被拒回滚撤新单且旧 OCO 保留、幂等重发零挂单且已分段仓跳过、非法 tp2 零改动零请求、无仓位拒绝；快照 version 与逐仓 algos 汇总）、v2.0.37（split_tp 保本已移位仓 algo_id 锚点回退：新 SL 取盘口实际止损价 0.1318、旧 OCO 已撤、watching 字段齐全，无缓存仍拒绝零改动；保本移位后记录 sl_px 同步新止损价）、v2.0.41（快照顶层 applied_seqs 三通道已应用序号与 waiting_plans 等待中计划及资金门槛字段在位）、v2.0.43（触发价去尾零认领：px_eq 数值比、_px_norm 归一、TRUST/LIT 实盘回放）、v2.0.44（双实例同步放大：margin_scale 放大张数、默认上限拦截与 max_margin_usdt 放行、非法 scale 回退、_margin_final 防二次放大、snapshot_file 三态）、v2.0.45（分账户定向 target：instance_id 解析与非法回退、target 不匹配在指令通道标 skipped_target 且零请求、匹配与缺省照常执行；启动日志打印生效上限）、v2.0.46（net_mode 归一化：config 原值 net_mode 时空单 set-leverage 不带 posSide、下单体 posSide=net）、v2.0.47（CPI 后九项：split_tp 尾零数值认领、cancel 等待/watch/未知如实回报且等待单封死、waiting required 按生效保证金、外部 _margin_final 忽略而内部参数强制、新单 mark 且存量不迁移、be_trigger_r 新单只许 1.0（存量原计划口径见 v2.0.63 F33）、事件 IOC 0.5R 封顶多空镜像、双实例同帧保本一致＋快照 be 对照字段、margin_final=100 不放大且一号超上限拦截）、v2.0.60（H2 过期 fail-closed、H4 min_r 钳制与 R 护栏 fail-closed、H5 双笔逐条同步与告警、H8 request 默认判 code 与 avail 暂缓、H9 杠杆恰 5/lock_r 强制 0/set_leverage 后移、H1 快照 margin）、v2.0.61（M1 pending 复核 void/现价 R 与 halt deadline 顺延、M2 限价超时 min(钳制≤4,expires 剩余)、M4 order_errors 扩收与节流去重及同 seq 异内容、M5 快照 waiting/active/watch_events30 字段、M6 state 锁深拷贝并发落盘、L6 commands 终局失败入快照、L8 自更新 sha256 校验与旧格式兼容）、v2.0.62（高8 同批 void 复核触发根 floor、中12 异常类节流刷新与 void 坏值 fail-closed、中13 分组归一/余数补 lot/fmt_sz/坏 watch 进快照、中11 回滚撤单判 sCode、低4 be 只许 1.0 与 tp 有限性及 placed_at 容错、低5 resume deadline/expires 同顺延、低6 快照 NaN 清洗与 waiting_reasons 清理、低7 版本文件严格解析）、v2.0.63（F11 对账保留顺延 expires、F16 复核窗 300 根/滚出 fail-closed/重武装清旧 pending/未来 trigger_ts 拒、F12 回滚逐条留痕与日志如实及 same_reason 看 kind、F30 fmt_sz 主路径与细 lot、F31 分配调剂/欠覆盖明示/net 与 long-short 并存分组、F32 对账持锁/commands seq defer/seq 损坏归一/save_json 锁外 fsync 代次、F33 存量 be 原计划与 watch be 明示按 1R 开火、F34 orders 读失败不删 waiting_reasons/递归深度/pending_reason 不 stale、F36 版本 BOM/v 前缀/sha 空格与解析失败日志、F37 set_leverage sCode/placed_at bool/畸形 placed 快照清理/resume 上限与缺失不复活及新武装只顺延武装后）全部通过")


def snapshot(client):
    """启动快照：可用余额、在场仓位、未成交挂单数，一眼看清账户现状（只读，失败不拦下单）"""
    try:
        bal = client.available_usdt()
        log(f"账户快照：USDT 可用余额 {bal if bal is not None else '未知'}")
        r = client.request("GET", "/api/v5/account/positions")
        ps = []
        for p in r.get("data", []):
            try:
                if float(p.get("pos", 0) or 0) != 0:
                    ps.append(p)
            except (TypeError, ValueError):
                continue
        if ps:
            for p in ps:
                log(f"  在场仓位 {p['instId']} {p.get('posSide')} 数量 {p['pos']} "
                    f"均价 {p.get('avgPx')} 浮盈亏 {p.get('upl')}U")
        else:
            log("  在场仓位：无")
        o = client.request("GET", "/api/v5/trade/orders-pending?instType=SWAP")
        log(f"  未成交挂单：{len(o.get('data', []))} 笔")
    except Exception as e:
        log(f"账户快照读取失败（不影响下单）：{e}")


def main():
    if "--selftest" in sys.argv:
        selftest()
        return
    # 只留最新版（v2.0.7 起）：清掉旧版本自更新遗留的 .bak 备份
    try:
        if os.path.exists(SELF_PATH + ".bak"):
            os.remove(SELF_PATH + ".bak")
    except OSError:
        pass
    cfg = load_json(CONFIG_PATH, None)
    if cfg is None:
        print("找不到 config.json：请先复制 config.example.json 为 config.json 并填入你的 OKX API 密钥")
        sys.exit(1)
    if "--check" in sys.argv:
        check(cfg)
        return
    ex = Executor(cfg)
    if "--once" in sys.argv:
        # --once 只跑一轮常规处理，不触发保本移位（v2.0.12：移位只在持续运行模式下做）
        ex.breakeven_enabled = False
    log(f"启动执行器：demo={ex.client.demo} dry_run={ex.client.dry_run} "
        f"实例={ex._instance_id()} 单笔保证金上限（生效值）={ex._max_margin():g}U "
        f"单日亏损预算闸已停用（机制保留）")
    if ex.client.dry_run:
        log("演练模式：不会真下单，只打印请求")
    else:
        snapshot(ex.client)
        ex._sync_feed()  # 启动先同步一次最新 orders / 版本，后续每 1 分钟自动同步
    ex._start_ntfy()  # v2.0.23：ntfy 推送订阅（无密钥自动不开；dry_run 也启、只记日志）
    fail_streak = 0
    while True:
        try:
            ex.tick()
            fail_streak = 0
        except SystemExit:
            raise
        except Exception as e:
            fail_streak += 1
            log(f"本轮出错：{e}")
            if fail_streak >= 30 and "--once" not in sys.argv:
                # 连续失败约 10 分钟多半是连接/句柄卡死，自重启清状态（v2.0.11）
                log("连续 30 轮出错，执行器自重启")
                args = [a for a in sys.argv[1:] if a != "--once"]
                os.execv(sys.executable, [sys.executable, SELF_PATH] + args)
        if "--once" in sys.argv:
            break
        time.sleep(int(cfg.get("poll_seconds", 5)))


if __name__ == "__main__":
    main()
