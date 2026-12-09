#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第二实例（镜像账号）一键生成 config.json：依次粘贴密钥即可，不用编辑文件。
与第一实例的区别：margin_scale=2 同步放大、max_margin_usdt=120、
snapshot_file=account_snapshot_2.json（快照与第一实例互不覆盖）、
instance_id=acc2（v2.0.45 分账户定向：只接 target=acc2/both 的单）。"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))

print("第二账号执行器配置。把下面几样依次粘贴进来，每样粘完按回车")
print("（输入时屏幕会显示，注意周围别有人看）：")
key = input("1/4 第二账号 API Key：").strip()
secret = input("2/4 第二账号 Secret Key：").strip()
pw = input("3/4 Passphrase（你建密钥时自设的那个）：").strip()
ght = input("4/4 GitHub token（只限 account_snapshot_2.json 的那个，可直接回车跳过、以后补）：").strip()
mode = input("运行模式：输入 live 直接实盘下单；直接回车 = 先演练（只打印不下单）：").strip().lower()

cfg = {
    "api_key": key,
    "api_secret": secret,
    "passphrase": pw,
    "demo": False,
    "dry_run": mode != "live",
    "github_token": ght,
    "ntfy_secret": "",
    "margin_scale": 2,
    "max_margin_usdt": 120,
    "instance_id": "acc2",
    "snapshot_file": "account_snapshot_2.json",
    "poll_seconds": 20,
}
with open(os.path.join(HERE, "config.json"), "w", encoding="utf-8") as f:
    json.dump(cfg, f, ensure_ascii=False, indent=1)


def mask(s):
    return s[:4] + "****" if len(s) > 4 else "****"


print(f"config.json 已生成：Key={mask(key)} Secret={mask(secret)} Passphrase=****")
print("放大倍数 margin_scale=2（25U 档→50U、50U 档→100U），保证金上限 120U。")
print("模式：" + ("实盘下单（dry_run=false）" if mode == "live" else "演练（dry_run=true，只打印不真下单）"))
print("下一步运行：bash start_termux2.sh")
