#!/data/data/com.termux/files/usr/bin/bash
# 第二账号执行器一键安装（在 Termux 里跑这一条即可）
set -e
mkdir -p ~/okx_executor2
cd ~/okx_executor2
BASE=https://raw.githubusercontent.com/merlinvoya/okx-feed-7f3k9x/main
curl -sL "$BASE/okx_executor.py" -o okx_executor.py
curl -sL "$BASE/setup_executor2.py" -o setup_executor2.py
curl -sL "$BASE/start_termux2.sh" -o start_termux2.sh
# ntfy 密钥与第一实例共用（同一条喂单通道），从第一实例目录本地复制、不经过网络
cp ~/okx_executor/ntfy_secret.txt ./ntfy_secret.txt 2>/dev/null || true
echo ""
echo "文件已下载完。下一步手动运行（不要用管道）："
echo "  cd ~/okx_executor2 && python setup_executor2.py"
