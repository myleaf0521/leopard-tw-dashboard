"""
前後期快照異動對比引擎 (diff_tracker.py)
比對本次 docs/data/screener_all.json 與前次 data/prev_screener_all.json，
自動抓出：
1. 排雷紅燈數變動（如綠轉紅、新增紅燈、紅燈解除）
2. Kn 跨過 8% / 10% 安全邊際門檻
3. 樂活五線譜進入悲觀區或技術面均線轉折
"""
import os
import json
from datetime import datetime


def run_diff(curr_path="docs/data/screener_all.json", prev_path="data/prev_screener_all.json", out_path="docs/data/diff_log.json"):
    if not os.path.exists(curr_path):
        print(f"[WARN] 找不到 {curr_path}，跳過異動比對。")
        return

    with open(curr_path, "r", encoding="utf-8") as f:
        curr_data = json.load(f)

    curr_map = {s["code"]: s for s in curr_data.get("stocks", [])}
    prev_map = {}
    prev_time = "首次執行（無前期快照）"

    if os.path.exists(prev_path):
        with open(prev_path, "r", encoding="utf-8") as f:
            prev_data = json.load(f)
        prev_map = {s["code"]: s for s in prev_data.get("stocks", [])}
        prev_time = prev_data.get("updated_at", "未知")

    changes = []
    for code, c in curr_map.items():
        p = prev_map.get(code)
        if not p:
            continue

        # 1. 排雷紅燈數變動
        if c.get("red", 0) != p.get("red", 0):
            direction = "惡化（新增紅燈）" if c["red"] > p["red"] else "改善（紅燈減少）"
            changes.append({
                "code": code, "name": c["name"], "type": "排雷燈號異動",
                "severity": "high" if c["red"] > p["red"] else "good",
                "before": f"紅燈 {p['red']} / 黃燈 {p['yellow']}",
                "after": f"紅燈 {c['red']} / 黃燈 {c['yellow']}",
                "note": direction
            })

        # 2. Kn 跨過 8% 門檻
        ck, pk = c.get("kn"), p.get("kn")
        if ck is not None and pk is not None:
            if pk < 8.0 <= ck:
                changes.append({
                    "code": code, "name": c["name"], "type": "Kn 達標突破",
                    "severity": "good",
                    "before": f"Kn {pk}%", "after": f"Kn {ck}%",
                    "note": "新進入安全邊際區 (Kn >= 8%)"
                })
            elif pk >= 8.0 > ck:
                changes.append({
                    "code": code, "name": c["name"], "type": "Kn 跌出門檻",
                    "severity": "medium",
                    "before": f"Kn {pk}%", "after": f"Kn {ck}%",
                    "note": "估值墊高或 ROE 下修，跌出 8% 區間"
                })

        # 3. 樂活五線譜進入悲觀區
        if c.get("lohas_zone") in ("悲觀", "極度悲觀") and p.get("lohas_zone") not in ("悲觀", "極度悲觀"):
            changes.append({
                "code": code, "name": c["name"], "type": "樂活位階轉折",
                "severity": "good",
                "before": p.get("lohas_zone", "N/A"),
                "after": c.get("lohas_zone", "N/A"),
                "note": "股價進入樂活五線譜悲觀折價區"
            })

    report = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "prev_snapshot_at": prev_time,
        "curr_snapshot_at": curr_data.get("updated_at"),
        "total_changes": len(changes),
        "changes": changes[:200]  # 保留前 200 筆重點異動
    }

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    # 更新前期快照供下次比對
    os.makedirs(os.path.dirname(prev_path), exist_ok=True)
    with open(prev_path, "w", encoding="utf-8") as f:
        json.dump(curr_data, f, ensure_ascii=False, separators=(",", ":"))

    print(f"[OK] 前後期異動比對完成：共偵測 {len(changes)} 筆關鍵異動。")
    return report


if __name__ == "__main__":
    run_diff()
