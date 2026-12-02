#!/data/data/com.termux/files/usr/bin/bash
# 币安执行器一键启动（与 OKX/Gate 执行器并行，互不干扰）
cd "$(dirname "$0")"
# 掐掉残留的同名进程（按脚本全路径匹配；pattern 含 binance_ 前缀，
# 不会误杀 okx_executor / gate_executor）
pkill -f "$(pwd)/binance_executor.py" 2>/dev/null
sleep 1
exec python3 binance_executor.py
