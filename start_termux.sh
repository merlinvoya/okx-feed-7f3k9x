#!/data/data/com.termux/files/usr/bin/bash
# Gate 执行器一键启动（与 OKX 执行器并行，互不干扰）
cd "$(dirname "$0")"
# 掐掉残留的同名进程（按脚本全路径匹配；pattern 含 gate_ 前缀，
# 不会误杀 okx_executor）
pkill -f "$(pwd)/gate_executor.py" 2>/dev/null
sleep 1
exec python3 gate_executor.py
