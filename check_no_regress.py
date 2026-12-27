#!/usr/bin/env python3
"""内容回退闸门：同一天里新数据不得比 HEAD 明显少（防经理号导出偶发回退冲空当日达成）。

用法：python3 check_no_regress.py <仓库目录>
退出码 0 = 允许更新；1 = 检测到回退，禁止推送。
"""
import json
import subprocess
import sys
import os

S = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__))


def head_data():
    try:
        raw = subprocess.check_output(
            ["git", "show", "HEAD:data.json"], cwd=S, stderr=subprocess.DEVNULL
        )
        return json.loads(raw)
    except Exception:
        return None


def main():
    old = head_data()
    if not old:
        print("ℹ️ HEAD 无 data.json，首次运行不判定回退")
        return 0
    with open(os.path.join(S, "data.json"), encoding="utf-8") as f:
        new = json.load(f)
    bad = []
    for store in ("ljc", "hyc"):
        om = old.get(store, {}).get("meta", {})
        nm = new.get(store, {}).get("meta", {})
        if om.get("date") != nm.get("date"):
            continue  # 换日不做回退判定
        osr, nsr = int(om.get("sourceRows") or 0), int(nm.get("sourceRows") or 0)
        odr, ndr = int(om.get("dayRows") or 0), int(nm.get("dayRows") or 0)
        if osr and nsr < osr - 2:
            bad.append(f"{store} 总行数回退 {osr} → {nsr}")
        if (odr > 0 and ndr == 0) or (odr and ndr < odr - 2):
            bad.append(f"{store} 当日行数回退 {odr} → {ndr}")
    if bad:
        print("🚨 内容回退闸门拦截：" + "；".join(bad))
        return 1
    print("✅ 内容回退闸门通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
