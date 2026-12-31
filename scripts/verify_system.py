"""
雙重自行驗證引擎 (verify_system.py)
1. 基準股公式單元測試（2308 台達電、6121 新普、2357 華碩紅燈反例、樂活五線譜數學驗證）
2. 全市場資料覆蓋率與合理性邊界檢查
輸出：docs/data/verification_report.json
"""
import os
import sys
import json
from datetime import datetime
import numpy as np
import pandas as pd

from analyze_leopard import calc_kn, calc_fair_price, calc_lohas_5line, evaluate_leopard_flags


def run_unit_tests():
    tests = []

    def record(test_id, title, passed, expected, actual, detail=""):
        tests.append({
            "id": test_id,
            "title": title,
            "status": "PASS" if passed else "FAIL",
            "expected": str(expected),
            "actual": str(actual),
            "detail": detail
        })

    # Test 1: 2308 台達電 Kn 基準驗證 (ROE 28.10%, Price 1110, BVPS 122.50 -> PB 9.06 -> Kn 3.10%)
    pb_2308 = round(1110.0 / 122.50, 2)
    kn_2308 = calc_kn(28.10, pb_2308)
    record("UT-01", "基準股 2308 台達電 Kn 公式驗證", abs(kn_2308 - 3.10) <= 0.02, "3.10%", f"{kn_2308}%", f"PB={pb_2308}, ROE=28.10%")

    # Test 2: 2308 台達電 K=10% 合理價驗證 (28.10 / 10 * 122.50 = 344.23)
    fp_2308 = calc_fair_price(28.10, 122.50, 10.0)
    record("UT-02", "基準股 2308 台達電 K=10% 合理價", abs(fp_2308 - 344.23) <= 0.1, "344.23 元", f"{fp_2308} 元", "公式 (ROE/K)*BVPS")

    # Test 3: 6121 新普 Kn 與排雷驗證 (ROE 16.39%, PB 1.30 -> Kn 12.61%; 營收紅燈)
    kn_6121 = calc_kn(16.39, 1.30)
    flags_6121, cnt_6121 = evaluate_leopard_flags({
        "ocf_ttm": 32.0, "net_income_ttm": 30.0, "fcf_annual": [20, 25, 28, 25.6], "fcf_quarterly": [9.95, 17.26, -1.38, -0.18],
        "fcf_ttm": 25.65, "cash_dividend_paid": 22.0, "ar_days": 60.99, "ar_days_prev": 53.97, "inv_days": 99.73, "inv_days_prev": 90.0,
        "current_ratio": 235.59, "quick_ratio": 171.71, "debt_ratio": 41.37, "interest_coverage": 197.25,
        "cash_and_equiv": 150.0, "short_term_debt": 20.0, "total_assets": 600.0,
        "rev_cum_yoy": -4.98, "rev_latest_yoy": -29.05, "rev_ma3": 58.0, "rev_ma12": 65.0,
        "gm_quarterly": [17.95, 18.30, 16.34], "opm_quarterly": [11.05, 11.88, 9.70], "npm_quarterly": [9.07, 10.37, 8.52],
        "non_op_ratio": 4.0, "director_pledge_pct": 0.0, "director_holding_pct": 12.5
    })
    ok_6121 = (abs(kn_6121 - 12.61) <= 0.02) and (cnt_6121["red"] == 1) and (cnt_6121["yellow"] >= 2)
    record("UT-03", "基準股 6121 新普 Kn 與排雷燈號", ok_6121, "Kn=12.61%, 紅燈=1, 黃燈>=2", f"Kn={kn_6121}%, 紅燈={cnt_6121['red']}, 黃燈={cnt_6121['yellow']}", "驗證營收紅燈與自由現金流連兩季微負黃燈")

    # Test 4: 2357 華碩反例排雷（高 Kn 但 OCF 為負 + 負債比偏高應亮紅燈）
    _, cnt_2357 = evaluate_leopard_flags({
        "ocf_ttm": -950.0, "net_income_ttm": 320.0, "fcf_annual": [100, 50, -300, -900], "fcf_quarterly": [-304, -597, -320, -100],
        "fcf_ttm": -1321.0, "cash_dividend_paid": 120.0, "debt_ratio": 64.23, "current_ratio": 135.0, "quick_ratio": 85.0, "interest_coverage": 15.0
    })
    record("UT-04", "地雷反例（有獲利無現金）紅燈攔截", cnt_2357["red"] >= 2, "紅燈 >= 2 (含金量+股利覆蓋)", f"紅燈={cnt_2357['red']}", "確認高 Kn 但現金流為負會被強制紅燈攔截")

    # Test 5: 樂活五線譜數學驗證（完美線性上升序列 + 尾端急跌 -2.5SD 應判為極度悲觀）
    rng = np.random.default_rng(42)
    x = np.arange(300)
    prices = 100 + 0.2 * x + rng.normal(0, 2.0, size=300)
    prices[-1] = (100 + 0.2 * 299) - 6.0  # 約 -3SD
    lohas = calc_lohas_5line(pd.Series(prices))
    record("UT-05", "樂活五線譜線性回歸與區間判定", lohas["zone"] == "極度悲觀" and lohas["z_score"] <= -2.0, "極度悲觀 (Z <= -2.0)", f"{lohas['zone']} (Z={lohas['z_score']})", "300日線性回歸標準差驗證")

    # Test 6: 金融/營建股負債比例外旗標驗證
    _, cnt_non_fin = evaluate_leopard_flags({"debt_ratio": 88.0, "current_ratio": 120.0}, is_fin_const=False)
    _, cnt_fin = evaluate_leopard_flags({"debt_ratio": 88.0, "current_ratio": 120.0}, is_fin_const=True)
    record("UT-06", "金融/營建高負債比旗標區隔", cnt_non_fin["red"] == 1 and cnt_fin["red"] == 0, "一般業紅燈 / 金融營建綠燈", f"一般業紅燈={cnt_non_fin['red']} / 金融營建紅燈={cnt_fin['red']}", "避免金融股因會計特性誤判")

    return tests


def run_market_coverage_check(screener_path="docs/data/screener_all.json"):
    if not os.path.exists(screener_path):
        return {"available": False, "note": "尚未產出全市場 screener_all.json"}

    with open(screener_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    stocks = data.get("stocks", [])
    total = len(stocks)
    twse_cnt = sum(1 for s in stocks if s.get("market") == "TWSE")
    tpex_cnt = sum(1 for s in stocks if s.get("market") == "TPEx")
    fc_cnt = sum(1 for s in stocks if s.get("is_fin_const"))
    has_kn = sum(1 for s in stocks if s.get("kn") is not None)
    has_lohas = sum(1 for s in stocks if s.get("lohas_zone") not in (None, "N/A", "資料不足"))
    kn_gt8_clean = sum(1 for s in stocks if (s.get("kn") or 0) >= 8.0 and s.get("red", 99) == 0 and not s.get("is_fin_const"))

    return {
        "available": True,
        "updated_at": data.get("updated_at"),
        "total_stocks": total,
        "twse_count": twse_cnt,
        "tpex_count": tpex_cnt,
        "fin_const_count": fc_cnt,
        "kn_coverage_pct": round(has_kn / total * 100, 1) if total else 0,
        "lohas_coverage_pct": round(has_lohas / total * 100, 1) if total else 0,
        "kn_ge8_zero_red_non_fc": kn_gt8_clean
    }


def main():
    tests = run_unit_tests()
    coverage = run_market_coverage_check()
    all_passed = all(t["status"] == "PASS" for t in tests)

    report = {
        "verified_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "overall_status": "PASS" if all_passed else "FAIL",
        "passed_count": sum(1 for t in tests if t["status"] == "PASS"),
        "total_tests": len(tests),
        "unit_tests": tests,
        "market_coverage": coverage
    }

    os.makedirs("docs/data", exist_ok=True)
    with open("docs/data/verification_report.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print(f"[VERIFY] 單元測試結果：{report['passed_count']}/{report['total_tests']} 通過 ({report['overall_status']})")
    if not all_passed:
        sys.exit(1)


if __name__ == "__main__":
    main()
