#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
币安（Binance）本地自动执行脚本（跑在老板自己的设备上，密钥只存在本机
config.json，绝不外传）

与 OKX 执行器（okx_executor.py v2.0.25）、Gate 执行器（gate_executor.py
v0.1.2）并行运行、互不干扰：同一喂单仓库（merlinvoya/okx-feed-7f3k9x）
内文件集独立加 _binance 后缀——orders_binance.json / feed_seq_binance.txt
/ commands_binance.json / commands_seq_binance.txt /
account_snapshot_binance.json / executor_version_binance.txt /
binance_executor.py。
通道协议与风控语义全部沿用 OKX/Gate 版：序号与内容绑定
（"N:sha256(原文)"）、双源（raw.githubusercontent＋jsdelivr）同源成对、
取序号大者、序号回退整轮忽略；只做市价即时单（_policy_skip 硬拦条件单
与非市价单）；计划 id 去重；state 原子落盘＋损坏隔离＋recovered_corrupt
停单；只读 GET 传输错误重试 3 次、POST 绝不重试；日志 5MB 轮转；自测
全程临时目录、绝不写真实状态路径。

与 OKX/Gate 的交易所层差异（Binance USD-M 合约 API，
https://fapi.binance.com；细节均按币安官方文档 developers.binance.com
核实，见文末版本注）：
  - 签名：HMAC-SHA256 十六进制，签名字符串＝全部请求参数按发送顺序拼
    的 query string（参数含 timestamp 毫秒＋recvWindow），请求头
    X-MBX-APIKEY；POST 参数放 form-urlencoded body、签名覆盖同一串。
    本机时钟与币安服务器的偏移在首次签名请求前经 /fapi/v1/time 校准，
    遇 -1021（timestamp 超出 recvWindow）刷新偏移后仅 GET 重试、POST
    绝不重发（靠 clientOrderId 反查收编兜底）
  - 下单：POST /fapi/v1/order 市价单（type=MARKET、newOrderRespType=
    RESULT 取最终成交结果），数量是基础币小数数量（按 LOT_SIZE 的
    stepSize 向下取整、受 minQty 与 MIN_NOTIONAL 约束，没有 Gate 的
    整数张/quanto 概念）；自定义 id 放 newClientOrderId（规则
    ^[\\.A-Z\\:/a-z0-9_-]{1,36}$，本执行器沿用 "t-"＋计划 id 清洗截断）
  - 止盈止损：2025-12-09 起币安条件单已迁出 /fapi/v1/order（再往普通
    接口发 STOP_MARKET 会被 -4120 拒绝）——走 Algo Order 接口
    POST /fapi/v1/algoOrder（algoType=CONDITIONAL、type=STOP_MARKET/
    TAKE_PROFIT_MARKET、triggerPrice、closePosition=true 全平语义、
    clientAlgoId 带计划 id、workingType=CONTRACT_PRICE 最新价触发）；
    成交后另挂两张（先止损后止盈），止损挂失败立即市价全平自保；
    在挂查询走 GET /fapi/v1/openAlgoOrders、撤销走 DELETE
    /fapi/v1/algoOrder（algoId）
  - 保本移位：algo 单没有原子改单口径——先按入场价新建止损 algo 单、
    再撤旧单（全程无“无止损”窗口，只有一瞬双止损并存、紧者先生效）；
    撤旧失败旧单留作备份、下轮重试撤
  - 杠杆/逐仓：杠杆 POST /fapi/v1/leverage、逐仓另需 POST
    /fapi/v1/marginType=ISOLATED（已是逐仓时返回 -4046「无需更改」，
    视为成功吞掉）；持仓模式 GET /fapi/v1/positionSide/dual
    （dualSidePosition）区分单向（positionSide=BOTH，不带 positionSide
    参数、平仓用 reduceOnly）与双向（开仓/平仓必须带 positionSide=
    LONG/SHORT、禁用 reduceOnly），执行器自动适配
  - 下单前反查（防 POST 响应丢失后重复下单）：按 newClientOrderId 在
    openOrders＋allOrders 里对位认单（allOrders 只覆盖近期订单，超窗
    的旧单认不到——与 Gate 按 text 拉 finished 列表同为近似兜底）
  - 已实现盈亏：GET /fapi/v1/income（incomeType=REALIZED_PNL）逐条
    流水，reconcile 按 since 时间窗汇总（income 不带平仓价，快照
    recent_history 的 close_px 填 null，与 OKX/Gate 的口径差在此）

用法：
  python3 binance_executor.py --check     只读校验密钥与合约权限，不下单
  python3 binance_executor.py             正常运行（持续轮询）
  python3 binance_executor.py --once      只处理一轮就退出
  python3 binance_executor.py --selftest  离线自测（假传输，不联网、不下单）

v0.1.0（2026-12-02，首版）：
  - 自 Gate 执行器 v0.1.2 移植通道/风控/状态机全套语义，交易所层换
    Binance USD-M：市价单＋algo 条件单 TP/SL、保本移位（先建后撤）、
    止盈补挂、保本补录、平仓指令通道、账户快照上报
    （account_snapshot_binance.json）一并移植
  - ntfy 推送快车道首版即带：话题隔离——币安专用话题 "bnbfd-"＋
    sha256(master＋b"|binance") 前 24 位，与 OKX 的 "okxfd-"、Gate 的
    "gatefd-" 话题同主密钥也永不串扰；加解密协议与懒加载密钥逻辑
    逐字沿用 Gate v0.1.2（enc_key＝sha256(master＋b"|enc")、nonce16＋
    HMAC-SHA256 keystream XOR、tag 截 16、base64(nonce‖ct‖tag)；
    config 的 ntfy_secret 字段优先、其次同目录 ntfy_secret.txt，
    运行中密钥出现即自动拉起订阅线程、无需重启；commands 经 ntfy
    只落盘不执行）

v0.1.1（2026-12-03）：
  - commands 指令通道新增远程开关 halt/resume：halt 置 state.halted
    并撤销全部未成交普通挂单（不撤在场仓位的 algo TP/SL 单）、进程
    不退出，主循环暂停全部新单下单（指令同步/仓位管理/保本/快照
    上报照常）；resume 清除标志恢复下单；快照顶层新增 halted 字段。
    与本机 STOP 急停的区别：STOP 撤普通挂单＋algo 单并退出进程，
    halt 只撤普通挂单、不退出、可远程 resume
"""

import argparse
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
import urllib.parse
import urllib.request
import urllib.error
from datetime import datetime, timedelta, timezone

BASE = "https://fapi.binance.com"
TESTNET_BASE = "https://testnet.binancefuture.com"  # demo=true 时走币安合约测试网（密钥与正式网不通用）
VERSION = "0.1.1"
# 主代理工作参数（与 OKX/Gate 版同一口径）：单笔保证金上限以此常量为准，
# config 里的 max_margin_per_order_usdt 不再生效。
WORKING_MAX_MARGIN_USDT = 50
# 单日风险预算已于 2026-12-02 被用户撤除（OKX/Gate 版同口径）：置极大
# 值等于停用，机制保留备查；约束只剩单笔保证金上限与下单前可用余额预检。
WORKING_DAILY_BUDGET_USDT = 1000000
RECV_WINDOW = 10000  # 签名请求有效窗（毫秒）：手机时钟/网络抖动留余量
SELF_PATH = os.path.abspath(__file__)
# 喂单仓库与 OKX/Gate 版共用（公开，只放交易计划与脚本本身，无任何密钥
# /账户信息）；币安文件集全部加 _binance 后缀、与另两通道互不干扰
FEED_BASES = [
    "https://raw.githubusercontent.com/merlinvoya/okx-feed-7f3k9x/main",
    "https://cdn.jsdelivr.net/gh/merlinvoya/okx-feed-7f3k9x@main",
]
FEED_SYNC_SECONDS = 10
SNAPSHOT_SECONDS = 300
# 快照上报：github_token 只许碰仓库里这一个文件路径，写死不许他用
GH_SNAPSHOT_URL = ("https://api.github.com/repos/merlinvoya/okx-feed-7f3k9x"
                   "/contents/account_snapshot_binance.json")
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")
ORDERS_PATH = os.path.join(HERE, "orders_binance.json")
COMMANDS_PATH = os.path.join(HERE, "commands_binance.json")
GH_TOKEN_PATH = os.path.join(HERE, "github_token.txt")
NTFY_SECRET_PATH = os.path.join(HERE, "ntfy_secret.txt")
# ntfy 推送通道（快车道）——主代理加密发布、执行器订阅秒级落盘；
# 服务地址与 OKX/Gate 版同为 envs.net（ntfy.sh 主代理侧网络不可达）
NTFY_BASE = "https://ntfy.envs.net"
# 懒加载复查间隔：启动时无密钥 → 主循环至多每 60 秒复查一次密钥来源，
# 文件/字段出现即拉起订阅线程，不需重启进程
NTFY_RECHECK_SECONDS = 60
STATE_PATH = os.path.join(HERE, "binance_executor_state.json")
STOP_PATH = os.path.join(HERE, "STOP")
LOG_PATH = os.path.join(HERE, "binance_executor.log")
# 仓库内文件名（币安通道独立文件集，均带 _binance 后缀，与 OKX/Gate
# 两通道互不干扰；本轮只命名、不推送）
FEED_REPO = "merlinvoya/okx-feed-7f3k9x"
FEED_ORDERS_NAME = "orders_binance.json"
FEED_SEQ_NAME = "feed_seq_binance.txt"
FEED_COMMANDS_NAME = "commands_binance.json"
FEED_COMMANDS_SEQ_NAME = "commands_seq_binance.txt"
SNAPSHOT_NAME = "account_snapshot_binance.json"
VERSION_NAME = "executor_version_binance.txt"
SELF_NAME = "binance_executor.py"
UPDATE_CHECK_SECONDS = 300  # 自更新版本检查间隔
LOOP_SECONDS = 5  # 主循环间隔（与 OKX/Gate 版同为 5 秒）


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


# ---------------- 币安客户端 ----------------

class BinanceClient:
    """Binance USD-M 合约 API 客户端（https://fapi.binance.com）。
    签名（官方文档 SIGNED Endpoint 一节）：全部参数按发送顺序拼成
    query string，末尾加 &signature=HMAC-SHA256(secret, 该串) 的十六
    进制小写；请求头 X-MBX-APIKEY 带 api key；签名参数必含 timestamp
    （毫秒）与 recvWindow。GET/DELETE 参数放 URL query、POST 放
    application/x-www-form-urlencoded body，签名覆盖同一串、逐字一致。
    对上层（Executor）暴露与 Gate 版同名同形的方法与归一化数据形状
    （contract/size/entry_price/mode 等），交易所差异收敛在本类内。"""

    def __init__(self, cfg):
        self.key = cfg.get("api_key", "")
        self.secret = cfg.get("api_secret", "")
        self.demo = bool(cfg.get("demo", False))
        self.dry_run = bool(cfg.get("dry_run", True))
        self.base = TESTNET_BASE if self.demo else BASE
        self.account_mode = None  # 'single' 或 'dual'，--check/首次下单时读取
        self._offset_ms = None    # 服务器时间－本机时间（毫秒），懒校准
        self._info_cache = (0.0, {})  # exchangeInfo 归一化映射缓存（10 分钟）

    # ---- 签名与时间校准 ----
    def _signature(self, qs):
        return hmac.new(self.secret.encode("utf-8"), qs.encode("utf-8"),
                        hashlib.sha256).hexdigest()

    def _signed_qs(self, params, ts_ms=None):
        """把参数 dict（保持插入顺序）拼成带签名的完整参数串：
        原参数＋recvWindow＋timestamp 在前，signature 殿后"""
        pairs = [(k, str(v)) for k, v in (params or {}).items()]
        pairs.append(("recvWindow", str(RECV_WINDOW)))
        ts = int(ts_ms if ts_ms is not None
                 else time.time() * 1000 + (self._offset_ms or 0))
        pairs.append(("timestamp", str(ts)))
        qs = urllib.parse.urlencode(pairs)
        return qs + "&signature=" + self._signature(qs)

    def sync_time(self):
        """校准服务器时间偏移（GET /fapi/v1/time，公开接口）：
        offset＝serverTime－本机毫秒。失败返回 False、偏移保持原值"""
        try:
            r = self.request("GET", "/fapi/v1/time", signed=False)
            st = int(r.get("serverTime") or 0)
            if st > 0:
                self._offset_ms = st - int(time.time() * 1000)
                return True
        except Exception:
            pass
        return False

    def _ensure_offset(self):
        if self._offset_ms is None:
            if not self.sync_time():
                self._offset_ms = 0  # 校准失败先按 0 走，-1021 时再刷新

    # ---- 传输层 ----
    def request(self, method, path, params=None, signed=True):
        """params 为 dict（币安参数名→值，值在内部统一转 str）。
        只读 GET 遇传输层错误重试共 3 次（退避 1.5s/3s、每次重新签名）；
        -1021（timestamp 超窗）刷新时间偏移后 GET 可重试、POST 绝不
        重发；其余 HTTP 错误直接抛 RuntimeError（带币安 code/msg 原文）。
        POST/DELETE 绝不重试：结果未知时盲重试可能重复执行，宁可由
        状态机下一轮按 clientOrderId 反查核对（OKX/Gate 版同口径）"""
        if self.dry_run and method in ("POST", "DELETE", "PUT"):
            log(f"[演练] 不发送：{method} {path} {params}")
            return self._dry_response(method, path, params)
        if signed:
            self._ensure_offset()
        attempts = 3 if method == "GET" else 1
        for attempt in range(1, attempts + 1):
            if signed:
                qs = self._signed_qs(params)
            elif params:
                qs = urllib.parse.urlencode(
                    [(k, str(v)) for k, v in params.items()])
            else:
                qs = ""
            if method in ("GET", "DELETE"):
                url = self.base + path + (f"?{qs}" if qs else "")
                data = None
            else:
                url = self.base + path
                data = qs.encode("utf-8") if qs else None
            req = urllib.request.Request(url, method=method, data=data)
            req.add_header("User-Agent", BROWSER_UA)
            req.add_header("Accept", "application/json")
            if data is not None:
                req.add_header("Content-Type",
                               "application/x-www-form-urlencoded")
            if signed:
                req.add_header("X-MBX-APIKEY", self.key)
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    raw = resp.read().decode("utf-8")
                    return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as e:
                raw = e.read().decode("utf-8", "ignore")
                if '"code":-1021' in raw or '"code": -1021' in raw:
                    # 本机时钟偏移过期：刷新偏移；GET 在重试额度内重签
                    # 重发，POST 仍绝不重发（该请求已被服务器明确拒绝、
                    # 没有成交，下一轮状态机按 clientOrderId 反查裁决）
                    self.sync_time()
                    if method == "GET" and attempt < attempts:
                        continue
                raise RuntimeError(f"HTTP {e.code} {method} {path}: {raw[:300]}")
            except (urllib.error.URLError, OSError) as e:
                if attempt < attempts:
                    time.sleep(1.5 * attempt)
                    continue
                raise RuntimeError(f"网络错误 {method} {path}: {e}")

    def _dry_response(self, method, path, params):
        """演练模式下写操作的假成功响应（币安原始响应形状，供归一化
        层统一处理）：市价单直接 FILLED、algo 单 NEW"""
        p = params or {}
        if method == "POST" and path.endswith("/order"):
            return {"orderId": 990000001,
                    "clientOrderId": p.get("newClientOrderId", ""),
                    "symbol": p.get("symbol"), "status": "FILLED",
                    "executedQty": p.get("quantity", "0"),
                    "origQty": p.get("quantity", "0"), "avgPrice": "0",
                    "side": p.get("side"),
                    "positionSide": p.get("positionSide", "BOTH"),
                    "type": "MARKET"}
        if method == "POST" and path.endswith("/algoOrder"):
            return {"algoId": 990000002,
                    "clientAlgoId": p.get("clientAlgoId", ""),
                    "algoType": "CONDITIONAL", "orderType": p.get("type"),
                    "symbol": p.get("symbol"), "algoStatus": "NEW",
                    "triggerPrice": p.get("triggerPrice"),
                    "closePosition": p.get("closePosition") in ("true", True)}
        return {}

    # ---- 合约规格（exchangeInfo，整表缓存 10 分钟） ----
    def _info_map(self):
        ts, m = self._info_cache
        if m and time.time() - ts < 600:
            return m
        r = self.request("GET", "/fapi/v1/exchangeInfo", signed=False)
        out = {}
        for s in (r or {}).get("symbols", []):
            filters = {f.get("filterType"): f for f in s.get("filters", [])}
            pf = filters.get("PRICE_FILTER") or {}
            lot = filters.get("LOT_SIZE") or {}
            mlot = filters.get("MARKET_LOT_SIZE") or {}
            mn = filters.get("MIN_NOTIONAL") or {}
            out[s.get("symbol")] = {
                "name": s.get("symbol"),
                "status": s.get("status"),
                "contractType": s.get("contractType"),
                # 币安数量就是基础币数量、无 quanto 概念，置 "1" 只为
                # 与 Gate 版 contract_info 形状对齐（执行层不读它折算）
                "quanto_multiplier": "1",
                "order_price_round": pf.get("tickSize", "0.1"),
                "step_size": lot.get("stepSize", "0.001"),
                "order_size_min": lot.get("minQty", "0"),
                "order_size_max": (mlot.get("maxQty")
                                   or lot.get("maxQty") or "0"),
                "min_notional": mn.get("notional", "0"),
            }
        self._info_cache = (time.time(), out)
        return out

    def contract_info(self, symbol):
        """合约规格（公开接口）：tick/stepSize/minQty/maxQty/MIN_NOTIONAL；
        未上架/未在交易/非永续抛 InstrumentMissing"""
        m = self._info_map()
        info = m.get(symbol)
        if not info or info.get("status") != "TRADING" \
                or info.get("contractType") != "PERPETUAL":
            raise InstrumentMissing(symbol)
        return info

    def _fmt_qty(self, symbol, qty):
        """按合约 stepSize 格式化数量字符串；规格拉不到时退回 8 位小数
        去尾零（平仓等关键路径不因规格接口抖动而卡死）"""
        try:
            step = float(self.contract_info(symbol)["step_size"])
            return fmt_px(qty, step)
        except Exception:
            s = f"{qty:.8f}".rstrip("0").rstrip(".")
            return s or "0"

    def last_price(self, symbol):
        """最新成交价（市价单折算数量用）；读不到返回 None"""
        try:
            r = self.request("GET", "/fapi/v1/ticker/price",
                             params={"symbol": symbol}, signed=False)
            v = (r or {}).get("price")
            return float(v) if v not in (None, "") else None
        except Exception:
            return None

    def candles_15m(self, symbol, limit=5):
        """15m K 线（公开接口）：币安返回数组行 [开盘时间, o, h, l, c,
        ...]，归一化成 Gate 版的 dict 形状（含 "c"）；最后一根为进行
        中、其余已收盘"""
        r = self.request("GET", "/fapi/v1/klines",
                         params={"symbol": symbol, "interval": "15m",
                                 "limit": int(limit)}, signed=False)
        out = []
        for row in (r if isinstance(r, list) else []):
            try:
                out.append({"t": int(row[0]) // 1000, "o": row[1],
                            "h": row[2], "l": row[3], "c": row[4]})
            except (TypeError, ValueError, IndexError):
                continue
        return out

    # ---- 账户/持仓（归一化成 Gate 版形状） ----
    def futures_account(self):
        """GET /fapi/v2/account 归一化：total＝钱包余额（不含未实现
        盈亏，与 Gate 的 total 同口径）、unrealised_pnl、available"""
        r = self.request("GET", "/fapi/v2/account")
        return {"total": r.get("totalWalletBalance"),
                "unrealised_pnl": r.get("totalUnrealizedProfit"),
                "available": r.get("availableBalance"),
                "margin_total": r.get("totalMarginBalance"),
                "can_trade": r.get("canTrade"),
                "_raw": r}

    def get_account_mode(self):
        """持仓模式：'single'（单向）或 'dual'（双向）；读一次缓存。
        依据 GET /fapi/v1/positionSide/dual 的 dualSidePosition"""
        if self.account_mode:
            return self.account_mode
        r = self.request("GET", "/fapi/v1/positionSide/dual")
        self.account_mode = "dual" if r.get("dualSidePosition") else "single"
        return self.account_mode

    def available_usdt(self):
        """合约账户 USDT 可用余额；读不到时返回 None（调用方据此跳过预检，不拦单）"""
        try:
            v = self.futures_account().get("available")
            return float(v) if v not in (None, "") else None
        except Exception:
            return None

    def list_positions(self, symbol=None):
        """全部非零持仓行（可选按 symbol 过滤），归一化成 Gate 版
        形状：contract/size（带符号小数）/entry_price/liq_price/
        mark_price/margin/mode（single/dual_long/dual_short）/leverage。
        positionRisk 的 positionSide：单向恒 BOTH、双向 LONG/SHORT"""
        params = {"symbol": symbol} if symbol else None
        r = self.request("GET", "/fapi/v2/positionRisk", params=params)
        rows = r if isinstance(r, list) else []
        out = []
        for p in rows:
            try:
                amt = float(p.get("positionAmt") or 0)
            except (TypeError, ValueError):
                continue
            if amt == 0:
                continue
            ps = p.get("positionSide")
            mode = ("dual_long" if ps == "LONG"
                    else "dual_short" if ps == "SHORT" else "single")
            out.append({"contract": p.get("symbol"), "size": amt,
                        "entry_price": p.get("entryPrice"),
                        "liq_price": p.get("liquidationPrice"),
                        "mark_price": p.get("markPrice"),
                        "margin": p.get("isolatedMargin"),
                        "unrealised_pnl": p.get("unRealizedProfit"),
                        "mode": mode, "leverage": p.get("leverage"),
                        "margin_type": p.get("marginType")})
        return out

    def get_position(self, symbol):
        rows = self.list_positions(symbol)
        if rows:
            return rows[0]
        return {"contract": symbol, "size": 0, "entry_price": "0",
                "mode": "single"}

    def position_close(self, symbol=None, limit=20):
        """平仓盈亏流水（GET /fapi/v1/income，incomeType=REALIZED_PNL）：
        逐条收入事件，归一化成 Gate 版形状——contract/time（epoch 秒）/
        pnl；币安 income 不带开/平仓价，long_price/short_price 填 None
        （快照 close_px 随之为空，与 OKX/Gate 的口径差）"""
        params = {"incomeType": "REALIZED_PNL", "limit": 100}
        if symbol:
            params["symbol"] = symbol
        r = self.request("GET", "/fapi/v1/income", params=params)
        rows = r if isinstance(r, list) else []

        def _t(x):
            try:
                return float(x.get("time") or 0)
            except (TypeError, ValueError):
                return 0.0
        rows.sort(key=_t, reverse=True)
        out = []
        for h in rows[:int(limit)]:
            out.append({"contract": h.get("symbol"),
                        "time": _t(h) / 1000.0,
                        "pnl": h.get("income"),
                        "side": None, "long_price": None,
                        "short_price": None})
        return out

    # ---- 写操作 ----
    def set_leverage(self, symbol, leverage):
        """逐仓＋杠杆：先 POST /fapi/v1/marginType=ISOLATED（已是逐仓
        返回 -4046「No need to change margin type」，视为成功吞掉），
        再 POST /fapi/v1/leverage（与 OKX 版 isolated 口径一致）"""
        try:
            self.request("POST", "/fapi/v1/marginType",
                         params={"symbol": symbol, "marginType": "ISOLATED"})
        except RuntimeError as e:
            if "-4046" not in str(e):
                raise
        return self.request("POST", "/fapi/v1/leverage",
                            params={"symbol": symbol,
                                    "leverage": int(leverage)})

    def _norm_order(self, r):
        """币安订单响应/查询行 → Gate 版形状：id/contract/size（带符号
        原始数量）/status（open|finished）/finish_as/fill_price/left/text"""
        try:
            orig = float(r.get("origQty") or 0)
        except (TypeError, ValueError):
            orig = 0.0
        try:
            execq = float(r.get("executedQty") or 0)
        except (TypeError, ValueError):
            execq = 0.0
        status = str(r.get("status") or "")
        is_open = status in ("NEW", "PARTIALLY_FILLED")
        return {"id": r.get("orderId"), "contract": r.get("symbol"),
                "size": orig if r.get("side") != "SELL" else -orig,
                "price": "0",
                "status": "open" if is_open else "finished",
                "finish_as": "filled" if status == "FILLED" else "cancelled",
                "fill_price": r.get("avgPrice"),
                "left": orig - execq,
                "text": r.get("clientOrderId")}

    def place_order(self, body):
        """下单（入参为执行层归一化 body，与 Gate 版同形：contract/
        size（带符号小数；全平为 0＋close 或 auto_size）/price/tif/
        text/reduce_only）。翻译成币安市价单：
        - 开仓：side 由 size 符号定；双向模式带 positionSide（BUY→
          LONG、SELL→SHORT），单向不带；
        - 全平（close/auto_size）：先查 positionRisk 取该方向仓位全量，
          市价反向平；单向带 reduceOnly=true、双向带 positionSide；
        - 部分平（reduce_only）：数量取 body.size 绝对值，单向带
          reduceOnly、双向按被平仓位带 positionSide；
        newOrderRespType=RESULT 让市价单直接返回最终成交结果"""
        symbol = body["contract"]
        size = float(body.get("size") or 0)
        mode = self.get_account_mode()
        params = {"symbol": symbol, "type": "MARKET",
                  "newOrderRespType": "RESULT"}
        if body.get("text"):
            params["newClientOrderId"] = body["text"]
        if body.get("close") or body.get("auto_size"):
            rows = self.list_positions(symbol)
            target = None
            if body.get("auto_size"):
                want = ("dual_long" if body["auto_size"] == "close_long"
                        else "dual_short")
                for row in rows:
                    if row.get("mode") == want:
                        target = row
                        break
            elif rows:
                target = rows[0]
            if target is None:
                raise RuntimeError(f"全平失败：{symbol} 无对应持仓可平")
            amt = float(target.get("size") or 0)
            is_long = amt > 0
            params["side"] = "SELL" if is_long else "BUY"
            params["quantity"] = self._fmt_qty(symbol, abs(amt))
            if mode == "dual":
                params["positionSide"] = "LONG" if is_long else "SHORT"
            else:
                params["reduceOnly"] = "true"
        elif body.get("reduce_only"):
            params["side"] = "BUY" if size > 0 else "SELL"
            params["quantity"] = self._fmt_qty(symbol, abs(size))
            if mode == "dual":
                want_long = size < 0  # 卖出平的是多仓、买入平的是空仓
                params["positionSide"] = "LONG" if want_long else "SHORT"
            else:
                params["reduceOnly"] = "true"
        else:
            params["side"] = "BUY" if size > 0 else "SELL"
            params["quantity"] = self._fmt_qty(symbol, abs(size))
            if mode == "dual":
                params["positionSide"] = ("LONG" if size > 0 else "SHORT")
        r = self.request("POST", "/fapi/v1/order", params=params)
        return self._norm_order(r)

    def get_order(self, order_id, symbol):
        """查单（币安必须带 symbol）：GET /fapi/v1/order"""
        r = self.request("GET", "/fapi/v1/order",
                         params={"symbol": symbol, "orderId": order_id})
        return self._norm_order(r)

    def list_orders(self, symbol, status):
        """open → GET /fapi/v1/openOrders；finished → GET /fapi/v1/
        allOrders（近 100 条）过滤已结束状态；均归一化"""
        if status == "open":
            r = self.request("GET", "/fapi/v1/openOrders",
                             params={"symbol": symbol})
            rows = r if isinstance(r, list) else []
            return [self._norm_order(x) for x in rows]
        r = self.request("GET", "/fapi/v1/allOrders",
                         params={"symbol": symbol, "limit": 100})
        rows = r if isinstance(r, list) else []
        return [self._norm_order(x) for x in rows
                if x.get("status") not in ("NEW", "PARTIALLY_FILLED")]

    def find_order_by_text(self, symbol, text):
        """下单前反查（按 newClientOrderId 对位）：先 open 后 finished
        （allOrders）；找到返回归一化订单 dict，确认没有返回 None；
        查询本身失败抛异常（调用方绝不盲下）"""
        for status in ("open", "finished"):
            for row in self.list_orders(symbol, status):
                if row.get("text") == text:
                    return row
        return None

    def cancel_order(self, order_id, symbol):
        r = self.request("DELETE", "/fapi/v1/order",
                         params={"symbol": symbol, "orderId": order_id})
        return self._norm_order(r)

    # ---- TP/SL：Algo Order 接口（2025-12-09 起条件单的唯一入口） ----
    def create_price_order(self, body):
        """挂 TP/SL（入参为执行层归一化 body，与 Gate 版同形：
        initial{contract,text,...}＋trigger{price,rule}＋order_type）。
        翻译成 POST /fapi/v1/algoOrder：algoType=CONDITIONAL、
        triggerPrice、closePosition=true（全平语义、不带 quantity）、
        workingType=CONTRACT_PRICE（最新价触发，与 OKX/Gate 版口径
        一致）；order_type＋rule → type 的映射：平多 rule 1＝
        TAKE_PROFIT_MARKET、rule 2＝STOP_MARKET；平空镜像（rule 1＝
        STOP_MARKET、rule 2＝TAKE_PROFIT_MARKET）；side 平多 SELL、
        平空 BUY；双向模式带 positionSide"""
        initial = body.get("initial") or {}
        trigger = body.get("trigger") or {}
        symbol = initial.get("contract")
        order_type = body.get("order_type")
        is_long_pos = order_type == "close-long-position"
        rule = trigger.get("rule")
        if is_long_pos:
            typ = "TAKE_PROFIT_MARKET" if rule == 1 else "STOP_MARKET"
        else:
            typ = "STOP_MARKET" if rule == 1 else "TAKE_PROFIT_MARKET"
        params = {"algoType": "CONDITIONAL", "symbol": symbol,
                  "side": "SELL" if is_long_pos else "BUY",
                  "type": typ, "triggerPrice": str(trigger.get("price")),
                  "closePosition": "true", "workingType": "CONTRACT_PRICE"}
        if initial.get("text"):
            params["clientAlgoId"] = initial["text"]
        if self.get_account_mode() == "dual":
            params["positionSide"] = "LONG" if is_long_pos else "SHORT"
        r = self.request("POST", "/fapi/v1/algoOrder", params=params)
        return {"id": r.get("algoId"), "status": "open",
                "initial": initial, "trigger": trigger}

    def list_price_orders(self, symbol=None, status="open"):
        """在挂 algo 单（GET /fapi/v1/openAlgoOrders）归一化成 Gate 版
        形状：id/order_type（close-long/short-position）/trigger
        {price（按 tick 规范化字符串）, rule}/initial{contract, size,
        text, close}——执行层的认单逻辑（order_type＋触发价＋rule
        三对位）不感知交易所差异"""
        params = {"symbol": symbol} if symbol else None
        r = self.request("GET", "/fapi/v1/openAlgoOrders", params=params)
        rows = r if isinstance(r, list) else []
        out = []
        for po in rows:
            sym = po.get("symbol")
            ps = po.get("positionSide")
            if ps == "LONG" or (ps in (None, "BOTH")
                                and po.get("side") == "SELL"):
                ot = "close-long-position"
            else:
                ot = "close-short-position"
            typ = po.get("orderType")
            if ot == "close-long-position":
                rule = 1 if typ == "TAKE_PROFIT_MARKET" else 2
            else:
                rule = 1 if typ == "STOP_MARKET" else 2
            px = po.get("triggerPrice")
            try:
                tick = float(self.contract_info(sym)["order_price_round"])
                px = fmt_px(float(px), tick)
            except Exception:
                px = str(px)
            try:
                q = float(po.get("quantity") or 0)
            except (TypeError, ValueError):
                q = 0.0
            out.append({"id": po.get("algoId"), "order_type": ot,
                        "trigger": {"price": px, "rule": rule},
                        "initial": {"contract": sym, "size": q,
                                    "text": po.get("clientAlgoId"),
                                    "close": bool(po.get("closePosition"))},
                        "status": "open"})
        return out

    def cancel_price_order(self, order_id):
        """撤 algo 单：DELETE /fapi/v1/algoOrder（algoId 定位即可）"""
        return self.request("DELETE", "/fapi/v1/algoOrder",
                            params={"algoId": order_id})


class InsufficientBalance(Exception):
    """可用余额不足：不是计划无效，等资金释放或计划过期，不刷屏重试"""
    def __init__(self, oid, avail, need):
        super().__init__(f"可用余额 {avail:.2f}U < 本单所需 {need:.2f}U")
        self.oid = oid
        self.avail = avail
        self.need = need


class InstrumentMissing(Exception):
    """币安未上架该永续：该单实盘下不了，跳过（只记实验账）"""


class SkipPlan(Exception):
    """计划本身不可下（保证金超配置上限/数量低于最小）：标记已处理，不再重试"""


class BudgetWait(Exception):
    """今日最大亏损预算暂时不够：不标记已处理，等预算释放（跨日重置）后自动重试"""


# ---------------- 工具 ----------------

def to_binance_symbol(symbol):
    """计划 symbol → 币安合约名：与币安原生一致（BTCUSDT），仅做归一
    化（大写、去连字符/下划线）。本执行器只做 USDT 本位永续"""
    return symbol.upper().replace("-", "").replace("_", "")


def from_binance_symbol(symbol):
    """币安合约名 → 计划 symbol 口径：原生同名、恒等返回"""
    return symbol


def _text_for(plan_id, suffix=""):
    """币安自定义 id（下单 newClientOrderId 与 algo 单 clientAlgoId
    共用同一函数，防两处漂移）：官方规则
    ^[\\.A-Z\\:/a-z0-9_-]{1,36}$；沿用跨通道一致的 "t-" 前缀＋后缀
    ≤28 字节、只许 [0-9A-Za-z_.-]（总长 ≤30、在 36 上限内）"""
    base = re.sub(r"[^0-9A-Za-z_.\-]", "-", str(plan_id))
    return "t-" + (base + suffix)[:28]


def round_step(value, step):
    if step <= 0:
        return value
    q = value / step
    # 浮点误差修正：38.9/0.1 = 388.99999…，直接 floor 会错降一档，加相对 epsilon
    return math.floor(q + max(1e-9, abs(q) * 1e-12)) * step


def fmt_px(value, tick):
    # 按 tick 向下取整并格式化；小数位数从 tick 的十进制指数推
    from decimal import Decimal
    v = round_step(value, tick)
    dec = max(0, -Decimal(str(tick)).as_tuple().exponent)
    return f"{v:.{dec}f}"


def _ver_tuple(v):
    """语义版本转可比较元组："0.1.0" → (0, 1, 0)；解析不了返回 None"""
    try:
        return tuple(int(x) for x in str(v).strip().split("."))
    except (TypeError, ValueError):
        return None


def _parse_feed_seq(txt):
    """解析 feed_seq_binance.txt：新格式 "N:sha256hex" → (N, hash)；旧
    格式纯整数 "N" → (N, None)（无哈希、照旧接受、视为未校验）；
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
    """币安通道 ntfy 主题名：由主密钥派生——"bnbfd-"＋sha256(master
    ＋b"|binance") 前 24 位十六进制。与 OKX 版的 "okxfd-"＋sha256
    (master)、Gate 版的 "gatefd-"＋sha256(master＋b"|gate") 派生口径
    都不同：三通道共用同一主密钥，话题也永不串扰（主题名公开也解不
    开密文）。与 feed_push.py 的 _ntfy_topic_binance 必须逐字一致"""
    return "bnbfd-" + hashlib.sha256(master + b"|binance").hexdigest()[:24]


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
        self.client = BinanceClient(cfg)
        self.state = load_json(STATE_PATH, {"handled": {}, "placed": [], "day": "", "day_maxloss": 0.0})
        self.state.setdefault("watching", [])
        self.state.setdefault("handled_commands", {})  # 已执行平仓指令 id（防重复平）
        self.state.setdefault("halted", False)  # 远程开关：True 时停新单（halt/resume 指令维护）
        self._throttle = {}
        self._last_beat = 0.0
        self._last_sync = 0.0
        self._last_snapshot = 0.0  # 快照上报节流（内存时间戳，重启后首轮可立即报）
        self._ntfy_thread = None  # ntfy 订阅线程（无密钥时不启、恒为 None）
        self._ntfy_lock = threading.Lock()  # 订阅线程落盘/state 推进的串行锁
        self._last_ntfy_check = 0.0  # 懒加载复查节流（0＝首轮立即查）
        self._ntfy_seen = {}  # ntfy 流内已落盘的最大序号（内存高水位，防乱序旧消息回落覆盖）
        self._no_exec = False  # 自测时置 True：自更新只校验换文件、不真的重启进程
        self.breakeven_enabled = True  # 保本移位开关；--once 模式由 main() 关掉
        self._roll_day()

    def _log_throttled(self, key, msg, minutes=30):
        """同一 key 的重复日志最多每 minutes 分钟一条，防失败刷屏"""
        now = time.time()
        if now - self._throttle.get(key, 0) >= minutes * 60:
            log(msg)
            self._throttle[key] = now

    def _roll_day(self):
        today = datetime.now().strftime("%Y-%m-%d")
        if self.state.get("day") != today:
            self.state["day"] = today
            self.state["day_realized_loss"] = 0.0
            save_json(STATE_PATH, self.state)

    def _budget_used(self):
        """今日预算占用＝在场风险（挂单/持仓中各单最大亏损，现算）＋今日已实现亏损。
        单子了结即自动释放占用"""
        open_risk = sum(float(p.get("risk") or 0) for p in self.state.get("placed", []))
        open_risk += sum(float(w.get("risk") or 0) for w in self.state.get("watching", []))
        return open_risk + float(self.state.get("day_realized_loss", 0.0))

    def _realized_pnl_latest(self, contract, since_ts=None):
        """从币安 income 流水取该合约已平仓的实现盈亏（U）；取不到返回 None。
        income（REALIZED_PNL）是逐条收入事件（不像 OKX positions-history
        按仓位聚合）：给了 since_ts（epoch 秒）时，把时间 ≥ (since_ts
        −300 秒) 的合格行 income 求和（本组的一次全平通常就是一行，
        部分平多行也应合并计）；无合格行返回 None 走 risk 回退，防把
        上一集的盈亏记到本集头上（OKX 版 F9 同口径）。since_ts 为 None
        时取最新一行（旧行为）。"""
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
        for r in rows:
            if _t(r) >= floor:
                try:
                    tot += float(r.get("pnl") or 0)
                    found = True
                except (TypeError, ValueError):
                    continue
        return tot if found else None

    # ---- 平仓订单体（全平语义，place_plan 自保与平仓指令共用）----
    def _full_close_body(self, contract, direction, mode, text):
        """构造全平市价单（归一化 body，客户端翻译成币安市价单：查
        positionRisk 取全量、反向平仓；单向 reduceOnly、双向带
        positionSide）：单向模式 close=true＋size=0；双向模式
        auto_size=close_long/close_short＋size=0"""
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

    # ---- 止盈止损触发单（币安走 algoOrder，成交后另挂）----
    def _ensure_tpsl(self, o, contract, mode, tick):
        """为已成交仓位确保 TP1 与止损两张 algo 触发单都在，返回
        (tp_order_id, sl_order_id)。识别靠 order_type＋trigger 价＋rule
        （与计划的 tp_px/sl_px 对位，归一化层已把币安 orderType/side
        映射回这套口径），已存在的不重复挂。
        顺序：先止损后止盈——止损挂失败＝仓位无保护，立即市价全平
        自保并抛 SkipPlan（计划标已处理，仓位已平、不留裸奔仓）；
        止盈挂失败只记日志（仓位有止损保护，TP 可后续补挂处理）。"""
        is_long = o["direction"] == "long"
        order_type = "close-long-position" if is_long else "close-short-position"
        sl_rule = 2 if is_long else 1   # 多头止损：价 ≤ 触发价；空头镜像
        tp_rule = 1 if is_long else 2
        sl_px = fmt_px(float(o["stop"]), tick)
        tp_px = fmt_px(float(o["take_profit"]), tick)
        try:
            existing = self.client.list_price_orders(contract, "open")
        except Exception:
            existing = []
        found = {}
        for po in existing:
            if po.get("order_type") != order_type:
                continue
            trg = po.get("trigger") or {}
            key = (str(trg.get("price")), trg.get("rule"))
            if key == (sl_px, sl_rule):
                found["sl"] = po.get("id")
            elif key == (tp_px, tp_rule):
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
                self._emergency_close(contract, o["direction"], mode, o["id"])
                raise SkipPlan("止损触发单挂失败，已市价全平自保（仓位未留裸奔）")
            if sl_id is None:
                log(f"错误：{o['id']} 止损触发单响应无 id，立即市价全平自保")
                self._emergency_close(contract, o["direction"], mode, o["id"])
                raise SkipPlan("止损触发单响应异常，已市价全平自保（仓位未留裸奔）")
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

    # ---- 下单：正式单（只做市价即时单，条件单在入口被 _policy_skip 拦下）----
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
        contract = to_binance_symbol(o["symbol"])
        info = self.client.contract_info(contract)
        tick = float(info["order_price_round"])
        step = float(info["step_size"])
        min_qty = float(info["order_size_min"])
        max_qty = float(info.get("order_size_max") or 0)
        min_notional = float(info.get("min_notional") or 0)
        lever = int(o.get("leverage", 5))
        margin = float(o["margin_usdt"])
        entry = float(o["entry"])
        market = bool(o.get("market"))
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
            # 拉不到现价绝不用计划 entry 估算数量下市价单，本轮暂缓、下轮重试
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
        # 数量：币安 quantity 为基础币小数数量，按 stepSize 向下取整
        # （名义÷现价；无 Gate 的整数张/quanto 概念）
        size = round_step(notional / ref_entry, step)
        if size < min_qty:
            raise SkipPlan(f"名义 {notional}U 折合数量 {size} < 最小数量 {min_qty}")
        if min_notional and size * ref_entry < min_notional:
            raise SkipPlan(f"名义 {size * ref_entry:.2f}U < 最小名义额 {min_notional}U（MIN_NOTIONAL）")
        if max_qty and size > max_qty:
            size = round_step(max_qty, step)
        signed_size = size if is_long else -size
        tp = float(o["take_profit"])
        text = _text_for(o["id"])

        def _record_placed(ord_id, filled_sz, entry_used, tp_id, sl_id):
            """把一笔已在币安存在的入场单记入 placed，并同一次落盘写好
            handled——placed 与 handled 原子落盘，防落盘间隙进程被杀后
            出现“单下了、状态没记”的失忆重下"""
            self.state["placed"].append({
                "plan_id": o["id"], "inst": contract, "ordId": ord_id,
                "placed_at": time.time(), "leg": "tp1",
                "pos_side": "net" if mode == "single" else o["direction"],
                "timeout_hours": float(o.get("entry_timeout_hours", 4)),
                "risk": ml,
                # 保本移位所需：入场（实际成交均价）/止损/止盈/方向/数量，
                # 以及 TP/SL 触发单 id 与实际发送的触发价字符串（认单对位用）
                "entry": entry_used, "stop": float(o["stop"]), "take_profit": tp,
                "direction": o["direction"], "sz": str(filled_sz),
                "sl_px": fmt_px(float(o["stop"]), tick), "tp_px": fmt_px(tp, tick),
                "tp_order_id": tp_id, "sl_order_id": sl_id,
            })
            self.state["handled"][o["id"]] = ("placed_after_trigger"
                                              if o.get("kind") == "conditional" else "placed")
            if not self.client.dry_run:
                save_json(STATE_PATH, self.state)

        # 下单前按 newClientOrderId 反查（防上一轮 POST 响应丢失后重复
        # 下单）：单已存在（且不是已取消）就收编——补齐 TP/SL 后记入
        # placed、不再重复下单；反查本身失败 → 本轮不下单（绝不盲下）
        try:
            found = self.client.find_order_by_text(contract, text)
        except Exception as e:
            raise BudgetWait(f"下单前按 clientOrderId 反查失败（{e}），本轮不下 {o['id']}，下一轮重试")
        if found is not None and found.get("finish_as") != "cancelled":
            filled = abs(float(found.get("size") or 0)) - abs(float(found.get("left") or 0))
            if filled > 0 or found.get("status") == "open":
                fill_px = 0.0
                try:
                    fill_px = float(found.get("fill_price") or 0)
                except (TypeError, ValueError):
                    fill_px = 0.0
                tp_id, sl_id = self._ensure_tpsl(o, contract, mode, tick)
                _record_placed(found.get("id"), filled if filled > 0 else size,
                               fill_px if fill_px > 0 else ref_entry, tp_id, sl_id)
                log(f"收编 {o['id']}：clientOrderId 反查发现该单已在币安（id={found.get('id')} "
                    f"status={found.get('status')}），不再重复下单，已记入跟踪")
                return True
            # 已结束且零成交（IOC 未成交等）：视为不存在，照常往下走正常下单
        body = {"contract": contract, "size": signed_size, "price": "0",
                "tif": "ioc", "text": text}
        try:
            r = self.client.place_order(body)
        except RuntimeError as e:
            # 余额不足类拒绝（币安 -2019 Margin is insufficient）：
            # 等资金释放，不刷屏、不标已处理
            if "-2019" in str(e) or "Margin is insufficient" in str(e) \
                    or "BALANCE" in str(e) or "INSUFFICIENT" in str(e):
                raise InsufficientBalance(o["id"], avail if avail is not None else 0, margin)
            raise
        if not isinstance(r, dict) or not r.get("id"):
            raise RuntimeError(f"币安下单响应异常：{json.dumps(r, ensure_ascii=False)[:200]}")
        filled = abs(float(r.get("size") or signed_size)) - abs(float(r.get("left") or 0))
        if filled <= 0:
            # 市价单零成交（盘口无量/被拒剩）：不标已处理，下一轮重试
            raise RuntimeError(f"市价单未成交（finish_as={r.get('finish_as')} left={r.get('left')}），下一轮重试")
        entry_used = ref_entry
        try:
            fp = float(r.get("fill_price") or 0)
            if fp > 0:
                entry_used = fp
        except (TypeError, ValueError):
            pass
        log(f"已下单 {o['id']}：{contract} {o['direction']} 市价 入场 {entry_used} "
            f"止损 {o['stop']} 止盈 {tp} 数量 {filled} orderId={r['id']}")
        tp_id, sl_id = self._ensure_tpsl(o, contract, mode, tick)
        _record_placed(r["id"], filled, entry_used, tp_id, sl_id)
        return True

    # ---- 条件单触发判定：最近一根已收盘 15m K 线（条件单现被口径拦截，
    # 本方法与 OKX/Gate 版同为保留实现，触发口径一致）----
    def trigger_hit(self, o):
        contract = to_binance_symbol(o["symbol"])
        candles = self.client.candles_15m(contract, 5)
        if len(candles) < 2:
            return False
        trig = float(o["trigger_price"])
        # K 线最后一根为进行中，倒数第二根为最近已收盘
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
        """实盘口径（2026-12-01 用户指令，OKX/Gate 版同）：只做现价即时
        单——条件单与非市价单不下实盘"""
        if o.get("kind") == "conditional":
            return "条件单不下实盘（只记试验账）"
        if not o.get("market"):
            return "非现价即时单（实盘只下带 market 标记的市价单）"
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
            save_json(STATE_PATH, self.state)
            sys.exit(0)
        if time.time() - self._last_sync >= FEED_SYNC_SECONDS:
            self._sync_feed()
        # 账户快照上报（内部自带 5 分钟节流与 token 开关，失败不进主循环）
        self._maybe_upload_snapshot()
        # ntfy 快车道懒加载（内部自带 60 秒复查节流；密钥出现自动拉起
        # 订阅线程，无密钥整段静默，失败不进主循环）
        self._maybe_start_ntfy()
        orders = load_json(ORDERS_PATH, [])
        # 远程开关 halted：跳过全部新计划下单（不标 handled、不动
        # orders 文件）；指令同步已在上方 _sync_feed 完成（resume 靠
        # 它解除），仓位管理/保本/快照上报在下方照常
        if self.state.get("halted"):
            self._log_throttled("halted", "已暂停（halt），本轮跳过新单")
        for o in ([] if self.state.get("halted") else orders):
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
                    self.client.contract_info(to_binance_symbol(o["symbol"]))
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
                log(f"跳过 {oid}：币安未上架 {e}，该单实盘下不了（只记实验账）")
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
                save_json(STATE_PATH, self.state)
        if not dry:
            self.manage_placed()
            self.reconcile_positions()
            self.manage_tp_orders()
            self.backfill_breakeven_fields()
            self.manage_breakeven()
            self._heartbeat(orders)


    def manage_placed(self):
        """逐笔跟踪已下单：触发单认单（仓位在＋algo 单在→继续）、
        仓位消失→用 income 盈亏收官（了结/预算回补/保本尾巴的盈亏认
        定）；部分成交按已成交比例切分（F14a 口径）；币安 algo 单消失
        而仓位还在 → 立即补挂（防裸奔，仓位无保护比 OKX/Gate 的
        in-order attach 更脆弱）；入口单被取消/未全成交→按已成交量记
        账，仓位还在则下轮走补录"""
        now = time.time()
        keep = []
        for p in self.state["placed"]:
            gone = False
            try:
                o = self.client.get_order(p["ordId"], p["inst"])
                if o.get("status") == "finished":
                    filled = abs(float(o.get("size") or 0)) - abs(float(o.get("left") or 0))
                    if filled <= 0:
                        gone = True  # 已结束但零成交（被取消）：无仓位，了结跟踪
                    elif float(p.get("sz") or 0) > filled:
                        log(f"更正 {p['plan_id']} 记录数量：币安实际成交 {filled} < 记录 {p.get('sz')}，"
                            f"按实际成交量记账（浮盈与 R 按比例缩放）")
                        p["sz"] = str(filled)
                        if filled > 0 and abs(float(o.get("size") or 0)) > 0:
                            _rf = filled / abs(float(o.get("size") or 0))
                            if _rf < 1:
                                log(f"{p['plan_id']} 部分成交风险按比例切分：risk "
                                    f"{float(p.get('risk') or 0):.2f}U → "
                                    f"{float(p.get('risk') or 0) * _rf:.2f}U")
                                p["risk"] = float(p.get("risk") or 0) * _rf
            except Exception as e:
                self._log_throttled(f"getord:{p['plan_id']}",
                                    f"警告：查单 {p['plan_id']} 失败（{e}），本轮跳过跟踪、保留待下轮",
                                    minutes=30)
            if not gone:
                # 仓位与 TP/SL 在挂状态核查（币安 algo 单不随仓位自动消失，
                # 仓位没了 algo 单可能还在挂着——必须先确认仓位）
                try:
                    pos = self.client.get_position(p["inst"])
                    sz_now = float(pos.get("size") or 0)
                except Exception:
                    sz_now = None
                if sz_now is not None and sz_now == 0:
                    # 仓位已消失：TP/SL 触价平仓（或人工平）→ 了结跟踪；
                    # 撤掉可能残留的孤儿 algo 单（closePosition 单残留会
                    # 在同标的下一次开仓后误触发，必须清掉）
                    try:
                        for po in self.client.list_price_orders(p["inst"], "open"):
                            try:
                                self.client.cancel_price_order(po.get("id"))
                            except Exception:
                                pass
                    except Exception:
                        pass
                    gone = True
                    closed_by = None
                    # 保本移位过的单了结时先查 income：盈亏 > 风险额 1%
                    # 判保本成功（真赚）、≈0 判保本平仓（BE 尾巴）、
                    # 明显负判止损；先查 income 免得把 BE 成功误判止损
                    # （OKX 版 F14b 口径）
                    if p.get("be_moved"):
                        pnl_chk = self._realized_pnl_latest(p["inst"], p.get("placed_at"))
                        if pnl_chk is not None and pnl_chk > float(p.get("risk") or 0) * 0.01:
                            closed_by = "tp1"
                        elif pnl_chk is not None and pnl_chk > -float(p.get("risk") or 0) * 0.01:
                            closed_by = "be"
                    if closed_by is None:
                        closed_by = "tp1"  # 币安无逐仓平仓原因字段：仓位消失即按目标了结记（见差异清单）
                    pnl = self._realized_pnl_latest(p["inst"], p.get("placed_at"))
                    if pnl is None:
                        pnl = float(p.get("risk") or 0) if closed_by in ("tp1", "be") \
                            else -float(p.get("risk") or 0)
                    if pnl < 0:
                        self.state["day_realized_loss"] = \
                            float(self.state.get("day_realized_loss", 0)) + (-pnl)
                    log(f"{p['plan_id']} 已了结（{closed_by}）：{p['inst']} 仓位消失，"
                        f"盈亏 {'+' if pnl >= 0 else ''}{pnl:.2f}U（币安 income 口径）")
                elif sz_now is not None and sz_now != 0:
                    # 仓位还在：核 TP/SL algo 单是否都在；缺哪张补哪张
                    # （补挂逻辑与 _ensure_tpsl 同口径，走 manage_tp_orders
                    # 的认单方式：这里只在缺失时调 _ensure_tpsl 重建）
                    try:
                        open_po = self.client.list_price_orders(p["inst"], "open")
                        ids = {str(x.get("id")) for x in open_po}
                        need = False
                        if p.get("sl_order_id") and str(p["sl_order_id"]) not in ids:
                            need = True
                        if p.get("tp_order_id") and str(p["tp_order_id"]) not in ids:
                            need = True
                        if need:
                            info = self.client.contract_info(p["inst"])
                            tick = float(info["order_price_round"])
                            mode = "dual" if str(p.get("pos_side")) in ("long", "short") \
                                else "single"
                            o_plan = {"id": p["plan_id"], "direction": p["direction"],
                                      "stop": float(p["stop"]),
                                      "take_profit": float(p["take_profit"])}
                            tp_id, sl_id = self._ensure_tpsl(o_plan, p["inst"], mode, tick)
                            p["tp_order_id"] = tp_id or p.get("tp_order_id")
                            p["sl_order_id"] = sl_id or p.get("sl_order_id")
                            log(f"{p['plan_id']} TP/SL algo 单缺失已补挂（tp={tp_id} sl={sl_id}）")
                    except SkipPlan:
                        gone = True  # 止损补挂失败且已自保全平
                    except Exception as e:
                        self._log_throttled(f"tpslchk:{p['plan_id']}",
                                            f"警告：{p['plan_id']} TP/SL 在挂核查失败（{e}），下一轮再查",
                                            minutes=30)
            if not gone:
                keep.append(p)
        self.state["placed"] = keep

    def reconcile_positions(self):
        """对账：币安有仓位、state 里没有的 → 补录跟踪（重启/状态丢失
        后自愈）。补录只在能无歧义推出 TP/SL 时做：持仓均价＋在挂
        algo 单认价（rule 口径认止损/止盈）；推不出的不动、不发任何单"""
        try:
            positions = self.client.list_positions()
        except Exception as e:
            log(f"对账跳过：拉持仓失败 {e}")
            return
        known = {p["inst"] for p in self.state.get("placed", [])}
        known |= {w["inst"] for w in self.state.get("watching", [])}
        for pos in positions:
            contract = pos.get("contract")
            if not contract or contract in known:
                continue
            try:
                sz = float(pos.get("size") or 0)
                entry = float(pos.get("entry_price") or 0)
            except (TypeError, ValueError):
                continue
            if sz == 0 or entry <= 0:
                continue
            direction = "long" if sz > 0 else "short"
            mode = pos.get("mode") or "single"
            sl_px = tp_px = None
            sl_id = tp_id = None
            try:
                for po in self.client.list_price_orders(contract, "open"):
                    if po.get("order_type") != ("close-long-position" if direction == "long"
                                                else "close-short-position"):
                        continue
                    rule = (po.get("trigger") or {}).get("rule")
                    px = (po.get("trigger") or {}).get("price")
                    if direction == "long":
                        if rule == 2:
                            sl_px, sl_id = px, po.get("id")
                        elif rule == 1:
                            tp_px, tp_id = px, po.get("id")
                    else:
                        if rule == 1:
                            sl_px, sl_id = px, po.get("id")
                        elif rule == 2:
                            tp_px, tp_id = px, po.get("id")
            except Exception:
                pass
            if sl_px is None or tp_px is None:
                self._log_throttled(
                    f"reconcile:{contract}",
                    f"对账发现未跟踪仓位 {contract} size={sz} entry={entry}，"
                    f"但在挂 algo 单推不出止损/止盈（sl={sl_px} tp={tp_px}），不自动补录、请人工核对",
                    minutes=60)
                continue
            stop = float(sl_px); tp = float(tp_px)
            risk = abs(entry - stop) / entry * abs(sz) * entry
            self.state["placed"].append({
                "plan_id": f"AUTO-{contract}",
                "inst": contract, "ordId": None, "placed_at": time.time(),
                "leg": "tp1",
                "pos_side": "net" if mode == "single" else direction,
                "timeout_hours": 0, "risk": risk,
                "entry": entry, "stop": stop, "take_profit": tp,
                "direction": direction, "sz": str(abs(sz)),
                "sl_px": str(sl_px), "tp_px": str(tp_px),
                "tp_order_id": tp_id, "sl_order_id": sl_id,
                "backfilled": True,
            })
            log(f"对账补录：{contract} {direction} 均价 {entry} 止损 {stop} 止盈 {tp} "
                f"数量 {abs(sz)} 已纳入跟踪（保本移位将自动接管）")
            known.add(contract)

    def manage_tp_orders(self):
        """止盈在挂补挂（v0.1.0 已含，Gate 版 v0.1.1 才补齐的同款逻辑）：
        对 state 里在跟踪、仓位还在的仓位逐个核在挂 algo 单——止盈单
        消失（被撤/过期）而止损单还在时，按计划止盈价补挂一张；止损单
        也消失的归 manage_placed 的缺失补挂处理，这里不动（防两处
        重复挂）。只补挂、不改任何价位"""
        for p in list(self.state.get("placed", [])):
            if p.get("ordId") is None:
                continue  # 补录仓位的 TP/SL 已由在挂单认领，不重复处理
            try:
                pos = self.client.get_position(p["inst"])
                if float(pos.get("size") or 0) == 0:
                    continue
                open_po = self.client.list_price_orders(p["inst"], "open")
            except Exception:
                continue
            ids = {str(x.get("id")) for x in open_po}
            tp_missing = p.get("tp_order_id") and str(p["tp_order_id"]) not in ids
            sl_alive = p.get("sl_order_id") and str(p["sl_order_id"]) in ids
            if not (tp_missing and sl_alive):
                continue
            try:
                info = self.client.contract_info(p["inst"])
                tick = float(info["order_price_round"])
                is_long = p["direction"] == "long"
                mode = "dual" if str(p.get("pos_side")) in ("long", "short") else "single"
                initial = {"contract": p["inst"], "size": 0, "price": "0",
                           "tif": "ioc",
                           "text": _text_for(p["plan_id"], "-tp")}
                if mode == "dual":
                    initial["auto_size"] = "close_long" if is_long else "close_short"
                else:
                    initial["close"] = True
                body = {"initial": initial,
                        "trigger": {"strategy_type": 0, "price_type": 0,
                                    "price": fmt_px(float(p["take_profit"]), tick),
                                    "rule": 1 if is_long else 2},
                        "order_type": "close-long-position" if is_long
                        else "close-short-position"}
                r = self.client.create_price_order(body)
                new_id = r.get("id") if isinstance(r, dict) else None
                if new_id:
                    p["tp_order_id"] = new_id
                    log(f"{p['plan_id']} 止盈单已自动补挂（新 id={new_id}，"
                        f"价 {fmt_px(float(p['take_profit']), tick)}）")
            except Exception as e:
                self._log_throttled(f"tpfix:{p['plan_id']}",
                                    f"警告：{p['plan_id']} 止盈补挂失败（{e}），下一轮重试",
                                    minutes=30)

    # ---- 保本移位：浮盈 ≥1R 后把止损移到入场价（币安 algo 单不支持
    # 改单 → 先挂新止损、再撤旧止损，与 Gate 版同序防裸奔）----
    def _be_move_sl(self, p, new_sl_px):
        """执行一笔保本移位：先按 new_sl_px 挂新止损 algo 单，成功后才
        撤旧止损单并更新 state；新单挂失败抛异常、旧单原样保留"""
        contract = p["inst"]
        is_long = p["direction"] == "long"
        mode = "dual" if str(p.get("pos_side")) in ("long", "short") else "single"
        initial = {"contract": contract, "size": 0, "price": "0",
                   "tif": "ioc", "text": _text_for(p["plan_id"], "-be")}
        if mode == "dual":
            initial["auto_size"] = "close_long" if is_long else "close_short"
        else:
            initial["close"] = True
        body = {"initial": initial,
                "trigger": {"strategy_type": 0, "price_type": 0,
                            "price": new_sl_px,
                            "rule": 2 if is_long else 1},
                "order_type": "close-long-position" if is_long
                else "close-short-position"}
        r = self.client.create_price_order(body)
        new_id = r.get("id") if isinstance(r, dict) else None
        if not new_id:
            raise RuntimeError("保本新止损单响应无 id")
        old_id = p.get("sl_order_id")
        if old_id:
            try:
                self.client.cancel_price_order(old_id)
            except Exception as e:
                # 新单已挂、旧单撤不掉：两张止损并存（新单更贴身、先触发
                # 的先生效），不算裸奔；记日志、state 指向新单
                log(f"警告：{p['plan_id']} 保本旧止损单 {old_id} 撤单失败（{e}），"
                    f"新旧止损并存、新单先生效，请人工核对")
        p["sl_order_id"] = new_id
        p["sl_px"] = new_sl_px
        p["stop"] = float(new_sl_px)
        p["be_moved"] = True

    def backfill_breakeven_fields(self):
        """补录保本字段：对 placed 中缺 entry/stop/take_profit/direction
        的旧条目，从币安持仓均价＋在挂 algo 单反推补齐（无歧义才补），
        使保本移位能接管存量仓。补不出的不动、不发任何单"""
        for p in self.state.get("placed", []):
            if all(p.get(k) not in (None, "") for k in
                   ("entry", "stop", "take_profit", "direction")):
                continue
            try:
                pos = self.client.get_position(p["inst"])
                sz = float(pos.get("size") or 0)
                entry = float(pos.get("entry_price") or 0)
            except Exception:
                continue
            if sz == 0 or entry <= 0:
                continue
            direction = "long" if sz > 0 else "short"
            sl_px = tp_px = None
            sl_id = tp_id = None
            try:
                for po in self.client.list_price_orders(p["inst"], "open"):
                    if po.get("order_type") != ("close-long-position" if direction == "long"
                                                else "close-short-position"):
                        continue
                    rule = (po.get("trigger") or {}).get("rule")
                    px = (po.get("trigger") or {}).get("price")
                    if direction == "long":
                        if rule == 2:
                            sl_px, sl_id = px, po.get("id")
                        elif rule == 1:
                            tp_px, tp_id = px, po.get("id")
                    else:
                        if rule == 1:
                            sl_px, sl_id = px, po.get("id")
                        elif rule == 2:
                            tp_px, tp_id = px, po.get("id")
            except Exception:
                continue
            if sl_px is None or tp_px is None:
                continue
            p["entry"] = entry
            p["stop"] = float(sl_px)
            p["take_profit"] = float(tp_px)
            p["direction"] = direction
            p["sl_px"] = str(sl_px)
            p["tp_px"] = str(tp_px)
            if sl_id:
                p["sl_order_id"] = sl_id
            if tp_id:
                p["tp_order_id"] = tp_id
            if not p.get("sz"):
                p["sz"] = str(abs(sz))
            log(f"补录保本字段：{p['plan_id']}（{p['inst']}）均价 {entry} "
                f"止损 {sl_px} 止盈 {tp_px}，保本移位已接管")

    def manage_breakeven(self):
        """保本移位主逻辑（与 OKX/Gate 版同口径）：浮盈 ≥1R（现价越过
        入场价＋1×止损距离）后，把止损 algo 单移到入场价。已移过的不
        重复动；--once 模式（breakeven_enabled=False）跳过。移动失败
        只记日志、下轮重试，旧止损仍在挂、不裸奔"""
        if not self.breakeven_enabled:
            return
        for p in list(self.state.get("placed", [])):
            if p.get("be_moved"):
                continue
            try:
                entry = float(p.get("entry") or 0)
                stop = float(p.get("stop") or 0)
                direction = p.get("direction")
            except (TypeError, ValueError):
                continue
            if entry <= 0 or stop <= 0 or direction not in ("long", "short"):
                continue
            r_dist = abs(entry - stop)
            if r_dist <= 0:
                continue
            last = self.client.last_price(p["inst"])
            if not last:
                continue
            if direction == "long" and last < entry + r_dist:
                continue
            if direction == "short" and last > entry - r_dist:
                continue
            try:
                info = self.client.contract_info(p["inst"])
                tick = float(info["order_price_round"])
            except Exception:
                continue
            new_sl = fmt_px(entry, tick)
            if new_sl == str(p.get("sl_px")):
                p["be_moved"] = True
                continue
            try:
                self._be_move_sl(p, new_sl)
                log(f"保本移位 {p['plan_id']}：{p['inst']} 浮盈达 1R，"
                    f"止损已移到入场价 {new_sl}（新单先挂、旧单后撤）")
            except Exception as e:
                self._log_throttled(f"be:{p['plan_id']}",
                                    f"警告：{p['plan_id']} 保本移位失败（{e}），旧止损仍在挂，下一轮重试",
                                    minutes=30)

    def cancel_open_normal_orders(self):
        """halt 远程暂停：只撤全部未成交普通挂单，不撤在场仓位的
        algo TP/SL 单（与 STOP 急停 cancel_all_open 的区别——急停连
        TP/SL 一并撤并退出进程，halt 进程不退出、仓位保护单保留）；
        单笔失败只记日志、不抛异常打断（halt 标志落盘为准）"""
        try:
            positions = self.client.list_positions()
            syms = {pos.get("contract") for pos in positions}
        except Exception:
            syms = set()
        syms |= {p["inst"] for p in self.state.get("placed", [])}
        syms |= {w["inst"] for w in self.state.get("watching", [])}
        for sym in sorted(s for s in syms if s):
            try:
                for o in self.client.list_orders(sym, "open"):
                    try:
                        self.client.cancel_order(o["id"], sym)
                        log(f"暂停撤单：{sym} orderId={o['id']}")
                    except Exception as e:
                        log(f"暂停撤单失败 {sym} {o.get('id')}：{e}")
            except Exception as e:
                log(f"暂停查挂单失败 {sym}：{e}")

    def cancel_all_open(self):
        """STOP 急停：撤全部未成交普通挂单＋全部在挂 algo 单
        （币安 algo 单与普通单分开查、分开撤）"""
        try:
            positions = self.client.list_positions()
            syms = {pos.get("contract") for pos in positions}
        except Exception:
            syms = set()
        syms |= {p["inst"] for p in self.state.get("placed", [])}
        syms |= {w["inst"] for w in self.state.get("watching", [])}
        for sym in sorted(s for s in syms if s):
            try:
                for o in self.client.list_orders(sym, "open"):
                    try:
                        self.client.cancel_order(o["id"], sym)
                        log(f"急停撤单：{sym} orderId={o['id']}")
                    except Exception as e:
                        log(f"急停撤单失败 {sym} {o.get('id')}：{e}")
            except Exception as e:
                log(f"急停查挂单失败 {sym}：{e}")
            try:
                for po in self.client.list_price_orders(sym, "open"):
                    try:
                        self.client.cancel_price_order(po.get("id"))
                        log(f"急停撤 TP/SL：{sym} algoId={po.get('id')}")
                    except Exception as e:
                        log(f"急停撤 TP/SL 失败 {sym} {po.get('id')}：{e}")
            except Exception as e:
                log(f"急停查 TP/SL 失败 {sym}：{e}")


    # ---- 喂单通道：从仓库拉 orders_binance.json（防重复下单核心）----
    def _fetch_pair(self, content_name, seq_name):
        """从仓库双源各取一对（内容文件, 序号文件），逐源校验序号绑定
        哈希，取序号最大的一对。返回 (seq, content_bytes) 或 None。
        - 任一源两个文件都取到、序号可解析、（有哈希时）内容哈希与
          序号文件绑定值一致 → 该源有效；
        - 两个源都无效/缺失 → None（整轮忽略，不落盘不处理）；
        - 旧格式序号无哈希时跳过校验、按序号比较取大（兼容迁移）。"""
        best = None
        for base in FEED_BASES:
            try:
                with urllib.request.urlopen(base + content_name, timeout=10) as r:
                    content = r.read()
                with urllib.request.urlopen(base + seq_name, timeout=10) as r:
                    seq_txt = r.read().decode("utf-8", "ignore")
            except Exception:
                continue
            seq, bound_hash = _parse_feed_seq(seq_txt)
            if seq is None:
                continue
            if bound_hash is not None:
                actual = hashlib.sha256(content).hexdigest()
                if actual != bound_hash:
                    log(f"喂单序号哈希校验失败（源 {base.split('/')[2]}）："
                        f"序号 {seq} 绑定的哈希与内容不符，整对作废")
                    continue
            if best is None or seq > best[0]:
                best = (seq, content)
        return best

    def _apply_pair(self, pair, content_path, seq_state_key, label):
        """把取到的 (seq, content) 落盘并推进 state 水位。返回是否落盘。
        序号规则：state 无记录（通道首次启用）→ 只记录序号、不落盘
        （防启用瞬间把仓库里的旧单当新单下掉）；序号 <= 已处理水位
        → 忽略（防 CDN 旧缓存复活）；序号更大 → 落盘＋推进水位。
        落盘用临时文件＋replace 原子替换，防半截文件被主循环读到。"""
        if not pair:
            return False
        seq, content = pair
        last = self.state.get(seq_state_key)
        if last is None:
            self.state[seq_state_key] = seq
            save_json(STATE_PATH, self.state)
            log(f"{label}序号闸首次启用：记录当前序号 {seq}，本轮不落盘"
                f"（防把仓库旧内容当新单）")
            return False
        if seq <= last:
            return False
        tmp = content_path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(content)
        os.replace(tmp, content_path)
        self.state[seq_state_key] = seq
        save_json(STATE_PATH, self.state)
        log(f"{label}已更新（序号 {seq}）")
        return True

    def _sync_feed(self):
        """主循环每 FEED_SYNC_SECONDS 拉一次仓库：orders_binance.json
        与 commands_binance.json 各过一遍序号闸；落盘后处理平仓指令
        （orders 的下单由 tick 主流程读文件处理）。本方法整体不抛异常
        （_fetch_pair/_apply_pair 已吞源级错误，这里再兜一层），失败
        下轮重试。ntfy 订阅线程与本方法都会调 _apply_pair，两边由
        调用方的 _ntfy_lock 串行化（主循环持锁 tick、ntfy 持锁落盘）"""
        self._last_sync = time.time()
        try:
            pair = self._fetch_pair(FEED_ORDERS_NAME, FEED_SEQ_NAME)
            self._apply_pair(pair, ORDERS_PATH, "feed_seq_seen", "喂单")
            cpair = self._fetch_pair(FEED_COMMANDS_NAME, FEED_COMMANDS_SEQ_NAME)
            if self._apply_pair(cpair, COMMANDS_PATH, "commands_seq_seen",
                                "平仓指令"):
                self._process_commands()
        except Exception as e:
            log(f"喂单同步失败（下一轮重试）：{e}")

    # ---- ntfy 快车道：订阅加密推送、秒级落盘（GitHub 通道保留作备份
    # 与自更新通道）。协议与 feed_push.py 必须逐字一致；话题派生见
    # _ntfy_topic（bnbfd- 前缀、与 OKX/Gate 话题互不串扰）----
    def _load_ntfy_master(self):
        """读 ntfy 主密钥（与 Gate 版 _resolve_ntfy_secret 及发布端
        feed_push.py 同构）：① cfg 的 ntfy_secret 字段（有值即用）；
        ② 同目录 ntfy_secret.txt（整文件 strip）。master 是这串
        32 字符十六进制串本身的 utf-8 字节（不是 fromhex 解码后的
        16 字节）——与发布端逐字一致，写错口径话题与密钥都对不上。
        两处皆空返回 None——快车道整段静默禁用，GitHub 通道照常。
        密钥只存手机本机与主代理本地，绝不进仓库"""
        s = str(self.cfg.get("ntfy_secret") or "").strip()
        if not s:
            try:
                with open(NTFY_SECRET_PATH, encoding="utf-8") as f:
                    s = f.read().strip()
            except OSError:
                s = ""
        return s.encode("utf-8") if s else None

    def _maybe_start_ntfy(self):
        """懒加载密钥（与 Gate v0.1.2 同逻辑）：主循环每 ≥60 秒复查一
        次 ntfy_secret.txt——文件出现且订阅线程未跑 → 拉起线程，全程
        不重启进程（用户运行中把密钥文件复制进目录即可生效）。线程已
        在跑则跳过；无文件静默。复查只是一次小文件 stat/读，失败不进
        主循环"""
        if self._ntfy_thread is not None:
            return
        now = time.time()
        if now - self._last_ntfy_check < 60:
            return
        self._last_ntfy_check = now
        master = self._load_ntfy_master()
        if not master:
            return
        try:
            t = threading.Thread(target=self._ntfy_loop, args=(master,),
                                 daemon=True, name="ntfy-sub")
            t.start()
            self._ntfy_thread = t
            log("ntfy 快车道已启用（懒加载到密钥，订阅线程已拉起）")
        except Exception as e:
            log(f"ntfy 订阅线程启动失败（GitHub 通道照常）：{e}")

    def _ntfy_loop(self, master):
        """订阅线程主循环：GET {NTFY_BASE}/{topic}/json?since=… 长轮询
        流；逐行解析 JSON 事件（event=message 时取 message 字段解密）；
        断线 5 秒重连（since 用消息 id 续读、断线期消息不丢）；任何异
        常只写日志、线程不死"""
        topic = _ntfy_topic(master)
        since = "all"
        while True:
            try:
                url = f"{NTFY_BASE}/{topic}/json?since={since}"
                req = urllib.request.Request(url, method="GET")
                req.add_header("User-Agent", BROWSER_UA)
                with urllib.request.urlopen(req, timeout=90) as resp:
                    for raw in resp:
                        line = raw.decode("utf-8", "ignore").strip()
                        if not line:
                            continue
                        try:
                            ev = json.loads(line)
                        except ValueError:
                            continue
                        mid = ev.get("id")
                        if mid:
                            since = mid
                        if ev.get("event") != "message":
                            continue
                        msg = ev.get("message") or ""
                        self._ntfy_on_message(master, msg)
            except Exception as e:
                log(f"ntfy 订阅断线（5 秒后重连）：{e}")
                time.sleep(5)

    def _ntfy_on_message(self, master, text):
        """处理一条 ntfy 消息：解密 → 解析 JSON 包 {"kind","seq",
        "content"} → 按 kind 选目标文件与序号水位，过与 GitHub 通道
        同一序号闸（_apply_pair＋内存高水位）落盘。全程持
        _ntfy_lock 与主循环的 GitHub 同步串行——两条通道谁先到都只
        落盘一次、序号只进不退。
        kind=commands 只落盘不执行：平仓执行仍由主循环在 GitHub 同步
        到同序号时触发（防快车道单边到达时仓位状态未对齐）。"""
        try:
            plain = _ntfy_decrypt(master, text)
            if plain is None:
                return
            env = json.loads(plain.decode("utf-8"))
            kind = env.get("kind")
            seq = env.get("seq")
            content = env.get("content")
            if kind not in ("orders", "commands") or not isinstance(seq, int) \
                    or not isinstance(content, str):
                return
            content_b = content.encode("utf-8")
            if kind == "orders":
                path, key, label = ORDERS_PATH, "feed_seq_seen", "喂单(ntfy)"
            else:
                path, key, label = COMMANDS_PATH, "commands_seq_seen", "平仓指令(ntfy)"
            with self._ntfy_lock:
                hi = self._ntfy_seen.get(key)
                if hi is not None and seq <= hi:
                    return
                self._apply_pair((seq, content_b), path, key, label)
                self._ntfy_seen[key] = max(hi or 0, seq,
                                           int(self.state.get(key) or 0))
        except Exception as e:
            log(f"ntfy 消息处理失败（丢弃本条）：{e}")

    # ---- 平仓指令通道（commands_binance.json）----
    def _process_commands(self):
        """处理平仓指令文件：每条 {"id","action":"close","symbol",
        "fraction"}，另有远程开关 {"id","action":"halt"|"resume"}
        （无 symbol 字段，先于 close 的 symbol 校验分流）。按 id 去重
        （handled_commands）；fraction≥1 全平、
        <1 部分平（按当前仓位比例，数量按 stepSize 取整）；平仓走市价
        单（单向 reduceOnly、双向 positionSide）。指令文件由 _sync_feed
        落盘后调用；ntfy 快车道只落盘、执行仍走本方法（GitHub 同步
        触发）"""
        cmds = load_json(COMMANDS_PATH, [])
        if not isinstance(cmds, list):
            return
        for c in cmds:
            if not isinstance(c, dict):
                continue
            cid = c.get("id")
            if not cid or cid in self.state.get("handled_commands", {}):
                continue
            if c.get("action") in ("halt", "resume"):
                # 远程开关（无 symbol，先分流）：演练模式不执行不落
                # handled；状态损坏保护在位时同样不执行、留待恢复后
                if self.client.dry_run or self.state.get("recovered_corrupt"):
                    continue
                if c.get("action") == "halt":
                    self.state["halted"] = True
                    save_json(STATE_PATH, self.state)
                    self.cancel_open_normal_orders()
                    self.state["handled_commands"][cid] = "halted"
                    log(f"远程开关指令 {cid} 已执行：halt（停新单＋撤未成交普通挂单，algo TP/SL 保留，进程不退出）")
                else:
                    self.state["halted"] = False
                    self.state["handled_commands"][cid] = "resumed"
                    log(f"远程开关指令 {cid} 已执行：resume（恢复下单）")
                save_json(STATE_PATH, self.state)
                continue
            if c.get("action") != "close" or not c.get("symbol"):
                self.state["handled_commands"][cid] = "skipped_bad"
                save_json(STATE_PATH, self.state)
                continue
            contract = to_binance_symbol(c["symbol"])
            try:
                frac = float(c.get("fraction", 1))
            except (TypeError, ValueError):
                frac = 1.0
            try:
                pos = self.client.get_position(contract)
                sz = float(pos.get("size") or 0)
                if sz == 0:
                    log(f"平仓指令 {cid}：{contract} 无持仓，跳过")
                    self.state["handled_commands"][cid] = "no_position"
                    save_json(STATE_PATH, self.state)
                    continue
                mode = pos.get("mode") or "single"
                direction = "long" if sz > 0 else "short"
                if frac >= 1:
                    body = self._full_close_body(
                        contract, direction, mode, _text_for(cid, "-cls"))
                else:
                    qty = round_step(abs(sz) * frac,
                                     float(self.client.contract_info(contract)
                                           ["step_size"]))
                    if qty <= 0:
                        log(f"平仓指令 {cid}：部分平数量取整为 0，跳过")
                        self.state["handled_commands"][cid] = "skipped_zero"
                        save_json(STATE_PATH, self.state)
                        continue
                    body = {"contract": contract,
                            "size": -qty if direction == "long" else qty,
                            "price": "0", "tif": "ioc", "reduce_only": True,
                            "text": _text_for(cid, "-cls")}
                r = self.client.place_order(body)
                log(f"平仓指令 {cid} 已执行：{contract} {direction} "
                    f"fraction={frac} orderId={r.get('id') if isinstance(r, dict) else '?'}")
                self.state["handled_commands"][cid] = "closed"
                save_json(STATE_PATH, self.state)
            except Exception as e:
                # 平仓失败不标 handled：下一轮 GitHub 同步再落盘时重试；
                # 但指令文件序号已推进、不会自动重落——记错误日志吵醒人
                log(f"错误：平仓指令 {cid}（{contract}）执行失败：{e}，请人工核对")

    # ---- 账户快照上报（与 OKX/Gate 版同协议：经 GitHub Contents API
    # PUT 到喂单仓库，主代理据此对账、不再等用户截图）----
    def _github_token(self):
        """快照上报 token（与 Gate 版 _github_token 同构）：先
        cfg.github_token、再 github_token.txt 文件（整文件 strip）；
        都没有返回空串——快照整段静默跳过。该 token 只许碰仓库里
        account_snapshot_binance.json 一个路径（GH_SNAPSHOT_URL 写死）"""
        t = str(self.cfg.get("github_token") or "").strip()
        if t:
            return t
        try:
            with open(GH_TOKEN_PATH, "r", encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""

    def build_snapshot(self):
        """组装快照 dict（纯组装、不发网络）：generated_at/beijing/
        executor_version/halted（远程开关状态）/account{total,unrealised_pnl,available}/
        positions[]（含在挂 TP/SL 认价）/recent_closes[]（income 口径，
        close_px 恒 None）"""
        acct = self.client.futures_account()
        positions = []
        for pos in self.client.list_positions():
            row = {"contract": pos.get("contract"),
                   "symbol": from_binance_symbol(pos.get("contract") or ""),
                   "size": pos.get("size"),
                   "entry_price": pos.get("entry_price"),
                   "mark_price": pos.get("mark_price"),
                   "liq_price": pos.get("liq_price"),
                   "margin": pos.get("margin"),
                   "unrealised_pnl": pos.get("unrealised_pnl"),
                   "mode": pos.get("mode"),
                   "stop": None, "take_profit": None}
            try:
                sz = float(pos.get("size") or 0)
                direction = "long" if sz > 0 else "short"
                for po in self.client.list_price_orders(pos.get("contract"),
                                                        "open"):
                    if po.get("order_type") != ("close-long-position"
                                                if direction == "long"
                                                else "close-short-position"):
                        continue
                    rule = (po.get("trigger") or {}).get("rule")
                    px = (po.get("trigger") or {}).get("price")
                    if direction == "long":
                        if rule == 2:
                            row["stop"] = px
                        elif rule == 1:
                            row["take_profit"] = px
                    else:
                        if rule == 1:
                            row["stop"] = px
                        elif rule == 2:
                            row["take_profit"] = px
            except Exception:
                pass
            positions.append(row)
        closes = []
        for h in self.client.position_close(limit=20):
            closes.append({"contract": h.get("contract"),
                           "symbol": from_binance_symbol(h.get("contract") or ""),
                           "time": h.get("time"), "pnl": h.get("pnl"),
                           "close_px": None})
        return {"generated_at": now_iso(), "beijing": _bj_now_str(),
                "executor_version": VERSION,
                "halted": bool(self.state.get("halted")),
                "account": {"total": acct.get("total"),
                            "unrealised_pnl": acct.get("unrealised_pnl"),
                            "available": acct.get("available")},
                "positions": positions, "recent_closes": closes}

    def _maybe_upload_snapshot(self):
        """每 ≥SNAPSHOT_SECONDS 上报一次快照：github_token（cfg 字段
        或 github_token.txt，只许碰快照文件一个路径）缺失或演练模式
        → 静默跳过；余额读不到（total 为 None）不覆盖仓库快照；先 GET
        现有文件拿 sha 再 PUT 更新（无文件则新建）；失败只记日志、下
        轮再试，绝不进主循环异常"""
        if self.client.dry_run:
            return
        now = time.time()
        if now - self._last_snapshot < SNAPSHOT_SECONDS:
            return
        self._last_snapshot = now
        token = self._github_token()
        if not token:
            return
        try:
            snap = self.build_snapshot()
            if (snap.get("account") or {}).get("total") is None:
                self._log_throttled(
                    "snapshot",
                    "快照跳过：本轮余额读取为空（total=None），不覆盖仓库快照",
                    minutes=30)
                return
            body = json.dumps(snap, ensure_ascii=False).encode("utf-8")
            api = GH_SNAPSHOT_URL
            sha = None
            try:
                req = urllib.request.Request(api, method="GET")
                req.add_header("Authorization", f"Bearer {token}")
                req.add_header("Accept", "application/vnd.github+json")
                req.add_header("User-Agent", BROWSER_UA)
                with urllib.request.urlopen(req, timeout=15) as r:
                    sha = json.loads(r.read().decode("utf-8")).get("sha")
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise
            payload = {"message": f"snapshot binance {snap['beijing']}",
                       "content": base64.b64encode(body).decode("ascii")}
            if sha:
                payload["sha"] = sha
            req = urllib.request.Request(
                api, method="PUT",
                data=json.dumps(payload).encode("utf-8"))
            req.add_header("Authorization", f"Bearer {token}")
            req.add_header("Accept", "application/vnd.github+json")
            req.add_header("Content-Type", "application/json")
            req.add_header("User-Agent", BROWSER_UA)
            with urllib.request.urlopen(req, timeout=20):
                pass
        except Exception as e:
            self._log_throttled("snapshot", f"快照上报失败（下一轮再试）：{e}",
                                minutes=30)

    # ---- 自更新：版本文件高于本机 → 下载新版 → py_compile＋子进程
    # --selftest 校验 → 替换 → 重启（防降级、防半截文件）----
    def _maybe_self_update(self):
        """每 ≥UPDATE_CHECK_SECONDS 查一次 executor_version_binance
        .txt；仓库版本 ≤ 本机版本直接返回（防降级）；更高才下载
        binance_executor.py 全文校验替换。下载/校验/替换任一步失败只
        记日志、旧版照常跑。_no_exec（自测）时只校验不真的重启"""
        now = time.time()
        if now - getattr(self, "_last_update_check", 0) < UPDATE_CHECK_SECONDS:
            return
        self._last_update_check = now
        remote_ver = None
        for base in FEED_BASES:
            try:
                with urllib.request.urlopen(base + VERSION_NAME, timeout=10) as r:
                    remote_ver = r.read().decode("utf-8", "ignore").strip()
                break
            except Exception:
                continue
        if not remote_ver:
            return
        rv, lv = _ver_tuple(remote_ver), _ver_tuple(VERSION)
        if rv is None or lv is None or rv <= lv:
            return
        log(f"发现新版本 {remote_ver}（本机 {VERSION}），开始自更新校验")
        new_src = None
        for base in FEED_BASES:
            try:
                with urllib.request.urlopen(base + SELF_NAME, timeout=20) as r:
                    new_src = r.read()
                break
            except Exception:
                continue
        if not new_src:
            log("自更新失败：新版脚本下载不到，继续跑旧版")
            return
        tmp = SELF_PATH + ".new"
        try:
            with open(tmp, "wb") as f:
                f.write(new_src)
            py_compile.compile(tmp, doraise=True)
            r = subprocess.run([sys.executable, tmp, "--selftest"],
                               capture_output=True, text=True, timeout=120)
            if r.returncode != 0:
                log(f"自更新中止：新版自测未过（{r.returncode}）："
                    f"{(r.stdout or '')[-200:]} {(r.stderr or '')[-200:]}")
                return
            os.replace(tmp, SELF_PATH)
            log(f"自更新完成：{VERSION} → {remote_ver}，重启进程")
            if not self._no_exec:
                os.execv(sys.executable, [sys.executable, SELF_PATH] +
                         sys.argv[1:])
        except Exception as e:
            log(f"自更新失败（继续跑旧版）：{e}")
        finally:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass

    def _heartbeat(self, orders):
        now = time.time()
        if now - self._last_beat < 600:
            return
        self._last_beat = now
        log(f"心跳：版本 {VERSION}，喂单 {len(orders)} 条、已处理 "
            f"{len(self.state.get('handled', {}))} 条、在场跟踪 "
            f"{len(self.state.get('placed', []))} 笔、观察中 "
            f"{len(self.state.get('watching', []))} 笔")


# ---------------- 只读检查（--check）----------------

def check(cfg):
    """只读验签与权限检查：时间校准、账户、持仓模式、持仓、income
    接口连通；不下任何单。返回 True/False 供 main 决定退出码"""
    client = BinanceClient(cfg)
    ok = True
    print(f"币安 USD-M 合约接口：{client.base}（demo={client.demo}）")
    if client.sync_time():
        print(f"时间校准 OK：offset={client._offset_ms}ms")
    else:
        print("时间校准失败：/fapi/v1/time 拉不到（先查网络/VPN 出口）")
        ok = False
    try:
        acct = client.futures_account()
        print(f"账户 OK：钱包余额 {acct.get('total')} USDT、未实现盈亏 "
              f"{acct.get('unrealised_pnl')}、可用 {acct.get('available')}、"
              f"canTrade={acct.get('can_trade')}")
    except Exception as e:
        print(f"账户读取失败（签名/权限问题先看这里）：{e}")
        ok = False
    try:
        mode = client.get_account_mode()
        print(f"持仓模式：{mode}（{'双向' if mode == 'dual' else '单向'}，"
              f"执行器自动适配）")
    except Exception as e:
        print(f"持仓模式读取失败：{e}")
        ok = False
    try:
        poss = client.list_positions()
        print(f"当前持仓 {len(poss)} 个："
              + ("；".join(f"{p['contract']} size={p['size']}"
                          for p in poss) if poss else "（空仓）"))
    except Exception as e:
        print(f"持仓读取失败：{e}")
        ok = False
    try:
        rows = client.position_close(limit=5)
        print(f"income(REALIZED_PNL) OK：近 {len(rows)} 条")
    except Exception as e:
        print(f"income 读取失败：{e}")
        ok = False
    try:
        info = client.contract_info("BTCUSDT")
        print(f"合约规格 OK：BTCUSDT tick={info['order_price_round']} "
              f"step={info['step_size']} minQty={info['order_size_min']} "
              f"minNotional={info['min_notional']}")
    except Exception as e:
        print(f"合约规格读取失败：{e}")
        ok = False
    print("check 结论：" + ("全部只读接口通、签名有效" if ok else "有失败项，见上"))
    return ok


def main():
    ap = argparse.ArgumentParser(description="币安 USD-M 合约执行器")
    ap.add_argument("--once", action="store_true", help="只跑一轮 tick 后退出")
    ap.add_argument("--check", action="store_true",
                    help="只读验签/权限检查后退出（不下单）")
    ap.add_argument("--selftest", action="store_true",
                    help="跑 mock 自测后退出（不触网、不写真实状态）")
    args = ap.parse_args()
    if args.selftest:
        sys.exit(0 if selftest() else 1)
    cfg = load_json(CONFIG_PATH, None)
    if not isinstance(cfg, dict) or not cfg.get("api_key") \
            or not cfg.get("api_secret"):
        print("config.json 缺失或 api_key/api_secret 未填，先按说明填好再跑")
        sys.exit(2)
    if args.check:
        sys.exit(0 if check(cfg) else 1)
    ex = Executor(cfg)
    if args.once:
        ex.breakeven_enabled = False  # --once 不做保本移位（防手动一轮误动存量仓）
        ex.tick()
        return
    log(f"币安执行器 v{VERSION} 启动（dry_run={ex.client.dry_run}，"
        f"demo={ex.client.demo}）")
    fails = 0
    while True:
        try:
            with ex._ntfy_lock:
                ex.tick()
            ex._maybe_self_update()
            fails = 0
        except SystemExit:
            raise
        except Exception as e:
            fails += 1
            log(f"主循环异常（第 {fails} 次）：{e}")
            if fails >= 30:
                log("连续失败 30 轮，进程自重启")
                os.execv(sys.executable, [sys.executable, SELF_PATH] +
                         sys.argv[1:])
        time.sleep(LOOP_SECONDS)


# ---------------- 自测（mock，不触网、不写真实状态路径）----------------

class _FakeBinanceClient(BinanceClient):
    """自测假客户端：接口形状与 BinanceClient 归一化层完全一致
    （Executor 只消费归一化形状）；内存里维护订单/价格单/持仓/income，
    记录每次调用供断言。绝不触网"""

    BTC_INFO = {"name": "BTCUSDT", "status": "TRADING",
                "contractType": "PERPETUAL", "quanto_multiplier": "1",
                "order_price_round": "0.1", "step_size": "0.001",
                "order_size_min": "0.001", "order_size_max": "1000000",
                "min_notional": "5"}

    def __init__(self):
        self.key = "k"
        self.secret = "s"
        self.demo = False
        self.dry_run = False
        self.base = BASE
        self.account_mode = None
        self._offset_ms = 0
        self._info_cache = (0.0, {})
        self.mode = "single"
        self.price = 100.0
        self.available = 1000.0
        self.orders = []        # 归一化订单 dict 列表
        self.price_orders = []  # 归一化价格单 dict 列表
        self.positions = {}     # contract -> {"size": float, "entry": float}
        self.income = []        # 归一化 income 行
        self.candles = [{"t": 0, "o": "100", "h": "100", "l": "100",
                         "c": "100"} for _ in range(5)]
        self.calls = []         # (方法名, 载荷) 有序记录
        self.place_calls = []
        self.fail_price_pred = None  # callable(body)->bool：命中则挂单抛错
        self._oid = 1000
        self._algo = 5000

    # --- 基础 ---
    def contract_info(self, symbol):
        if symbol != "BTCUSDT":
            raise InstrumentMissing(symbol)
        return dict(self.BTC_INFO)

    def available_usdt(self):
        return self.available

    def get_account_mode(self):
        return self.mode

    def set_leverage(self, symbol, leverage):
        self.calls.append(("set_leverage", (symbol, leverage)))
        return {}

    def last_price(self, symbol):
        return self.price

    def candles_15m(self, symbol, limit=5):
        return list(self.candles)

    # --- 订单 ---
    def place_order(self, body):
        import copy as _copy
        body = _copy.deepcopy(body)
        self.calls.append(("place_order", body))
        self.place_calls.append(body)
        self._oid += 1
        contract = body["contract"]
        if body.get("close") or body.get("auto_size"):
            pos = self.positions.get(contract)
            if not pos or float(pos["size"]) == 0:
                raise RuntimeError("全平失败：无对应持仓")
            qty = abs(float(pos["size"]))
            signed = -qty if pos["size"] > 0 else qty
            self.positions[contract] = {"size": 0.0, "entry": 0.0}
        elif body.get("reduce_only"):
            qty = abs(float(body["size"]))
            signed = float(body["size"])
            pos = self.positions.get(contract) or {"size": 0.0, "entry": 0.0}
            new = float(pos["size"]) + signed
            self.positions[contract] = {"size": new, "entry": pos["entry"]}
        else:
            signed = float(body["size"])
            qty = abs(signed)
            pos = self.positions.get(contract) or {"size": 0.0, "entry": 0.0}
            self.positions[contract] = {
                "size": float(pos["size"]) + signed, "entry": self.price}
        o = {"id": self._oid, "contract": contract, "size": signed,
             "price": "0", "status": "finished", "finish_as": "filled",
             "fill_price": str(self.price), "left": 0.0,
             "text": body.get("text")}
        self.orders.append(o)
        return dict(o)

    def get_order(self, order_id, symbol):
        for o in self.orders:
            if str(o["id"]) == str(order_id):
                return dict(o)
        raise RuntimeError(f"订单不存在 {order_id}")

    def list_orders(self, symbol, status):
        return [dict(o) for o in self.orders
                if o["contract"] == symbol
                and ((status == "open") == (o["status"] == "open"))]

    def find_order_by_text(self, symbol, text):
        for o in self.orders:
            if o["contract"] == symbol and o.get("text") == text:
                return dict(o)
        return None

    def cancel_order(self, order_id, symbol):
        self.calls.append(("cancel_order", order_id))
        for o in self.orders:
            if str(o["id"]) == str(order_id):
                o["status"] = "finished"
                o["finish_as"] = "cancelled"
                return dict(o)
        raise RuntimeError("撤单失败")

    # --- 价格单（algo）---
    def create_price_order(self, body):
        import copy as _copy
        body = _copy.deepcopy(body)
        self.calls.append(("create_price_order", body))
        if self.fail_price_pred and self.fail_price_pred(body):
            raise RuntimeError("假客户端：价格单被拒")
        self._algo += 1
        po = {"id": self._algo, "order_type": body.get("order_type"),
              "trigger": {"price": (body.get("trigger") or {}).get("price"),
                          "rule": (body.get("trigger") or {}).get("rule")},
              "initial": body.get("initial") or {}, "status": "open"}
        self.price_orders.append(po)
        return {"id": self._algo, "status": "open",
                "initial": po["initial"], "trigger": po["trigger"]}

    def list_price_orders(self, symbol=None, status="open"):
        return [dict(po) for po in self.price_orders
                if symbol is None
                or (po.get("initial") or {}).get("contract") == symbol]

    def cancel_price_order(self, order_id):
        self.calls.append(("cancel_price_order", order_id))
        self.price_orders = [po for po in self.price_orders
                             if str(po["id"]) != str(order_id)]
        return {}

    # --- 账户/持仓 ---
    def list_positions(self, symbol=None):
        out = []
        for c, p in self.positions.items():
            if symbol and c != symbol:
                continue
            if float(p["size"]) == 0:
                continue
            mode = "single"
            if self.mode == "dual":
                mode = "dual_long" if p["size"] > 0 else "dual_short"
            out.append({"contract": c, "size": float(p["size"]),
                        "entry_price": str(p["entry"]),
                        "liq_price": "0", "mark_price": str(self.price),
                        "margin": "10", "unrealised_pnl": "0",
                        "mode": mode, "leverage": "5",
                        "margin_type": "isolated"})
        return out

    def get_position(self, symbol):
        rows = self.list_positions(symbol)
        if rows:
            return rows[0]
        return {"contract": symbol, "size": 0, "entry_price": "0",
                "mode": "single"}

    def position_close(self, symbol=None, limit=20):
        rows = [r for r in self.income
                if symbol is None or r.get("contract") == symbol]
        return rows[:int(limit)]

    def futures_account(self):
        return {"total": "1000", "unrealised_pnl": "0",
                "available": str(self.available), "margin_total": "1000",
                "can_trade": True, "_raw": {}}


def selftest():
    """mock 自测：全部路径重定向到临时目录（绝不写真实状态/日志/
    喂单文件），网络一律假客户端或打桩 urlopen。返回 True/False"""
    import io
    import itertools
    import tempfile
    tmp = tempfile.mkdtemp(prefix="bn_exec_selftest_")
    g = globals()
    for k, fn_ in (("STATE_PATH", "state.json"),
                   ("ORDERS_PATH", "orders_binance.json"),
                   ("COMMANDS_PATH", "commands_binance.json"),
                   ("LOG_PATH", "executor.log"), ("STOP_PATH", "STOP"),
                   ("NTFY_SECRET_PATH", "ntfy_secret.txt"),
                   ("GH_TOKEN_PATH", "github_token.txt")):
        g[k] = os.path.join(tmp, fn_)
    _ctr = itertools.count(1)

    def _mk_ex():
        g["STATE_PATH"] = os.path.join(tmp, f"state_{next(_ctr)}.json")
        ex = Executor({"api_key": "k", "api_secret": "s",
                       "dry_run": False})
        fake = _FakeBinanceClient()
        ex.client = fake
        return ex, fake

    def _plan(**kw):
        p = {"id": "T-SELF", "symbol": "BTCUSDT", "direction": "long",
             "entry": 100.0, "stop": 95.0, "take_profit": 110.0,
             "margin_usdt": 50, "leverage": 5, "market": True}
        p.update(kw)
        return p

    results = []

    def check(name, fn):
        try:
            fn()
            results.append((name, True, ""))
            print(f"  ✓ {name}")
        except Exception as e:
            results.append((name, False, f"{type(e).__name__}: {e}"))
            print(f"  ✗ {name}：{type(e).__name__}: {e}")

    # 1 签名拼串：参数顺序＋recvWindow＋timestamp＋HMAC 十六进制
    def t01():
        c = BinanceClient({"api_key": "k", "api_secret": "testsecret"})
        qs = c._signed_qs({"symbol": "BTCUSDT", "side": "BUY"},
                          ts_ms=1700000000000)
        body = ("symbol=BTCUSDT&side=BUY&recvWindow=10000"
                "&timestamp=1700000000000")
        want = body + "&signature=" + hmac.new(
            b"testsecret", body.encode(), hashlib.sha256).hexdigest()
        assert qs == want, qs
    check("签名拼串与参数顺序", t01)

    # 2 自定义 id 字符集/长度（官方 ^[\.A-Z\:/a-z0-9_-]{1,36}$）
    def t02():
        import re as _re
        pat = _re.compile(r"^[\.A-Z\:/a-z0-9_-]{1,36}$")
        for pid in ("P2R6-TEST.BTC_1", "X" * 60, "weird id!@#"):
            for suf in ("", "-sl", "-tp", "-be", "-emg", "-cls"):
                t = _text_for(pid, suf)
                assert pat.match(t), t
                assert len(t) <= 36, t
        assert _text_for("A", "-sl").startswith("t-A")
    check("_text_for 字符集与长度", t02)

    # 3 symbol 归一化＋数量/价格取整
    def t03():
        assert to_binance_symbol("btc-usdt") == "BTCUSDT"
        assert to_binance_symbol("BTCUSDT") == "BTCUSDT"
        assert from_binance_symbol("BTCUSDT") == "BTCUSDT"
        assert round_step(2.5004, 0.001) == 2.5
        assert round_step(0.0005, 0.001) == 0.0
        assert fmt_px(59990.19, 0.1) == "59990.1"
        assert fmt_px(95.03, 0.1) == "95.0"
        assert fmt_px(0.69395, 0.0001) == "0.6939"
    check("symbol 归一化与取整", t03)

    # 4 市价多单全链：数量按名义/现价折算、先 SL 后 TP、触发价按 tick
    def t04():
        ex, fake = _mk_ex()
        assert ex.place_plan(_plan(stop=95.03, take_profit=110.07)) is True
        assert len(fake.place_calls) == 1
        assert fake.place_calls[0]["size"] == 2.5  # 250U 名义 / 100
        assert fake.place_calls[0]["text"] == _text_for("T-SELF")
        cps = [c for c in fake.calls if c[0] == "create_price_order"]
        assert len(cps) == 2
        assert cps[0][1]["trigger"]["rule"] == 2  # 先止损
        assert cps[0][1]["trigger"]["price"] == "95.0"  # tick 取整
        assert cps[1][1]["trigger"]["rule"] == 1  # 后止盈
        assert cps[1][1]["trigger"]["price"] == "110.0"
        assert len(ex.state["placed"]) == 1
        p = ex.state["placed"][0]
        assert p["sl_order_id"] and p["tp_order_id"]
        assert ex.state["handled"].get("T-SELF") == "placed"
    check("市价多单全链（先 SL 后 TP）", t04)

    # 5 市价空单镜像：负数量、SL rule=1 先行、TP rule=2
    def t05():
        ex, fake = _mk_ex()
        assert ex.place_plan(_plan(direction="short", stop=105.0,
                                   take_profit=90.0)) is True
        assert fake.place_calls[0]["size"] == -2.5
        cps = [c for c in fake.calls if c[0] == "create_price_order"]
        assert cps[0][1]["trigger"]["rule"] == 1
        assert cps[0][1]["trigger"]["price"] == "105.0"
        assert cps[0][1]["order_type"] == "close-short-position"
        assert cps[1][1]["trigger"]["rule"] == 2
    check("市价空单镜像", t05)

    # 6 _policy_skip：条件单/非市价单拦、现价即时单放行
    def t06():
        ex, _ = _mk_ex()
        assert ex._policy_skip(_plan(kind="conditional")) is not None
        assert ex._policy_skip(_plan(market=False)) is not None
        assert ex._policy_skip(_plan()) is None
    check("_policy_skip 硬拦口径", t06)

    # 7 余额预检：可用不足抛 InsufficientBalance（不标已处理）
    def t07():
        ex, fake = _mk_ex()
        fake.available = 10.0
        try:
            ex.place_plan(_plan())
            raise AssertionError("应抛 InsufficientBalance")
        except InsufficientBalance:
            pass
        assert fake.place_calls == []
    check("余额预检 InsufficientBalance", t07)

    # 8 预算等待：今日已实现亏损爆表 → BudgetWait
    def t08():
        ex, fake = _mk_ex()
        ex.state["day_realized_loss"] = WORKING_DAILY_BUDGET_USDT + 1
        try:
            ex.place_plan(_plan())
            raise AssertionError("应抛 BudgetWait")
        except BudgetWait:
            pass
    check("预算 BudgetWait", t08)

    # 9 序关系不成立 → SkipPlan（计划本身写错、永久跳过）
    def t09():
        ex, fake = _mk_ex()
        try:
            ex.place_plan(_plan(stop=105.0))
            raise AssertionError("应抛 SkipPlan")
        except SkipPlan:
            pass
        assert fake.place_calls == []
    check("序关系 SkipPlan", t09)

    # 10 clientOrderId 反查收编：单已在交易所 → 不重复下、补 TP/SL 收编
    def t10():
        ex, fake = _mk_ex()
        fake.orders.append({"id": 42, "contract": "BTCUSDT", "size": 2.5,
                            "price": "0", "status": "finished",
                            "finish_as": "filled", "fill_price": "100",
                            "left": 0.0, "text": _text_for("T-REC")})
        assert ex.place_plan(_plan(id="T-REC")) is True
        assert fake.place_calls == []  # 没有重复下单
        assert len(ex.state["placed"]) == 1
        cps = [c for c in fake.calls if c[0] == "create_price_order"]
        assert len(cps) == 2  # TP/SL 已补齐
    check("clientOrderId 反查收编", t10)

    # 11 条件单触发判定：最近已收盘 15m 收盘价对位（进行中那根不算）
    def t11():
        ex, fake = _mk_ex()
        fake.candles = [{"c": "100"}, {"c": "100"}, {"c": "100"},
                        {"c": "89"}, {"c": "120"}]
        o = _plan(direction="short", kind="conditional",
                  trigger_price=90.0)
        assert ex.trigger_hit(o) is True
        fake.candles[-2] = {"c": "95"}
        assert ex.trigger_hit(o) is False
    check("trigger_hit 已收盘 K 线口径", t11)

    # 12 序号闸：首次只记录、更高才落盘、回退忽略（币安文件名集）
    def t12():
        assert FEED_ORDERS_NAME == "orders_binance.json"
        assert FEED_SEQ_NAME == "feed_seq_binance.txt"
        assert FEED_COMMANDS_NAME == "commands_binance.json"
        assert FEED_COMMANDS_SEQ_NAME == "commands_seq_binance.txt"
        assert SNAPSHOT_NAME == "account_snapshot_binance.json"
        assert VERSION_NAME == "executor_version_binance.txt"
        ex, _ = _mk_ex()
        path = os.path.join(tmp, "pair_orders.json")
        assert ex._apply_pair((5, b"[]"), path, "feed_seq_seen", "喂单") is False
        assert not os.path.exists(path)  # 首次只记录不落盘
        assert ex._apply_pair((6, b'[{"id":"A"}]'), path,
                              "feed_seq_seen", "喂单") is True
        with open(path, "rb") as f:
            assert f.read() == b'[{"id":"A"}]'
        assert ex._apply_pair((6, b"[]"), path, "feed_seq_seen", "喂单") is False
        assert ex._apply_pair((3, b"[]"), path, "feed_seq_seen", "喂单") is False
    check("序号闸首次记录/取大/防回退", t12)

    # 13 序号绑定哈希：内容与序号文件哈希不符整对作废、符则取对
    def t13():
        ex, _ = _mk_ex()
        content = b'[{"id":"H"}]'
        good = f"7:{hashlib.sha256(content).hexdigest()}"
        bad = f"7:{hashlib.sha256(b'other').hexdigest()}"

        class _R:
            def __init__(self, data):
                self._d = data

            def read(self):
                return self._d

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        store = {"seq": bad}

        def fake_open(url, timeout=None):
            if url.endswith(FEED_ORDERS_NAME):
                return _R(content)
            if url.endswith(FEED_SEQ_NAME):
                return _R(store["seq"].encode())
            raise OSError("no")

        orig = urllib.request.urlopen
        urllib.request.urlopen = fake_open
        try:
            assert ex._fetch_pair(FEED_ORDERS_NAME, FEED_SEQ_NAME) is None
            store["seq"] = good
            pair = ex._fetch_pair(FEED_ORDERS_NAME, FEED_SEQ_NAME)
            assert pair == (7, content), pair
            assert _parse_feed_seq("9") == (9, None)  # 旧纯整数兼容
            assert _parse_feed_seq("x:y") == (None, None)
        finally:
            urllib.request.urlopen = orig
    check("序号绑定哈希校验", t13)

    # 14 平仓指令全平＋id 去重
    def t14():
        ex, fake = _mk_ex()
        fake.positions["BTCUSDT"] = {"size": 2.5, "entry": 100.0}
        cmds = [{"id": "C1", "action": "close", "symbol": "BTCUSDT",
                 "fraction": 1}]
        with open(g["COMMANDS_PATH"], "w", encoding="utf-8") as f:
            json.dump(cmds, f)
        ex._process_commands()
        assert len(fake.place_calls) == 1
        assert fake.place_calls[0].get("close") is True
        assert ex.state["handled_commands"]["C1"] == "closed"
        ex._process_commands()  # 重复处理：id 去重、不再平
        assert len(fake.place_calls) == 1
    check("平仓指令全平与去重", t14)

    # 15 平仓指令部分平：fraction 0.5 → reduce_only、数量按比例取整
    def t15():
        ex, fake = _mk_ex()
        fake.positions["BTCUSDT"] = {"size": 2.5, "entry": 100.0}
        with open(g["COMMANDS_PATH"], "w", encoding="utf-8") as f:
            json.dump([{"id": "C2", "action": "close",
                        "symbol": "BTCUSDT", "fraction": 0.5}], f)
        ex._process_commands()
        assert len(fake.place_calls) == 1
        b = fake.place_calls[0]
        assert b.get("reduce_only") is True and b["size"] == -1.25
    check("平仓指令部分平", t15)

    # 16 平仓指令无仓/坏参数
    def t16():
        ex, fake = _mk_ex()
        with open(g["COMMANDS_PATH"], "w", encoding="utf-8") as f:
            json.dump([{"id": "C3", "action": "close",
                        "symbol": "BTCUSDT", "fraction": 1},
                       {"id": "C4", "action": "open",
                        "symbol": "BTCUSDT"}], f)
        ex._process_commands()
        assert fake.place_calls == []
        assert ex.state["handled_commands"]["C3"] == "no_position"
        assert ex.state["handled_commands"]["C4"] == "skipped_bad"
    check("平仓指令无仓与坏参数", t16)

    # 17 保本移位先挂后撤：新止损先建、旧止损后撤、state 指向新单
    def t17():
        ex, fake = _mk_ex()
        fake.price_orders.append(
            {"id": 111, "order_type": "close-long-position",
             "trigger": {"price": "95.0", "rule": 2},
             "initial": {"contract": "BTCUSDT", "size": 0,
                         "text": "t-T1-sl", "close": True},
             "status": "open"})
        p = {"plan_id": "T1", "inst": "BTCUSDT", "direction": "long",
             "pos_side": "net", "sl_order_id": 111, "sl_px": "95.0",
             "stop": 95.0, "entry": 100.0, "take_profit": 110.0}
        ex._be_move_sl(p, "100.0")
        names = [c[0] for c in fake.calls]
        assert names.index("create_price_order") < names.index(
            "cancel_price_order")
        assert p["sl_order_id"] != 111 and p["be_moved"] is True
        assert p["sl_px"] == "100.0"
    check("保本移位先挂后撤", t17)

    # 18 保本新单挂失败：抛错、旧单不撤、state 不动
    def t18():
        ex, fake = _mk_ex()
        fake.fail_price_pred = lambda body: True
        p = {"plan_id": "T2", "inst": "BTCUSDT", "direction": "long",
             "pos_side": "net", "sl_order_id": 111, "sl_px": "95.0",
             "stop": 95.0, "entry": 100.0, "take_profit": 110.0}
        try:
            ex._be_move_sl(p, "100.0")
            raise AssertionError("应抛错")
        except RuntimeError:
            pass
        assert "cancel_price_order" not in [c[0] for c in fake.calls]
        assert p["sl_order_id"] == 111 and not p.get("be_moved")
    check("保本挂失败保旧单", t18)

    # 19 manage_breakeven：浮盈达 1R 自动移位到入场价
    def t19():
        ex, fake = _mk_ex()
        fake.price = 106.0  # 入场 100、止损 95 → 1R=5，106 ≥ 105 触发
        fake.price_orders.append(
            {"id": 111, "order_type": "close-long-position",
             "trigger": {"price": "95.0", "rule": 2},
             "initial": {"contract": "BTCUSDT", "size": 0,
                         "text": "t-T3-sl", "close": True},
             "status": "open"})
        p = {"plan_id": "T3", "inst": "BTCUSDT", "direction": "long",
             "pos_side": "net", "sl_order_id": 111, "sl_px": "95.0",
             "stop": 95.0, "entry": 100.0, "take_profit": 110.0,
             "sz": "2.5", "ordId": 1}
        ex.state["placed"] = [p]
        ex.manage_breakeven()
        assert p.get("be_moved") is True and p["sl_px"] == "100.0"
    check("manage_breakeven 1R 触发", t19)

    # 20 income 对账：窗口内多行求和、窗口外不计、无行返回 None
    def t20():
        ex, fake = _mk_ex()
        now = time.time()
        fake.income = [
            {"contract": "BTCUSDT", "time": now - 100, "pnl": "10.5",
             "side": None, "long_price": None, "short_price": None},
            {"contract": "BTCUSDT", "time": now - 200, "pnl": "-2.5",
             "side": None, "long_price": None, "short_price": None},
            {"contract": "BTCUSDT", "time": now - 100000, "pnl": "99",
             "side": None, "long_price": None, "short_price": None}]
        v = ex._realized_pnl_latest("BTCUSDT", since_ts=now)
        assert v == 8.0, v
        assert ex._realized_pnl_latest("BTCUSDT",
                                       since_ts=now + 100000) is None
    check("income 对账窗口求和", t20)

    # 21 快照组装：权益字段、持仓带 TP/SL 认价、close_px 恒 None
    def t21():
        ex, fake = _mk_ex()
        fake.positions["BTCUSDT"] = {"size": 2.5, "entry": 100.0}
        fake.price_orders.append(
            {"id": 111, "order_type": "close-long-position",
             "trigger": {"price": "95.0", "rule": 2},
             "initial": {"contract": "BTCUSDT", "size": 0,
                         "text": "t-T1-sl", "close": True},
             "status": "open"})
        fake.price_orders.append(
            {"id": 112, "order_type": "close-long-position",
             "trigger": {"price": "110.0", "rule": 1},
             "initial": {"contract": "BTCUSDT", "size": 0,
                         "text": "t-T1-tp", "close": True},
             "status": "open"})
        fake.income = [{"contract": "BTCUSDT", "time": 1.0, "pnl": "3.2",
                        "side": None, "long_price": None,
                        "short_price": None}]
        snap = ex.build_snapshot()
        assert snap["executor_version"] == VERSION
        assert snap["account"]["total"] == "1000"
        assert snap["positions"][0]["stop"] == "95.0"
        assert snap["positions"][0]["take_profit"] == "110.0"
        assert snap["recent_closes"][0]["close_px"] is None
        assert snap["recent_closes"][0]["pnl"] == "3.2"
    check("快照组装（income 口径）", t21)

    # 22 ntfy 话题隔离：bnbfd- 前缀、与 OKX/Gate 派生互不相同
    def t22():
        master = b"0123456789abcdef" * 2  # 32 字符十六进制串的 utf-8 字节（发布端口径）
        tb = _ntfy_topic(master)
        assert tb == "bnbfd-" + hashlib.sha256(
            master + b"|binance").hexdigest()[:24]
        assert tb.startswith("bnbfd-") and len(tb) == 30
        assert tb != "okxfd-" + hashlib.sha256(master).hexdigest()[:24]
        assert tb != "gatefd-" + hashlib.sha256(
            master + b"|gate").hexdigest()[:24]
    check("ntfy 话题隔离派生", t22)

    # 23 ntfy 加解密回环：对得上解开、错密钥/篡改解不开
    def t23():
        master = b"0123456789abcdef" * 2
        other = b"fedcba9876543210" * 2
        ct = _ntfy_encrypt(master, b'{"kind":"orders","seq":1}')
        assert _ntfy_decrypt(master, ct) == b'{"kind":"orders","seq":1}'
        assert _ntfy_decrypt(other, ct) is None
        bad = ct[:10] + ("A" if ct[10] != "A" else "B") + ct[11:]
        assert _ntfy_decrypt(master, bad) is None
    check("ntfy 加解密与验签", t23)

    # 24 ntfy 懒加载：无文件静默、有文件自动拉起订阅线程（不重启）
    def t24():
        ex, _ = _mk_ex()
        ex._ntfy_loop = lambda master: None
        assert ex._load_ntfy_master() is None
        ex._maybe_start_ntfy()
        assert ex._ntfy_thread is None
        with open(g["NTFY_SECRET_PATH"], "w", encoding="utf-8") as f:
            f.write("0123456789abcdef" * 2)
        assert ex._load_ntfy_master() == b"0123456789abcdef" * 2
        ex._last_ntfy_check = 0
        ex._maybe_start_ntfy()
        assert ex._ntfy_thread is not None
        ex._ntfy_thread.join(timeout=2)
    check("ntfy 懒加载密钥", t24)

    # 25 ntfy 落盘：过同一序号闸（首次只记录）、commands 只落盘不执行
    def t25():
        ex, _ = _mk_ex()
        master = b"0123456789abcdef" * 2
        called = []
        ex._process_commands = lambda: called.append(1)

        def send(kind, seq, content):
            env = json.dumps({"kind": kind, "seq": seq,
                              "content": content})
            ex._ntfy_on_message(master, _ntfy_encrypt(
                master, env.encode("utf-8")))

        send("orders", 5, "[]")
        assert not os.path.exists(g["ORDERS_PATH"])  # 首次只记录序号
        assert ex.state.get("feed_seq_seen") == 5
        send("orders", 6, '[{"id":"Z"}]')
        with open(g["ORDERS_PATH"], encoding="utf-8") as f:
            assert f.read() == '[{"id":"Z"}]'
        send("orders", 6, '[{"id":"W"}]')  # 同序号：高水位挡下
        with open(g["ORDERS_PATH"], encoding="utf-8") as f:
            assert f.read() == '[{"id":"Z"}]'
        send("commands", 1, "[]")
        send("commands", 2, '[{"id":"C"}]')
        assert os.path.exists(g["COMMANDS_PATH"])
        assert called == []  # ntfy 只落盘、执行仍走 GitHub 同步触发
    check("ntfy 落盘序号闸与只落盘", t25)

    # 26 双向模式适配：价格单带 auto_size、placed 记 pos_side=方向
    def t26():
        ex, fake = _mk_ex()
        fake.mode = "dual"
        assert ex.place_plan(_plan()) is True
        cps = [c for c in fake.calls if c[0] == "create_price_order"]
        assert cps[0][1]["initial"].get("auto_size") == "close_long"
        assert ex.state["placed"][0]["pos_side"] == "long"
    check("双向模式 positionSide 适配", t26)

    # 27 真客户端翻译层：市价单/algo 条件单/全平/逐仓 -4046 吞掉
    def t27():
        class _Cap(BinanceClient):
            def __init__(self):
                super().__init__({"api_key": "k", "api_secret": "s",
                                  "dry_run": False})
                self._offset_ms = 0
                self._info_cache = (time.time(),
                                    {"BTCUSDT": dict(
                                        _FakeBinanceClient.BTC_INFO)})
                self.sent = []
                self.margin_err = False

            def request(self, method, path, params=None, signed=True):
                self.sent.append((method, path, dict(params or {})))
                if path.endswith("/positionSide/dual"):
                    return {"dualSidePosition": False}
                if path.endswith("/positionRisk"):
                    return [{"symbol": "BTCUSDT", "positionAmt": "2.500",
                             "entryPrice": "100", "liquidationPrice": "50",
                             "markPrice": "100", "isolatedMargin": "50",
                             "unRealizedProfit": "0",
                             "positionSide": "BOTH", "leverage": "5",
                             "marginType": "isolated"}]
                if path.endswith("/marginType"):
                    if self.margin_err:
                        raise RuntimeError(
                            'HTTP 400: {"code":-4046,"msg":"No need to '
                            'change margin type."}')
                    return {}
                if path.endswith("/leverage"):
                    return {"leverage": 5}
                if path.endswith("/algoOrder") and method == "POST":
                    return {"algoId": 7,
                            "clientAlgoId": (params or {}).get(
                                "clientAlgoId"),
                            "algoType": "CONDITIONAL",
                            "orderType": (params or {}).get("type"),
                            "symbol": (params or {}).get("symbol"),
                            "algoStatus": "NEW",
                            "triggerPrice": (params or {}).get(
                                "triggerPrice"), "closePosition": True}
                if path.endswith("/order") and method == "POST":
                    p = params or {}
                    return {"orderId": 1,
                            "clientOrderId": p.get("newClientOrderId"),
                            "symbol": p.get("symbol"), "status": "FILLED",
                            "executedQty": p.get("quantity"),
                            "origQty": p.get("quantity"),
                            "avgPrice": "100", "side": p.get("side"),
                            "positionSide": "BOTH", "type": "MARKET"}
                return {}

        c = _Cap()
        r = c.place_order({"contract": "BTCUSDT", "size": 2.5,
                           "price": "0", "tif": "ioc", "text": "t-X"})
        p = [s for s in c.sent if s[1].endswith("/order")][0][2]
        assert p["side"] == "BUY" and p["quantity"] == "2.500"
        assert p["type"] == "MARKET" and p["newOrderRespType"] == "RESULT"
        assert "reduceOnly" not in p and p["newClientOrderId"] == "t-X"
        assert r["status"] == "finished" and r["fill_price"] == "100"
        c.create_price_order(
            {"initial": {"contract": "BTCUSDT", "size": 0, "price": "0",
                         "tif": "ioc", "text": "t-X-sl", "close": True},
             "trigger": {"strategy_type": 0, "price_type": 0,
                         "price": "95.0", "rule": 2},
             "order_type": "close-long-position"})
        p = [s for s in c.sent if s[1].endswith("/algoOrder")][0][2]
        assert p["algoType"] == "CONDITIONAL"
        assert p["type"] == "STOP_MARKET"
        assert p["triggerPrice"] == "95.0"
        assert p["closePosition"] == "true" and "quantity" not in p
        assert p["workingType"] == "CONTRACT_PRICE"
        c.place_order({"contract": "BTCUSDT", "size": 0, "price": "0",
                       "tif": "ioc", "text": "t-X-cls", "close": True})
        p = [s for s in c.sent if s[1].endswith("/order")][-1][2]
        assert p["side"] == "SELL" and p["quantity"] == "2.500"
        assert p["reduceOnly"] == "true"
        c.margin_err = True
        c.set_leverage("BTCUSDT", 5)  # -4046 必须被吞、杠杆照常设置
        paths = [s[1] for s in c.sent]
        assert any(x.endswith("/leverage") for x in paths)
    check("真客户端参数翻译层", t27)

    # 28 真客户端重试口径：GET 3 次、POST 绝不重试、dry 不触网、-1021 恢复
    def t28():
        class _Resp:
            def __init__(self, data):
                self._d = data

            def read(self):
                return self._d

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        orig = urllib.request.urlopen
        try:
            calls = {"n": 0}

            def flaky(req, timeout=None):
                calls["n"] += 1
                if calls["n"] < 3:
                    raise urllib.error.URLError("boom")
                return _Resp(b"{}")

            urllib.request.urlopen = flaky
            c = BinanceClient({"api_key": "k", "api_secret": "s",
                               "dry_run": False})
            c._offset_ms = 0
            assert c.request("GET", "/fapi/v1/ping", signed=False) == {}
            assert calls["n"] == 3
            calls["n"] = 0

            def dead(req, timeout=None):
                calls["n"] += 1
                raise urllib.error.URLError("boom")

            urllib.request.urlopen = dead
            try:
                c.request("POST", "/fapi/v1/order",
                          params={"symbol": "BTCUSDT"})
                raise AssertionError("POST 应抛错")
            except RuntimeError:
                pass
            assert calls["n"] == 1  # POST 绝不重试

            def no_net(req, timeout=None):
                raise AssertionError("dry_run 不许触网")

            urllib.request.urlopen = no_net
            cd = BinanceClient({"api_key": "k", "api_secret": "s",
                                "dry_run": True})
            cd._offset_ms = 0
            r = cd.request("POST", "/fapi/v1/order",
                           params={"symbol": "BTCUSDT", "quantity": "1",
                                   "newClientOrderId": "t-D"})
            assert r["status"] == "FILLED"

            state = {"n": 0}

            def t1021(req, timeout=None):
                url = req.full_url
                if "/fapi/v1/time" in url:
                    return _Resp(b'{"serverTime": 9999999999999}')
                state["n"] += 1
                if state["n"] == 1:
                    raise urllib.error.HTTPError(
                        url, 400, "err", {},
                        io.BytesIO(b'{"code":-1021,"msg":"ts ahead"}'))
                return _Resp(b'{"dualSidePosition": false}')

            urllib.request.urlopen = t1021
            c2 = BinanceClient({"api_key": "k", "api_secret": "s"})
            assert c2.get_account_mode() == "single"
            assert state["n"] == 2  # -1021 刷新偏移后 GET 重试成功
        finally:
            urllib.request.urlopen = orig
    check("真客户端重试与时间同步口径", t28)

    # 29 最小数量/最小名义额 SkipPlan
    def t29():
        ex, fake = _mk_ex()
        try:
            ex.place_plan(_plan(margin_usdt=0.01))  # 数量取整为 0
            raise AssertionError("应抛 SkipPlan（minQty）")
        except SkipPlan:
            pass
        ex2, fake2 = _mk_ex()
        try:
            ex2.place_plan(_plan(margin_usdt=0.5))  # 名义 2.5U < 5U
            raise AssertionError("应抛 SkipPlan（MIN_NOTIONAL）")
        except SkipPlan:
            pass
    check("minQty 与 MIN_NOTIONAL 拦截", t29)

    # 30 止盈补挂：TP 单消失而 SL 还在 → 自动补挂；在挂齐全不重复挂
    def t30():
        ex, fake = _mk_ex()
        fake.positions["BTCUSDT"] = {"size": 2.5, "entry": 100.0}
        fake.price_orders.append(
            {"id": 111, "order_type": "close-long-position",
             "trigger": {"price": "95.0", "rule": 2},
             "initial": {"contract": "BTCUSDT", "size": 0,
                         "text": "t-T9-sl", "close": True},
             "status": "open"})
        p = {"plan_id": "T9", "inst": "BTCUSDT", "direction": "long",
             "pos_side": "net", "sl_order_id": 111, "tp_order_id": 222,
             "sl_px": "95.0", "tp_px": "110.0", "stop": 95.0,
             "entry": 100.0, "take_profit": 110.0, "sz": "2.5",
             "ordId": 9}
        ex.state["placed"] = [p]
        ex.manage_tp_orders()
        cps = [c for c in fake.calls if c[0] == "create_price_order"]
        assert len(cps) == 1 and cps[0][1]["trigger"]["rule"] == 1
        assert p["tp_order_id"] not in (222, None)
        ex.manage_tp_orders()  # 已齐全：不再重复挂
        cps = [c for c in fake.calls if c[0] == "create_price_order"]
        assert len(cps) == 1
    check("止盈自动补挂", t30)

    # 31 tick 入口：条件单/非市价单标 skipped_policy、畸形条目标 malformed
    def t31():
        ex, fake = _mk_ex()
        ex._sync_feed = lambda: None
        ex._maybe_upload_snapshot = lambda: None
        ex._maybe_start_ntfy = lambda: None
        orders = [_plan(id="TC", kind="conditional", market=False),
                  _plan(id="TN", market=False),
                  {"id": "TBAD"}]
        with open(g["ORDERS_PATH"], "w", encoding="utf-8") as f:
            json.dump(orders, f)
        ex.tick()
        assert ex.state["handled"]["TC"] == "skipped_policy"
        assert ex.state["handled"]["TN"] == "skipped_policy"
        assert ex.state["handled"]["TBAD"] == "skipped_malformed"
        assert fake.place_calls == []
    check("tick 入口政策与畸形拦截", t31)

    # 32 halt：置 halted、落 handled=halted；重复投递不重复执行
    def t32():
        ex, fake = _mk_ex()
        fake.positions["BTCUSDT"] = {"size": 1.0, "entry": 100.0}
        with open(g["COMMANDS_PATH"], "w", encoding="utf-8") as f:
            json.dump([{"id": "H1", "action": "halt"}], f)
        ex._process_commands()
        assert ex.state["halted"] is True
        assert ex.state["handled_commands"]["H1"] == "halted"
        # 重复投递：新挂一张普通单后再处理一次，halt 不得再跑
        fake.orders.append({"id": 777, "contract": "BTCUSDT",
                            "size": 0.5, "price": "0", "status": "open",
                            "finish_as": None, "fill_price": "0",
                            "left": 0.5, "text": "t-X"})
        ex._process_commands()
        assert fake.orders[-1]["status"] == "open"
        assert [c for c in fake.calls if c[0] == "cancel_order"] == []
    check("halt 置位与去重", t32)

    # 33 halted 时 tick 零下单：计划不标 handled、place_calls 为空
    def t33():
        ex, fake = _mk_ex()
        ex._sync_feed = lambda: None
        ex._maybe_upload_snapshot = lambda: None
        ex._maybe_start_ntfy = lambda: None
        ex.state["halted"] = True
        with open(g["ORDERS_PATH"], "w", encoding="utf-8") as f:
            json.dump([_plan(id="TH")], f)
        ex.tick()
        assert fake.place_calls == []
        assert "TH" not in ex.state["handled"]
    check("halted 时 tick 零下单", t33)

    # 34 resume：清 halted、落 handled=resumed
    def t34():
        ex, fake = _mk_ex()
        ex.state["halted"] = True
        with open(g["COMMANDS_PATH"], "w", encoding="utf-8") as f:
            json.dump([{"id": "H2", "action": "resume"}], f)
        ex._process_commands()
        assert ex.state["halted"] is False
        assert ex.state["handled_commands"]["H2"] == "resumed"
    check("resume 清除 halted", t34)

    # 35 halt 只撤未成交普通挂单，algo TP/SL 单不撤
    def t35():
        ex, fake = _mk_ex()
        fake.positions["BTCUSDT"] = {"size": 1.0, "entry": 100.0}
        fake.orders.append({"id": 777, "contract": "BTCUSDT",
                            "size": 0.5, "price": "0", "status": "open",
                            "finish_as": None, "fill_price": "0",
                            "left": 0.5, "text": "t-X"})
        fake.price_orders.append(
            {"id": 888, "order_type": "close-long-position",
             "trigger": {"price": "95.0", "rule": 2},
             "initial": {"contract": "BTCUSDT", "size": 0,
                         "text": "t-X-sl", "close": True},
             "status": "open"})
        with open(g["COMMANDS_PATH"], "w", encoding="utf-8") as f:
            json.dump([{"id": "H3", "action": "halt"}], f)
        ex._process_commands()
        assert ex.state["halted"] is True
        assert fake.orders[0]["status"] == "finished"
        assert fake.orders[0]["finish_as"] == "cancelled"
        assert [c for c in fake.calls
                if c[0] == "cancel_price_order"] == []
        assert len(fake.price_orders) == 1  # algo 单未动
    check("halt 只撤普通挂单不撤 algo", t35)

    # 36 快照顶层含 halted 字段且随状态变
    def t36():
        ex, fake = _mk_ex()
        assert ex.build_snapshot()["halted"] is False
        ex.state["halted"] = True
        assert ex.build_snapshot()["halted"] is True
    check("快照 halted 字段", t36)

    # 37 halt/resume 守卫：dry_run 与 recovered_corrupt 时不执行不落 handled
    def t37():
        ex, fake = _mk_ex()
        fake.dry_run = True
        with open(g["COMMANDS_PATH"], "w", encoding="utf-8") as f:
            json.dump([{"id": "H4", "action": "halt"}], f)
        ex._process_commands()
        assert not ex.state.get("halted")
        assert "H4" not in ex.state["handled_commands"]
        ex2, fake2 = _mk_ex()
        ex2.state["recovered_corrupt"] = True
        ex2._process_commands()  # 同一指令文件（H4 仍在，未被演练轮落 handled）
        assert not ex2.state.get("halted")
        assert "H4" not in ex2.state["handled_commands"]
    check("halt 守卫 dry_run 与状态损坏", t37)

    ok = sum(1 for _, s, _ in results if s)
    print(f"自测：{ok}/{len(results)} 通过")
    return ok == len(results)


if __name__ == "__main__":
    main()
