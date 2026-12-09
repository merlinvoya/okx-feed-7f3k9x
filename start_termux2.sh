#!/data/data/com.termux/files/usr/bin/bash
# Termux 第二实例启动脚本：防休眠 + 启动镜像账号执行器
cd ~/okx_executor2 || exit 1
termux-wake-lock
echo "已开启防休眠。第二账号执行器启动中，关掉这个 Termux 会话即停止。"
python okx_executor.py
