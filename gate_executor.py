#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gate.io 本地自动执行脚本（跑在老板自己的设备上，密钥只存在本机 config.json，绝不外传）

与 OKX 执行器（okx_executor.py v2.0.25）并行运行、互不干扰：同一喂单仓库
（merlinvoya/okx-feed-7f3k9x）内文件集独立加 _gate 后缀——orders_gate.json /
feed_seq_gate.txt / commands_gate.json / commands_seq_gate.txt /
account_snapshot_gate.json / executor_version_gate.txt / gate_executor.py。
通道协议与风控语义全部沿用 OKX 版：序号与内容绑定（"N:sha256(原文)"）、
双源（raw.githubusercontent＋jsdelivr）同源成对、取序号大者、序号回退整轮
忽略；市价即时单与限价挂单双模式（_policy_skip 硬拦条件单与无标记单，
v0.1.5 起）；计划 id 去重；
state 原子落盘＋损坏隔离＋recovered_corrupt 停单；只读 GET 传输错误重试
3 次、POST 绝不重试；日志 5MB 轮转；自测全程临时目录、绝不写真实状态路径。

与 OKX 的交易所层差异（Gate 期货 API v4，https://api.gateio.ws/api/v4，
settle=usdt；细节均按 Gate 官方文档/SDK 模型核实，见文末版本注）：
  - 签名：HMAC-SHA512，签名串＝METHOD\n/api/v4<path>\n<query>\n
    HexEncode(SHA512(body))\n<timestamp 秒>，请求头 KEY/SIGN/Timestamp
  - 下单：POST /futures/usdt/orders，市价单＝price="0"＋tif="ioc"，
    size 为带符号整数张数（正买负卖），张数＝名义÷(价格×quanto_multiplier)
    向下取整；自定义 id 放在 text 字段（必须 "t-" 前缀、后缀 ≤28 字节）
  - 止盈止损：Gate 普通单没有 attachAlgoOrds——下单成交后另挂两张价格
    触发单（POST /futures/usdt/price_orders，order_type=close-long/short-
    position，initial 全平语义，trigger.rule 多头止盈 1(≥)/止损 2(≤)、
    空头镜像）；先挂止损后挂止盈，止损挂失败立即市价平仓自保
  - 保本移位：Gate 触发单没有原子改单口径——先按入场价新建止损触发单、
    再撤旧止损单（全程无“无止损”窗口，只有一瞬双止损并存、紧者先生效）；
    撤旧失败旧单留作备份、下轮重试撤
  - 杠杆/逐仓：POST /futures/usdt/positions/{contract}/leverage?leverage=N
    设置逐仓杠杆（leverage>0 即逐仓，0 为全仓）；持仓 mode 区分
    single（单向）与 dual_long/dual_short（双向），平仓语义随之不同
  - 下单前反查（防 POST 响应丢失后重复下单）：Gate 无 clOrdId 查询接口，
    改按合约拉 open＋finished 订单列表、按 text 字段对位认单
  - 已实现盈亏：GET /futures/usdt/position_close（逐条平仓事件），
    reconcile 按 since 时间窗汇总合格行（OKX 是取 positions-history 首行）

用法：
  python3 gate_executor.py --check     只读校验密钥与账户模式，不下单
  python3 gate_executor.py             正常运行（持续轮询）
  python3 gate_executor.py --once      只处理一轮就退出
  python3 gate_executor.py --selftest  离线自测（假传输，不联网、不下单）

v0.1.0（2026-12-02，首版）：
  - 自 OKX 执行器 v2.0.25 移植通道/风控/状态机全套语义，交易所层换 Gate；
    ntfy 推送快车道本版不做（只走 GitHub 双源轮询）；保本补录、平仓指令
    通道、账户快照上报（account_snapshot_gate.json）一并移植

v0.1.1（2026-12-02）：
  - 止盈补挂：watching 仓位每轮核对在挂价格触发单，止盈单缺失（下单时
    挂失败或被外部撤销）按计划 TP 价补挂，补挂前查在挂列表防重复；
    止损缺失维持既有自保口径不动
  - 快照 positions 每条加该仓计划的 stop/take_profit（自 watching 状态
    取，无计划仓位填 null），供巡盘按线算距线距离

v0.1.2（2026-12-02）：
  - ntfy 推送快车道（协议与 OKX 版 v2.0.23/24 逐字同构）：主代理加密
    发布、执行器 daemon 线程订阅秒级落盘，GitHub 双源轮询保留作备份
    与自更新/序号推进的唯一权威路径。话题隔离：Gate 专用话题
    "gatefd-"＋sha256(master＋b"|gate") 前 24 位，与 OKX 的 "okxfd-"
    话题（sha256(master) 派生）同主密钥也永不串扰；加解密协议逐字
    沿用（enc_key＝sha256(master＋b"|enc")、nonce16＋HMAC-SHA256
    keystream XOR、tag 截 16、base64(nonce‖ct‖tag)）
  - 密钥懒加载：config 的 ntfy_secret 字段优先、其次同目录
    ntfy_secret.txt；主循环每轮复查（无线程时至多每 60 秒一次），
    密钥出现即自动拉起订阅线程、无需重启进程；两处皆空整段静默
    关闭、GitHub 通道照常。commands 经 ntfy 只落盘不执行，执行仍由
    主循环 GitHub 同步到同序号时走既有 _process_commands 路径

v0.1.3（2026-12-02，查缺补漏 10 项）：
  - 部分平加 text 反查兜底（响应丢失重执不重复平）；_process_commands
    在 dry_run 下只记日志不执行不落 handled（与 OKX 版对齐）
  - 止损挂失败且紧急平仓再失败 → 仓位记 orphan_no_sl 进 watching，
    每轮重试补挂 SL/TP（manage_orphan_tpsl），不再成无人接管的孤儿仓
  - TP/SL 认单三处改 float 数值对位（_px_eq，容差半 tick/相对 1e-9）
  - _ensure_tpsl 查在挂失败改抛 BudgetWait 暂缓，绝不当作无在挂续挂、
    更不触发紧急平仓；_sync_feed 喂单源全空时也同步一次 commands
  - 双向模式部分平返回 skipped_dual_partial（不拿 reduce_only 体硬平）；
    平仓盈亏窗口内同合约多行时结算日志标 pnl_window_rows 供对账甄别
  - 主线程写 state 统一走 _save_state()（与 ntfy 线程共用 _ntfy_lock）
  - 收编 open 零成交单只记 placed 不挂 TP/SL，成交转 watching 时补挂

v0.1.4（2026-12-03 深度检查，五修＋一补测，自测 41 项）：
  - 仓位了结后残留触发单无人撤——reconcile 结算时对该条目记录的
    TP/SL/保本旧止损 id 逐个 best-effort 撤销（仍被在场条目引用的
    不撤、同 id 只撤一次、撤失败不阻断结算），防残留全平单日后误
    平同合约新仓（Gate 是否自动撤 close 触发单官方文档未明示，
    执行器侧主动撤无论如何无害）
  - 止损触发单中途消失（外部撤销等）此前无人补、仓位可长期无止
    损——新增 manage_sl_orders：按有效止损价（sl_px，保本后即入
    场价、不回退）认单/补挂，orphan 条目跳过防与 orphan 链打架，
    补挂失败明写「仓位无止损」下轮重试
  - 保本移位中间态重复建单——建新保本单前先查在挂收编同价保本单
    （上一进程建单成功但 state 未落盘即崩溃时重启不再重复建），
    查在挂失败本轮不建防盲建
  - 自更新替换第二步失败无回滚——旧实现 SELF 已被移成 .bak、脚
    本缺位却记日志称「保留现版」；现 except 里先把 .bak 回滚回
    原位再报错
  - 快照 stop 保本后失真——plan stop 改报有效止损（保本移位后取
    sl_px），巡盘距止损距离不再按原始止损误算
  - 补测：张数换算 quanto≠1 两例（0.0001→41 张、10→208 张）逐
    例验算（公式与公开接口实测规格一致、无代码改动）

v0.1.5（2026-12-03，老板指令改双模式，OKX v2.0.26 同步）：
  - _policy_skip 放开限价挂单：计划带 "limit": true（且非条件单）照常
    下——GTC 限价单挂在计划入场价（price=入场价、tif=gtc），张数按入场
    价折算；下单前现价只判计划生死（越过止损/止盈 → SkipPlan），不做
    市价单的偏离暂缓
  - 限价单挂出后先记 placed（TP/SL 单 id 为空）：成交后订单 finished
    转 watching 时由 manage_placed 按 v0.1.3 发现 10 既有口径补挂 TP/SL
    触发单；部分成交按比例切分风险；entry_timeout_hours（默认 4 小时）
    未成交由 manage_placed 超时撤单——全程沿用既有状态机，无新路径
  - 市价模式（market: true）行为不变；条件单与无 market/limit 标记的
    计划照旧硬拦

v0.1.6（2026-12-03，远程撤单——与 OKX v2.0.27 同步）：
  - commands 通道新增 cancel 动作：{"id", "action": "cancel", "plan_id",
    "symbol"}——撤该计划未成交的限价入场单、释放被占资金，结构已坏时
    主代理可提前撤、不必等 entry_timeout_hours 4 小时超时
  - 撤后按订单 size/left 算已成交量：零成交摘除 placed；部分成交保留
    placed，下一轮 manage_placed 的 finished 路径转 watching 并补挂
    TP/SL；撤单响应非订单对象抛异常、不标 handled、下轮重试（与
    manage_placed 超时撤单同口径）；缺 plan_id 返回 skipped_no_plan、
    无在挂单返回 cancel_no_pending（幂等）
  - 自更新回滚测试夹具的新版本号顺延 0.1.6 → 0.1.7，避免与本版撞号

v0.1.7（2026-12-03，撤单竞态修复——与 OKX v2.0.28 同步）：
  - _exec_cancel_command 逐 target 先 get_order 判订单状态：已
    finished（已成交或已被撤/过期）不再强撤——旧版无条件 DELETE、
    必然 HTTP 400 抛异常、指令标不了 handled 每轮反复重试
  - finished 且已成交 >0：保留 placed 待 manage_placed 转跟踪，
    全 target 皆如此返回新结果码 already_finished；finished 且零
    成交：当场摘除条目；open/状态不明才走真撤路径（口径不变）
  - 自更新回滚测试夹具的新版本号顺延 0.1.7 → 0.1.8，避免与本版撞号

v0.1.8（2026-12-03，远程开关 halt/resume——与 OKX 版同步）：
  - commands 通道新增 halt / resume 动作：{"id", "action": "halt"}
    （无 symbol 字段）——halt 置 state["halted"]=True 立即落盘，随后
    复用急停撤单逻辑撤销全部未成交挂单（失败只记日志，进程不退出）；
    resume 清标志恢复下单。去重（handled_commands）、dry_run 不执行
    不落 handled、recovered_corrupt 不执行，口径与 close/cancel 一致
  - 主循环下单闸：halted 时跳过全部新计划下单（不标 handled、不动
    orders 文件，resume 后继续处理）；指令同步/仓位管理（manage_
    placed、保本移位）/快照上报照常。快照顶层加 halted 字段
  - 与 STOP 文件的区别：STOP＝本机急停（撤单＋退出进程，重启须跑
    start_termux.sh）；halt 不退出进程、可远程 resume；进程被关时
    远程开不了，只能在手机上跑启动脚本
  - 自更新回滚测试夹具的新版本号顺延 0.1.8 → 0.1.9，避免与本版撞号
"""

import base64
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
from datetime import datetime, timedelta, timezone

BASE = "https://api.gateio.ws"
TESTNET_BASE = "https://api-testnet.gateapi.io"  # demo=true 时走 Gate 测试网
API_PREFIX = "/api/v4"
SETTLE = "usdt"
VERSION = "0.1.8"
# 主代理工作参数（与 OKX 版同一口径）：单笔保证金上限以此常量为准，
# config 里的 max_margin_per_order_usdt 不再生效。
WORKING_MAX_MARGIN_USDT = 50
# 单日风险预算已于 2026-12-02 被用户撤除（OKX 版同口径）：置极大值等于
# 停用，机制保留备查；约束只剩单笔保证金上限与下单前可用余额预检。
WORKING_DAILY_BUDGET_USDT = 1000000
SELF_PATH = os.path.abspath(__file__)
# 喂单仓库与 OKX 版共用（公开，只放交易计划与脚本本身，无任何密钥/账户
# 信息）；Gate 文件集全部加 _gate 后缀、与 OKX 文件互不干扰；双源互为备份
FEED_BASES = [
    "https://raw.githubusercontent.com/merlinvoya/okx-feed-7f3k9x/main",
    "https://cdn.jsdelivr.net/gh/merlinvoya/okx-feed-7f3k9x@main",
]
FEED_SYNC_SECONDS = 10
SNAPSHOT_SECONDS = 300
# 快照上报：github_token 只许碰仓库里这一个文件路径，写死不许他用
GH_SNAPSHOT_URL = ("https://api.github.com/repos/merlinvoya/okx-feed-7f3k9x"
                   "/contents/account_snapshot_gate.json")
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")
ORDERS_PATH = os.path.join(HERE, "orders_gate.json")
COMMANDS_PATH = os.path.join(HERE, "commands_gate.json")
GH_TOKEN_PATH = os.path.join(HERE, "github_token.txt")
NTFY_SECRET_PATH = os.path.join(HERE, "ntfy_secret.txt")
# v0.1.2：ntfy 推送通道（快车道）——主代理加密发布、执行器订阅秒级落盘；
# 服务地址与 OKX 版 v2.0.24 同为 envs.net（ntfy.sh 主代理侧网络不可达）
NTFY_BASE = "https://ntfy.envs.net"
# 懒加载复查间隔：启动时无密钥 → 主循环至多每 60 秒复查一次密钥来源，
# 文件/字段出现即拉起订阅线程，不需重启进程
NTFY_RECHECK_SECONDS = 60
STATE_PATH = os.path.join(HERE, "gate_executor_state.json")
STOP_PATH = os.path.join(HERE, "STOP")
LOG_PATH = os.path.join(HERE, "gate_executor.log")


def now_iso():
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")


_BJ_TZ = timezone(timedelta(hours=8))


def _bj_now_str():
    """北京时间字符串（快照 ts 与平仓历史时间统一口径，不依赖设备时区设置）"""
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
        # 文件损坏兜底：隔离坏文件留证、用默认值继续，
        # 不让执行器在启动阶段直接崩掉
        try:
            os.replace(path, path + ".corrupt")
        except OSError:
            pass
        log(f"警告：{os.path.basename(path)} 解析失败（{e}），已隔离为 .corrupt 并使用默认值")
        if isinstance(default, dict):
            # 状态文件损坏后以空状态继续会“失忆”重下旧单——在默认状态里打
            # recovered_corrupt 标记，Executor 见标记停下新单（manage/
            # reconcile 照常），标记随 save_json 持久保留、重启不消失，
            # 直到人工换上完好状态文件（OKX 版 F2b 同口径）
            d = dict(default)
            d["recovered_corrupt"] = True
            return d
        return default


def save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())  # 落盘前先刷盘，防断电/进程被杀时 tmp 是空/半截文件
    os.replace(tmp, path)
    try:
        # replace 后再对所在目录 best-effort fsync，让改名本身也落盘（失败不抛）
        dfd = os.open(os.path.dirname(os.path.abspath(path)), os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


# ---------------- Gate 客户端 ----------------

class GateClient:
    """Gate 期货 API v4 客户端（settle=usdt）。
    签名（官方文档 Authentication 一节）：SIGN＝HexEncode(HMAC_SHA512(
    secret, METHOD + "\\n" + "/api/v4" + path + "\\n" + query + "\\n" +
    HexEncode(SHA512(body)) + "\\n" + timestamp))，timestamp 为 Unix 秒，
    请求头 KEY/SIGN/Timestamp。query 必须与 URL 里实际发送的查询串逐字
    一致（不做 URL 编码、顺序一致）。"""

    def __init__(self, cfg):
        self.key = cfg.get("api_key", "")
        self.secret = cfg.get("api_secret", "")
        self.demo = bool(cfg.get("demo", False))
        self.dry_run = bool(cfg.get("dry_run", True))
        self.base = TESTNET_BASE if self.demo else BASE
        self.account_mode = None  # 'single' 或 'dual'，--check/首次下单时读取

    def _sign(self, method, path, query, body, ts):
        hashed_payload = hashlib.sha512(body.encode("utf-8")).hexdigest()
        sign_str = f"{method}\n{API_PREFIX}{path}\n{query}\n{hashed_payload}\n{ts}"
        return hmac.new(self.secret.encode("utf-8"),
                        sign_str.encode("utf-8"), hashlib.sha512).hexdigest()

    def request(self, method, path, query="", body_obj=None, signed=True):
        body = json.dumps(body_obj) if body_obj is not None else ""
        if self.dry_run and method in ("POST", "DELETE", "PUT"):
            log(f"[演练] 不发送：{method} {path} {body}")
            return self._dry_response(method, path, body_obj)
        url = self.base + API_PREFIX + path + (f"?{query}" if query else "")
        # 只读 GET 遇传输层错误（SSL EOF、超时、连接重置）重试，共 3 次
        # 尝试、退避 1.5s/3s，每次重试重新签名；POST/DELETE 绝不重试：
        # 下单/撤单/平仓结果未知时盲重试可能重复执行，宁可由状态机
        # 下一轮核对（OKX 版 v2.0.13 同口径）
        attempts = 3 if method == "GET" else 1
        for attempt in range(1, attempts + 1):
            req = urllib.request.Request(url, method=method,
                                         data=body.encode("utf-8") if body else None)
            req.add_header("Content-Type", "application/json")
            req.add_header("User-Agent", BROWSER_UA)
            req.add_header("Accept", "application/json")
            if signed:
                ts = str(int(time.time()))
                req.add_header("KEY", self.key)
                req.add_header("SIGN", self._sign(method, path, query, body, ts))
                req.add_header("Timestamp", ts)
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    raw = resp.read().decode("utf-8")
                    return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as e:
                raw = e.read().decode("utf-8", "ignore")
                raise RuntimeError(f"HTTP {e.code} {method} {path}: {raw[:300]}")
            except (urllib.error.URLError, OSError) as e:
                if attempt < attempts:
                    time.sleep(1.5 * attempt)
                    continue
                raise RuntimeError(f"网络错误 {method} {path}: {e}")

    def _dry_response(self, method, path, body_obj):
        """演练模式下写操作的假成功响应（形状对齐真实接口，供状态机走完流程）"""
        b = body_obj or {}
        if method == "POST" and path.endswith("/orders"):
            return {"id": 990000001, "contract": b.get("contract"),
                    "size": b.get("size"), "price": b.get("price", "0"),
                    "status": "finished", "finish_as": "filled",
                    "fill_price": "0", "left": 0, "text": b.get("text", "")}
        if method == "POST" and path.endswith("/price_orders"):
            return {"id": 990000002, "status": "open",
                    "initial": b.get("initial"), "trigger": b.get("trigger")}
        return {}

    # ---- 基础查询 ----
    def contract_info(self, contract):
        """合约规格（公开接口）：quanto_multiplier/order_price_round/
        order_size_min 等；404（未上架）抛 InstrumentMissing"""
        try:
            r = self.request("GET", f"/futures/{SETTLE}/contracts/{contract}",
                             signed=False)
        except RuntimeError as e:
            if "HTTP 404" in str(e):
                raise InstrumentMissing(contract)
            raise
        if not isinstance(r, dict) or not r.get("name"):
            raise InstrumentMissing(contract)
        if r.get("status") in ("delisted", "circuit_breaker"):
            raise InstrumentMissing(contract)
        return r

    def last_price(self, contract):
        """最新成交价（市价单折算张数用）；读不到返回 None"""
        try:
            r = self.request("GET", f"/futures/{SETTLE}/tickers",
                             query=f"contract={contract}", signed=False)
            row = (r or [{}])[0] if isinstance(r, list) else {}
            v = row.get("last")
            return float(v) if v not in (None, "") else None
        except Exception:
            return None

    def candles_15m(self, contract, limit=5):
        """15m K 线（公开接口）：返回列表，元素含 t/o/h/l/c，最后
        一根为进行中、其余已收盘（Gate candlesticks 官方格式）"""
        r = self.request("GET", f"/futures/{SETTLE}/candlesticks",
                         query=f"contract={contract}&interval=15m&limit={limit}",
                         signed=False)
        return r if isinstance(r, list) else []

    def futures_account(self):
        return self.request("GET", f"/futures/{SETTLE}/accounts")

    def get_account_mode(self):
        """持仓模式：'single'（单向）或 'dual'（双向）；读一次缓存。
        依据 FuturesAccount.position_mode（single/dual/split）与
        in_dual_mode 字段；split 子仓模式本版按 dual 处理不了 → 抛错
        让调用方本轮不下单（账户模式不对绝不盲下）"""
        if self.account_mode:
            return self.account_mode
        acct = self.futures_account()
        pm = str(acct.get("position_mode") or "").lower()
        if pm == "split":
            raise RuntimeError("账户为 split 子仓模式，Gate 执行器 v0.1 不支持，请改回单向/双向模式")
        if pm in ("single", "dual"):
            self.account_mode = pm
        elif acct.get("in_dual_mode"):
            self.account_mode = "dual"
        else:
            self.account_mode = "single"
        return self.account_mode

    def available_usdt(self):
        """期货账户 USDT 可用余额；读不到时返回 None（调用方据此跳过预检，不拦单）"""
        try:
            acct = self.futures_account()
            v = acct.get("available")
            return float(v) if v not in (None, "") else None
        except Exception:
            return None

    def list_positions(self, contract=None):
        """全部非零持仓行（可选按合约过滤）。Position 字段：contract/
        size（带符号）/entry_price/liq_price/mark_price/margin/
        unrealised_pnl/mode（single/dual_long/dual_short）/leverage"""
        q = f"contract={contract}" if contract else ""
        r = self.request("GET", f"/futures/{SETTLE}/positions", query=q)
        rows = r if isinstance(r, list) else []
        out = []
        for p in rows:
            try:
                if int(p.get("size") or 0) != 0:
                    out.append(p)
            except (TypeError, ValueError):
                continue
        return out

    def get_position(self, contract):
        r = self.request("GET", f"/futures/{SETTLE}/positions/{contract}")
        return r if isinstance(r, dict) else {}

    def position_close(self, contract=None, limit=20):
        """平仓历史（GET /futures/{settle}/position_close）：逐条平仓
        事件，字段 time（秒）/contract/side/pnl/long_price/short_price"""
        parts = [f"limit={int(limit)}"]
        if contract:
            parts.insert(0, f"contract={contract}")
        r = self.request("GET", f"/futures/{SETTLE}/position_close",
                         query="&".join(parts))
        return r if isinstance(r, list) else []

    # ---- 写操作 ----
    def set_leverage(self, contract, leverage):
        """设置逐仓杠杆：POST /futures/{settle}/positions/{contract}/
        leverage?leverage=N（leverage>0 即逐仓杠杆；全仓走
        cross_leverage_limit，本执行器只用逐仓、与 OKX 版 isolated 同口径）"""
        return self.request("POST", f"/futures/{SETTLE}/positions/{contract}/leverage",
                            query=f"leverage={int(leverage)}")

    def place_order(self, body):
        return self.request("POST", f"/futures/{SETTLE}/orders", body_obj=body)

    def get_order(self, order_id):
        return self.request("GET", f"/futures/{SETTLE}/orders/{order_id}")

    def list_orders(self, contract, status):
        q = f"contract={contract}&status={status}&limit=100"
        r = self.request("GET", f"/futures/{SETTLE}/orders", query=q)
        return r if isinstance(r, list) else []

    def find_order_by_text(self, contract, text):
        """下单前反查（OKX 版 clOrdId 反查的 Gate 等价物）：按合约拉
        open＋finished 订单、按 text 字段对位。找到返回订单 dict；
        确认没有返回 None；查询本身失败抛异常（调用方绝不盲下）"""
        for status in ("open", "finished"):
            for row in self.list_orders(contract, status):
                if row.get("text") == text:
                    return row
        return None

    def cancel_order(self, order_id):
        return self.request("DELETE", f"/futures/{SETTLE}/orders/{order_id}")

    def create_price_order(self, body):
        return self.request("POST", f"/futures/{SETTLE}/price_orders", body_obj=body)

    def list_price_orders(self, contract=None, status="open"):
        parts = [f"status={status}"]
        if contract:
            parts.append(f"contract={contract}")
        r = self.request("GET", f"/futures/{SETTLE}/price_orders",
                         query="&".join(parts))
        return r if isinstance(r, list) else []

    def cancel_price_order(self, order_id):
        return self.request("DELETE", f"/futures/{SETTLE}/price_orders/{order_id}")


class InsufficientBalance(Exception):
    """可用余额不足：不是计划无效，等资金释放或计划过期，不刷屏重试"""
    def __init__(self, oid, avail, need):
        super().__init__(f"可用余额 {avail:.2f}U < 本单所需 {need:.2f}U")
        self.oid = oid
        self.avail = avail
        self.need = need


class InstrumentMissing(Exception):
    """Gate 未上架该永续：该单实盘下不了，跳过（只记实验账）"""


class SkipPlan(Exception):
    """计划本身不可下（保证金超配置上限/张数低于最小）：标记已处理，不再重试"""


class OrphanPosition(Exception):
    """止损触发单挂失败且紧急平仓也失败：仓位已成交但无止损保护。
    place_plan 捕获后把仓位记入跟踪并打 orphan_no_sl 标记，交
    manage_orphan_tpsl 每轮重试补挂 SL/TP（v0.1.3 发现 3）"""


class BudgetWait(Exception):
    """今日最大亏损预算暂时不够：不标记已处理，等预算释放（跨日重置）后自动重试"""


# ---------------- 工具 ----------------

def to_gate_contract(symbol):
    """计划 symbol → Gate 合约名：RIVERUSDT → RIVER_USDT（已带下划线/
    连字符的先归一化）。本执行器只做 USDT 本位（settle=usdt）"""
    s = symbol.upper().replace("-", "").replace("_", "")
    if s.endswith("USDT"):
        return f"{s[:-4]}_USDT"
    return symbol.upper()


def from_gate_contract(contract):
    """Gate 合约名 → 计划 symbol 口径：RIVER_USDT → RIVERUSDT"""
    if contract.endswith("_USDT"):
        return contract[:-5] + "USDT"
    return contract


def _text_for(plan_id, suffix=""):
    """Gate 订单 text 字段（下单与反查共用同一函数，防两处漂移）：
    官方规则——必须 "t-" 前缀、后缀 ≤28 字节、只许 [0-9A-Za-z_.-]"""
    base = re.sub(r"[^0-9A-Za-z_.\-]", "-", str(plan_id))
    return "t-" + (base + suffix)[:28]


def round_step(value, step):
    if step <= 0:
        return value
    q = value / step
    # 浮点误差修正：38.9/0.1 = 388.99999…，直接 floor 会错降一档，加相对 epsilon
    return math.floor(q + max(1e-9, abs(q) * 1e-12)) * step


def fmt_px(value, tick):
    # 按 order_price_round 向下取整并格式化；小数位数从 tick 的十进制指数推
    from decimal import Decimal
    v = round_step(value, tick)
    dec = max(0, -Decimal(str(tick)).as_tuple().exponent)
    return f"{v:.{dec}f}"


def _px_eq(got, want, tick=None):
    """触发价数值对位（v0.1.3 发现 4）：Gate 返回的触发价表示不稳定
    （"95.0"/"95.00"/95 都可能），字符串精确匹配会认不出已在挂的单、
    导致重复挂单或认错单。改 float 比较：容差取半个 tick 与相对
    1e-9 的较大者（与 backfill_breakeven_fields 用 round(…, 10) 做
    价格唯一性的口径一致）。解析不了返回 False（认不上就不动）。"""
    try:
        g = float(got)
        w = float(want)
    except (TypeError, ValueError):
        return False
    tol = abs(w) * 1e-9
    if tick:
        try:
            tol = max(tol, 0.5 * float(tick))
        except (TypeError, ValueError):
            pass
    return abs(g - w) <= tol


def _ver_tuple(v):
    """语义版本转可比较元组："0.1.0" → (0, 1, 0)；解析不了返回 None"""
    try:
        return tuple(int(x) for x in str(v).strip().split("."))
    except (TypeError, ValueError):
        return None


def _parse_feed_seq(txt):
    """解析 feed_seq_gate.txt：新格式 "N:sha256hex" → (N, hash)；旧格式
    纯整数 "N" → (N, None)（无哈希、照旧接受、视为未校验）；
    解析不了 → (None, None)"""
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


def _ntfy_topic(master):
    """Gate 通道 ntfy 主题名：由主密钥派生——"gatefd-"＋sha256(master
    ＋b"|gate") 前 24 位十六进制。与 OKX 版的 "okxfd-"＋sha256(master)
    派生口径不同：两通道共用同一主密钥，话题也永不串扰（主题名公开
    也解不开密文）。与 feed_push.py 的 _ntfy_topic_gate 必须逐字一致"""
    return "gatefd-" + hashlib.sha256(master + b"|gate").hexdigest()[:24]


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
    return bytes(a ^ b for a, b in zip(ct, ks))


def order_max_loss(o):
    """单笔最大亏损 U = 名义 × 止损距离% ；名义 = 保证金 × 杠杆"""
    entry = float(o["entry"]); stop = float(o["stop"])
    dist = abs(entry - stop) / entry
    return float(o["margin_usdt"]) * float(o.get("leverage", 5)) * dist


# ---------------- 执行核心 ----------------

class Executor:
    def __init__(self, cfg):
        self.cfg = cfg
        self.client = GateClient(cfg)
        self.state = load_json(STATE_PATH, {"handled": {}, "placed": [], "day": "", "day_maxloss": 0.0})
        self.state.setdefault("watching", [])
        self.state.setdefault("handled_commands", {})  # 已执行平仓指令 id（防重复平）
        self._throttle = {}
        self._last_beat = 0.0
        self._last_sync = 0.0
        self._last_snapshot = 0.0  # 快照上报节流（内存时间戳，重启后首轮可立即报）
        self._ntfy_thread = None  # v0.1.2：ntfy 订阅线程（无密钥时不启、恒为 None）
        self._ntfy_lock = threading.Lock()  # v0.1.2：订阅线程落盘/state 推进的串行锁
        self._last_ntfy_check = 0.0  # v0.1.2：懒加载复查节流（0＝首轮立即查）
        self._ntfy_seen = {}  # v0.1.2：ntfy 流内已落盘的最大序号（内存高水位，防乱序旧消息回落覆盖）
        self._no_exec = False  # 自测时置 True：自更新只校验换文件、不真的重启进程
        self.breakeven_enabled = True  # 保本移位开关；--once 模式由 main() 关掉
        self._pnl_window_rows = 0  # v0.1.3：_realized_pnl_latest 最近一次窗口内合格平仓行数（发现 8 对账甄别）
        self._roll_day()

    def _log_throttled(self, key, msg, minutes=30):
        """同一 key 的重复日志最多每 minutes 分钟一条，防失败刷屏"""
        now = time.time()
        if now - self._throttle.get(key, 0) >= minutes * 60:
            log(msg)
            self._throttle[key] = now

    def _save_state(self):
        """主线程写状态的统一入口（v0.1.3 发现 9）：与 ntfy 订阅线程
        共用 _ntfy_lock 串行。save_json 本身是 tmp＋replace 原子写，
        单次写不会写坏文件；但主线程与订阅线程交错保存各自时刻的
        self.state 快照会互相覆盖（后写者赢、先写者的更新丢失）。
        本方法把「落盘当前 self.state」收进同一把锁；ntfy 侧
        _ntfy_apply 已在该锁内写 STATE_PATH，保持不变。"""
        lock = getattr(self, "_ntfy_lock", None)
        if lock is None:
            lock = self._ntfy_lock = threading.Lock()
        with lock:
            save_json(STATE_PATH, self.state)

    def _roll_day(self):
        today = datetime.now().strftime("%Y-%m-%d")
        if self.state.get("day") != today:
            self.state["day"] = today
            self.state["day_realized_loss"] = 0.0
            self._save_state()

    def _budget_used(self):
        """今日预算占用＝在场风险（挂单/持仓中各单最大亏损，现算）＋今日已实现亏损。
        单子了结即自动释放占用"""
        open_risk = sum(float(p.get("risk") or 0) for p in self.state.get("placed", []))
        open_risk += sum(float(w.get("risk") or 0) for w in self.state.get("watching", []))
        return open_risk + float(self.state.get("day_realized_loss", 0.0))

    def _realized_pnl_latest(self, contract, since_ts=None):
        """从 Gate 平仓历史取该合约已平仓的实现盈亏（U）；取不到返回 None。
        Gate position_close 是逐条平仓事件（不像 OKX positions-history
        按仓位聚合）：给了 since_ts（epoch 秒）时，把平仓时间 ≥
        (since_ts−300 秒) 的合格行 pnl 求和（本组的一次全平通常就是一行，
        部分平多行也应合并计）；无合格行返回 None 走 risk 回退，防把
        上一集的盈亏记到本集头上（OKX 版 F9 同口径）。since_ts 为 None
        时取最新一行（旧行为）。
        v0.1.3（发现 8）：数字口径不变；窗口内合格行数记到
        self._pnl_window_rows——同合约手工单的平仓行也会落进窗口，
        行数 >1 时 reconcile 在结算留痕里打标记供主代理对账甄别。"""
        self._pnl_window_rows = 0
        try:
            rows = self.client.position_close(contract, limit=20)
        except Exception:
            return None
        rows = [r for r in rows if r.get("contract") == contract]
        if not rows:
            return None
        def _t(r):
            try:
                return float(r.get("time") or 0)
            except (TypeError, ValueError):
                return 0.0
        rows.sort(key=_t, reverse=True)
        if since_ts is None:
            v = rows[0].get("pnl")
            try:
                return float(v) if v not in (None, "") else None
            except (TypeError, ValueError):
                return None
        floor = float(since_ts) - 300.0
        tot = 0.0
        found = False
        n_rows = 0
        for r in rows:
            if _t(r) >= floor:
                try:
                    tot += float(r.get("pnl") or 0)
                    found = True
                    n_rows += 1
                except (TypeError, ValueError):
                    continue
        if found:
            self._pnl_window_rows = n_rows
        return tot if found else None

    # ---- 平仓订单体（全平语义，place_plan 自保与平仓指令共用）----
    def _full_close_body(self, contract, direction, mode, text):
        """构造全平市价单：单向模式 close=true＋size=0；双向模式
        auto_size=close_long/close_short＋size=0（FuturesOrder 官方口径）"""
        body = {"contract": contract, "size": 0, "price": "0",
                "tif": "ioc", "text": text}
        if mode == "dual":
            body["auto_size"] = "close_long" if direction == "long" else "close_short"
        else:
            body["close"] = True
        return body

    def _emergency_close(self, contract, direction, mode, plan_id):
        """止损触发单挂失败时的自保：立即市价全平刚成交的仓位。
        平仓本身再失败只记日志——仓位无止损裸奔是最坏情况，必须吵醒人"""
        try:
            r = self.client.place_order(
                self._full_close_body(contract, direction, mode,
                                      _text_for(plan_id, "-emg")))
            log(f"紧急平仓 {plan_id}：{contract} 全平单已发出（id={r.get('id') if isinstance(r, dict) else '?'}）")
            return True
        except Exception as e:
            log(f"错误：紧急平仓 {plan_id}（{contract}）失败：{e}——仓位可能无止损，请立即人工处理")
            return False

    # ---- 止盈止损触发单（Gate 无 attachAlgoOrds，成交后另挂）----
    def _ensure_tpsl(self, o, contract, mode, tick):
        """为已成交仓位确保 TP1 与止损两张价格触发单都在，返回
        (tp_order_id, sl_order_id)。识别靠 order_type＋trigger 价＋rule
        （与计划的 tp_px/sl_px 对位），已存在的不重复挂。
        顺序：先止损后止盈——止损挂失败＝仓位无保护，立即市价全平
        自保并抛 SkipPlan（计划标已处理，仓位已平、不留裸奔仓）；
        止盈挂失败只记日志（仓位有止损保护，TP 可后续人工/补录处理）。
        v0.1.3：①查在挂失败抛 BudgetWait 暂缓本轮（发现 5）——把查询
        失败当作"无在挂"会重复挂单、更可能误判止损缺失触发紧急平仓；
        ②触发价对位改 _px_eq 数值比较（发现 4）；③紧急平仓再失败抛
        OrphanPosition（发现 3），由 place_plan 记 orphan_no_sl 进
        watching、manage_orphan_tpsl 每轮重试补挂，不留无人接管的仓。"""
        is_long = o["direction"] == "long"
        order_type = "close-long-position" if is_long else "close-short-position"
        sl_rule = 2 if is_long else 1   # 多头止损：价 ≤ 触发价；空头镜像
        tp_rule = 1 if is_long else 2
        sl_px = fmt_px(float(o["stop"]), tick)
        tp_px = fmt_px(float(o["take_profit"]), tick)
        try:
            existing = self.client.list_price_orders(contract, "open")
        except Exception as e:
            raise BudgetWait(f"{o['id']} 查在挂触发单失败（{e}），本轮暂缓 TP/SL 确认，下轮重试")
        found = {}
        for po in existing:
            if po.get("order_type") != order_type:
                continue
            trg = po.get("trigger") or {}
            if trg.get("rule") == sl_rule and _px_eq(trg.get("price"), sl_px, tick):
                found["sl"] = po.get("id")
            elif trg.get("rule") == tp_rule and _px_eq(trg.get("price"), tp_px, tick):
                found["tp"] = po.get("id")

        def _mk(px, rule, suffix):
            initial = {"contract": contract, "size": 0, "price": "0",
                       "tif": "ioc", "text": _text_for(o["id"], suffix)}
            if mode == "dual":
                initial["auto_size"] = "close_long" if is_long else "close_short"
            else:
                initial["close"] = True
            body = {"initial": initial,
                    "trigger": {"strategy_type": 0, "price_type": 0,
                                "price": px, "rule": rule},
                    "order_type": order_type}
            r = self.client.create_price_order(body)
            return r.get("id") if isinstance(r, dict) else None

        sl_id = found.get("sl")
        if sl_id is None:
            try:
                sl_id = _mk(sl_px, sl_rule, "-sl")
            except Exception as e:
                log(f"错误：{o['id']} 止损触发单挂单失败（{e}），立即市价全平自保")
                if self._emergency_close(contract, o["direction"], mode, o["id"]):
                    raise SkipPlan("止损触发单挂失败，已市价全平自保（仓位未留裸奔）")
                raise OrphanPosition(f"{o['id']} 止损触发单挂失败且紧急平仓也失败，仓位无止损")
            if sl_id is None:
                log(f"错误：{o['id']} 止损触发单响应无 id，立即市价全平自保")
                if self._emergency_close(contract, o["direction"], mode, o["id"]):
                    raise SkipPlan("止损触发单响应异常，已市价全平自保（仓位未留裸奔）")
                raise OrphanPosition(f"{o['id']} 止损触发单响应异常且紧急平仓也失败，仓位无止损")
        tp_id = found.get("tp")
        if tp_id is None:
            try:
                tp_id = _mk(tp_px, tp_rule, "-tp")
            except Exception as e:
                self._log_throttled(f"tp:{o['id']}",
                                    f"警告：{o['id']} 止盈触发单挂单失败（{e}），仓位有止损保护，止盈待补",
                                    minutes=5)
                tp_id = None
        return tp_id, sl_id

    # ---- 下单：正式单（市价即时/限价挂单双模式，条件单在入口被 _policy_skip 拦下）----
    def place_plan(self, o):
        # 状态曾损坏恢复 → 停下任何新单（防失忆重下），等人工换状态文件；
        # 抛 BudgetWait 让 tick 不标已处理、逐轮重试检查
        if self.state.get("recovered_corrupt"):
            raise BudgetWait("状态文件曾损坏（recovered_corrupt），已停下新单，等待人工处理")
        # 方向序关系校验（计划价）——多单 stop<entry<tp、空单 tp<entry<stop，
        # 任一不成立说明计划本身写错，永久跳过不重试
        _e = float(o["entry"]); _s = float(o["stop"]); _t = float(o["take_profit"])
        if o["direction"] == "long":
            if not (_s < _e < _t):
                raise SkipPlan(f"多单价格序关系不成立：止损 {_s} < 入场 {_e} < 止盈 {_t} 不满足")
        elif o["direction"] == "short":
            if not (_t < _e < _s):
                raise SkipPlan(f"空单价格序关系不成立：止盈 {_t} < 入场 {_e} < 止损 {_s} 不满足")
        else:
            raise SkipPlan(f"方向非法：{o.get('direction')!r}")
        contract = to_gate_contract(o["symbol"])
        info = self.client.contract_info(contract)
        quanto = float(info["quanto_multiplier"])
        tick = float(info["order_price_round"])
        min_sz = int(info.get("order_size_min") or 1)
        max_sz = int(info.get("order_size_max") or 0)
        lever = int(o.get("leverage", 5))
        margin = float(o["margin_usdt"])
        entry = float(o["entry"])
        market = bool(o.get("market"))
        limit_mode = bool(o.get("limit")) and not market  # v0.1.5：限价挂单（双模式）
        is_long = o["direction"] == "long"

        cap = float(WORKING_MAX_MARGIN_USDT)
        if margin > cap:
            raise SkipPlan(f"保证金 {margin}U 超过工作参数上限 {cap}U")
        ml = order_max_loss(o)
        budget = float(WORKING_DAILY_BUDGET_USDT)
        self._roll_day()
        used = self._budget_used()
        if used + ml > budget:
            raise BudgetWait(f"今日亏损预算 {budget}U 已用 {used:.2f}U（在场风险＋今日已实现亏损），"
                             f"本单需 {ml:.2f}U，超预算")

        # 下单前查可用余额（不查就下会撞余额不足错误码、每轮刷屏重试）
        avail = self.client.available_usdt()
        if avail is not None and not self.client.dry_run:
            buffer_u = max(1.0, margin * 0.04)  # 手续费/资金费缓冲
            if avail < margin + buffer_u:
                raise InsufficientBalance(o["id"], avail, margin)

        mode = self.client.get_account_mode()
        self.client.set_leverage(contract, lever)

        notional = margin * lever
        ref_entry = entry
        if market:
            live = self.client.last_price(contract)
            # 拉不到现价绝不用计划 entry 估算张数下市价单，本轮暂缓、下轮重试
            if not live:
                raise BudgetWait(f"市价单 {o['id']}：拉不到现价，本轮不下单，下一轮重试")
            ref_entry = live
            stop_f = float(o["stop"]); tp_f = float(o["take_profit"])
            # 现价已越过计划止损/止盈 → 计划前提已死，永久跳过
            if is_long and (live <= stop_f or live >= tp_f):
                raise SkipPlan(f"市价单现价 {live} 已越过计划止损/止盈（stop={stop_f} tp={tp_f}），计划已失效")
            if not is_long and (live >= stop_f or live <= tp_f):
                raise SkipPlan(f"市价单现价 {live} 已越过计划止损/止盈（stop={stop_f} tp={tp_f}），计划已失效")
            # 用市价单的 ref_entry（现价）再验一遍序关系
            if is_long and not (stop_f < live < tp_f):
                raise SkipPlan(f"市价单现价序关系不成立：止损 {stop_f} < 现价 {live} < 止盈 {tp_f} 不满足")
            if not is_long and not (tp_f < live < stop_f):
                raise SkipPlan(f"市价单现价序关系不成立：止盈 {tp_f} < 现价 {live} < 止损 {stop_f} 不满足")
            # 现价相对计划入场偏离 >5%：计划多半已过期，暂缓等清喂单/价格回归
            dev = abs(live - entry) / entry if entry else 0.0
            if dev > 0.05:
                raise BudgetWait(f"市价单现价 {live} 相对计划入场 {entry} 偏离 {dev * 100:.2f}% > 5%，"
                                 f"暂缓下单（等清喂单或价格回归）")
        if limit_mode:
            # v0.1.5：限价挂单——现价仅用于判计划生死（已越过止损/止盈），
            # 不做偏离暂缓；张数按计划入场价折算（ref_entry 保持 entry）
            live = self.client.last_price(contract)
            if not live:
                raise BudgetWait(f"限价单 {o['id']}：拉不到现价，本轮不下单，下一轮重试")
            stop_f = float(o["stop"]); tp_f = float(o["take_profit"])
            if is_long and (live <= stop_f or live >= tp_f):
                raise SkipPlan(f"限价单现价 {live} 已越过计划止损/止盈（stop={stop_f} tp={tp_f}），计划已失效")
            if not is_long and (live >= stop_f or live <= tp_f):
                raise SkipPlan(f"限价单现价 {live} 已越过计划止损/止盈（stop={stop_f} tp={tp_f}），计划已失效")
        # 张数：Gate size 为整数张，向下取整（名义÷(价格×quanto_multiplier)）
        size = int(round_step((notional / ref_entry) / quanto, 1))
        if size < min_sz:
            raise SkipPlan(f"名义 {notional}U 折合 {size} 张 < 最小 {min_sz} 张")
        if max_sz and size > max_sz:
            size = max_sz
        signed_size = size if is_long else -size
        tp = float(o["take_profit"])
        text = _text_for(o["id"])

        def _record_placed(ord_id, filled_sz, entry_used, tp_id, sl_id, orphan=False):
            """把一笔已在 Gate 存在的入场单记入 placed，并同一次落盘写好
            handled——placed 与 handled 原子落盘，防落盘间隙进程被杀后
            出现“单下了、状态没记”的失忆重下。
            orphan=True（v0.1.3 发现 3）：止损没挂上、紧急平仓也失败，
            条目带 orphan_no_sl 标记，manage_orphan_tpsl 每轮重试补挂"""
            rec = {
                "plan_id": o["id"], "inst": contract, "ordId": ord_id,
                "placed_at": time.time(), "leg": "tp1",
                "pos_side": "net" if mode == "single" else o["direction"],
                "timeout_hours": float(o.get("entry_timeout_hours", 4)),
                "risk": ml,
                # 保本移位所需：入场（实际成交均价）/止损/止盈/方向/张数，
                # 以及 TP/SL 触发单 id 与实际发送的触发价字符串（认单对位用）
                "entry": entry_used, "stop": float(o["stop"]), "take_profit": tp,
                "direction": o["direction"], "sz": str(filled_sz),
                "sl_px": fmt_px(float(o["stop"]), tick), "tp_px": fmt_px(tp, tick),
                "tp_order_id": tp_id, "sl_order_id": sl_id,
            }
            if orphan:
                rec["orphan_no_sl"] = True
            self.state["placed"].append(rec)
            self.state["handled"][o["id"]] = ("placed_after_trigger"
                                              if o.get("kind") == "conditional" else "placed")
            if not self.client.dry_run:
                self._save_state()

        # 下单前按 text 反查（防上一轮 POST 响应丢失后重复下单）：单已
        # 存在（且不是已取消）就收编——补齐 TP/SL 后记入 placed、不再
        # 重复下单；反查本身失败 → 本轮不下单（绝不盲下）
        try:
            found = self.client.find_order_by_text(contract, text)
        except Exception as e:
            raise BudgetWait(f"下单前按 text 反查失败（{e}），本轮不下 {o['id']}，下一轮重试")
        if found is not None and found.get("finish_as") != "cancelled":
            filled = abs(int(found.get("size") or 0)) - abs(int(found.get("left") or 0))
            if filled > 0 or found.get("status") == "open":
                fill_px = 0.0
                try:
                    fill_px = float(found.get("fill_price") or 0)
                except (TypeError, ValueError):
                    fill_px = 0.0
                entry_used = fill_px if fill_px > 0 else ref_entry
                if filled <= 0:
                    # v0.1.3（发现 10）：单还 open 且零成交——仓位尚不
                    # 存在，此刻挂的全平语义 TP/SL 没有标的物。只记
                    # placed、不调 _ensure_tpsl，交 manage_placed 在
                    # 成交转 watching 时补挂
                    _record_placed(found.get("id"), size, entry_used, None, None)
                    log(f"收编 {o['id']}：text 反查发现该单已在 Gate（id={found.get('id')} "
                        f"status=open、零成交），只记入跟踪，TP/SL 待成交后补挂")
                    return True
                try:
                    tp_id, sl_id = self._ensure_tpsl(o, contract, mode, tick)
                except OrphanPosition as e:
                    _record_placed(found.get("id"), filled, entry_used, None, None,
                                   orphan=True)
                    log(f"错误：收编 {o['id']}：{e}；已记入跟踪并标记 orphan_no_sl，每轮重试补挂")
                    return True
                _record_placed(found.get("id"), filled, entry_used, tp_id, sl_id)
                log(f"收编 {o['id']}：text 反查发现该单已在 Gate（id={found.get('id')} "
                    f"status={found.get('status')}），不再重复下单，已记入跟踪")
                return True
            # 已结束且零成交（IOC 未成交等）：视为不存在，照常往下走正常下单
        if limit_mode:
            body = {"contract": contract, "size": signed_size,
                    "price": fmt_px(entry, tick), "tif": "gtc", "text": text}
        else:
            body = {"contract": contract, "size": signed_size, "price": "0",
                    "tif": "ioc", "text": text}
        try:
            r = self.client.place_order(body)
        except RuntimeError as e:
            # 余额不足类拒绝：等资金释放，不刷屏、不标已处理
            if "BALANCE" in str(e) or "INSUFFICIENT" in str(e):
                raise InsufficientBalance(o["id"], avail if avail is not None else 0, margin)
            raise
        if not isinstance(r, dict) or not r.get("id"):
            raise RuntimeError(f"Gate 下单响应异常：{json.dumps(r, ensure_ascii=False)[:200]}")
        filled = abs(int(r.get("size") or signed_size)) - abs(int(r.get("left") or 0))
        if limit_mode and r.get("status") == "open":
            # v0.1.5：限价单已挂出（零成交或部分成交）——先记 placed 跟踪，
            # TP/SL 等订单 finished 转 watching 时由 manage_placed 补挂
            # （v0.1.3 发现 10 同口径）；超时未成交由 manage_placed 撤单
            entry_used = entry
            try:
                fp = float(r.get("fill_price") or 0)
                if fp > 0:
                    entry_used = fp
            except (TypeError, ValueError):
                pass
            _record_placed(r["id"], size, entry_used, None, None)
            log(f"限价挂单 {o['id']}：{contract} {o['direction']} 入场 {entry} "
                f"止损 {o['stop']} 止盈 {tp} 张数 {size} orderId={r['id']}"
                f"（成交后自动补挂止盈止损；{float(o.get('entry_timeout_hours', 4))}h 未成交自动撤）")
            return True
        if filled <= 0:
            # 市价 IOC 零成交（盘口无量/被拒剩）：不标已处理，下一轮重试
            raise RuntimeError(f"市价单未成交（finish_as={r.get('finish_as')} left={r.get('left')}），下一轮重试")
        entry_used = ref_entry
        try:
            fp = float(r.get("fill_price") or 0)
            if fp > 0:
                entry_used = fp
        except (TypeError, ValueError):
            pass
        log(f"已下单 {o['id']}：{contract} {o['direction']} 市价 入场 {entry_used} "
            f"止损 {o['stop']} 止盈 {tp} 张数 {filled} orderId={r['id']}")
        try:
            tp_id, sl_id = self._ensure_tpsl(o, contract, mode, tick)
        except OrphanPosition as e:
            _record_placed(r["id"], filled, entry_used, None, None, orphan=True)
            log(f"错误：{o['id']}：{e}；已记入跟踪并标记 orphan_no_sl，每轮重试补挂")
            return True
        _record_placed(r["id"], filled, entry_used, tp_id, sl_id)
        return True

    # ---- 条件单触发判定：最近一根已收盘 15m K 线（条件单现被口径拦截，
    # 本方法与 OKX 版同为保留实现，触发口径一致）----
    def trigger_hit(self, o):
        contract = to_gate_contract(o["symbol"])
        candles = self.client.candles_15m(contract, 5)
        if len(candles) < 2:
            return False
        trig = float(o["trigger_price"])
        # Gate candlesticks 最后一根为进行中，倒数第二根为最近已收盘
        close = float(candles[-2].get("c") or 0)
        if o["direction"] == "short" and close < trig:
            log(f"条件单 {o['id']} 触发：15m 收盘 {close} < 触发线 {trig}")
            return True
        if o["direction"] == "long" and close > trig:
            log(f"条件单 {o['id']} 触发：15m 收盘 {close} > 触发线 {trig}")
            return True
        return False

    # ---- 主循环一轮 ----
    def _policy_skip(self, o):
        """实盘口径（2026-12-03 用户指令改双模式，OKX 版同）：市价即时单
        （market）与限价挂单（limit）都下；条件单与无标记计划不下实盘"""
        if o.get("kind") == "conditional":
            return "条件单不下实盘（只记试验账）"
        if not o.get("market") and not o.get("limit"):
            return "无 market/limit 标记（实盘只下市价即时单与限价挂单）"
        return None

    def tick(self):
        # 每轮开头先切日——长时间没有新单时 day_realized_loss 跨日归零靠它
        self._roll_day()
        # 状态曾损坏 → 每轮记一条错误日志提醒人工处理
        # （place_plan 已停新单，其余流程照常）
        if self.state.get("recovered_corrupt"):
            log("错误：状态文件曾损坏（recovered_corrupt），已停下新单；"
                "manage/reconcile 照常，请人工换上完好状态文件后重启")
        # 演练模式只打印、不落状态：否则演练过的单子会被标记已处理，
        # 关掉演练后真下时被跳过
        dry = self.client.dry_run
        if os.path.exists(STOP_PATH):
            log("检测到 STOP 文件：撤销全部未成交挂单并退出")
            self.cancel_all_open()
            self._save_state()
            sys.exit(0)
        if time.time() - self._last_sync >= FEED_SYNC_SECONDS:
            self._sync_feed()
        # 账户快照上报（内部自带 5 分钟节流与 token 开关，失败不进主循环）
        self._maybe_upload_snapshot()
        # ntfy 快车道懒加载（内部自带 60 秒复查节流；密钥出现自动拉起
        # 订阅线程，无密钥整段静默，失败不进主循环）
        self._maybe_start_ntfy()
        orders = load_json(ORDERS_PATH, [])
        # 远程暂停（halt，v0.1.8）下单闸：halted 时跳过全部新计划
        # 下单——不标 handled、不动 orders 文件，resume 后下一轮继续
        # 处理；下方 manage/reconcile/保本/心跳照常，快照上报在本段
        # 之前、亦照常
        if self.state.get("halted"):
            self._log_throttled("halted", "已暂停（halt），本轮跳过新单", minutes=30)
            plan_orders = []
        else:
            plan_orders = orders
        for o in plan_orders:
            # 逐条校验计划结构——一条畸形数据不许打断整轮；坏条记日志
            # 跳过，有 id 的标 handled 防每轮重复刷屏
            if not isinstance(o, dict):
                log(f"跳过喂单中的畸形条目（不是对象）：{str(o)[:80]}")
                continue
            oid = o.get("id")
            _bad = None
            if not oid or not o.get("symbol") or o.get("direction") not in ("long", "short"):
                _bad = "缺 id/symbol 或 direction 非法"
            else:
                try:
                    float(o.get("margin_usdt"))
                except (TypeError, ValueError):
                    _bad = "margin_usdt 不可解析"
            if _bad:
                log(f"跳过畸形计划 {oid or '（无 id）'}：{_bad}")
                if oid:
                    self.state["handled"][oid] = "skipped_malformed"
                continue
            if oid in self.state["handled"]:
                continue
            skip = self._policy_skip(o)
            if skip:
                log(f"跳过 {oid}：{skip}，标记已处理")
                self.state["handled"][oid] = "skipped_policy"
                continue
            if float(o.get("margin_usdt", 0)) > WORKING_MAX_MARGIN_USDT:
                log(f"跳过 {oid}：保证金超工作参数上限 {WORKING_MAX_MARGIN_USDT}U，标记已处理（调小保证金后再删 state 中该条）")
                self.state["handled"][oid] = "skipped_margin"
                continue
            exp = o.get("expires_at")
            if exp:
                try:
                    exp_dt = datetime.fromisoformat(str(exp))
                    if exp_dt.tzinfo is None:
                        exp_dt = exp_dt.astimezone()
                    if datetime.now(timezone.utc) > exp_dt.astimezone(timezone.utc):
                        log(f"跳过 {oid}：计划已过期（expires_at={exp}），手机关机/脚本停机期间不补下旧单")
                        self.state["handled"][oid] = "expired_plan"
                        continue
                except ValueError:
                    log(f"警告 {oid}：expires_at 格式无法解析（{exp}），忽略过期检查")
            try:
                if o.get("kind") == "conditional":
                    # 未上架的标的条件单永远等不到触发（K 线接口无数据），先拦下免得白等
                    self.client.contract_info(to_gate_contract(o["symbol"]))
                    if self.trigger_hit(o):
                        if self.place_plan(o):
                            self.state["handled"][oid] = "placed_after_trigger"
                    # 未触发：保持等待，下一轮再看
                else:
                    if self.place_plan(o):
                        self.state["handled"][oid] = "placed"
                    else:
                        self.state["handled"][oid] = "skipped"
            except InstrumentMissing as e:
                log(f"跳过 {oid}：Gate 未上架 {e}，该单实盘下不了（只记实验账）")
                self.state["handled"][oid] = "skipped_no_instrument"
            except SkipPlan as e:
                log(f"跳过 {oid}：{e}")
                self.state["handled"][oid] = "skipped"
            except BudgetWait as e:
                self._log_throttled(f"bud:{oid}", f"等预算 {oid}：{e}，跨日重置或预算释放后自动重试")
            except InsufficientBalance as e:
                self._log_throttled(f"bal:{oid}",
                                    f"等待 {oid}：{e}，资金释放后自动下单，计划过期则作罢")
            except Exception as e:
                self._log_throttled(f"err:{oid}", f"处理 {oid} 出错：{e}（下一轮重试）", minutes=5)
            if not dry:
                self._save_state()
        if not dry:
            self.manage_placed()
            self.reconcile_positions()
            self.manage_orphan_tpsl()
            self.manage_tp_orders()
            self.manage_sl_orders()
            self.backfill_breakeven_fields()
            self.manage_breakeven()
            self._heartbeat(orders)


    def manage_placed(self):
        """已下单管理：市价单通常下单即 finished——把已成交的移入
        watching 监控仓位了结；长时间仍 open（Gate 异常残留）超时撤单"""
        keep = []
        changed = False
        for p in self.state["placed"]:
            try:
                st = self.client.get_order(p["ordId"])
                if not isinstance(st, dict) or "status" not in st:
                    raise RuntimeError(f"订单状态响应异常：{json.dumps(st, ensure_ascii=False)[:120]}")
            except Exception as e:
                # 查不到 ≠ 已了结，留着下一轮再查（OKX 版 F13 同口径）
                self._log_throttled(f"ordq:{p['plan_id']}",
                                    f"查询 {p['plan_id']}（{p['inst']}）订单状态失败：{e}，本轮跳过不改状态",
                                    minutes=5)
                keep.append(p)
                continue
            status = st.get("status")
            if status == "open":
                if time.time() - p["placed_at"] > p["timeout_hours"] * 3600:
                    try:
                        # 撤单响应异常（Gate 返回非订单对象）时不摘除，
                        # 留着下一轮继续查（防单子还活着却被摘除失联）
                        cr = self.client.cancel_order(p["ordId"])
                        if not isinstance(cr, dict):
                            raise RuntimeError("撤单响应非订单对象")
                        log(f"撤单 {p['plan_id']}（{p['inst']}）：挂单 {p['timeout_hours']} 小时未成交，超时撤单")
                        changed = True
                    except Exception as e:
                        log(f"撤单 {p['plan_id']}（{p['inst']}）失败：{e}，下一轮重试")
                        keep.append(p)
                else:
                    keep.append(p)
            else:  # finished
                filled = abs(int(st.get("size") or 0)) - abs(int(st.get("left") or 0))
                total = abs(int(st.get("size") or 0)) or filled
                if filled > 0:
                    w = dict(p)
                    w.pop("placed_at", None)
                    w.pop("timeout_hours", None)
                    # 部分成交的风险口径（OKX 版 F14a 同理）：撤单/结束时
                    # 实际成交张数 < 下单张数 → risk 按成交比例切分；
                    # reconcile 时组内只取首行 risk、切分后的值随首行计，
                    # 比例不切分会把未成交部分的风险也算进去高估占用
                    if total > 0 and filled < total:
                        frac = filled / total
                        if p.get("risk") is not None:
                            w["risk"] = float(p["risk"]) * frac
                        log(f"部分成交 {p['plan_id']}（{p['inst']}）：成交 {filled}/{total} 张，"
                            f"risk 按比例切分 {w.get('risk')}")
                    w["sz"] = str(filled)
                    w["watch_since"] = time.time()  # 认仓时刻，reconcile 盈亏对位用
                    # v0.1.3（发现 10 后半）：收编时 open 零成交、没挂
                    # TP/SL 的条目（sl_order_id 为空）在成交转 watching
                    # 时在此补挂；正常下单路径的条目已有 id、跳过。
                    # 补挂止损失败且自保平仓成功（SkipPlan）→ 仓位已
                    # 平，不进 watching；其余失败（含 OrphanPosition/
                    # BudgetWait）→ 打 orphan_no_sl 交每轮重试补挂
                    skip_watch = False
                    if (not p.get("sl_order_id") and p.get("stop")
                            and p.get("take_profit")
                            and p.get("direction") in ("long", "short")):
                        try:
                            _tick = float(self.client.contract_info(
                                p["inst"])["order_price_round"])
                            _mode = self.client.get_account_mode()
                            _o = {"id": p["plan_id"], "direction": p["direction"],
                                  "stop": p["stop"], "take_profit": p["take_profit"]}
                            _tp_id, _sl_id = self._ensure_tpsl(_o, p["inst"], _mode, _tick)
                            w["tp_order_id"] = _tp_id
                            w["sl_order_id"] = _sl_id
                            w["sl_px"] = fmt_px(float(p["stop"]), _tick)
                            w["tp_px"] = fmt_px(float(p["take_profit"]), _tick)
                        except SkipPlan as e:
                            skip_watch = True
                            log(f"收编单成交后补挂 {p['plan_id']}（{p['inst']}）：{e}，仓位已自保平仓，不进监控")
                        except Exception as e:
                            w["orphan_no_sl"] = True
                            log(f"收编单成交后补挂 {p['plan_id']}（{p['inst']}）未成：{e}，标记 orphan_no_sl 每轮重试")
                    if not skip_watch:
                        self.state["watching"].append(w)
                        log(f"成交 {p['plan_id']}（{p['inst']}）：已成交 {filled} 张，进入持仓监控")
                else:
                    log(f"了结 {p['plan_id']}（{p['inst']}）：订单已结束但零成交"
                        f"（finish_as={st.get('finish_as')}）")
                changed = True
        self.state["placed"] = keep
        if changed:
            self._save_state()

    def reconcile_positions(self):
        """对账监控中的仓位：还在 Gate 就留着，没了就记已了结＋结算
        实现盈亏到今日亏损累计。同一 (合约, 方向) 的多条 watch 条目
        （双轨分腿等）只结算一次，防同一次平仓被重复计亏"""
        if not self.state.get("watching"):
            return
        try:
            rows = self.client.list_positions()
        except Exception as e:
            self._log_throttled("recq", f"查询持仓失败：{e}，本轮跳过对账（仓位状态不改）", minutes=5)
            return
        # Gate 持仓行 mode：single（单向净仓）/dual_long/dual_short；
        # watch 条目 pos_side：单向 "net"、双向为方向本身
        live = set()
        for p in rows:
            m = p.get("mode")
            side = ("net" if m == "single"
                    else "long" if m == "dual_long"
                    else "short" if m == "dual_short"
                    else "net")
            live.add((p.get("contract"), side))
        remaining = []
        settled_entries = []
        changed = False
        settled_groups = set()
        for w in self.state["watching"]:
            key = (w["inst"], w.get("pos_side", "net"))
            # 兼容：Gate 侧返回的模式与下单时记录不一致时，按合约在场即认在场
            if key in live or (w["inst"], "net") in live:
                remaining.append(w)
                continue
            risk = float(w.get("risk") or 0)
            if key not in settled_groups:
                settled_groups.add(key)
                # 组内每一条都先查平仓历史取真实实现盈亏（OKX 版 F14b
                # 同口径：保本移位后 risk 已置 0，若按 risk==0 直接跳过
                # 查询，保本了结的小额盈亏会被整组漏记、连亏段少计）
                rp = self._realized_pnl_latest(w["inst"],
                                                since_ts=w.get("watch_since") or w.get("placed_at"))
                # v0.1.3（发现 8）：窗口内同合约平仓行 >1 行（可能混入
                # 同合约手工单）时在结算留痕里打标记，供主代理对账甄别
                nrows = getattr(self, "_pnl_window_rows", 0)
                mark = ""
                if nrows > 1:
                    w["pnl_window_rows"] = nrows
                    mark = (f"（pnl_window_rows={nrows}：窗口内同合约平仓行"
                            f"多于一行，可能含手工单）")
                if rp is not None:
                    if rp < 0:
                        self.state["day_realized_loss"] += -rp
                    log(f"已了结 {w['plan_id']}（{w['inst']}）：仓位已平，实现盈亏 {rp:+.2f}U（Gate 平仓历史）{mark}")
                elif risk > 0:
                    self.state["day_realized_loss"] += risk
                    log(f"已了结 {w['plan_id']}（{w['inst']}）：仓位已平，平仓历史查不到，按最大亏损 {risk:.2f}U 保守计{mark}")
                else:
                    log(f"已了结 {w['plan_id']}（{w['inst']}）：仓位已平（保本后了结且平仓历史查不到，盈亏按 0 记）{mark}")
            else:
                log(f"已了结 {w['plan_id']}（{w['inst']}）：同仓另一条已结算，本条不重复计")
            settled_entries.append(w)
            changed = True
        self.state["watching"] = remaining
        if settled_entries and not self.client.dry_run:
            self._cancel_settled_triggers(settled_entries, remaining)
        if changed:
            self._save_state()

    def _cancel_settled_triggers(self, settled_entries, remaining):
        """仓位了结后撤残留触发单（v0.1.4）：Gate 的价格触发单是独立
        的自动单，仓位平掉后另一张（止盈或止损，及保本移位待补撤的
        旧止损）若仍 open 会长期挂着；同一账户日后在同合约再开仓
        （后续计划单或手工单）时，残留的全平触发单到价会把新仓平
        掉。此处对已了结条目记录的触发单 id 逐个 best-effort 撤销：
        仍被在场条目引用的 id 不撤、同 id 只撤一次、撤单失败（已
        结束/404 等）忽略——结算本身绝不因撤单失败受阻。"""
        keep_ids = set()
        for w in remaining:
            for k in ("tp_order_id", "sl_order_id", "old_sl_order_id"):
                if w.get(k) is not None:
                    keep_ids.add(w[k])
        done = set()
        for w in settled_entries:
            for k in ("tp_order_id", "sl_order_id", "old_sl_order_id"):
                oid = w.get(k)
                if oid is None or oid in keep_ids or oid in done:
                    continue
                done.add(oid)
                try:
                    self.client.cancel_price_order(oid)
                    log(f"了结撤单 {w['plan_id']}（{w['inst']}）：仓位已了结，"
                        f"残留触发单 {oid} 已撤销")
                except Exception:
                    pass  # 已触发/已结束/不存在：目的已达，不吵人

    def manage_tp_orders(self):
        """止盈补挂：watching 仓位每轮核对在挂价格触发单——止盈单缺失
        （下单时挂失败只记了日志、或被外部撤销）则按计划 TP 价补挂。
        补挂前先查在挂列表，按（order_type＋触发价＋rule）对位认单：
        已在挂（含同合约同方向另一条目共用的同价同规单）绝不重复挂；
        认到在挂单时顺带把 tp_order_id 回填对齐。止损缺失不在此处
        处理——维持 _ensure_tpsl 下单时挂失败即市价自保、保本链认不
        出止损单不动的既有口径。补挂失败只记节流日志、下轮重试（仓
        位有止损保护，不自保平仓）。"""
        if self.client.dry_run:
            return
        changed = False
        mode = None
        for w in self.state.get("watching", []):
            tp = w.get("take_profit")
            direction = w.get("direction")
            if not tp or direction not in ("long", "short"):
                continue  # 无计划条目（补录仓等）没有计划 TP 价可补
            is_long = direction == "long"
            order_type = ("close-long-position" if is_long
                          else "close-short-position")
            tp_rule = 1 if is_long else 2
            try:
                tick = float(self.client.contract_info(w["inst"])["order_price_round"])
                existing = self.client.list_price_orders(w["inst"], "open")
            except Exception as e:
                self._log_throttled(f"tpq:{w['plan_id']}",
                                    f"止盈核对 {w['plan_id']}（{w['inst']}）查询失败：{e}，本轮跳过",
                                    minutes=5)
                continue
            tp_px = w.get("tp_px") or fmt_px(float(tp), tick)
            found_id = None
            for po in existing:
                if po.get("order_type") != order_type:
                    continue
                trg = po.get("trigger") or {}
                if _px_eq(trg.get("price"), tp_px, tick) and trg.get("rule") == tp_rule:
                    found_id = po.get("id")
                    break
            if found_id is not None:
                if w.get("tp_order_id") != found_id:
                    w["tp_order_id"] = found_id
                    changed = True
                continue
            # 缺失 → 按计划 TP 价补挂（initial 构造与 _ensure_tpsl 同口径）
            if mode is None:
                try:
                    mode = self.client.get_account_mode()
                except Exception as e:
                    self._log_throttled(f"tpm:{w['plan_id']}",
                                        f"止盈补挂 {w['plan_id']}（{w['inst']}）读账户模式失败：{e}，本轮跳过",
                                        minutes=5)
                    continue
            initial = {"contract": w["inst"], "size": 0, "price": "0",
                       "tif": "ioc", "text": _text_for(w["plan_id"], "-tp")}
            if mode == "dual":
                initial["auto_size"] = "close_long" if is_long else "close_short"
            else:
                initial["close"] = True
            body = {"initial": initial,
                    "trigger": {"strategy_type": 0, "price_type": 0,
                                "price": tp_px, "rule": tp_rule},
                    "order_type": order_type}
            try:
                r = self.client.create_price_order(body)
                new_id = r.get("id") if isinstance(r, dict) else None
                if new_id is None:
                    raise RuntimeError("补挂止盈触发单响应无 id")
            except Exception as e:
                self._log_throttled(f"tpr:{w['plan_id']}",
                                    f"止盈补挂 {w['plan_id']}（{w['inst']}）失败：{e}，"
                                    f"仓位有止损保护，下轮重试",
                                    minutes=5)
                continue
            w["tp_order_id"] = new_id
            w["tp_px"] = tp_px
            changed = True
            log(f"止盈补挂 {w['plan_id']}（{w['inst']}）：在挂触发单缺止盈，"
                f"已按计划价 {tp_px} 补挂（id={new_id}）")
        if changed:
            self._save_state()

    def manage_sl_orders(self):
        """止损补挂（v0.1.4）：watching 仓位的止损触发单中途消失（被
        外部撤销/交易所侧异常）时按当前有效止损价补挂——下单时的
        _ensure_tpsl 与 orphan 链只覆盖入场瞬间与孤儿场景，在场期间
        止损消失此前无人管，仓位可长期无止损裸奔。认单/补挂价取
        sl_px（保本移位后即入场价，补挂保持保本位不回退到原止损），
        无 sl_px 时按计划 stop 格式化。orphan_no_sl 条目由
        manage_orphan_tpsl 专管，此处跳过防双路打架；查在挂失败本轮
        跳过（绝不当作缺失乱挂）；补挂失败记明确的「仓位无止损」
        日志、下轮重试。"""
        if self.client.dry_run:
            return
        changed = False
        mode = None
        for w in self.state.get("watching", []):
            if w.get("orphan_no_sl"):
                continue  # orphan 链专管，避免两条路同时补挂打架
            stop = w.get("stop")
            direction = w.get("direction")
            if not stop or direction not in ("long", "short"):
                continue  # 无计划条目（补录未完成等）没有计划止损价可补
            is_long = direction == "long"
            order_type = ("close-long-position" if is_long
                          else "close-short-position")
            sl_rule = 2 if is_long else 1
            try:
                tick = float(self.client.contract_info(w["inst"])["order_price_round"])
                existing = self.client.list_price_orders(w["inst"], "open")
            except Exception as e:
                self._log_throttled(f"slq:{w['plan_id']}",
                                    f"止损核对 {w['plan_id']}（{w['inst']}）查询失败：{e}，本轮跳过",
                                    minutes=5)
                continue
            want_px = w.get("sl_px") or fmt_px(float(stop), tick)
            found_id = None
            for po in existing:
                if po.get("order_type") != order_type:
                    continue
                trg = po.get("trigger") or {}
                if trg.get("rule") == sl_rule and _px_eq(trg.get("price"), want_px, tick):
                    found_id = po.get("id")
                    break
            if found_id is not None:
                if w.get("sl_order_id") != found_id:
                    w["sl_order_id"] = found_id
                    changed = True
                continue
            # 缺失 → 按当前有效止损价补挂（initial 构造与 _ensure_tpsl 同口径）
            if mode is None:
                try:
                    mode = self.client.get_account_mode()
                except Exception as e:
                    self._log_throttled(f"slm:{w['plan_id']}",
                                        f"止损补挂 {w['plan_id']}（{w['inst']}）读账户模式失败：{e}，本轮跳过",
                                        minutes=5)
                    continue
            initial = {"contract": w["inst"], "size": 0, "price": "0",
                       "tif": "ioc", "text": _text_for(w["plan_id"], "-sl")}
            if mode == "dual":
                initial["auto_size"] = "close_long" if is_long else "close_short"
            else:
                initial["close"] = True
            body = {"initial": initial,
                    "trigger": {"strategy_type": 0, "price_type": 0,
                                "price": want_px, "rule": sl_rule},
                    "order_type": order_type}
            try:
                r = self.client.create_price_order(body)
                new_id = r.get("id") if isinstance(r, dict) else None
                if new_id is None:
                    raise RuntimeError("补挂止损触发单响应无 id")
            except Exception as e:
                self._log_throttled(f"slr:{w['plan_id']}",
                                    f"警告：{w['plan_id']}（{w['inst']}）止损触发单缺失且补挂失败"
                                    f"（{e}）——仓位当前无止损，下轮重试",
                                    minutes=5)
                continue
            w["sl_order_id"] = new_id
            w["sl_px"] = want_px
            changed = True
            log(f"止损补挂 {w['plan_id']}（{w['inst']}）：在挂触发单缺止损，"
                f"已按有效止损价 {want_px} 补挂（id={new_id}）")
        if changed:
            self._save_state()

    def manage_orphan_tpsl(self):
        """无止损孤儿仓补挂（v0.1.3 发现 3）：orphan_no_sl 标记的
        watching 仓位（下单时止损挂失败、紧急平仓也失败）每轮重试
        _ensure_tpsl 补挂 SL/TP——补上后回填触发单 id、清标记；重试
        中止损再失败时 _ensure_tpsl 会再试紧急平仓：平成功抛
        SkipPlan（仓位已平，条目留下轮 reconcile 结算，本方法只记
        日志）；仍失败抛 OrphanPosition、查在挂失败抛 BudgetWait，
        都保留标记下轮再试。"""
        if self.client.dry_run:
            return
        changed = False
        for w in self.state.get("watching", []):
            if not w.get("orphan_no_sl"):
                continue
            if (not w.get("stop") or not w.get("take_profit")
                    or w.get("direction") not in ("long", "short")):
                continue  # 字段不全没法补挂（理论上不会发生，防御）
            try:
                tick = float(self.client.contract_info(w["inst"])["order_price_round"])
                mode = self.client.get_account_mode()
                o = {"id": w["plan_id"], "direction": w["direction"],
                     "stop": w["stop"], "take_profit": w["take_profit"]}
                tp_id, sl_id = self._ensure_tpsl(o, w["inst"], mode, tick)
            except SkipPlan as e:
                log(f"孤儿仓 {w['plan_id']}（{w['inst']}）：补挂中止损再失败、"
                    f"紧急平仓已执行（{e}），条目待对账结算")
                continue
            except Exception as e:
                self._log_throttled(f"orph:{w['plan_id']}",
                                    f"孤儿仓 {w['plan_id']}（{w['inst']}）无止损，"
                                    f"补挂未成：{e}，下轮重试",
                                    minutes=5)
                continue
            w["tp_order_id"] = tp_id
            w["sl_order_id"] = sl_id
            w["sl_px"] = fmt_px(float(w["stop"]), tick)
            w["tp_px"] = fmt_px(float(w["take_profit"]), tick)
            w["orphan_no_sl"] = False
            changed = True
            log(f"孤儿仓补挂成功 {w['plan_id']}（{w['inst']}）：止损/止盈触发单"
                f"已补齐（sl={sl_id} tp={tp_id}），清除 orphan_no_sl 标记")
        if changed:
            self._save_state()

    def backfill_breakeven_fields(self):
        """保本补录（OKX 版 v2.0.16 同语义）：存量仓（执行器接管前已开、
        或 state 条目缺 entry/stop/direction 字段）从 Gate 仓位与在挂
        触发单反推补齐字段，让保本移位能接管；三道闸——止损价候选集与
        止盈价候选集须各恰一个值、且候选单的初始张数集合恰一个值、
        且反推价落在仓位方向的正确一侧（止损须在入场下方/上方），
        任一不满足不补；补录全程只读，绝不发任何下单/撤单请求。
        Gate 触发单每个 order 只带一个触发价（OKX 是 TP/SL 合一的
        algo），故按 order_type＋rule 分类候选：多头 rule=2 且触发价
        < 入场价＝止损候选、rule=1 且触发价 > 入场价＝止盈候选，空头镜像"""
        targets = [w for w in self.state.get("watching", [])
                   if not w.get("entry") or not w.get("stop") or not w.get("direction")]
        if not targets:
            return
        changed = False
        for w in targets:
            try:
                rows = [p for p in self.client.list_positions(w["inst"])
                        if p.get("contract") == w["inst"]]
                if not rows:
                    continue
                pos = None
                for p in rows:
                    if w.get("pos_side") == "long" and p.get("mode") != "dual_long":
                        continue
                    if w.get("pos_side") == "short" and p.get("mode") != "dual_short":
                        continue
                    pos = p
                    break
                if pos is None:
                    pos = rows[0]
                size = int(pos.get("size") or 0)
                if size == 0:
                    continue
                direction = "long" if size > 0 else "short"
                entry = float(pos.get("entry_price") or 0)
                if entry <= 0:
                    continue
                orders = self.client.list_price_orders(w["inst"], "open")
                ot = "close-long-position" if direction == "long" else "close-short-position"
                sl_rule = 2 if direction == "long" else 1
                sl_c, tp_c = [], []
                for po in orders:
                    if po.get("order_type") != ot:
                        continue
                    trg = po.get("trigger") or {}
                    try:
                        px = float(trg.get("price") or 0)
                    except (TypeError, ValueError):
                        continue
                    if px <= 0:
                        continue
                    ini_sz = (po.get("initial") or {}).get("size")
                    if trg.get("rule") == sl_rule and (
                            (direction == "long" and px < entry) or
                            (direction == "short" and px > entry)):
                        sl_c.append((px, ini_sz, po.get("id")))
                    elif trg.get("rule") != sl_rule and (
                            (direction == "long" and px > entry) or
                            (direction == "short" and px < entry)):
                        tp_c.append((px, ini_sz, po.get("id")))
                sl_prices = {round(c[0], 10) for c in sl_c}
                tp_prices = {round(c[0], 10) for c in tp_c}
                sizes = {c[1] for c in sl_c + tp_c}
                if len(sl_prices) != 1 or len(tp_prices) != 1 or len(sizes) != 1:
                    self._log_throttled(
                        f"bf:{w['plan_id']}",
                        f"保本补录跳过 {w['plan_id']}（{w['inst']}）：在挂触发单止损价候选 "
                        f"{sorted(sl_prices)}、止盈价候选 {sorted(tp_prices)}、初始张数候选 "
                        f"{sorted(sizes, key=str)}，无法唯一反推，仓位照常由原止损保护",
                        minutes=360)
                    continue
                w["entry"] = entry
                w["stop"] = sl_c[0][0]
                w["take_profit"] = tp_c[0][0]
                w["direction"] = direction
                w["sl_px"] = str((sl_c[0][0]))
                w["tp_px"] = str((tp_c[0][0]))
                sl_ids = {c[2] for c in sl_c}
                tp_ids = {c[2] for c in tp_c}
                if len(sl_ids) == 1:
                    w["sl_order_id"] = sl_c[0][2]
                if len(tp_ids) == 1:
                    w["tp_order_id"] = tp_c[0][2]
                changed = True
                log(f"保本补录 {w['plan_id']}（{w['inst']}）：反推入场 {entry}、"
                    f"止损 {w['stop']}、止盈 {w['take_profit']}、方向 {direction}，"
                    f"已接管保本移位（未发任何单）")
            except Exception as e:
                self._log_throttled(f"bf:{w['plan_id']}",
                                    f"保本补录 {w['plan_id']}（{w['inst']}）失败：{e}，本轮跳过",
                                    minutes=60)
        if changed and not self.client.dry_run:
            self._save_state()

    def _find_sl_order(self, w, claimed, tick):
        """定位 w 当前的止损触发单 id：先用记录的 sl_order_id 在在挂
        列表里验明正身（合约＋order_type＋触发价＋rule 都对位）；验不
        上再按触发价＋order_type＋rule 搜索（排除已被别的条目认领的）。
        找不到返回 None（本轮不移位，旧止损原样保留）"""
        is_long = w["direction"] == "long"
        ot = "close-long-position" if is_long else "close-short-position"
        sl_rule = 2 if is_long else 1
        try:
            orders = self.client.list_price_orders(w["inst"], "open")
        except Exception:
            return None
        want_px = w.get("sl_px") or fmt_px(float(w["stop"]), tick)
        sid = w.get("sl_order_id")
        for po in orders:
            if po.get("order_type") != ot:
                continue
            trg = po.get("trigger") or {}
            if _px_eq(trg.get("price"), want_px, tick) and trg.get("rule") == sl_rule:
                if sid is not None and po.get("id") == sid:
                    return sid
        for po in orders:
            if po.get("order_type") != ot:
                continue
            trg = po.get("trigger") or {}
            if (_px_eq(trg.get("price"), want_px, tick) and trg.get("rule") == sl_rule
                    and po.get("id") not in claimed):
                return po.get("id")
        return None

    def manage_breakeven(self):
        """保本移位（Gate 版）：仓位浮盈达到 1R（现价向有利方向走满
        入场→止损的距离）后，把止损触发单移到入场价。
        Gate 触发单没有 OKX amend-algos 那种原子改单——用“先建新、再
        撤旧”实现：新止损单（触发价＝入场价）建成后才撤旧单，全程不
        存在无止损窗口，只有一瞬双止损并存（保本位更紧、先触发；仓位
        平掉后另一张自动失效）。新单建失败 → 旧单原样保留、本轮不动、
        不置 breakeven_moved；撤旧失败 → 旧单留作备份（触发价更松、
        无害），id 记 old_sl_order_id、下轮重试撤。
        移位成功后该仓 risk 置 0（预算占用释放，与 OKX 版同口径）。"""
        if self.client.dry_run or not self.breakeven_enabled:
            return
        changed = False
        claimed = set()
        for w in self.state.get("watching", []):
            # 已移位但撤旧未完成的，先重试撤旧（防双止损长期并存）
            old_id = w.get("old_sl_order_id")
            if w.get("breakeven_moved") and old_id:
                try:
                    self.client.cancel_price_order(old_id)
                    w["old_sl_order_id"] = None
                    changed = True
                    log(f"保本移位补撤 {w['plan_id']}（{w['inst']}）：旧止损触发单 {old_id} 已撤销")
                except Exception as e:
                    self._log_throttled(f"bec:{w['plan_id']}",
                                        f"保本移位补撤旧止损 {w['plan_id']}（{w['inst']}）失败：{e}，"
                                        f"旧止损仍在（触发价更松、无害），下轮重试",
                                        minutes=30)
                continue
            if w.get("breakeven_moved"):
                continue
            entry = w.get("entry")
            stop = w.get("stop")
            direction = w.get("direction")
            if not entry or not stop or direction not in ("long", "short"):
                continue  # 旧条目缺字段：跳过不报错（backfill 会补录）
            entry = float(entry); stop = float(stop)
            dist = abs(entry - stop)
            if dist <= 0:
                continue
            try:
                live = self.client.last_price(w["inst"])
            except Exception:
                live = None
            if not live:
                continue
            fav = (live - entry) if direction == "long" else (entry - live)
            if fav < dist - 1e-12:
                continue
            # 已达 1R：定位当前止损单（认不准绝不动——动错单比不移位更糟）
            try:
                tick = float(self.client.contract_info(w["inst"])["order_price_round"])
                mode = self.client.get_account_mode()
            except Exception as e:
                self._log_throttled(f"bei:{w['plan_id']}",
                                    f"保本移位 {w['plan_id']}（{w['inst']}）准备失败：{e}，本轮跳过",
                                    minutes=30)
                continue
            sl_id = self._find_sl_order(w, claimed, tick)
            if sl_id is None:
                self._log_throttled(f"bes:{w['plan_id']}",
                                    f"保本移位 {w['plan_id']}（{w['inst']}）：在挂触发单里认不出"
                                    f"止损单（目标触发价 {w.get('sl_px')}），本轮不移位、原止损保留",
                                    minutes=30)
                continue
            claimed.add(sl_id)
            is_long = direction == "long"
            new_px = fmt_px(entry, tick)
            ot_be = ("close-long-position" if is_long
                     else "close-short-position")
            sl_rule_be = 2 if is_long else 1
            # v0.1.4：建新单前先查在挂里有没有同价保本单——上一进程
            # 可能已建好新止损但在 state 落盘前崩溃，重启后 state 仍
            # 指向旧止损、达 1R 判定仍成立，若不先收编就会再建一张、
            # 保本单逐轮累积。查在挂失败 → 本轮不建（防盲建重复）。
            try:
                open_pos = self.client.list_price_orders(w["inst"], "open")
            except Exception as e:
                self._log_throttled(f"beq:{w['plan_id']}",
                                    f"保本移位 {w['plan_id']}（{w['inst']}）：查在挂触发单失败"
                                    f"（{e}），本轮不建新止损防重复，旧止损保留",
                                    minutes=30)
                continue
            new_id = None
            for po in open_pos:
                if po.get("order_type") != ot_be:
                    continue
                trg = po.get("trigger") or {}
                if (trg.get("rule") == sl_rule_be
                        and _px_eq(trg.get("price"), new_px, tick)
                        and po.get("id") not in claimed
                        and po.get("id") != sl_id):
                    new_id = po.get("id")
                    break
            initial = {"contract": w["inst"], "size": 0, "price": "0",
                       "tif": "ioc", "text": _text_for(w["plan_id"], "-be")}
            if mode == "dual":
                initial["auto_size"] = "close_long" if is_long else "close_short"
            else:
                initial["close"] = True
            body = {"initial": initial,
                    "trigger": {"strategy_type": 0, "price_type": 0,
                                "price": new_px, "rule": 2 if is_long else 1},
                    "order_type": "close-long-position" if is_long else "close-short-position"}
            if new_id is not None:
                log(f"保本移位 {w['plan_id']}（{w['inst']}）：在挂里已有同价保本止损单 "
                    f"{new_id}（疑似上轮建单后状态未落盘），直接收编、不再新建")
            else:
                try:
                    r = self.client.create_price_order(body)
                    new_id = r.get("id") if isinstance(r, dict) else None
                    if new_id is None:
                        raise RuntimeError("新建止损触发单响应无 id")
                except Exception as e:
                    self._log_throttled(f"ben:{w['plan_id']}",
                                        f"保本移位 {w['plan_id']}（{w['inst']}）：新建保本止损单失败"
                                        f"（{e}），旧止损原样保留，下轮重试",
                                        minutes=30)
                    continue
            # 新止损已生效 → 此刻起仓位有保本保护，先落标记再撤旧单
            w["sl_order_id"] = new_id
            w["sl_px"] = new_px
            w["old_sl_order_id"] = sl_id
            w["breakeven_moved"] = True
            w["risk"] = 0.0
            changed = True
            log(f"保本移位 {w['plan_id']}（{w['inst']}）：浮盈达 1R，现价 {live}，"
                f"新止损触发单 {new_id} 已挂在入场价 {new_px}，撤销旧止损 {sl_id}")
            try:
                self.client.cancel_price_order(sl_id)
                w["old_sl_order_id"] = None
            except Exception as e:
                log(f"保本移位 {w['plan_id']}（{w['inst']}）：撤旧止损 {sl_id} 失败（{e}），"
                    f"旧单留作备份（触发价更松、无害），下轮自动补撤")
        if changed:
            self._save_state()

    def _heartbeat(self, orders):
        """心跳：每 30 分钟一行存活日志（附当前在场单数与待触发条件单数）"""
        now = time.time()
        if now - self._last_beat < 1800:
            return
        self._last_beat = now
        open_n = len(self.state.get("placed", [])) + len(self.state.get("watching", []))
        pend = sum(1 for o in orders
                   if isinstance(o, dict) and o.get("kind") == "conditional"
                   and o.get("id") not in self.state.get("handled", {}))
        log(f"心跳：执行器存活，在场 {open_n} 单，待触发条件单 {pend} 个")

    def cancel_all_open(self):
        """STOP 急停：只撤未成交的普通挂单（placed 里 status=open 的）；
        已成交仓位的 TP/SL 触发单在 Gate 服务器侧继续保护仓位、不撤"""
        for p in list(self.state.get("placed", [])):
            try:
                st = self.client.get_order(p["ordId"])
                if isinstance(st, dict) and st.get("status") == "open":
                    self.client.cancel_order(p["ordId"])
                    log(f"急停撤单 {p['plan_id']}（{p['inst']}）")
            except Exception as e:
                log(f"急停撤单 {p['plan_id']}（{p['inst']}）失败：{e}")


    # ---- 仓库同步：喂单（orders_gate.json）＋版本自更新，双源取序号大者 ----
    def _fetch_text(self, url):
        try:
            req = urllib.request.Request(url)
            req.add_header("User-Agent", BROWSER_UA)
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.read().decode("utf-8")
        except Exception:
            return None

    def _fetch_seq_pair(self, base, orders_name, seq_name):
        """从单个源取一对（orders 原文, 序号, 绑定哈希）：
        哈希校验在原文层面做（sha256(orders 原文字节)）——必须先有
        orders 原文才能验；任一文件拉不到返回 None"""
        otxt = self._fetch_text(f"{base}/{orders_name}")
        if otxt is None:
            return None
        stxt = self._fetch_text(f"{base}/{seq_name}")
        if stxt is None:
            return None
        seq, bind = _parse_feed_seq(stxt)
        return otxt, seq, bind

    def _sync_feed(self):
        self._last_sync = time.time()
        # 拉版本文件：看到更高版本 → 同步执行器代码并自校验重启；
        # 低于本机 max_seen_version 的一律忽略（防降级，OKX 版同口径）
        cur = _ver_tuple(VERSION)
        best_ver, best_vtxt = None, None
        for base in FEED_BASES:
            vtxt = self._fetch_text(f"{base}/executor_version_gate.txt")
            if vtxt is None:
                continue
            vt = _ver_tuple(vtxt)
            if vt is not None and (best_ver is None or vt > best_ver):
                best_ver, best_vtxt = vt, vtxt.strip()
        max_seen = _ver_tuple(self.state.get("max_seen_version", ""))
        if best_ver is not None and (max_seen is None or best_ver > max_seen):
            self.state["max_seen_version"] = best_vtxt
            self._save_state()
            max_seen = best_ver
        if best_ver is not None and cur is not None and best_ver > cur:
            if max_seen is not None and best_ver < max_seen:
                log(f"忽略降级版本 {best_vtxt}（历史最高 {self.state.get('max_seen_version')}）")
            else:
                self._self_update(best_vtxt)
        # 双源各取一对，校验绑定后取序号大者（与 OKX 版同一协议）
        pairs = []
        for base in FEED_BASES:
            pair = self._fetch_seq_pair(base, "orders_gate.json", "feed_seq_gate.txt")
            if pair is None:
                continue
            otxt, seq, bind = pair
            if seq is None:
                continue
            if bind is not None:
                actual = hashlib.sha256(otxt.encode("utf-8")).hexdigest()
                if actual != bind:
                    log(f"喂单序号对哈希不符（{base}）：序号文件绑 {bind[:12]}…，"
                        f"内容实算 {actual[:12]}…，该源整对作废")
                    continue
            pairs.append((seq, otxt, bind is not None))
        if not pairs:
            # v0.1.3（发现 6）：喂单双源全拉不到不许连带跳过指令同步
            # （其内部自有序号对校验），否则平仓指令会被无谓延迟一轮
            self._sync_commands()
            return
        seq, otxt, verified = max(pairs, key=lambda p: p[0])
        cur_seq = self.state.get("feed_seq")
        if cur_seq is not None:
            if seq < cur_seq:
                log(f"忽略回退的喂单序号 {seq}（本机已见 {cur_seq}）")
                self._sync_commands()
                return
            if seq == cur_seq:
                self._sync_commands()
                return
        # seq > cur_seq，或本机还没有序号记录：
        # cur_seq 为 None（首次/旧 state）时，缺序号文件整轮忽略
        if cur_seq is None:
            log("本机尚无 feed_seq_gate 记录：本轮不采纳仓库喂单（防旧单复活），仅记录序号")
            self.state["feed_seq"] = seq
            self._save_state()
            self._sync_commands()
            return
        try:
            data = json.loads(otxt)
            if not isinstance(data, list):
                raise ValueError("orders_gate.json 顶层不是数组")
        except Exception as e:
            log(f"喂单序号 {seq} 内容解析失败：{e}，本轮忽略（序号不前进，下轮重试）")
            self._sync_commands()
            return
        save_json(ORDERS_PATH, data)
        self.state["feed_seq"] = seq
        self._save_state()
        log(f"已同步远程喂单（序号 {seq}，{'哈希已校验' if verified else '旧格式无哈希'}），共 {len(data)} 条计划")
        self._sync_commands()

    def _self_update(self, new_ver):
        """自更新：从喂单仓库拉 gate_executor.py，先 py_compile＋
        --selftest（子进程、临时目录）双重校验，通过才换文件重启"""
        code = None
        for base in FEED_BASES:
            code = self._fetch_text(f"{base}/gate_executor.py")
            if code:
                break
        if not code:
            log(f"自更新失败：拉不到 {new_ver} 的 gate_executor.py，下轮重试")
            return
        if f'VERSION = "{new_ver}"' not in code:
            log(f"自更新中止：下载的代码内 VERSION 与版本文件 {new_ver} 不一致，拒绝替换")
            return
        tmp = SELF_PATH + ".new"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(code)
            py_compile.compile(tmp, doraise=True)
            # 子进程跑新代码自测；env 标记让新进程自测时不真的 execv
            env = dict(os.environ, GATE_EXECUTOR_VALIDATING="1")
            r = subprocess.run([sys.executable, tmp, "--selftest"],
                               capture_output=True, text=True, timeout=120, env=env)
            if r.returncode != 0:
                tail = (r.stdout or "")[-400:] + (r.stderr or "")[-400:]
                log(f"自更新中止：新版 {new_ver} 自测未通过，保留现版 {VERSION}。输出尾部：{tail}")
                os.remove(tmp)
                return
        except Exception as e:
            log(f"自更新中止：新版 {new_ver} 校验失败（{e}），保留现版 {VERSION}")
            try:
                os.remove(tmp)
            except OSError:
                pass
            return
        bak = SELF_PATH + ".bak"
        try:
            if os.path.exists(bak):
                os.remove(bak)
            os.replace(SELF_PATH, bak)
            os.replace(tmp, SELF_PATH)
        except OSError as e:
            # v0.1.4：第二步 replace 失败时 SELF_PATH 已被移成 .bak、
            # 脚本文件缺位（旧实现只记日志称「保留现版」，重启即无
            # 文件可跑）——先把 .bak 回滚回原位再报错
            try:
                if not os.path.exists(SELF_PATH) and os.path.exists(bak):
                    os.replace(bak, SELF_PATH)
            except OSError:
                pass
            log(f"自更新中止：替换文件失败（{e}），已回滚保留现版 {VERSION}")
            return
        log(f"自更新完成：{VERSION} → {new_ver}，重启进程")
        if not self._no_exec:
            os.execv(sys.executable, [sys.executable, SELF_PATH] + sys.argv[1:])

    # ---- 平仓指令通道（commands_gate.json）：主代理经仓库下达平仓，
    # 执行器 1 分钟内执行（市价全平/部分平），id 去重防重复平 ----
    def _sync_commands(self):
        pairs = []
        for base in FEED_BASES:
            pair = self._fetch_seq_pair(base, "commands_gate.json", "commands_seq_gate.txt")
            if pair is None:
                continue
            otxt, seq, bind = pair
            if seq is None:
                continue
            if bind is not None:
                actual = hashlib.sha256(otxt.encode("utf-8")).hexdigest()
                if actual != bind:
                    log(f"指令序号对哈希不符（{base}），该源整对作废")
                    continue
            pairs.append((seq, otxt))
        if not pairs:
            return
        seq, otxt = max(pairs, key=lambda p: p[0])
        cur_seq = self.state.get("commands_seq")
        if cur_seq is not None and seq <= cur_seq:
            return
        try:
            data = json.loads(otxt)
            if not isinstance(data, list):
                raise ValueError("commands_gate.json 顶层不是数组")
        except Exception as e:
            log(f"指令序号 {seq} 内容解析失败：{e}，本轮忽略（序号不前进）")
            return
        if cur_seq is None:
            # 首次见指令文件：只记录序号、不执行存量指令（防旧指令复活）
            self.state["commands_seq"] = seq
            self._save_state()
            log(f"首次记录平仓指令序号 {seq}（存量指令不执行）")
            return
        save_json(COMMANDS_PATH, data)
        self.state["commands_seq"] = seq
        self._save_state()
        log(f"已同步平仓指令（序号 {seq}），共 {len(data)} 条")
        self._process_commands(data)

    # ---- v0.1.2 ntfy 推送通道（快车道；GitHub 轮询保留作备份＋自更新，
    # 且是序号推进与采纳的唯一权威路径） ----
    def _resolve_ntfy_secret(self):
        """推送通道主密钥来源（与 _resolve_github_token 同构）：
        ① config 的 ntfy_secret 字段（有值即用）；② 同目录纯文本文件
        ntfy_secret.txt，整文件 strip——首选路线同 github_token.txt，
        免手改 config.json 写坏 JSON。两处皆空 → 返回 b""（通道关闭）。
        协议里的 master 就是这 32 字符十六进制串本身的 utf-8 字节，
        与 OKX 通道共用同一主密钥（话题靠派生盐隔离）。"""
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
        零请求、返回 False，行为与旧版完全一致。返回是否已启动。"""
        master = self._resolve_ntfy_secret()
        if not master:
            return False
        t = threading.Thread(target=self._ntfy_loop, name="ntfy-sub-gate", daemon=True)
        self._ntfy_thread = t
        t.start()
        log(f"ntfy 推送通道已开启（Gate）：订阅主题 {_ntfy_topic(master)}（密文，GitHub 轮询作备份）")
        return True

    def _maybe_start_ntfy(self):
        """懒加载入口（tick 每轮调用）：订阅线程存活 → 直接返回；线程
        未启/已死 → 至多每 NTFY_RECHECK_SECONDS 秒复查一次密钥来源，
        密钥一出现即拉起线程——用户把 ntfy_secret.txt 复制进本目录后
        无需重启进程即可生效。_ntfy_loop 本身无限重连、理论上不退出，
        已死分支只是兜底。本方法绝不抛异常进主循环。"""
        try:
            t = getattr(self, "_ntfy_thread", None)
            if t is not None and t.is_alive():
                return
            now = time.time()
            if now - getattr(self, "_last_ntfy_check", 0.0) < NTFY_RECHECK_SECONDS:
                return
            self._last_ntfy_check = now
            if t is not None:
                self._ntfy_thread = None  # 线程已死：清掉引用，本轮重新拉起
            self._start_ntfy()
        except Exception as e:
            self._log_throttled("ntfylazy", f"ntfy 懒加载复查出错（下轮重试）：{e}", minutes=30)

    def _ntfy_loop(self):
        """订阅主循环：流断/超时 → 节流记日志、5 秒后重连。ntfy 服务端
        周期发 keep-alive 行保活，urlopen 120 秒超时只在流真死时触发"""
        master = self._resolve_ntfy_secret()
        url = f"{NTFY_BASE}/{_ntfy_topic(master)}/json"
        while True:
            try:
                resp = self._ntfy_open(url)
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
            except Exception as e:
                self._log_throttled("ntfyline", f"ntfy 订阅行处理出错（已跳过）：{e}", minutes=30)

    def _ntfy_handle_message(self, msg_text):
        """单条推送消息：解密验签 → 解析明文 JSON → 按 kind 路由落盘。
        验签不过/明文格式不对/kind 非法一律丢弃（节流日志），不抛异常。
        本话题内 kind=="orders" 指 orders_gate、"commands" 指
        commands_gate（话题已隔离，不会收到 OKX 通道的消息）。"""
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
        if kind not in ("orders", "commands") or not isinstance(data, list):
            self._log_throttled("ntfyfmt", f"ntfy 消息 kind/data 不合法（kind={kind!r}），已丢弃", minutes=30)
            return
        self._ntfy_apply(kind, seq, data)

    def _ntfy_apply(self, kind, seq, data):
        """序号闸＋落盘（与 _sync_feed/_sync_commands 的 state 序号口径
        一致，序号语义与 GitHub 侧同一套）：
        - seq 非合法整数 → 整条丢弃（发布端恒带与 GitHub 通道相同的
          序号，缺序号不采纳——Gate 侧比 OKX 侧更严，不设无序号兼容）；
        - seq ≤ state 已同步序号，或 ≤ 本进程 ntfy 流内已落盘高水位
          （_ntfy_seen）→ 回退/重复/乱序旧消息，整条忽略；
        - state 尚无该 kind 序号（首次）→ 只推进 state 序号、不落盘
          采纳（防存量消息复活，同 GitHub 侧首次只记录口径）；
        - 其余（seq 大于 state 序号与流内高水位）→ 只落本地文件，
          不推进 state 序号：序号推进与内容采纳（哈希绑定校验）统一
          留给主循环 GitHub 同步路径单一裁决，本方法不下单、不执行
          指令。orders 落盘后由 tick 既有路径处理；commands 只落
          COMMANDS_PATH——绝不在订阅线程里执行平仓，执行由主循环
          _sync_commands 同步到同序号时走既有路径、handled_commands
          去重（ntfy 先到只负责让文件提前到位，不改变执行归属）。
        dry_run 只记日志、不落文件、不动 state。落盘与 state 写入
        都在 _ntfy_lock 内串行，tmp 名带 .ntfy 后缀，与主线程
        save_json 的 .tmp 错开，防两线程并发写坏文件。"""
        state_key = "feed_seq" if kind == "orders" else "commands_seq"
        path = ORDERS_PATH if kind == "orders" else COMMANDS_PATH
        label = "orders_gate.json" if kind == "orders" else "commands_gate.json"
        seq_ok = isinstance(seq, int) and not isinstance(seq, bool) and seq >= 0
        if not seq_ok:
            self._log_throttled(f"ntfynoseq:{kind}",
                                f"ntfy {label} 序号缺失/异常（{seq!r}），整条丢弃",
                                minutes=30)
            return
        lock = getattr(self, "_ntfy_lock", None)
        if lock is None:
            lock = self._ntfy_lock = threading.Lock()
        with lock:
            state_seq = self.state.get(state_key)
            seen = getattr(self, "_ntfy_seen", {}).get(kind)
            floor = state_seq
            if seen is not None:
                floor = seen if floor is None else max(floor, seen)
            if floor is not None and seq <= floor:
                self._log_throttled(f"ntfystale:{kind}",
                                    f"ntfy {label} 序号 {seq} 不大于已同步/已落盘 {floor}，已忽略",
                                    minutes=30)
                return
            if self.client.dry_run:
                log(f"演练模式：ntfy 收到 {label}（序号 {seq}，{len(data)} 条），只记日志不落文件")
                return
            if state_seq is None:
                # 首次：只记录序号、不采纳内容（与 GitHub 侧首次口径一致）
                self.state[state_key] = seq
                tmp = STATE_PATH + ".ntfy.tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self.state, f, ensure_ascii=False, indent=1)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, STATE_PATH)
                if getattr(self, "_ntfy_seen", None) is None:
                    self._ntfy_seen = {}
                self._ntfy_seen[kind] = seq
                log(f"ntfy 首次记录 {label} 序号 {seq}（存量不采纳，与 GitHub 侧首次口径一致）")
                return
            txt = json.dumps(data, ensure_ascii=False)
            cur = ""
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    cur = f.read()
            if txt.strip() != cur.strip():
                tmp = path + ".ntfy.tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(txt)
                os.replace(tmp, path)
                log(f"ntfy 已同步最新 {label}（{len(data)} 条，序号 {seq}；序号推进待 GitHub 同步裁决）")
            if getattr(self, "_ntfy_seen", None) is None:
                self._ntfy_seen = {}
            self._ntfy_seen[kind] = seq

    def _process_commands(self, cmds):
        for c in cmds:
            if not isinstance(c, dict):
                continue
            cid = c.get("id")
            if not cid or cid in self.state.get("handled_commands", {}):
                continue
            if self.client.dry_run:
                # v0.1.3（发现 2，与 OKX 版逐字对齐）：演练模式只记
                # 日志、不执行、不落 handled——否则演练跑过的指令会被
                # 误标已处理，关掉演练后真指令永远不再执行
                self._log_throttled("cmddry", f"演练模式：平仓指令 {cid} 不执行、不落状态", minutes=30)
                continue
            if self.state.get("recovered_corrupt"):
                log(f"平仓指令 {cid} 未执行：状态曾损坏（recovered_corrupt），请人工处理")
                return
            try:
                if c.get("action") == "halt":
                    outcome = self._exec_halt_command(c)
                elif c.get("action") == "resume":
                    outcome = self._exec_resume_command(c)
                elif c.get("action") == "cancel":
                    outcome = self._exec_cancel_command(c)
                else:
                    outcome = self._exec_close_command(c)
            except Exception as e:
                # 执行异常：不标已处理，下一份指令文件到达时重试
                self._log_throttled(f"cmd:{cid}", f"平仓指令 {cid} 执行出错：{e}，下轮重试", minutes=5)
                continue
            self.state["handled_commands"][cid] = outcome
            log(f"平仓指令 {cid} 完成：{outcome}")
            self._save_state()

    def _exec_halt_command(self, c):
        """执行一条远程暂停指令（v0.1.8），返回结果码 "halted"。
        指令无 symbol 字段（在 _process_commands 里先于 close/cancel
        分流，不走 _exec_close_command 的 symbol 校验）。语义：置
        state["halted"]=True 并立即落盘（标志落盘为准），随后复用
        cancel_all_open 急停撤单逻辑撤销全部未成交挂单、释放被占
        资金；撤单失败只记日志、不抛异常打断（标志已生效）；进程
        不退出。在场仓位与已挂 TP/SL 触发单、保本移位、快照上报
        照常——与 STOP 文件（撤单＋退出进程、本机人工重启）的区别
        见文件头 v0.1.8 注"""
        self.state["halted"] = True
        self._save_state()
        try:
            self.cancel_all_open()
        except Exception as e:
            log(f"暂停指令 {c['id']}：撤未成交挂单出错（标志已落盘、暂停生效）：{e}")
        log(f"暂停指令 {c['id']}：已暂停（halt），停止新单、未成交挂单已撤")
        return "halted"

    def _exec_resume_command(self, c):
        """执行一条远程恢复指令（v0.1.8），返回结果码 "resumed"：
        清 state["halted"] 并落盘，主循环下一轮起恢复处理新计划
        （halt 期间未标 handled 的计划会被继续处理）"""
        self.state["halted"] = False
        self._save_state()
        log(f"恢复指令 {c['id']}：已恢复（resume），重新接受新单")
        return "resumed"

    def _exec_close_command(self, c):
        """执行一条平仓指令，返回结果码。语义与 OKX 版一致：
        action=close；fraction≥1 全平、0<fraction<1 按比例部分平
        （reduce-only 市价单）；无持仓/参数非法返回 skipped_*"""
        if c.get("action") != "close":
            return "skipped_action"
        sym = c.get("symbol")
        if not sym:
            return "skipped_no_symbol"
        try:
            frac = float(c.get("fraction", 1))
        except (TypeError, ValueError):
            return "skipped_bad_fraction"
        if frac <= 0:
            return "skipped_bad_fraction"
        contract = to_gate_contract(sym)
        rows = self.client.list_positions(contract)
        if not rows:
            return "skipped_no_position"
        mode = self.client.get_account_mode()
        if frac >= 1:
            done = 0
            for p in rows:
                pm = p.get("mode")
                d = ("long" if pm == "dual_long" else
                     "short" if pm == "dual_short" else
                     "long" if int(p.get("size") or 0) > 0 else "short")
                m = "dual" if pm in ("dual_long", "dual_short") else mode
                r = self.client.place_order(
                    self._full_close_body(contract, d, m, _text_for(c["id"])))
                if not isinstance(r, dict) or not r.get("id"):
                    raise RuntimeError(f"全平下单响应异常：{json.dumps(r, ensure_ascii=False)[:160]}")
                done += 1
            return "closed_full"
        # 部分平反查兜底（v0.1.3 发现 1，OKX 版 clOrdId 兜底的 Gate
        # 等价）：部分平不是幂等的——上一轮部分平 POST 响应丢失、指令
        # 没标 handled、本轮重执时若再平一次就会多平。执行前先按
        # text 反查该指令 id 的单：已存在（成交或在挂、非已取消）说明
        # 上一轮其实已经平过，直接标 handled 返回；反查本身失败抛
        # 异常 → 调用方不标 handled、下轮重试（绝不盲平）
        found = self.client.find_order_by_text(contract, _text_for(c["id"]))
        if found is not None and found.get("finish_as") != "cancelled":
            log(f"平仓指令 {c['id']}：text 反查发现该指令的部分平单已存在"
                f"（id={found.get('id')} status={found.get('status')}），不再重复部分平")
            return "closed_partial"
        # 部分平：取张数最大的持仓行，按比例向下取整到整数张
        p = max(rows, key=lambda x: abs(int(x.get("size") or 0)))
        if p.get("mode") in ("dual_long", "dual_short"):
            # v0.1.3（发现 7）：双向模式部分平须 auto_size=close_long/
            # close_short＋目标张数的订单体，reduce_only 体在双向模式
            # 语义不对——本版先跳过并记日志，不许硬平
            log(f"平仓指令 {c['id']}：双向模式部分平暂不支持（持仓行 mode={p.get('mode')}），跳过")
            return "skipped_dual_partial"
        total = abs(int(p.get("size") or 0))
        close_sz = int(round_step(total * frac, 1))
        info = self.client.contract_info(contract)
        min_sz = int(info.get("order_size_min") or 1)
        if close_sz < min_sz:
            return "skipped_sz_too_small"
        sign = 1 if int(p.get("size") or 0) > 0 else -1
        body = {"contract": contract, "size": -sign * close_sz, "price": "0",
                "tif": "ioc", "reduce_only": True, "text": _text_for(c["id"])}
        r = self.client.place_order(body)
        if not isinstance(r, dict) or not r.get("id"):
            raise RuntimeError(f"部分平下单响应异常：{json.dumps(r, ensure_ascii=False)[:160]}")
        return "closed_partial"

    def _exec_cancel_command(self, c):
        """执行一条撤单指令（v0.1.6；v0.1.7 先判状态），返回结果码。
        语义与 OKX 版一致：action=cancel、按 plan_id 撤该计划尚未成交
        的限价入场单、释放被占资金（结构已坏时主代理提前撤，不必等
        4 小时超时）。撤后查订单按 size/left 算已成交量（与
        manage_placed 同口径）：部分成交保留 placed（下一轮
        manage_placed 的 finished 路径转 watching 并补挂 TP/SL），
        零成交摘除。撤单响应非订单对象 → 抛异常（调用方不标
        handled、下轮重试，与 manage_placed 超时撤单同口径）；
        缺 plan_id/无在挂单返回跳过码（幂等）。
        v0.1.7：逐 target 先 get_order 判状态——订单已 finished
        （已成交或已被撤/过期）时 DELETE 必然 HTTP 400 抛异常、指令
        永远标不了 handled，先判可避此竞态（与 OKX v2.0.28 同步）：
        finished 且已成交 >0 → 不撤、保留 placed 待转跟踪（全
        target 皆如此返回 already_finished）；finished 且零成交 →
        不撤、当场摘除；open/状态不明才走真撤路径。撤前查询响应
        非 dict 同样抛异常、下轮重试"""
        plan_id = c.get("plan_id")
        if not plan_id:
            return "skipped_no_plan"
        targets = [p for p in self.state.get("placed", [])
                   if p.get("plan_id") == plan_id]
        if not targets:
            return "cancel_no_pending"
        kept_partial = False
        all_finished_filled = True
        for p in targets:
            st0 = self.client.get_order(p["ordId"])
            if not isinstance(st0, dict):
                raise RuntimeError(f"撤单前订单查询响应异常：{str(st0)[:120]}")
            if st0.get("status") == "finished":
                filled0 = abs(int(st0.get("size") or 0)) \
                    - abs(int(st0.get("left") or 0))
                if filled0 > 0:
                    kept_partial = True
                    log(f"撤单指令 {c['id']}：{plan_id}（{p['inst']}）订单已 "
                        f"finished 且已成交 {filled0} 张，无需撤单，保留 "
                        f"placed 待 manage_placed 转跟踪")
                else:
                    all_finished_filled = False
                    self.state["placed"] = [x for x in self.state["placed"]
                                            if x is not p]
                    log(f"撤单指令 {c['id']}：{plan_id}（{p['inst']}）订单已 "
                        f"finished 且零成交，无需撤单，摘除跟踪")
                continue
            all_finished_filled = False
            cr = self.client.cancel_order(p["ordId"])
            if not isinstance(cr, dict):
                raise RuntimeError(f"撤单响应非订单对象：{str(cr)[:120]}")
            st = self.client.get_order(p["ordId"])
            if not isinstance(st, dict):
                raise RuntimeError(f"撤单后订单查询响应异常：{str(st)[:120]}")
            filled = abs(int(st.get("size") or 0)) - abs(int(st.get("left") or 0))
            if filled > 0:
                kept_partial = True
                log(f"撤单指令 {c['id']}：{plan_id}（{p['inst']}）已部分成交 "
                    f"{filled} 张，保留 placed 待 manage_placed 转跟踪")
            else:
                self.state["placed"] = [x for x in self.state["placed"]
                                        if x is not p]
                log(f"撤单指令 {c['id']}：{plan_id}（{p['inst']}）未成交挂单已撤销，摘除跟踪")
        if all_finished_filled:
            return "already_finished"
        return "cancel_partial_kept" if kept_partial else "cancelled"

    # ---- 账户快照上报：每 5 分钟把余额/持仓/近 20 条平仓历史 PUT 到
    # 仓库 account_snapshot_gate.json（主代理据此对账）；github_token 只
    # 许碰这一个写死路径；失败只记日志节流、绝不进主循环异常 ----
    def _github_token(self):
        t = str(self.cfg.get("github_token") or "").strip()
        if t:
            return t
        try:
            with open(GH_TOKEN_PATH, "r", encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""

    def _collect_snapshot(self):
        acct = self.client.futures_account()
        def _f(v):
            try:
                return float(v) if v not in (None, "") else None
            except (TypeError, ValueError):
                return None
        total_raw = _f(acct.get("total"))
        upl_acct = _f(acct.get("unrealised_pnl"))
        # Gate 的 total 不含未实现盈亏（FuturesAccount 官方注释），权益
        # 口径与 OKX eq 对齐须 total＋unrealised_pnl
        equity = (total_raw + upl_acct) if (total_raw is not None and upl_acct is not None) else None
        balance = {"ccy": "USDT", "total": equity, "available": _f(acct.get("available"))}
        # 计划止损/止盈按（合约，方向）自 watching 状态对位，供巡盘算
        # 距线距离；无计划仓位（补录/手工仓）查不到 → stop/take_profit
        # 填 null。同键多条（双轨分腿）取首条——同仓计划价一致
        plan_by_pos = {}
        for w in self.state.get("watching", []):
            key = (w.get("inst"), w.get("direction"))
            if key not in plan_by_pos:
                stop_v = w.get("stop")
                # v0.1.4：保本移位后真实止损已在入场价（sl_px），快照
                # 若仍报计划原始止损，巡盘按线算的距止损距离会失真
                if w.get("breakeven_moved") and w.get("sl_px"):
                    try:
                        stop_v = float(w["sl_px"])
                    except (TypeError, ValueError):
                        pass
                plan_by_pos[key] = (stop_v, w.get("take_profit"))
        positions = []
        for p in self.client.list_positions():
            sz = int(p.get("size") or 0)
            m = p.get("mode")
            direction = ("long" if m == "dual_long" else
                         "short" if m == "dual_short" else
                         "long" if sz > 0 else "short")
            plan = plan_by_pos.get((p.get("contract"), direction), (None, None))
            positions.append({
                "symbol": from_gate_contract(p.get("contract", "")),
                "inst_id": p.get("contract"),
                "direction": direction,
                "size": abs(sz),
                "avg_px": _f(p.get("entry_price")),
                "upl": _f(p.get("unrealised_pnl")),
                "margin": _f(p.get("margin")),
                "liq_px": _f(p.get("liq_price")),
                "stop": _f(plan[0]),
                "take_profit": _f(plan[1]),
            })
        hist = []
        for h in self.client.position_close(limit=20):
            side = h.get("side")
            # long_price/short_price 语义随 side 翻转：side=long 时
            # long_price＝开仓均价、short_price＝平仓均价，short 时反之
            close_px = _f(h.get("short_price") if side == "long" else h.get("long_price"))
            ts = None
            try:
                t = float(h.get("time") or 0)
                if t > 0:
                    ts = datetime.fromtimestamp(t, _BJ_TZ).strftime("%Y-%m-%d %H:%M:%S")
            except (TypeError, ValueError, OSError):
                ts = None
            hist.append({
                "symbol": from_gate_contract(h.get("contract", "")),
                "inst_id": h.get("contract"),
                "realized_pnl": _f(h.get("pnl")),
                "close_px": close_px,
                "time": ts,
            })
        return {"ts": _bj_now_str(), "executor_version": VERSION,
                "halted": bool(self.state.get("halted")),
                "balance": balance, "positions": positions,
                "recent_history": hist}

    def _upload_snapshot(self, snap):
        token = self._github_token()
        if not token:
            return
        headers = {"Authorization": f"Bearer {token}",
                   "Accept": "application/vnd.github+json",
                   "User-Agent": BROWSER_UA, "Content-Type": "application/json"}
        sha = None
        try:
            req = urllib.request.Request(GH_SNAPSHOT_URL, headers=headers)
            with urllib.request.urlopen(req, timeout=15) as resp:
                sha = json.loads(resp.read().decode("utf-8")).get("sha")
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
        body = {"message": f"gate account snapshot {snap['ts']}",
                "content": base64.b64encode(
                    json.dumps(snap, ensure_ascii=False, indent=1).encode("utf-8")).decode("ascii")}
        if sha:
            body["sha"] = sha
        req = urllib.request.Request(GH_SNAPSHOT_URL, method="PUT",
                                     data=json.dumps(body).encode("utf-8"),
                                     headers=headers)
        with urllib.request.urlopen(req, timeout=20) as resp:
            resp.read()

    def _maybe_upload_snapshot(self):
        if self.client.dry_run:
            return
        if time.time() - self._last_snapshot < SNAPSHOT_SECONDS:
            return
        self._last_snapshot = time.time()
        if not self._github_token():
            return
        try:
            snap = self._collect_snapshot()
            # 防空覆盖：余额读不到（total 为 None）时跳过本轮 PUT
            if snap.get("balance", {}).get("total") is None:
                self._log_throttled("snap", "快照跳过：本轮余额读取为空（total=None），不覆盖仓库快照",
                                    minutes=30)
                return
            self._upload_snapshot(snap)
        except Exception as e:
            self._log_throttled("snap", f"账户快照上报失败：{e}（下个周期重试）", minutes=30)


def snapshot(client):
    """启动时打印账户现状（只读），让人一眼确认连的是哪个账户、什么模式"""
    try:
        acct = client.futures_account()
        mode = client.get_account_mode()
        log(f"账户模式：{mode}（in_dual_mode={acct.get('in_dual_mode')}），"
            f"权益 total={acct.get('total')}（不含未实现盈亏 {acct.get('unrealised_pnl')}），"
            f"可用 {acct.get('available')} USDT")
        rows = client.list_positions()
        if not rows:
            log("当前无持仓")
        for p in rows:
            log(f"持仓 {p.get('contract')} size={p.get('size')} 均价 {p.get('entry_price')} "
                f"未实现盈亏 {p.get('unrealised_pnl')} mode={p.get('mode')}")
    except Exception as e:
        log(f"启动快照失败（密钥或网络问题）：{e}")


def check(cfg):
    """--check：只读校验，不下单"""
    client = GateClient(cfg)
    log("=== Gate 执行器自检 ===")
    log(f"运行模式：{'测试网 demo' if client.demo else '正式网'}；"
        f"dry_run（演练）= {client.dry_run}（演练开着时写操作只打印不发送）")
    if not client.key or not client.secret:
        log("结果：config.json 里 api_key/api_secret 为空，请先填入 Gate 密钥")
        return 1
    try:
        acct = client.futures_account()
        mode = client.get_account_mode()
        log(f"密钥可用 ✓ 账户模式 {mode}，可用余额 {acct.get('available')} USDT，"
            f"权益 total {acct.get('total')} USDT")
        rows = client.list_positions()
        log(f"当前持仓 {len(rows)} 个")
        return 0
    except Exception as e:
        log(f"密钥校验失败：{e}")
        return 1


def main():
    cfg = load_json(CONFIG_PATH, {})
    if "--check" in sys.argv:
        sys.exit(check(cfg))
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    ex = Executor(cfg)
    if "--once" in sys.argv:
        ex.breakeven_enabled = False  # 一次性模式不移位保本（常驻进程统一管）
    snapshot(ex.client)
    log(f"Gate 执行器 v{VERSION} 启动（轮询 {cfg.get('poll_seconds', 5)} 秒，"
        f"喂单同步 {FEED_SYNC_SECONDS} 秒/次；演练模式={ex.client.dry_run}）")
    fails = 0
    while True:
        try:
            ex.tick()
            fails = 0
        except SystemExit:
            raise
        except Exception as e:
            fails += 1
            log(f"主循环异常（连续第 {fails} 次）：{e}")
            if fails >= 30:
                # 连续失败多半是代码/环境层面的系统性问题，自重启换干净进程
                log("连续失败 30 轮，自重启")
                if os.environ.get("GATE_EXECUTOR_VALIDATING") == "1":
                    return
                os.execv(sys.executable, [sys.executable, SELF_PATH] + sys.argv[1:])
        if "--once" in sys.argv:
            break
        time.sleep(float(cfg.get("poll_seconds", 5)))


# ---------------- 离线自测（假传输层，不联网、不下单、不碰真实状态） ----------------

class _FakeGateClient(GateClient):
    """内存版 Gate：request 全走假实现，按官方响应形状返回；
    记录每次调用供断言（顺序、body、次数）"""

    def __init__(self):
        super().__init__({"api_key": "k", "api_secret": "s", "dry_run": False})
        self.calls = []
        self.contracts = {}
        self.orders = {}
        self.price_orders = {}
        self.positions = []
        self.close_rows = []
        self.acct = {"total": "1000", "unrealised_pnl": "0", "available": "1000",
                     "position_mode": "single", "in_dual_mode": False,
                     "currency": "USDT"}
        self.ticker = {}
        self.candles = []
        self.next_oid = 7000
        self.next_poid = 8000
        self.fail_price_order = False
        self.fail_list_price = False  # v0.1.3 自测：GET price_orders 抛错开关（发现 5）

    # -- 测试辅助 --
    def posts(self, substr):
        return [c[3] for c in self.calls if c[0] == "POST" and substr in c[1]]
    def count(self, method, substr):
        return sum(1 for c in self.calls if c[0] == method and substr in c[1])
    def call_index(self, method, substr, pred=None):
        for i, c in enumerate(self.calls):
            if c[0] == method and substr in c[1] and (pred is None or pred(c)):
                return i
        return -1

    def request(self, method, path, query="", body_obj=None, signed=True):
        self.calls.append((method, path, query, body_obj))
        q = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
        # 合约规格
        if method == "GET" and "/contracts/" in path:
            c = path.rsplit("/", 1)[1]
            if c in self.contracts:
                return dict(self.contracts[c])
            raise RuntimeError(f"HTTP 404 GET {path}: contract not found")
        if method == "GET" and path.endswith("/tickers"):
            return [{"last": self.ticker.get(q.get("contract"), "100")}]
        if method == "GET" and path.endswith("/candlesticks"):
            return list(self.candles)
        if method == "GET" and path.endswith("/accounts"):
            return dict(self.acct)
        if method == "GET" and path.endswith("/positions"):
            rows = self.positions
            if q.get("contract"):
                rows = [p for p in rows if p["contract"] == q["contract"]]
            return [dict(p) for p in rows]
        if method == "GET" and "/positions/" in path:
            c = path.rsplit("/", 1)[1]
            for p in self.positions:
                if p["contract"] == c:
                    return dict(p)
            return {"contract": c, "size": 0, "entry_price": "0", "mode": "single"}
        if method == "GET" and path.endswith("/position_close"):
            rows = self.close_rows
            if q.get("contract"):
                rows = [r for r in rows if r["contract"] == q["contract"]]
            return [dict(r) for r in rows]
        if method == "GET" and path.endswith("/orders"):
            rows = [o for o in self.orders.values()
                    if o["contract"] == q.get("contract")]
            if q.get("status") == "open":
                rows = [o for o in rows if o["status"] == "open"]
            elif q.get("status") == "finished":
                rows = [o for o in rows if o["status"] == "finished"]
            return [dict(o) for o in rows]
        if method == "GET" and "/orders/" in path:
            oid = int(path.rsplit("/", 1)[1])
            if oid in self.orders:
                return dict(self.orders[oid])
            raise RuntimeError(f"HTTP 404 GET {path}: order not found")
        if method == "GET" and path.endswith("/price_orders"):
            if getattr(self, "fail_list_price", False):
                raise RuntimeError("HTTP 500 GET /futures/usdt/price_orders: boom")
            rows = list(self.price_orders.values())
            if q.get("contract"):
                rows = [o for o in rows
                        if (o.get("initial") or {}).get("contract") == q["contract"]]
            return [dict(o) for o in rows]
        if method == "POST" and path.endswith("/leverage"):
            return {}
        if method == "POST" and path.endswith("/orders"):
            b = body_obj or {}
            self.next_oid += 1
            fill = self.ticker.get(b.get("contract"), "100")
            o = {"id": self.next_oid, "contract": b.get("contract"),
                 "size": b.get("size"), "price": b.get("price", "0"),
                 "status": "finished", "finish_as": "filled",
                 "fill_price": fill, "left": 0, "text": b.get("text", "")}
            self.orders[o["id"]] = o
            self._apply_fill(b, fill)
            return dict(o)
        if method == "DELETE" and "/orders/" in path:
            oid = int(path.rsplit("/", 1)[1])
            if oid in self.orders:
                self.orders[oid]["status"] = "finished"
                self.orders[oid]["finish_as"] = "cancelled"
                return dict(self.orders[oid])
            raise RuntimeError(f"HTTP 404 DELETE {path}")
        if method == "POST" and path.endswith("/price_orders"):
            if self.fail_price_order:
                raise RuntimeError("HTTP 400 POST /futures/usdt/price_orders: bad trigger")
            self.next_poid += 1
            po = {"id": self.next_poid, "status": "open",
                  "order_type": (body_obj or {}).get("order_type"),
                  "trigger": dict((body_obj or {}).get("trigger") or {}),
                  "initial": dict((body_obj or {}).get("initial") or {})}
            self.price_orders[po["id"]] = po
            return {"id": po["id"], "status": "open"}
        if method == "DELETE" and "/price_orders/" in path:
            oid = int(path.rsplit("/", 1)[1])
            self.price_orders.pop(oid, None)
            return {}
        raise RuntimeError(f"Fake 未实现的请求：{method} {path}")

    def _apply_fill(self, b, fill):
        contract = b.get("contract")
        if b.get("close") or b.get("auto_size"):
            self.positions = [p for p in self.positions if p["contract"] != contract]
            return
        sz = int(b.get("size") or 0)
        if b.get("reduce_only"):
            for p in self.positions:
                if p["contract"] == contract:
                    # sz 是带符号下单张数：平多为负、平空为正，直接相加
                    p["size"] = int(p["size"]) + sz
                    if int(p["size"]) == 0:
                        self.positions.remove(p)
                    return
            return
        for p in self.positions:
            if p["contract"] == contract:
                p["size"] = int(p["size"]) + sz
                return
        self.positions.append({"contract": contract, "size": sz,
                                "entry_price": fill, "mode": "single",
                                "margin": "0", "unrealised_pnl": "0",
                                "liq_price": "0"})


def _cinfo(fake, contract, quanto="1", tick="0.1", min_sz=1):
    fake.contracts[contract] = {
        "name": contract, "quanto_multiplier": quanto,
        "order_price_round": tick, "order_size_min": min_sz,
        "order_size_max": 0, "status": "trading",
        "leverage_min": "1", "leverage_max": "100"}


def _mk_exec(fake):
    ex = Executor.__new__(Executor)
    ex.cfg = {}
    ex.client = fake
    ex.state = {"handled": {}, "placed": [], "watching": [],
                "handled_commands": {},
                "day": datetime.now().strftime("%Y-%m-%d"),
                "day_realized_loss": 0.0, "day_maxloss": 0.0}
    ex._throttle = {}
    ex._last_beat = 0.0
    ex._last_sync = 0.0
    ex._last_snapshot = 0.0
    ex._ntfy_thread = None
    ex._ntfy_lock = threading.Lock()
    ex._last_ntfy_check = 0.0
    ex._ntfy_seen = {}
    ex._no_exec = True
    ex.breakeven_enabled = True
    return ex


def _plan(**kw):
    p = {"id": "T1", "symbol": "AAAUSDT", "direction": "long",
         "entry": 100.0, "stop": 95.0, "take_profit": 110.0,
         "margin_usdt": 50, "leverage": 5, "market": True}
    p.update(kw)
    return p


def _selftest_inner():
    results = []

    def T(name, fn):
        try:
            fn()
            results.append((name, True, ""))
        except Exception as e:
            results.append((name, False, f"{type(e).__name__}: {e}"))

    # 1) 签名：空 body 的 SHA512 必须是官方常量；签名串拼法逐字复核
    def t_sign():
        assert hashlib.sha512(b"").hexdigest() == (
            "cf83e1357eefb8bdf1542850d66d8007d620e4050b5715dc83f4a921d36ce9ce"
            "47d0d13c5d85f2b0ff8318d2877eec2f63b931bd47417a81a538327af927da3e")
        c = GateClient({"api_key": "K", "api_secret": "S"})
        got = c._sign("GET", "/futures/usdt/accounts", "", "", "1700000000")
        raw = ("GET\n/api/v4/futures/usdt/accounts\n\n"
               + hashlib.sha512(b"").hexdigest() + "\n1700000000")
        exp = hmac.new(b"S", raw.encode(), hashlib.sha512).hexdigest()
        assert got == exp and len(got) == 128
    T("签名 HMAC-SHA512 拼串与空 body 常量", t_sign)

    # 2) 标的/text/价格格式化
    def t_fmt():
        assert to_gate_contract("RIVERUSDT") == "RIVER_USDT"
        assert to_gate_contract("SOL-USDT") == "SOL_USDT"
        assert from_gate_contract("RIVER_USDT") == "RIVERUSDT"
        t = _text_for("ADHOC-1202-RIVER")
        assert t.startswith("t-") and len(t) - 2 <= 28
        assert len(_text_for("A" * 40)) == 30
        assert fmt_px(0.65049, 0.0001) == "0.6504"
        assert fmt_px(100, 0.1) == "100.0"
    T("标的转换/text 规则/价格取整", t_fmt)

    # 3) 市价多单全链：下单 body、先 SL 后 TP、placed 落盘字段
    def t_long():
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        fake.ticker["AAA_USDT"] = "100"
        ex = _mk_exec(fake)
        assert ex.place_plan(_plan()) is True
        ob = fake.posts("/orders")
        assert len(ob) == 1 and ob[0]["size"] == 2 and ob[0]["price"] == "0" \
            and ob[0]["tif"] == "ioc" and ob[0]["text"] == "t-T1", ob
        pos = fake.posts("/price_orders")
        assert len(pos) == 2, pos
        assert pos[0]["trigger"]["price"] == "95.0" and pos[0]["trigger"]["rule"] == 2 \
            and pos[0]["order_type"] == "close-long-position", pos[0]
        assert pos[0]["initial"]["close"] is True and pos[0]["initial"]["size"] == 0
        assert pos[1]["trigger"]["price"] == "110.0" and pos[1]["trigger"]["rule"] == 1
        p = ex.state["placed"][0]
        assert p["sl_order_id"] and p["tp_order_id"] and p["entry"] == 100.0
        assert ex.state["handled"]["T1"] == "placed"
        assert fake.positions and int(fake.positions[0]["size"]) == 2
    T("市价多单：下单＋先止损后止盈＋落盘", t_long)

    # 4) 市价空单镜像：负张数、SL rule=1、TP rule=2
    def t_short():
        fake = _FakeGateClient(); _cinfo(fake, "BBB_USDT")
        fake.ticker["BBB_USDT"] = "50"
        ex = _mk_exec(fake)
        assert ex.place_plan(_plan(id="T2", symbol="BBBUSDT", direction="short",
                                   entry=50.0, stop=52.5, take_profit=45.0)) is True
        ob = fake.posts("/orders")
        assert ob[0]["size"] == -5, ob
        pos = fake.posts("/price_orders")
        assert pos[0]["trigger"]["price"] == "52.5" and pos[0]["trigger"]["rule"] == 1 \
            and pos[0]["order_type"] == "close-short-position"
        assert pos[1]["trigger"]["price"] == "45.0" and pos[1]["trigger"]["rule"] == 2
    T("市价空单：负张数与触发规则镜像", t_short)

    # 5) _policy_skip 口径（v0.1.5 双模式）
    def t_policy():
        ex = _mk_exec(_FakeGateClient())
        assert ex._policy_skip({"kind": "conditional", "market": True})
        assert ex._policy_skip({"market": False})
        assert ex._policy_skip({"market": True}) is None
        assert ex._policy_skip({"limit": True}) is None
        assert ex._policy_skip({"kind": "conditional", "limit": True})
    T("policy 条件单硬拦、市价/限价放行、无标记拦截", t_policy)

    # 6) 余额不足：抛 InsufficientBalance 且零下单 POST
    def t_bal():
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        fake.acct["available"] = "10"
        ex = _mk_exec(fake)
        try:
            ex.place_plan(_plan())
            raise AssertionError("应抛 InsufficientBalance")
        except InsufficientBalance:
            pass
        assert fake.count("POST", "/orders") == 0
    T("余额不足预检拦截、零下单", t_bal)

    # 7) 预算占满 → BudgetWait（不标已处理）
    def t_budget():
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        ex = _mk_exec(fake)
        ex.state["day_realized_loss"] = float(WORKING_DAILY_BUDGET_USDT)
        try:
            ex.place_plan(_plan())
            raise AssertionError("应抛 BudgetWait")
        except BudgetWait:
            pass
        assert "T1" not in ex.state["handled"]
    T("预算占满抛 BudgetWait", t_budget)

    # 8) 价格序关系错误 → SkipPlan（多空各一）
    def t_order_chk():
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        ex = _mk_exec(fake)
        for kw in ({"stop": 105.0},):
            try:
                ex.place_plan(_plan(**kw))
                raise AssertionError("多单序关系应拦")
            except SkipPlan:
                pass
        try:
            ex.place_plan(_plan(id="T3", direction="short", entry=100.0,
                                stop=105.0, take_profit=110.0))
            raise AssertionError("空单序关系应拦")
        except SkipPlan:
            pass
    T("价格序关系校验 SkipPlan", t_order_chk)

    # 9) text 反查收编：单已存在不重复下单、补 TP/SL 后记 placed
    def t_adopt():
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        fake.orders[4242] = {"id": 4242, "contract": "AAA_USDT", "size": 2,
                             "price": "0", "status": "finished",
                             "finish_as": "filled", "fill_price": "99.5",
                             "left": 0, "text": "t-T9"}
        fake.positions.append({"contract": "AAA_USDT", "size": 2,
                               "entry_price": "99.5", "mode": "single",
                               "margin": "0", "unrealised_pnl": "0",
                               "liq_price": "0"})
        ex = _mk_exec(fake)
        assert ex.place_plan(_plan(id="T9")) is True
        assert fake.count("POST", "/orders") == 0, fake.calls
        assert ex.state["placed"][0]["ordId"] == 4242
        assert len(fake.posts("/price_orders")) == 2
    T("text 反查收编不重复下单", t_adopt)

    # 10) 条件单触发判定（最近已收盘 15m 线）
    def t_trigger():
        fake = _FakeGateClient()
        fake.candles = [{"c": "96"}, {"c": "94"}, {"c": "93"},
                        {"c": "90"}, {"c": "99"}]
        ex = _mk_exec(fake)
        o = {"id": "TC", "symbol": "AAAUSDT", "direction": "short",
             "trigger_price": 95.0}
        assert ex.trigger_hit(o) is True   # 倒数第二根收 90 < 95
        fake.candles[-2] = {"c": "96"}
        assert ex.trigger_hit(o) is False
    T("条件单 15m 收盘触发判定", t_trigger)

    # 11) v0.1.5 限价挂单全链：GTC 挂单（placed 无 TP/SL）→ 成交 finished
    # 后 manage_placed 补挂 TP/SL 并转 watching
    def t_limit():
        class FakeLimit(_FakeGateClient):
            def request(self, method, path, query="", body_obj=None, signed=True):
                if method == "POST" and path.endswith("/orders") \
                        and (body_obj or {}).get("tif") == "gtc":
                    self.calls.append((method, path, query, body_obj))
                    self.next_oid += 1
                    o = {"id": self.next_oid, "contract": body_obj.get("contract"),
                         "size": body_obj.get("size"), "price": body_obj.get("price", "0"),
                         "status": "open", "finish_as": "", "fill_price": "0",
                         "left": body_obj.get("size"), "text": body_obj.get("text", "")}
                    self.orders[o["id"]] = o
                    return dict(o)
                return super().request(method, path, query, body_obj, signed)
        fake = FakeLimit(); _cinfo(fake, "AAA_USDT")
        fake.ticker["AAA_USDT"] = "100"
        ex = _mk_exec(fake)
        assert ex.place_plan(_plan(id="TL1", market=False, limit=True,
                                   entry=95.0, stop=90.0,
                                   take_profit=105.0)) is True
        ob = fake.posts("/orders")
        assert len(ob) == 1 and ob[0]["tif"] == "gtc" and ob[0]["price"] == "95.0", ob
        assert fake.posts("/price_orders") == [], "挂单未成交时不许先挂 TP/SL"
        p = ex.state["placed"][0]
        assert p["sl_order_id"] is None and p["tp_order_id"] is None
        # 模拟成交：订单 finished、仓位出现
        oid = p["ordId"]
        fake.orders[oid].update({"status": "finished", "finish_as": "filled",
                                 "fill_price": "95.0", "left": 0})
        fake._apply_fill({"contract": "AAA_USDT",
                          "size": fake.orders[oid]["size"]}, "95.0")
        ex.manage_placed()
        assert ex.state["placed"] == [], ex.state["placed"]
        assert len(ex.state["watching"]) == 1, ex.state["watching"]
        pos = fake.posts("/price_orders")
        assert len(pos) == 2, pos  # 成交后补挂 SL+TP
        w = ex.state["watching"][0]
        assert w["sl_order_id"] and w["tp_order_id"]
    T("限价挂单：GTC 挂单→成交后补挂止盈止损转跟踪", t_limit)
    return results, T



def _selftest_inner2():
    results = []

    def T(name, fn):
        try:
            fn()
            results.append((name, True, ""))
        except Exception as e:
            results.append((name, False, f"{type(e).__name__}: {e}"))

    def _pos(contract="AAA_USDT", size=3):
        return {"contract": contract, "size": size, "entry_price": "100",
                "mode": "single", "margin": "15", "unrealised_pnl": "0",
                "liq_price": "50"}

    # 11) 喂单序号对：哈希不符整对作废、对了才前进、回退忽略
    def t_seq():
        ex = _mk_exec(_FakeGateClient())
        ex.state["feed_seq"] = 3
        holder = {"seq": "5:" + "0" * 64}
        def ft(url):
            if url.endswith("orders_gate.json"):
                return "[]"
            if url.endswith("feed_seq_gate.txt"):
                return holder["seq"]
            return None
        ex._fetch_text = ft
        ex._sync_feed()
        assert ex.state["feed_seq"] == 3, "哈希不符应整对作废"
        holder["seq"] = "5:" + hashlib.sha256(b"[]").hexdigest()
        ex._sync_feed()
        assert ex.state["feed_seq"] == 5
        assert load_json(ORDERS_PATH, None) == []
        holder["seq"] = "4:" + hashlib.sha256(b"[]").hexdigest()
        ex._sync_feed()
        assert ex.state["feed_seq"] == 5, "序号回退应忽略"
    T("喂单序号绑定/取大/回退忽略", t_seq)

    # 12) 指令序号首次见：只记录不执行存量
    def t_cmdseq():
        ex = _mk_exec(_FakeGateClient())
        h = hashlib.sha256(b"[]").hexdigest()
        def ft(url):
            if url.endswith("commands_gate.json"):
                return "[]"
            if url.endswith("commands_seq_gate.txt"):
                return f"2:{h}"
            return None
        ex._fetch_text = ft
        ex._sync_commands()
        assert ex.state["commands_seq"] == 2
        assert ex.state["handled_commands"] == {}
    T("指令序号首次只记录不执行", t_cmdseq)

    # 13) 平仓指令：全平/部分平/无持仓/坏参数
    def t_close():
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        ex = _mk_exec(fake)
        assert ex._exec_close_command({"id": "C0", "action": "hold",
                                       "symbol": "AAAUSDT"}) == "skipped_action"
        assert ex._exec_close_command({"id": "C0", "action": "close",
                                       "symbol": "AAAUSDT",
                                       "fraction": "x"}) == "skipped_bad_fraction"
        assert ex._exec_close_command({"id": "C0", "action": "close",
                                       "symbol": "ZZZUSDT"}) == "skipped_no_position"
        fake.positions.append(_pos(size=3))
        assert ex._exec_close_command({"id": "C1", "action": "close",
                                       "symbol": "AAAUSDT",
                                       "fraction": 1}) == "closed_full"
        ob = fake.posts("/orders")[-1]
        assert ob["close"] is True and ob["size"] == 0, ob
        assert not fake.positions
        fake.positions.append(_pos(size=10))
        assert ex._exec_close_command({"id": "C2", "action": "close",
                                       "symbol": "AAAUSDT",
                                       "fraction": 0.5}) == "closed_partial"
        ob = fake.posts("/orders")[-1]
        assert ob["size"] == -5 and ob["reduce_only"] is True, ob
        assert int(fake.positions[0]["size"]) == 5
    T("平仓指令全平/部分平/跳过口径", t_close)

    # 13b) v0.1.6 cancel 撤单指令：零成交摘除/未知计划/部分成交保留/响应异常
    def t_cancel():
        class FakeGtc(_FakeGateClient):
            def request(self, method, path, query="", body_obj=None, signed=True):
                if method == "POST" and path.endswith("/orders") \
                        and (body_obj or {}).get("tif") == "gtc":
                    self.calls.append((method, path, query, body_obj))
                    self.next_oid += 1
                    o = {"id": self.next_oid, "contract": body_obj.get("contract"),
                         "size": body_obj.get("size"), "price": body_obj.get("price", "0"),
                         "status": "open", "finish_as": "", "fill_price": "0",
                         "left": body_obj.get("size"), "text": body_obj.get("text", "")}
                    self.orders[o["id"]] = o
                    return dict(o)
                return super().request(method, path, query, body_obj, signed)
        # (a) open 的限价在挂单（零成交）：cancel → 条目摘除、outcome cancelled
        fake = FakeGtc(); _cinfo(fake, "AAA_USDT")
        fake.ticker["AAA_USDT"] = "100"
        ex = _mk_exec(fake)
        assert ex.place_plan(_plan(id="TX1", market=False, limit=True,
                                   entry=95.0, stop=90.0,
                                   take_profit=105.0)) is True
        assert len(ex.state["placed"]) == 1
        assert ex._exec_cancel_command({"id": "CX1", "action": "cancel",
                                        "plan_id": "TX1",
                                        "symbol": "AAAUSDT"}) == "cancelled"
        assert ex.state["placed"] == [], ex.state["placed"]
        assert fake.count("DELETE", "/orders/") == 1
        # (b) 未知 plan → cancel_no_pending；缺 plan_id → skipped_no_plan
        assert ex._exec_cancel_command({"id": "CX2", "action": "cancel",
                                        "plan_id": "NOPE",
                                        "symbol": "AAAUSDT"}) == "cancel_no_pending"
        assert ex._exec_cancel_command({"id": "CX3", "action": "cancel",
                                        "symbol": "AAAUSDT"}) == "skipped_no_plan"
        # (c) 部分成交（left<size）：条目保留、outcome cancel_partial_kept
        fake2 = FakeGtc(); _cinfo(fake2, "AAA_USDT")
        fake2.ticker["AAA_USDT"] = "100"
        ex2 = _mk_exec(fake2)
        assert ex2.place_plan(_plan(id="TX2", market=False, limit=True,
                                    entry=95.0, stop=90.0,
                                    take_profit=105.0)) is True
        p2 = ex2.state["placed"][0]
        _sz = abs(int(fake2.orders[p2["ordId"]]["size"]))
        assert _sz >= 2
        fake2.orders[p2["ordId"]]["left"] = _sz - 1  # 已成交 1 张
        assert ex2._exec_cancel_command({"id": "CX4", "action": "cancel",
                                         "plan_id": "TX2",
                                         "symbol": "AAAUSDT"}) == "cancel_partial_kept"
        assert len(ex2.state["placed"]) == 1, "部分成交条目须保留跟踪"
        # (d) cancel 返回非 dict → 异常；经 _process_commands 不标 handled、条目保留
        class FakeBadCancel(_FakeGateClient):
            def request(self, method, path, query="", body_obj=None, signed=True):
                if method == "DELETE" and "/orders/" in path:
                    self.calls.append((method, path, query, body_obj))
                    return ["not-a-dict"]
                return super().request(method, path, query, body_obj, signed)
        fake3 = FakeBadCancel(); _cinfo(fake3, "AAA_USDT")
        ex3 = _mk_exec(fake3)
        ex3.state["placed"] = [{"plan_id": "TX3", "inst": "AAA_USDT",
                                "ordId": 777001, "placed_at": 0,
                                "timeout_hours": 4}]
        try:
            ex3._exec_cancel_command({"id": "CX5", "action": "cancel",
                                      "plan_id": "TX3", "symbol": "AAAUSDT"})
            raise AssertionError("cancel 响应非 dict 应抛异常")
        except RuntimeError:
            pass
        ex3._process_commands([{"id": "CX5", "action": "cancel",
                                "plan_id": "TX3", "symbol": "AAAUSDT"}])
        assert "CX5" not in ex3.state["handled_commands"], \
            ex3.state["handled_commands"]
        assert len(ex3.state["placed"]) == 1
    T("v0.1.6 撤单指令 cancelled/保留/跳过/异常", t_cancel)

    # 13c) v0.1.7 cancel 竞态：订单已 finished 时不强撤（DELETE 必 400）
    def t_cancel_finished():
        class FakeGtc2(_FakeGateClient):
            def request(self, method, path, query="", body_obj=None, signed=True):
                if method == "POST" and path.endswith("/orders") \
                        and (body_obj or {}).get("tif") == "gtc":
                    self.calls.append((method, path, query, body_obj))
                    self.next_oid += 1
                    o = {"id": self.next_oid, "contract": body_obj.get("contract"),
                         "size": body_obj.get("size"), "price": body_obj.get("price", "0"),
                         "status": "open", "finish_as": "", "fill_price": "0",
                         "left": body_obj.get("size"), "text": body_obj.get("text", "")}
                    self.orders[o["id"]] = o
                    return dict(o)
                return super().request(method, path, query, body_obj, signed)
        # (h) finished/filled（已成交 >0）：不调 DELETE、already_finished、条目保留
        fake = FakeGtc2(); _cinfo(fake, "AAA_USDT")
        fake.ticker["AAA_USDT"] = "100"
        ex = _mk_exec(fake)
        assert ex.place_plan(_plan(id="TX6", market=False, limit=True,
                                   entry=95.0, stop=90.0,
                                   take_profit=105.0)) is True
        p = ex.state["placed"][0]
        o = fake.orders[p["ordId"]]
        _sz = abs(int(o["size"]))
        assert _sz >= 2
        o["status"] = "finished"; o["finish_as"] = "filled"
        o["left"] = _sz - 1  # 已成交 1 张
        ex._process_commands([{"id": "CX6", "action": "cancel",
                               "plan_id": "TX6", "symbol": "AAAUSDT"}])
        assert ex.state["handled_commands"].get("CX6") == "already_finished", \
            ex.state["handled_commands"]
        assert fake.count("DELETE", "/orders/") == 0, "已 finished 不得强撤"
        assert len(ex.state["placed"]) == 1, "已成交条目须保留待转跟踪"
        # (i) finished/cancelled 且零成交：不调 DELETE、cancelled、条目摘除
        fake2 = FakeGtc2(); _cinfo(fake2, "AAA_USDT")
        fake2.ticker["AAA_USDT"] = "100"
        ex2 = _mk_exec(fake2)
        assert ex2.place_plan(_plan(id="TX7", market=False, limit=True,
                                    entry=95.0, stop=90.0,
                                    take_profit=105.0)) is True
        p2 = ex2.state["placed"][0]
        o2 = fake2.orders[p2["ordId"]]
        o2["status"] = "finished"; o2["finish_as"] = "cancelled"
        # left 保持 == size → 已成交 0
        assert ex2._exec_cancel_command({"id": "CX7", "action": "cancel",
                                         "plan_id": "TX7",
                                         "symbol": "AAAUSDT"}) == "cancelled"
        assert fake2.count("DELETE", "/orders/") == 0, "已 finished 不得强撤"
        assert ex2.state["placed"] == [], ex2.state["placed"]
    T("v0.1.7 撤单已 finished 不强撤（filled 保留/cancelled 摘除）",
      t_cancel_finished)

    # 14) 保本移位：先建新止损、后撤旧止损；建失败旧单不动
    def t_be():
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        fake.ticker["AAA_USDT"] = "100"
        ex = _mk_exec(fake)
        assert ex.place_plan(_plan()) is True
        ex.manage_placed()
        assert len(ex.state["watching"]) == 1
        old_sl = ex.state["watching"][0]["sl_order_id"]
        fake.ticker["AAA_USDT"] = "105"  # 浮盈恰达 1R（100→95 距离 5）
        ex.manage_breakeven()
        w = ex.state["watching"][0]
        assert w.get("breakeven_moved") is True and w["risk"] == 0.0
        assert old_sl not in fake.price_orders, "旧止损应已撤销"
        i_new = fake.call_index("POST", "/price_orders",
                                lambda c: (c[3] or {}).get("trigger", {}).get("price") == "100.0")
        i_del = fake.call_index("DELETE", f"/price_orders/{old_sl}")
        assert 0 <= i_new < i_del, (i_new, i_del)
        # 建新失败：旧止损原样保留、不置 breakeven_moved
        fake2 = _FakeGateClient(); _cinfo(fake2, "AAA_USDT")
        fake2.ticker["AAA_USDT"] = "100"
        ex2 = _mk_exec(fake2)
        assert ex2.place_plan(_plan()) is True
        ex2.manage_placed()
        old2 = ex2.state["watching"][0]["sl_order_id"]
        fake2.fail_price_order = True
        fake2.ticker["AAA_USDT"] = "106"
        ex2.manage_breakeven()
        w2 = ex2.state["watching"][0]
        assert not w2.get("breakeven_moved") and old2 in fake2.price_orders
    T("保本移位先建后撤/失败保旧单", t_be)

    # 15) reconcile：同组两条只结算一次、亏损进 day_realized_loss
    def t_rec():
        fake = _FakeGateClient()
        ex = _mk_exec(fake)
        now = time.time()
        for pid in ("W1", "W2"):
            ex.state["watching"].append(
                {"plan_id": pid, "inst": "AAA_USDT", "pos_side": "net",
                 "risk": 12.5, "watch_since": now})
        fake.close_rows.append({"contract": "AAA_USDT", "time": now,
                                "pnl": "-3.5", "side": "long",
                                "long_price": "100", "short_price": "98"})
        ex.reconcile_positions()
        assert ex.state["watching"] == []
        assert abs(ex.state["day_realized_loss"] - 3.5) < 1e-9, \
            ex.state["day_realized_loss"]
    T("对账了结同组只计一次", t_rec)

    # 16) 快照组装：权益＝total＋未实现盈亏；空余额不 PUT
    def t_snap():
        fake = _FakeGateClient()
        fake.acct.update({"total": "1000", "unrealised_pnl": "25.5",
                          "available": "900"})
        fake.positions.append(_pos(size=2))
        fake.close_rows.append({"contract": "AAA_USDT", "time": time.time(),
                                "pnl": "5.25", "side": "long",
                                "long_price": "100", "short_price": "99.5"})
        ex = _mk_exec(fake)
        snap = ex._collect_snapshot()
        assert snap["balance"]["total"] == 1025.5, snap["balance"]
        assert snap["positions"][0]["symbol"] == "AAAUSDT"
        assert snap["recent_history"][0]["close_px"] == 99.5
        fake.acct["total"] = ""
        ex.cfg = {"github_token": "tok"}
        ex._last_snapshot = 0.0
        def boom(s):
            raise AssertionError("空余额不应 PUT")
        ex._upload_snapshot = boom
        ex._maybe_upload_snapshot()  # 不抛错即通过（守卫拦截）
    T("快照组装与空余额守卫", t_snap)

    # 17) 真客户端：GET 重试 3 次、POST 绝不重试、dry_run 不触网
    def t_retry():
        orig_open, orig_sleep = urllib.request.urlopen, time.sleep
        calls = {"n": 0}
        class Resp:
            def __init__(s, p):
                s.p = p
            def read(s):
                return s.p
            def __enter__(s):
                return s
            def __exit__(s, *a):
                return False
        def flaky(req, timeout=20):
            calls["n"] += 1
            if calls["n"] < 3:
                raise urllib.error.URLError("boom")
            return Resp(b'{"available": "5", "total": "5"}')
        try:
            time.sleep = lambda s: None
            urllib.request.urlopen = flaky
            c = GateClient({"api_key": "K", "api_secret": "S", "dry_run": False})
            acct = c.futures_account()
            assert acct["available"] == "5" and calls["n"] == 3, calls
            calls["n"] = 0
            def always_fail(req, timeout=20):
                calls["n"] += 1
                raise urllib.error.URLError("boom")
            urllib.request.urlopen = always_fail
            try:
                c.place_order({"contract": "AAA_USDT", "size": 1,
                               "price": "0", "tif": "ioc"})
                raise AssertionError("POST 应抛错")
            except RuntimeError:
                pass
            assert calls["n"] == 1, calls
            def no_net(req, timeout=20):
                raise AssertionError("dry_run 不应触网")
            urllib.request.urlopen = no_net
            cd = GateClient({"api_key": "K", "api_secret": "S", "dry_run": True})
            r = cd.place_order({"contract": "AAA_USDT", "size": 1,
                                "price": "0", "tif": "ioc", "text": "t-x"})
            assert r["id"] == 990000001
            r2 = cd.create_price_order({"initial": {}, "trigger": {}})
            assert r2["id"] == 990000002
        finally:
            urllib.request.urlopen = orig_open
            time.sleep = orig_sleep
    T("GET 重试/POST 不重试/dry_run 不触网", t_retry)

    # 18) 全链一例：喂单文件→tick 下单→成交转 watching→快照→平仓指令→对账了结
    def t_chain():
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        fake.ticker["AAA_USDT"] = "100"
        ex = _mk_exec(fake)
        ex._fetch_text = lambda url: None
        save_json(ORDERS_PATH, [_plan()])
        ex.tick()
        # tick 同轮内 manage_placed 已把成交单转入 watching（与 OKX 版同）
        assert len(ex.state["placed"]) + len(ex.state["watching"]) == 1, ex.state
        ex.tick()
        assert len(ex.state["watching"]) == 1, ex.state
        snap = ex._collect_snapshot()
        assert snap["balance"]["total"] == 1000.0
        fake.close_rows.append({"contract": "AAA_USDT", "time": time.time(),
                                "pnl": "12.0", "side": "long",
                                "long_price": "100", "short_price": "106"})
        ex._process_commands([{"id": "CX1", "action": "close",
                               "symbol": "AAAUSDT", "fraction": 1}])
        assert ex.state["handled_commands"]["CX1"] == "closed_full"
        assert not fake.positions
        ex.tick()
        assert ex.state["watching"] == []
        assert ex.state["day_realized_loss"] == 0.0  # 盈利单不进亏损累计
    T("全链：喂单→下单→TP/SL→快照→平仓→了结", t_chain)

    # 19) 止盈补挂：watching 仓位的 TP 触发单缺失 → 按计划价补挂并回填 id
    def t_tp_rehang():
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        fake.ticker["AAA_USDT"] = "100"
        ex = _mk_exec(fake)
        assert ex.place_plan(_plan()) is True
        ex.manage_placed()
        assert len(ex.state["watching"]) == 1
        tp_id = ex.state["watching"][0]["tp_order_id"]
        fake.price_orders.pop(tp_id)  # 模拟 TP 单被外部撤销
        n0 = fake.count("POST", "/price_orders")
        ex.manage_tp_orders()
        assert fake.count("POST", "/price_orders") == n0 + 1, fake.calls
        tps = [po for po in fake.price_orders.values()
               if (po.get("trigger") or {}).get("price") == "110.0"
               and (po.get("trigger") or {}).get("rule") == 1
               and po.get("order_type") == "close-long-position"]
        assert len(tps) == 1, fake.price_orders
        assert ex.state["watching"][0]["tp_order_id"] == tps[0]["id"]
        # 补挂失败（接口报错）：只记日志不抛错、tp_order_id 保持缺失待重试
        fake.price_orders.pop(tps[0]["id"])
        fake.fail_price_order = True
        ex.manage_tp_orders()
        assert ex.state["watching"][0]["tp_order_id"] == tps[0]["id"]
    T("止盈缺失按计划价补挂/失败下轮重试", t_tp_rehang)

    # 20) 止盈在挂：连续两轮核对零新增 POST（不重复补挂）
    def t_tp_present():
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        fake.ticker["AAA_USDT"] = "100"
        ex = _mk_exec(fake)
        assert ex.place_plan(_plan()) is True
        ex.manage_placed()
        n0 = fake.count("POST", "/price_orders")
        ex.manage_tp_orders()
        ex.manage_tp_orders()
        assert fake.count("POST", "/price_orders") == n0, fake.calls
        # 无计划条目（补录仓：缺 take_profit）直接跳过、不查不挂
        ex.state["watching"].append(
            {"plan_id": "NP1", "inst": "AAA_USDT", "direction": "long",
             "pos_side": "net", "risk": 5.0, "watch_since": time.time()})
        ex.manage_tp_orders()
        assert fake.count("POST", "/price_orders") == n0, fake.calls
    T("止盈在挂不重复补挂/无计划仓跳过", t_tp_present)

    # 21) 快照 positions 带计划 stop/take_profit；无计划仓位为 null
    def t_snap_plan():
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        fake.ticker["AAA_USDT"] = "100"
        ex = _mk_exec(fake)
        assert ex.place_plan(_plan()) is True
        ex.manage_placed()
        fake.positions.append({"contract": "ZZZ_USDT", "size": -2,
                               "entry_price": "5", "mode": "single",
                               "margin": "5", "unrealised_pnl": "0",
                               "liq_price": "9"})
        snap = ex._collect_snapshot()
        by_sym = {p["symbol"]: p for p in snap["positions"]}
        assert by_sym["AAAUSDT"]["stop"] == 95.0, by_sym["AAAUSDT"]
        assert by_sym["AAAUSDT"]["take_profit"] == 110.0, by_sym["AAAUSDT"]
        assert by_sym["ZZZUSDT"]["stop"] is None
        assert by_sym["ZZZUSDT"]["take_profit"] is None
    T("快照 positions 带 stop/take_profit", t_snap_plan)

    # 22) ntfy 话题派生：Gate 专用 gatefd- 与 OKX 的 okxfd- 同主密钥不串扰
    def t_ntfy_topic():
        master = b"0123456789abcdef0123456789abcdef"
        gate_topic = _ntfy_topic(master)
        okx_topic = "okxfd-" + hashlib.sha256(master).hexdigest()[:24]
        assert gate_topic == "gatefd-" + hashlib.sha256(master + b"|gate").hexdigest()[:24]
        assert gate_topic.startswith("gatefd-") and len(gate_topic) == 31
        assert gate_topic != okx_topic, "两通道话题必须不同"
        assert _ntfy_topic(master) == gate_topic, "派生必须确定性"
        assert _ntfy_topic(b"fedcba9876543210fedcba9876543210") != gate_topic
    T("ntfy 话题派生 Gate/OKX 隔离", t_ntfy_topic)

    # 23) ntfy 加解密往返、篡改/错密钥丢弃（协议与 OKX 版逐字同构）
    def t_ntfy_crypto():
        master = b"0123456789abcdef0123456789abcdef"
        pt = json.dumps({"kind": "orders", "seq": 7,
                         "data": [{"id": "X1"}]}).encode("utf-8")
        ct = _ntfy_encrypt(master, pt)
        assert _ntfy_decrypt(master, ct) == pt, "加解密往返应一致"
        raw = bytearray(base64.b64decode(ct)); raw[-1] ^= 1
        assert _ntfy_decrypt(master, base64.b64encode(bytes(raw)).decode()) is None, \
            "tag 篡改必须丢弃"
        assert _ntfy_decrypt(b"fedcba9876543210fedcba9876543210", ct) is None, \
            "错误 master 必须解不开"
        assert _ntfy_decrypt(master, "不是base64!!") is None
        assert _ntfy_decrypt(master, "") is None
    T("ntfy 加解密往返/篡改丢弃", t_ntfy_crypto)

    # 24) ntfy 序号闸：回退/重复/乱序忽略、首次只记录、落盘不推进 state
    def t_ntfy_gate():
        ex = _mk_exec(_FakeGateClient())
        ex.state["feed_seq"] = 5
        # 回退与重复：一律忽略，文件不动
        ex._ntfy_apply("orders", 4, [{"id": "OLD"}])
        ex._ntfy_apply("orders", 5, [{"id": "DUP"}])
        assert load_json(ORDERS_PATH, None) is None or \
            all(o.get("id") not in ("OLD", "DUP") for o in load_json(ORDERS_PATH, []))
        # 前进：落盘，但 state 序号不推进（留给 GitHub 路径裁决）
        ex._ntfy_apply("orders", 6, [{"id": "N6"}])
        assert [o["id"] for o in load_json(ORDERS_PATH, [])] == ["N6"]
        assert ex.state["feed_seq"] == 5, "ntfy 落盘不得推进 state 序号"
        # 流内乱序：seq 6 已落盘后 seq 5 的迟到消息不得回落覆盖
        # （5 本就 ≤ state 也会被拦；再验一条 state 之后、seen 之前的）
        ex._ntfy_apply("orders", 7, [{"id": "N7"}])
        ex._ntfy_apply("orders", 6, [{"id": "N6B"}])
        assert [o["id"] for o in load_json(ORDERS_PATH, [])] == ["N7"], \
            "流内高水位应拦住乱序旧消息"
        # 序号非法：整条丢弃
        ex._ntfy_apply("orders", None, [{"id": "BAD"}])
        ex._ntfy_apply("orders", "8", [{"id": "BAD"}])
        assert [o["id"] for o in load_json(ORDERS_PATH, [])] == ["N7"]
        # 首次（state 无序号）：只记录序号、不落盘采纳
        ex2 = _mk_exec(_FakeGateClient())
        ex2._ntfy_apply("orders", 9, [{"id": "FIRST"}])
        assert ex2.state["feed_seq"] == 9
        assert all(o.get("id") != "FIRST" for o in load_json(ORDERS_PATH, []))
    T("ntfy 序号闸作废/首次只记录/不推进 state", t_ntfy_gate)

    # 25) ntfy commands 只落盘、绝不执行；验签不过的消息整条丢弃
    def t_ntfy_cmd():
        ex = _mk_exec(_FakeGateClient())
        ex.state["commands_seq"] = 2
        called = []
        ex._process_commands = lambda cmds: called.append(cmds)
        ex._ntfy_apply("commands", 3, [{"id": "C1", "action": "close",
                                        "symbol": "AAAUSDT", "fraction": 1}])
        assert [c["id"] for c in load_json(COMMANDS_PATH, [])] == ["C1"]
        assert ex.state["commands_seq"] == 2, "ntfy 不得推进指令序号"
        assert called == [] and ex.state["handled_commands"] == {}, \
            "订阅线程绝不执行平仓指令"
        # 经 _ntfy_handle_message 全程：合法密文落盘、篡改密文丢弃
        master = b"0123456789abcdef0123456789abcdef"
        ex.cfg = {"ntfy_secret": master.decode()}
        good = _ntfy_encrypt(master, json.dumps(
            {"kind": "commands", "seq": 4,
             "data": [{"id": "C2", "action": "close",
                       "symbol": "AAAUSDT", "fraction": 1}]}).encode("utf-8"))
        ex._ntfy_handle_message(good)
        assert [c["id"] for c in load_json(COMMANDS_PATH, [])] == ["C2"]
        raw = bytearray(base64.b64decode(good)); raw[20] ^= 1
        ex._ntfy_handle_message(base64.b64encode(bytes(raw)).decode())
        assert [c["id"] for c in load_json(COMMANDS_PATH, [])] == ["C2"], \
            "验签不过必须整条丢弃"
        assert called == []
    T("ntfy commands 只落盘不执行/验签丢弃", t_ntfy_cmd)

    # 26) ntfy 懒加载：无密钥不启线程；运行中放入密钥文件后自动拉起
    def t_ntfy_lazy():
        ex = _mk_exec(_FakeGateClient())
        ex.cfg = {}
        assert not os.path.exists(NTFY_SECRET_PATH)
        ex._maybe_start_ntfy()
        assert ex._ntfy_thread is None, "无密钥不得启线程"
        # 60 秒复查节流：刚查过，立刻再查也不应重复解析（仍无线程）
        ex._maybe_start_ntfy()
        assert ex._ntfy_thread is None
        # 放入密钥文件（临时目录内的重定向路径）→ 过节流窗口后自动拉起
        with open(NTFY_SECRET_PATH, "w", encoding="utf-8") as f:
            f.write("0123456789abcdef0123456789abcdef")
        urls = []
        class _FakeStream:
            def __iter__(self):
                return iter([])
            def close(self):
                pass
        def fake_open(url):
            urls.append(url)
            return _FakeStream()
        ex._ntfy_open = fake_open
        ex._last_ntfy_check = 0.0  # 模拟复查窗口已过
        ex._maybe_start_ntfy()
        assert ex._ntfy_thread is not None and ex._ntfy_thread.is_alive(), \
            "密钥出现后应自动拉起订阅线程、无需重启"
        # 等订阅线程至少连一次，核对话题确为 Gate 话题
        for _ in range(100):
            if urls:
                break
            time.sleep(0.05)
        assert urls and urls[0] == (NTFY_BASE + "/" + _ntfy_topic(
            b"0123456789abcdef0123456789abcdef") + "/json"), urls
        assert "/gatefd-" in urls[0] and "/okxfd-" not in urls[0]
        # 线程存活时重复调用不重复拉起
        t1 = ex._ntfy_thread
        ex._maybe_start_ntfy()
        assert ex._ntfy_thread is t1
    T("ntfy 懒加载密钥出现自动拉起", t_ntfy_lazy)

    # 27) v0.1.3 发现 1：部分平 text 反查兜底——上一轮已平过不再重复平；
    # 反查失败抛异常不盲平
    def t_partial_dup():
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        ex = _mk_exec(fake)
        fake.positions.append(_pos(size=10))
        # 上一轮部分平其实已成交（响应丢失、指令未标 handled）
        fake.orders[6001] = {"id": 6001, "contract": "AAA_USDT", "size": -5,
                             "price": "0", "status": "finished",
                             "finish_as": "filled", "fill_price": "100",
                             "left": 0, "text": _text_for("C9")}
        out = ex._exec_close_command({"id": "C9", "action": "close",
                                      "symbol": "AAAUSDT", "fraction": 0.5})
        assert out == "closed_partial", out
        assert fake.count("POST", "/orders") == 0, fake.calls
        assert int(fake.positions[0]["size"]) == 10, "不得重复部分平"
        orig = fake.request
        def boom(method, path, query="", body_obj=None, signed=True):
            if method == "GET" and path.endswith("/orders"):
                raise RuntimeError("list orders boom")
            return orig(method, path, query, body_obj, signed)
        fake.request = boom
        try:
            ex._exec_close_command({"id": "C10", "action": "close",
                                    "symbol": "AAAUSDT", "fraction": 0.5})
            raise AssertionError("反查失败应抛异常")
        except RuntimeError:
            pass
        assert fake.count("POST", "/orders") == 0, "反查失败绝不盲平"
    T("v0.1.3 部分平反查兜底不重复平", t_partial_dup)

    # 28) v0.1.3 发现 2：dry_run 下平仓指令只记日志、不执行、不落 handled
    def t_cmd_dry():
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        fake.dry_run = True
        ex = _mk_exec(fake)
        fake.positions.append(_pos(size=3))
        ex._process_commands([{"id": "CD1", "action": "close",
                               "symbol": "AAAUSDT", "fraction": 1}])
        assert ex.state["handled_commands"] == {}, "dry_run 不许落 handled"
        assert fake.count("POST", "/orders") == 0, "dry_run 不许执行平仓"
        assert int(fake.positions[0]["size"]) == 3
        # 关掉演练后同一条指令应能真正执行（证明没被演练误标已处理）
        fake.dry_run = False
        ex._process_commands([{"id": "CD1", "action": "close",
                               "symbol": "AAAUSDT", "fraction": 1}])
        assert ex.state["handled_commands"]["CD1"] == "closed_full"
        assert not fake.positions
    T("v0.1.3 dry_run 平仓指令不执行不落 handled", t_cmd_dry)

    # 29) v0.1.3 发现 3：止损挂失败＋紧急平仓再失败 → orphan_no_sl 接管，
    # 故障恢复后 manage_orphan_tpsl 补齐 SL/TP 并清标记
    def t_orphan():
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        fake.ticker["AAA_USDT"] = "100"
        fake.fail_price_order = True  # 触发单创建全失败
        orig_req = fake.request
        def guarded(method, path, query="", body_obj=None, signed=True):
            if (method == "POST" and path.endswith("/orders")
                    and str((body_obj or {}).get("text", "")).endswith("-emg")):
                raise RuntimeError("emergency close boom")
            return orig_req(method, path, query, body_obj, signed)
        fake.request = guarded
        ex = _mk_exec(fake)
        assert ex.place_plan(_plan()) is True
        p0 = ex.state["placed"][0]
        assert p0.get("orphan_no_sl") is True and p0["sl_order_id"] is None, p0
        ex.manage_placed()
        assert len(ex.state["watching"]) == 1
        assert ex.state["watching"][0].get("orphan_no_sl") is True
        fake.fail_price_order = False
        fake.request = orig_req
        ex.manage_orphan_tpsl()
        w = ex.state["watching"][0]
        assert w.get("orphan_no_sl") is False and w["sl_order_id"] \
            and w["tp_order_id"], w
        sls = [po for po in fake.price_orders.values()
               if (po.get("trigger") or {}).get("price") == "95.0"
               and (po.get("trigger") or {}).get("rule") == 2]
        assert len(sls) == 1, fake.price_orders
    T("v0.1.3 孤儿仓 orphan_no_sl 接管与补挂", t_orphan)

    # 30) v0.1.3 发现 5：_ensure_tpsl 查在挂失败 → BudgetWait 暂缓，
    # 不新建触发单、不触发紧急平仓、不标已处理
    def t_listfail():
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        fake.ticker["AAA_USDT"] = "100"
        fake.fail_list_price = True
        ex = _mk_exec(fake)
        try:
            ex.place_plan(_plan())
            raise AssertionError("查在挂失败应抛 BudgetWait 暂缓")
        except BudgetWait:
            pass
        except SkipPlan:
            raise AssertionError("查在挂失败绝不许走 SkipPlan/紧急平仓路径")
        assert fake.count("POST", "/price_orders") == 0, "查不到在挂不许新建"
        emgs = [b for b in fake.posts("/orders")
                if str(b.get("text", "")).endswith("-emg")]
        assert emgs == [], "查在挂失败绝不许触发紧急平仓"
        assert "T1" not in ex.state["handled"], "暂缓不得标已处理"
    T("v0.1.3 查在挂失败暂缓不误平", t_listfail)

    # 31) v0.1.3 发现 6：喂单双源全空时 _sync_feed 仍同步 commands
    def t_feed_cmd_sync():
        ex = _mk_exec(_FakeGateClient())
        ex.state["feed_seq"] = 3
        ex.state["commands_seq"] = 1
        cmds = json.dumps([{"id": "C6", "action": "close", "symbol": "AAAUSDT"}])
        h = hashlib.sha256(cmds.encode("utf-8")).hexdigest()
        def ft(url):
            if url.endswith("commands_gate.json"):
                return cmds
            if url.endswith("commands_seq_gate.txt"):
                return f"2:{h}"
            return None  # 喂单双源全拉不到（orders 对为空）
        ex._fetch_text = ft
        ex._sync_feed()
        assert ex.state["commands_seq"] == 2, "喂单源全空时指令仍须同步"
        assert ex.state["handled_commands"].get("C6") == "skipped_no_position"
    T("v0.1.3 喂单全空仍同步指令", t_feed_cmd_sync)

    # 32) v0.1.3 发现 4：触发价数值对位——交易所格式漂移（110.00）认得出、
    # 不重复补挂；差两个 tick 认不上
    def t_px_match():
        assert _px_eq("110.00", "110.0", 0.1) and _px_eq(95, "95.0", 0.1)
        assert _px_eq("0.6504", "0.65040", 0.0001)
        assert not _px_eq("110.2", "110.0", 0.1), "差两个 tick 必须认不上"
        assert not _px_eq("abc", "110.0", 0.1)
        assert not _px_eq(None, "110.0", 0.1)
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        fake.ticker["AAA_USDT"] = "100"
        ex = _mk_exec(fake)
        assert ex.place_plan(_plan()) is True
        ex.manage_placed()
        for po in fake.price_orders.values():
            trg = po.get("trigger") or {}
            if trg.get("price") == "110.0":
                trg["price"] = "110.00"  # 模拟交易所返回格式漂移
        n0 = fake.count("POST", "/price_orders")
        ex.manage_tp_orders()
        assert fake.count("POST", "/price_orders") == n0, fake.calls
    T("v0.1.3 触发价数值对位认单", t_px_match)

    # 33) v0.1.3 发现 7：双向模式部分平跳过、不拿 reduce_only 体硬平
    def t_dual_partial():
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        ex = _mk_exec(fake)
        fake.positions.append({"contract": "AAA_USDT", "size": 10,
                               "entry_price": "100", "mode": "dual_long",
                               "margin": "20", "unrealised_pnl": "0",
                               "liq_price": "50"})
        out = ex._exec_close_command({"id": "CD9", "action": "close",
                                      "symbol": "AAAUSDT", "fraction": 0.5})
        assert out == "skipped_dual_partial", out
        assert fake.count("POST", "/orders") == 0, "双向部分平不许硬平"
        assert int(fake.positions[0]["size"]) == 10
    T("v0.1.3 双向模式部分平跳过", t_dual_partial)

    # 34) v0.1.3 发现 8：平仓盈亏窗口行数被记录（>1 行含手工单污染可能）
    def t_pnl_rows():
        fake = _FakeGateClient()
        ex = _mk_exec(fake)
        now = time.time()
        ex.state["watching"].append(
            {"plan_id": "WP", "inst": "AAA_USDT", "pos_side": "net",
             "risk": 12.5, "watch_since": now})
        fake.close_rows.append({"contract": "AAA_USDT", "time": now,
                                "pnl": "-1.5", "side": "long"})
        fake.close_rows.append({"contract": "AAA_USDT", "time": now,
                                "pnl": "-2.5", "side": "long"})
        ex.reconcile_positions()
        assert ex.state["watching"] == []
        assert abs(ex.state["day_realized_loss"] - 4.0) < 1e-9, \
            "数字口径不变：窗口内两行仍求和"
        assert ex._pnl_window_rows == 2, "窗口行数应被记录供对账甄别"
        ex.state["watching"].append(
            {"plan_id": "WQ", "inst": "AAA_USDT", "pos_side": "net",
             "risk": 12.5, "watch_since": now})
        fake.close_rows[:] = [{"contract": "AAA_USDT", "time": now,
                               "pnl": "3.0", "side": "long"}]
        ex.reconcile_positions()
        assert ex._pnl_window_rows == 1
    T("v0.1.3 盈亏窗口行数记录", t_pnl_rows)

    # 35) v0.1.3 发现 10：收编 open 零成交单只记 placed、不挂 TP/SL；
    # 成交转 watching 时补齐
    def t_adopt_open():
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        fake.ticker["AAA_USDT"] = "100"
        fake.orders[5151] = {"id": 5151, "contract": "AAA_USDT", "size": 2,
                             "price": "0", "status": "open", "finish_as": "",
                             "fill_price": "0", "left": 2, "text": "t-T10"}
        ex = _mk_exec(fake)
        assert ex.place_plan(_plan(id="T10")) is True
        assert fake.count("POST", "/orders") == 0, "收编不得重复下单"
        assert fake.count("POST", "/price_orders") == 0, \
            "open 零成交时不许挂全平语义 TP/SL"
        p = ex.state["placed"][0]
        assert p["ordId"] == 5151 and p["sl_order_id"] is None
        fake.orders[5151].update({"status": "finished", "finish_as": "filled",
                                  "left": 0, "fill_price": "100"})
        fake.positions.append({"contract": "AAA_USDT", "size": 2,
                               "entry_price": "100", "mode": "single",
                               "margin": "0", "unrealised_pnl": "0",
                               "liq_price": "0"})
        ex.manage_placed()
        assert len(ex.state["watching"]) == 1
        w = ex.state["watching"][0]
        assert w["sl_order_id"] and w["tp_order_id"], w
        assert fake.count("POST", "/price_orders") == 2
    T("v0.1.3 收编 open 零成交待成交补挂", t_adopt_open)

    return results


def _selftest_inner3():
    results = []

    def T(name, fn):
        try:
            fn()
            results.append((name, True, ""))
        except Exception as e:
            results.append((name, False, f"{type(e).__name__}: {e}"))

    # 36) v0.1.4：仓位了结后撤残留触发单；撤单失败不阻断结算
    def t_settle_cancel():
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        fake.ticker["AAA_USDT"] = "100"
        ex = _mk_exec(fake)
        assert ex.place_plan(_plan()) is True
        ex.manage_placed()
        assert len(fake.price_orders) == 2
        fake.positions = []
        fake.close_rows.append({"contract": "AAA_USDT", "time": time.time(),
                                "pnl": "5.0", "side": "long"})
        ex.reconcile_positions()
        assert ex.state["watching"] == []
        assert fake.price_orders == {}, fake.price_orders
        fake2 = _FakeGateClient(); _cinfo(fake2, "AAA_USDT")
        fake2.ticker["AAA_USDT"] = "100"
        ex2 = _mk_exec(fake2)
        assert ex2.place_plan(_plan(id="T1B")) is True
        ex2.manage_placed()
        orig = fake2.request
        def boom(method, path, query="", body_obj=None, signed=True):
            if method == "DELETE" and "/price_orders/" in path:
                raise RuntimeError("delete boom")
            return orig(method, path, query, body_obj, signed)
        fake2.request = boom
        fake2.positions = []
        fake2.close_rows.append({"contract": "AAA_USDT", "time": time.time(),
                                 "pnl": "-2.0", "side": "long"})
        ex2.reconcile_positions()
        assert ex2.state["watching"] == []
        assert abs(ex2.state["day_realized_loss"] - 2.0) < 1e-9
    T("v0.1.4 了结撤残留触发单/撤失败不阻断结算", t_settle_cancel)

    # 37) v0.1.4：止损单中途消失按有效止损价补挂；保本位不回退；orphan 跳过
    def t_sl_rehang():
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        fake.ticker["AAA_USDT"] = "100"
        ex = _mk_exec(fake)
        assert ex.place_plan(_plan()) is True
        ex.manage_placed()
        w = ex.state["watching"][0]
        fake.price_orders.pop(w["sl_order_id"])  # 止损单被外部撤销
        ex.manage_sl_orders()
        sls = [po for po in fake.price_orders.values()
               if (po.get("trigger") or {}).get("rule") == 2]
        assert len(sls) == 1 and sls[0]["trigger"]["price"] == "95.0", \
            fake.price_orders
        assert w["sl_order_id"] == sls[0]["id"]
        n0 = fake.count("POST", "/price_orders")
        ex.manage_sl_orders(); ex.manage_sl_orders()
        assert fake.count("POST", "/price_orders") == n0, "在挂时不许重复补挂"
        # 保本移位后止损再消失：按 sl_px（入场价）补，不回退到原止损 95
        fake.ticker["AAA_USDT"] = "105"
        ex.manage_breakeven()
        assert w.get("breakeven_moved") is True and w["sl_px"] == "100.0"
        fake.price_orders.pop(w["sl_order_id"])
        ex.manage_sl_orders()
        sls = [po for po in fake.price_orders.values()
               if (po.get("trigger") or {}).get("rule") == 2
               and (po.get("trigger") or {}).get("price") == "100.0"]
        assert len(sls) == 1, fake.price_orders
        # orphan_no_sl 条目跳过（orphan 链专管）
        w["orphan_no_sl"] = True
        fake.price_orders.pop(w["sl_order_id"])
        n1 = fake.count("POST", "/price_orders")
        ex.manage_sl_orders()
        assert fake.count("POST", "/price_orders") == n1
    T("v0.1.4 止损中途消失补挂/保本位不回退", t_sl_rehang)

    # 38) v0.1.4：保本移位收编已存在的同价保本单（防崩溃后重复建单）
    def t_be_adopt():
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        fake.ticker["AAA_USDT"] = "100"
        ex = _mk_exec(fake)
        assert ex.place_plan(_plan()) is True
        ex.manage_placed()
        w = ex.state["watching"][0]
        old_sl = w["sl_order_id"]
        # 模拟上一进程已建好保本单、state 未落盘即崩溃
        fake.price_orders[999001] = {
            "id": 999001, "status": "open",
            "order_type": "close-long-position",
            "trigger": {"strategy_type": 0, "price_type": 0,
                        "price": "100.0", "rule": 2},
            "initial": {"contract": "AAA_USDT", "size": 0, "price": "0",
                        "tif": "ioc", "close": True, "text": "t-T1-be"}}
        fake.ticker["AAA_USDT"] = "106"
        n0 = fake.count("POST", "/price_orders")
        ex.manage_breakeven()
        assert fake.count("POST", "/price_orders") == n0, "已有保本单应收编"
        assert w.get("breakeven_moved") is True and w["sl_order_id"] == 999001, w
        assert old_sl not in fake.price_orders, "旧止损应被撤销"
        assert w["risk"] == 0.0
    T("v0.1.4 保本收编已有保本单不重复建", t_be_adopt)

    # 39) v0.1.4：自更新替换第二步失败 → 回滚旧文件、脚本不缺位
    def t_update_rollback():
        import tempfile
        global SELF_PATH
        fake = _FakeGateClient()
        ex = _mk_exec(fake)
        d = tempfile.mkdtemp(prefix="gate_upd_test_")
        sp = os.path.join(d, "gate_executor.py")
        with open(sp, "w", encoding="utf-8") as f:
            f.write('VERSION = "0.1.3"\n# old\n')
        old_self = SELF_PATH
        SELF_PATH = sp
        orig_run = subprocess.run
        orig_replace = os.replace
        calls = {"n": 0}
        def flaky(src, dst):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("simulated replace failure")
            return orig_replace(src, dst)
        try:
            ex._fetch_text = lambda url: (
                'VERSION = "0.1.9"\n# new\n' if url.endswith("gate_executor.py")
                else "0.1.9")
            subprocess.run = lambda *a, **k: type(
                "R", (), {"returncode": 0, "stdout": "", "stderr": ""})()
            os.replace = flaky
            ex._self_update("0.1.9")
        finally:
            os.replace = orig_replace
            subprocess.run = orig_run
            SELF_PATH = old_self
        assert os.path.exists(sp), "替换失败后脚本文件必须还在"
        assert 'VERSION = "0.1.3"' in open(sp, encoding="utf-8").read(), \
            "应回滚为旧版内容"
    T("v0.1.4 自更新替换失败回滚", t_update_rollback)

    # 40) v0.1.4：保本移位后快照 stop 报有效止损（入场价）而非原始止损
    def t_snap_be_stop():
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        fake.ticker["AAA_USDT"] = "100"
        ex = _mk_exec(fake)
        assert ex.place_plan(_plan()) is True
        ex.manage_placed()
        snap0 = ex._collect_snapshot()
        assert snap0["positions"][0]["stop"] == 95.0
        fake.ticker["AAA_USDT"] = "105"
        ex.manage_breakeven()
        snap = ex._collect_snapshot()
        assert snap["positions"][0]["stop"] == 100.0, snap["positions"]
    T("v0.1.4 快照 stop 报保本后有效止损", t_snap_be_stop)

    # 41) 张数换算 quanto≠1 覆盖：BTC 型 0.0001 与 DOGE 型 10 逐例验算
    def t_quanto():
        fake = _FakeGateClient()
        _cinfo(fake, "BTC_USDT", quanto="0.0001", tick="0.1")
        fake.ticker["BTC_USDT"] = "60000"
        ex = _mk_exec(fake)
        assert ex.place_plan(_plan(id="TQ1", symbol="BTCUSDT",
                                   entry=60000.0, stop=57000.0,
                                   take_profit=66000.0)) is True
        ob = fake.posts("/orders")
        # 名义 250U ÷（60000×0.0001＝6U/张）＝41.67 → 向下取整 41 张
        assert ob[0]["size"] == 41, ob
        fake2 = _FakeGateClient()
        _cinfo(fake2, "DOGE_USDT", quanto="10", tick="0.00001")
        fake2.ticker["DOGE_USDT"] = "0.12"
        ex2 = _mk_exec(fake2)
        assert ex2.place_plan(_plan(id="TQ2", symbol="DOGEUSDT",
                                    entry=0.12, stop=0.114,
                                    take_profit=0.132)) is True
        ob2 = fake2.posts("/orders")
        # 名义 250U ÷（0.12×10＝1.2U/张）＝208.33 → 208 张
        assert ob2[0]["size"] == 208, ob2
    T("张数换算 quanto 0.0001/10 验算", t_quanto)

    # 42) v0.1.8：halt 置标志＋落 handled；重复投递不重复执行
    def t_halt_basic():
        fake = _FakeGateClient()
        ex = _mk_exec(fake)
        ex._process_commands([{"id": "H1", "action": "halt"}])
        assert ex.state.get("halted") is True
        assert ex.state["handled_commands"]["H1"] == "halted"
        # 先 resume 清标志，再重投同一条 halt：已 handled 应跳过、标志不变
        ex._process_commands([{"id": "H2", "action": "resume"}])
        assert ex.state.get("halted") is False
        ex._process_commands([{"id": "H1", "action": "halt"}])
        assert ex.state.get("halted") is False, "重复投递的 halt 不许重复执行"
    T("v0.1.8 halt 置标志/重复投递不重复执行", t_halt_basic)

    # 43) v0.1.8：halt 触发未成交挂单撤销（复用急停撤单逻辑）
    def t_halt_cancels():
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        fake.orders[7101] = {"id": 7101, "contract": "AAA_USDT", "size": 2,
                             "price": "95.0", "status": "open", "finish_as": "",
                             "fill_price": "0", "left": 2, "text": "t-HX1"}
        ex = _mk_exec(fake)
        ex.state["placed"].append({"plan_id": "HX1", "inst": "AAA_USDT",
                                   "ordId": 7101})
        ex._process_commands([{"id": "H4", "action": "halt"}])
        assert ex.state.get("halted") is True
        assert fake.orders[7101]["status"] == "finished" \
            and fake.orders[7101]["finish_as"] == "cancelled", fake.orders[7101]
        assert fake.count("DELETE", "/orders/") == 1
    T("v0.1.8 halt 撤销未成交挂单", t_halt_cancels)

    # 44) v0.1.8：halted 时 tick 零下单、不标 handled；resume 后继续处理
    def t_halt_gate():
        fake = _FakeGateClient(); _cinfo(fake, "AAA_USDT")
        fake.ticker["AAA_USDT"] = "100"
        ex = _mk_exec(fake)
        ex._last_sync = time.time()  # 跳过喂单同步（离线自测不联网）
        with open(ORDERS_PATH, "w", encoding="utf-8") as f:
            json.dump([_plan(id="HG1")], f)
        ex.state["halted"] = True
        ex.tick()
        assert fake.count("POST", "/orders") == 0, fake.calls
        assert "HG1" not in ex.state["handled"], "halt 期间不许标 handled"
        ex._process_commands([{"id": "H5", "action": "resume"}])
        assert ex.state.get("halted") is False
        ex.tick()
        assert fake.count("POST", "/orders") == 1, fake.calls
        assert ex.state["handled"].get("HG1") == "placed"
    T("v0.1.8 halted 零下单/resume 后继续处理", t_halt_gate)

    # 45) v0.1.8：resume 清标志＋落 handled
    def t_resume_basic():
        fake = _FakeGateClient()
        ex = _mk_exec(fake)
        ex.state["halted"] = True
        ex._process_commands([{"id": "H6", "action": "resume"}])
        assert ex.state.get("halted") is False
        assert ex.state["handled_commands"]["H6"] == "resumed"
    T("v0.1.8 resume 清标志", t_resume_basic)

    # 46) v0.1.8：快照顶层 halted 字段与状态一致
    def t_snap_halted():
        fake = _FakeGateClient()
        ex = _mk_exec(fake)
        assert ex._collect_snapshot()["halted"] is False
        ex._process_commands([{"id": "H7", "action": "halt"}])
        assert ex._collect_snapshot()["halted"] is True
        ex._process_commands([{"id": "H8", "action": "resume"}])
        assert ex._collect_snapshot()["halted"] is False
    T("v0.1.8 快照 halted 字段", t_snap_halted)

    return results


def selftest():
    """--selftest 入口（与 OKX 版同款安全闸）：全部状态/日志路径重定向
    到临时目录，并断言真实状态文件与日志在自测前后逐字不变——自测
    绝不许写真实状态路径（OKX 版 v2.0.2 事故教训）"""
    import tempfile
    global STATE_PATH, LOG_PATH, ORDERS_PATH, COMMANDS_PATH, GH_TOKEN_PATH, \
        NTFY_SECRET_PATH
    real_paths = (STATE_PATH, LOG_PATH, ORDERS_PATH, COMMANDS_PATH, GH_TOKEN_PATH,
                  NTFY_SECRET_PATH)
    def _bytes(p):
        try:
            with open(p, "rb") as f:
                return f.read()
        except OSError:
            return None
    before = {p: _bytes(p) for p in (STATE_PATH, LOG_PATH)}
    tmp = tempfile.mkdtemp(prefix="gate_executor_selftest_")
    STATE_PATH = os.path.join(tmp, "gate_executor_state.json")
    LOG_PATH = os.path.join(tmp, "gate_executor.log")
    ORDERS_PATH = os.path.join(tmp, "orders_gate.json")
    COMMANDS_PATH = os.path.join(tmp, "commands_gate.json")
    GH_TOKEN_PATH = os.path.join(tmp, "github_token.txt")
    NTFY_SECRET_PATH = os.path.join(tmp, "ntfy_secret.txt")
    try:
        r1, _ = _selftest_inner()
        r2 = _selftest_inner2()
        r3 = _selftest_inner3()
        results = r1 + r2 + r3
    finally:
        (STATE_PATH, LOG_PATH, ORDERS_PATH,
         COMMANDS_PATH, GH_TOKEN_PATH, NTFY_SECRET_PATH) = real_paths
    ok = True
    for name, passed, err in results:
        print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f" — {err}" if err else ""))
        ok = ok and passed
    after = {p: _bytes(p) for p in (STATE_PATH, LOG_PATH)}
    sealed = before == after
    print(f"[{'PASS' if sealed else 'FAIL'}] 自测未触碰真实状态文件/日志（临时目录隔离）")
    n_pass = sum(1 for _, p, _ in results if p)
    print(f"自测结论：{n_pass}/{len(results)} 项通过"
          + ("，状态密封通过" if sealed else "，状态密封失败！"))
    return 0 if (ok and sealed) else 1


if __name__ == "__main__":
    main()
