"""
全市場台股（上市 + 上櫃約 1,800 檔）自動化資料抓取引擎
設計原則：
1. 每日股價、PE/PB、公司產業別、月營收、董監質押：直接抓 TWSE / TPEx 官方 Open API（每次請求即全市場，免限流）
2. 3.5年歷史日K（計算樂活五線譜/均線/KD/RSI/MACD）：用 yfinance 分批抓取並快取於 data/cache/prices/
3. 歷年季財報（ROE/現金流/週轉天數/三率）：用 FinMind API 增量快取於 data/cache/financials/，受配額控管不超時
"""
import os
import sys
import json
import time
import argparse
from datetime import datetime, timedelta
import requests
import pandas as pd
import yfinance as yf
import urllib3

from analyze_leopard import calc_technicals, safe_float

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

FINMIND_TOKEN = os.environ.get("FINMIND_TOKEN", "").strip()
FINMIND_URL = "https://api.finmindtrade.com/api/v4/data"

# 證交所/櫃買中心 金融保險與建材營造產業代碼對照
FIN_CONST_KEYWORDS = ("金融", "保險", "銀行", "證券", "金控", "建材營造", "營造")
FIN_CONST_CODES = {"14", "17"}  # 14: 建材營造, 17: 金融保險 (TWSE 產業別代碼)


def fetch_json(url, timeout=30):
    try:
        r = requests.get(url, timeout=timeout, verify=False, headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        return r.json()
    except Exception as e:
        print(f"[WARN] GET {url} 失敗: {e}")
        return []


def fetch_twse_tpex_master():
    """一次抓取全市場上市與上櫃股票基本資料、當日行情、PE/PB、最新月營收、董監質押"""
    stocks = {}

    # 1. 上市公司基本資料（含產業別）
    twse_info = fetch_json("https://openapi.twse.com.tw/v1/opendata/t187ap03_L")
    for row in twse_info:
        code = str(row.get("公司代號", "")).strip()
        if not (len(code) == 4 and code.isdigit()):
            continue
        ind_code = str(row.get("產業別", "")).strip()
        name = str(row.get("公司簡稱", "")).strip()
        is_fc = (ind_code in FIN_CONST_CODES) or any(k in name for k in ("金", "銀", "保", "建", "營"))
        stocks[code] = {
            "code": code,
            "name": name,
            "market": "TWSE",
            "industry": f"產業{ind_code}" if ind_code else "上市",
            "is_fin_const": is_fc,
            "price": None, "pe": None, "pb": None,
            "financials": {}, "technicals": {}
        }

    # 2. 上櫃公司基本資料
    tpex_info = fetch_json("https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O")
    for row in tpex_info:
        code = str(row.get("SecuritiesCompanyCode", "")).strip()
        if not (len(code) == 4 and code.isdigit()):
            continue
        ind_code = str(row.get("SecuritiesIndustryCode", "")).strip()
        name = str(row.get("CompanyAbbreviation", "")).strip()
        is_fc = (ind_code in FIN_CONST_CODES) or any(k in name for k in ("金", "銀", "保", "建", "營"))
        stocks[code] = {
            "code": code,
            "name": name,
            "market": "TPEx",
            "industry": f"產業{ind_code}" if ind_code else "上櫃",
            "is_fin_const": is_fc,
            "price": None, "pe": None, "pb": None,
            "financials": {}, "technicals": {}
        }

    # 3. 上市每日收盤與 PE/PB
    for row in fetch_json("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"):
        code = str(row.get("Code", "")).strip()
        if code in stocks:
            stocks[code]["price"] = safe_float(str(row.get("ClosingPrice", "")).replace(",", ""))
    for row in fetch_json("https://openapi.twse.com.tw/v1/exchangeReport/BWIBBU_ALL"):
        code = str(row.get("Code", "")).strip()
        if code in stocks:
            stocks[code]["pe"] = safe_float(row.get("PEratio"))
            stocks[code]["pb"] = safe_float(row.get("PBratio"))

    # 4. 上櫃每日收盤與 PE/PB
    for row in fetch_json("https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes"):
        code = str(row.get("SecuritiesCompanyCode", "")).strip()
        if code in stocks:
            stocks[code]["price"] = safe_float(str(row.get("Close", "")).replace(",", ""))
    for row in fetch_json("https://www.tpex.org.tw/openapi/v1/tpex_mainboard_peratio_analysis"):
        code = str(row.get("SecuritiesCompanyCode", "")).strip()
        if code in stocks:
            stocks[code]["pe"] = safe_float(row.get("PriceEarningRatio"))
            stocks[code]["pb"] = safe_float(row.get("PriceBookRatio"))

    # 5. 上市/上櫃最新月營收（整批）
    for row in fetch_json("https://openapi.twse.com.tw/v1/opendata/t187ap05_L"):
        code = str(row.get("公司代號", "")).strip()
        if code in stocks:
            stocks[code]["financials"]["rev_latest_yoy"] = safe_float(row.get("營業收入-去年同月增減(%)"))
            stocks[code]["financials"]["rev_cum_yoy"] = safe_float(row.get("累計營業收入-前期比較增減(%)"))
    for row in fetch_json("https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap05_O"):
        code = str(row.get("公司代號", "")).strip()
        if code in stocks:
            stocks[code]["financials"]["rev_latest_yoy"] = safe_float(row.get("營業收入-去年同月增減(%)"))
            stocks[code]["financials"]["rev_cum_yoy"] = safe_float(row.get("累計營業收入-前期比較增減(%)"))

    # 6. 上市/上櫃董監持股與質押（整批）
    for row in fetch_json("https://openapi.twse.com.tw/v1/opendata/t187ap11_L"):
        code = str(row.get("公司代號", "")).strip()
        if code in stocks:
            stocks[code]["financials"]["director_holding_pct"] = safe_float(row.get("全體董監持股比率(%)"))
            stocks[code]["financials"]["director_pledge_pct"] = safe_float(row.get("全體董監設質比率(%)"))
    for row in fetch_json("https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap11_O"):
        code = str(row.get("公司代號", "")).strip()
        if code in stocks:
            stocks[code]["financials"]["director_holding_pct"] = safe_float(row.get("全體董監持股比率(%)"))
            stocks[code]["financials"]["director_pledge_pct"] = safe_float(row.get("全體董監設質比率(%)"))

    print(f"[INFO] 已取得全市場基本資料：共 {len(stocks)} 檔上市櫃公司。")
    return stocks


def update_price_history_and_technicals(stocks: dict, batch_size=100, max_tickers=None):
    """用 yfinance 分批抓 3.5 年歷史日K並計算全套技術指標"""
    cache_dir = "data/cache/prices"
    os.makedirs(cache_dir, exist_ok=True)
    codes = list(stocks.keys())
    if max_tickers:
        codes = codes[:max_tickers]

    ticker_map = {
        (f"{c}.TW" if stocks[c]["market"] == "TWSE" else f"{c}.TWO"): c
        for c in codes
    }
    tickers = list(ticker_map.keys())

    for i in range(0, len(tickers), batch_size):
        chunk = tickers[i:i + batch_size]
        try:
            data = yf.download(chunk, period="42mo", group_by="ticker", auto_adjust=True, threads=True, progress=False)
            for tk in chunk:
                code = ticker_map[tk]
                try:
                    df = data[tk] if len(chunk) > 1 else data
                    df = df.dropna(subset=["Close"])
                    if len(df) >= 30:
                        stocks[code]["technicals"] = calc_technicals(df)
                        # 快取近 30 日摘要供除錯
                        df.tail(5).to_csv(f"{cache_dir}/{code}.csv")
                except Exception:
                    pass
        except Exception as e:
            print(f"[WARN] yfinance 批次 {i} 發生錯誤: {e}")
        time.sleep(0.5)


def fetch_finmind_dataset(dataset, stock_id, start_date):
    params = {"dataset": dataset, "data_id": stock_id, "start_date": start_date}
    if FINMIND_TOKEN:
        params["token"] = FINMIND_TOKEN
    try:
        r = requests.get(FINMIND_URL, params=params, timeout=20)
        js = r.json()
        if js.get("msg") == "success":
            return js.get("data", [])
    except Exception:
        pass
    return []


def update_financial_cache(stocks: dict, fin_batch_limit=80):
    """
    增量更新 FinMind 財報快取：
    每次排程優先更新「尚未快取」或「距離上次更新超過 30 天」的股票，
    每次最多處理 fin_batch_limit 檔（每檔約 3 次 API 請求，安全低於 600 次/小時免費限額）。
    """
    cache_dir = "data/cache/financials"
    os.makedirs(cache_dir, exist_ok=True)
    start_date = (datetime.now() - timedelta(days=365 * 4)).strftime("%Y-%m-%d")

    processed = 0
    for code, info in stocks.items():
        cache_file = f"{cache_dir}/{code}.json"
        cached = {}
        need_fetch = True

        if os.path.exists(cache_file):
            try:
                with open(cache_file, "r", encoding="utf-8") as f:
                    cached = json.load(f)
                last_ts = cached.get("_cached_at", "2000-01-01")
                days_old = (datetime.now() - datetime.strptime(last_ts, "%Y-%m-%d")).days
                if days_old < 30:
                    need_fetch = False
            except Exception:
                need_fetch = True

        if need_fetch and processed < fin_batch_limit:
            inc = fetch_finmind_dataset("TaiwanStockFinancialStatements", code, start_date)
            bs = fetch_finmind_dataset("TaiwanStockBalanceSheet", code, start_date)
            cf = fetch_finmind_dataset("TaiwanStockCashFlowsStatement", code, start_date)
            parsed = parse_finmind_statements(inc, bs, cf)
            if parsed:
                parsed["_cached_at"] = datetime.now().strftime("%Y-%m-%d")
                with open(cache_file, "w", encoding="utf-8") as f:
                    json.dump(parsed, f, ensure_ascii=False)
                cached = parsed
            processed += 1
            time.sleep(0.3)

        # 合併快取財報與最新 Open API 欄位
        if cached:
            merged_fin = {**cached, **info["financials"]}
            info["financials"] = merged_fin

    print(f"[INFO] 本次 FinMind 財報增量更新完成：{processed} 檔（上限 {fin_batch_limit} 檔）。")


def parse_finmind_statements(inc_rows, bs_rows, cf_rows):
    """將 FinMind 三大報表整理為獵豹排雷引擎所需欄位（單位：億元）"""
    if not inc_rows or not bs_rows:
        return {}

    def to_pivot(rows):
        df = pd.DataFrame(rows)
        if df.empty:
            return pd.DataFrame()
        return df.pivot_table(index="date", columns="type", values="value", aggfunc="last").sort_index()

    df_i = to_pivot(inc_rows)
    df_b = to_pivot(bs_rows)
    df_c = to_pivot(cf_rows)

    def get_series(df, keys):
        for k in keys:
            if k in df.columns:
                return df[k].dropna()
        return pd.Series(dtype=float)

    rev = get_series(df_i, ["Revenue"])
    gp = get_series(df_i, ["GrossProfit"])
    op = get_series(df_i, ["OperatingIncome"])
    ni = get_series(df_i, ["IncomeAfterTaxes", "NetIncome"])
    pretax = get_series(df_i, ["PreTaxIncome", "IncomeFromContinuingOperations"])

    equity = get_series(df_b, ["Equity", "EquityAttributableToOwnersOfParent"])
    assets = get_series(df_b, ["TotalAssets"])
    liab = get_series(df_b, ["Liabilities"])
    curr_a = get_series(df_b, ["CurrentAssets"])
    curr_l = get_series(df_b, ["CurrentLiabilities"])
    inv = get_series(df_b, ["Inventories"])
    ar = get_series(df_b, ["AccountsReceivableNet", "AccountsAndNotesReceivable"])
    cash = get_series(df_b, ["CashAndCashEquivalents"])
    st_debt = get_series(df_b, ["ShorttermBorrowings"])

    ocf = get_series(df_c, ["CashFlowsFromOperatingActivities"])
    capex = get_series(df_c, ["PropertyAndPlantAndEquipment", "CashFlowsUsedInInvestingActivities"])

    out = {}
    if len(ni) >= 4 and len(equity) >= 1 and float(equity.iloc[-1]) > 0:
        ni_ttm = float(ni.iloc[-4:].sum())
        out["net_income_ttm"] = round(ni_ttm / 1e8, 2)
        out["roe_ttm"] = round((ni_ttm / float(equity.iloc[-1])) * 100, 2)

    if len(ocf) >= 4:
        out["ocf_ttm"] = round(float(ocf.iloc[-4:].sum()) / 1e8, 2)
        if len(capex) >= 4:
            fcf_s = (ocf.reindex(capex.index).fillna(0) + capex.fillna(0)) / 1e8
            out["fcf_quarterly"] = [round(float(x), 2) for x in fcf_s.iloc[-8:]]
            out["fcf_ttm"] = round(float(fcf_s.iloc[-4:].sum()), 2)
            # 依年份加總近 3~5 年 FCF
            fcf_s.index = pd.to_datetime(fcf_s.index)
            out["fcf_annual"] = [round(float(x), 2) for x in fcf_s.resample("YE").sum().iloc[-5:]]

    if len(assets) >= 1 and len(liab) >= 1 and float(assets.iloc[-1]) > 0:
        out["total_assets"] = round(float(assets.iloc[-1]) / 1e8, 2)
        out["debt_ratio"] = round(float(liab.iloc[-1]) / float(assets.iloc[-1]) * 100, 2)

    if len(curr_a) >= 1 and len(curr_l) >= 1 and float(curr_l.iloc[-1]) > 0:
        out["current_ratio"] = round(float(curr_a.iloc[-1]) / float(curr_l.iloc[-1]) * 100, 2)
        inv_last = float(inv.iloc[-1]) if len(inv) >= 1 else 0.0
        out["quick_ratio"] = round((float(curr_a.iloc[-1]) - inv_last) / float(curr_l.iloc[-1]) * 100, 2)

    if len(cash) >= 1:
        out["cash_and_equiv"] = round(float(cash.iloc[-1]) / 1e8, 2)
    if len(st_debt) >= 1:
        out["short_term_debt"] = round(float(st_debt.iloc[-1]) / 1e8, 2)

    # 三率近 8 季
    if len(rev) >= 3:
        common_idx = rev.index.intersection(gp.index).intersection(op.index).intersection(ni.index)[-8:]
        if len(common_idx) >= 3:
            r_sub = rev.loc[common_idx].replace(0, pd.NA)
            out["quarters"] = [str(d)[:7] for d in common_idx]
            out["gm_quarterly"] = [round(float(x), 2) for x in (gp.loc[common_idx] / r_sub * 100).fillna(0)]
            out["opm_quarterly"] = [round(float(x), 2) for x in (op.loc[common_idx] / r_sub * 100).fillna(0)]
            out["npm_quarterly"] = [round(float(x), 2) for x in (ni.loc[common_idx] / r_sub * 100).fillna(0)]

    if len(op) >= 1 and len(pretax) >= 1 and float(pretax.iloc[-1]) != 0:
        non_op = float(pretax.iloc[-1]) - float(op.iloc[-1])
        out["non_op_ratio"] = round((non_op / abs(float(pretax.iloc[-1]))) * 100, 2)

    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", default="daily", choices=["daily", "quarterly", "init_batch"])
    parser.add_argument("--fin-limit", type=int, default=120, help="單次排程 FinMind 更新檔數上限")
    parser.add_argument("--max-tickers", type=int, default=None, help="測試用：限制抓取檔數")
    args = parser.parse_args()

    stocks = fetch_twse_tpex_master()
    update_price_history_and_technicals(stocks, max_tickers=args.max_tickers)
    update_financial_cache(stocks, fin_batch_limit=args.fin_limit)

    os.makedirs("data", exist_ok=True)
    with open("data/raw_merged.json", "w", encoding="utf-8") as f:
        json.dump(list(stocks.values()), f, ensure_ascii=False)
    print("[OK] 已輸出 data/raw_merged.json")


if __name__ == "__main__":
    main()
