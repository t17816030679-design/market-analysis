#!/usr/bin/env python3
"""账户资金总和：Monzo + IBKR（单位：GBP）。

用法:
    python total_funds.py --ibkr 9949.22                 # Monzo 通过 API 读取
    python total_funds.py --ibkr 9949.22 --monzo 1500.00 # 手动填 Monzo 余额

IBKR 的净值（Net Liquidation，含持仓市值 + 现金，已折算 GBP）
由 Claude 通过 IBKR 连接器读取后传入 --ibkr。

Monzo 走官方 API (api.monzo.com)。Token 由环境的网络密钥自动注入，
代码里只放占位值；也可以设置 MONZO_ACCESS_TOKEN 环境变量直接使用。
每个账户取 total_balance（= 可用余额 + 所有 Pots）。
"""
import argparse
import json
import os
import sys
import urllib.parse
import urllib.request

MONZO_API = "https://api.monzo.com"


def monzo_get(path, params=None):
    url = MONZO_API + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    token = os.environ.get("MONZO_ACCESS_TOKEN", "placeholder")
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp)


def monzo_total_gbp():
    """返回 (总额GBP, 明细列表)。"""
    accounts = monzo_get("/accounts")["accounts"]
    total, details = 0.0, []
    for acc in accounts:
        if acc.get("closed"):
            continue
        bal = monzo_get("/balance", {"account_id": acc["id"]})
        if bal["currency"] != "GBP":
            raise ValueError(f"Monzo 账户 {acc['id']} 币种为 {bal['currency']}，未处理换汇")
        amount = bal["total_balance"] / 100  # 便士 -> 英镑
        total += amount
        label = {"uk_retail": "当前账户", "uk_retail_joint": "联名账户"}.get(acc.get("type"), acc.get("type", "账户"))
        details.append((f"{label}(含Pots)", amount))
    return total, details


def main():
    p = argparse.ArgumentParser(description="Monzo + IBKR 资金总和 (GBP)")
    p.add_argument("--ibkr", type=float, required=True, help="IBKR 账户净值 (GBP)")
    p.add_argument("--monzo", type=float, help="手动填写 Monzo 余额 (GBP)，不填则调用 API")
    args = p.parse_args()

    if args.monzo is not None:
        monzo, details = args.monzo, [("手动输入", args.monzo)]
    else:
        try:
            monzo, details = monzo_total_gbp()
        except Exception as e:  # noqa: BLE001
            print(f"无法读取 Monzo：{e}\n可改用 --monzo 手动填写余额。", file=sys.stderr)
            sys.exit(1)

    print("账户资金总和 (GBP)")
    print("-" * 32)
    for name, amt in details:
        print(f"Monzo  {name:<16} £{amt:>12,.2f}")
    print(f"IBKR   {'净值':<16} £{args.ibkr:>12,.2f}")
    print("-" * 32)
    print(f"合计{'':<19} £{monzo + args.ibkr:>12,.2f}")


if __name__ == "__main__":
    main()
