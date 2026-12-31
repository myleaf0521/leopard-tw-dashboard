"""
獵豹財務長投資邏輯 — 全市場分析與排雷計算引擎
計算：
1. 技術指標：20MA/60MA、乖離率、樂活五線譜(3.5年線性回歸±1/2SD)、KD(9,3,3)、RSI(14)、MACD(12,26,9)、20日量能倍數、52週高點回檔
2. 財報排雷四大面向：現金流、資產負債表、損益與營收動能、公司治理(董監持股/質押)
3. Kn 外部股東實質報酬率與多情境合理價
4. 分層輸出：docs/data/screener_all.json 與 docs/data/details/{code}.json
"""
import os
import json
import math
from datetime import datetime
import numpy as np
import pandas as pd


def safe_float(val, default=None):
    try:
        if val is None or (isinstance(val, float) and (math.isnan(val) or math.isinf(val))):
            return default
        return float(val)
    except (TypeError, ValueError):
        return default


def round_or_none(val, digits=2):
    v = safe_float(val)
    return round(v, digits) if v is not None else None


def calc_kn(roe_pct, pb):
    """計算外部股東實質報酬率 Kn (%) = ROE(%) / PB"""
    roe = safe_float(roe_pct)
    pb_val = safe_float(pb)
    if roe is None or pb_val is None or pb_val <= 0:
        return None
    return round(roe / pb_val, 2)


def calc_fair_price(roe_pct, bvps, required_k_pct):
    """合理股價 = (預估 ROE / 要求報酬率 K) * 每股淨值"""
    roe = safe_float(roe_pct)
    bv = safe_float(bvps)
    k = safe_float(required_k_pct)
    if roe is None or bv is None or k is None or k <= 0 or bv <= 0:
        return None
    return round((roe / k) * bv, 2)


def calc_lohas_5line(closes: pd.Series):
    """
    樂活五線譜（建議 3.5 年約 850 個交易日，至少需 240 日）
    以收盤價對時間序列做線性回歸，計算 TL 與 ±1SD, ±2SD。
    """
    s = closes.dropna().astype(float)
    if len(s) < 120:
        return {
            "tl": None, "sd": None, "z_score": None, "zone": "資料不足",
            "bands": None
        }
    y = s.values
    x = np.arange(len(y), dtype=float)
    slope, intercept = np.polyfit(x, y, 1)
    trend = slope * x + intercept
    residuals = y - trend
    sd = float(np.std(residuals, ddof=1))
    tl_now = float(trend[-1])
    price_now = float(y[-1])
    z = (price_now - tl_now) / sd if sd > 0 else 0.0

    if z <= -2.0:
        zone = "極度悲觀"
    elif z <= -1.0:
        zone = "悲觀"
    elif z <= 0.0:
        zone = "合理偏低"
    elif z <= 1.0:
        zone = "合理偏高"
    elif z <= 2.0:
        zone = "樂觀"
    else:
        zone = "極度樂觀"

    return {
        "tl": round(tl_now, 2),
        "sd": round(sd, 2),
        "z_score": round(z, 2),
        "zone": zone,
        "bands": {
            "p2sd": round(tl_now + 2 * sd, 2),
            "p1sd": round(tl_now + sd, 2),
            "tl": round(tl_now, 2),
            "m1sd": round(tl_now - sd, 2),
            "m2sd": round(tl_now - 2 * sd, 2),
        }
    }


def calc_technicals(df: pd.DataFrame):
    """
    df 需含欄位: Close, High, Low, Volume（依日期升冪排序）
    """
    if df is None or len(df) < 30:
        return {}
    df = df.dropna(subset=["Close"]).copy()
    close = df["Close"].astype(float)
    high = df["High"].astype(float) if "High" in df.columns else close
    low = df["Low"].astype(float) if "Low" in df.columns else close
    vol = df["Volume"].astype(float) if "Volume" in df.columns else pd.Series(0.0, index=df.index)

    price = float(close.iloc[-1])
    ma20 = float(close.rolling(20).mean().iloc[-1]) if len(close) >= 20 else None
    ma60 = float(close.rolling(60).mean().iloc[-1]) if len(close) >= 60 else None
    bias20 = round((price - ma20) / ma20 * 100, 2) if ma20 and ma20 > 0 else None
    bias60 = round((price - ma60) / ma60 * 100, 2) if ma60 and ma60 > 0 else None

    # 52 週高點回檔（約 252 交易日）
    win_52w = high.iloc[-252:] if len(high) >= 252 else high
    high_52w = float(win_52w.max())
    low_52w = float((low.iloc[-252:] if len(low) >= 252 else low).min())
    drawdown_52w = round((price - high_52w) / high_52w * 100, 2) if high_52w > 0 else None

    # 20日量能倍數
    vol_ma20 = float(vol.rolling(20).mean().iloc[-1]) if len(vol) >= 20 else None
    vol_ratio = round(float(vol.iloc[-1]) / vol_ma20, 2) if vol_ma20 and vol_ma20 > 0 else None

    # KD (9, 3, 3)
    low9 = low.rolling(9).min()
    high9 = high.rolling(9).max()
    rsv = ((close - low9) / (high9 - low9).replace(0, np.nan) * 100).fillna(50.0)
    k_val, d_val = 50.0, 50.0
    for r in rsv.iloc[-120:]:
        k_val = (2 / 3) * k_val + (1 / 3) * float(r)
        d_val = (2 / 3) * d_val + (1 / 3) * k_val
    kd_status = "黃金交叉/多方" if k_val >= d_val else "死亡交叉/空方"

    # RSI (14)
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1/14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1/14, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    rsi14_series = 100 - (100 / (1 + rs))
    rsi14 = round_or_none(rsi14_series.iloc[-1], 2)

    # MACD (12, 26, 9)
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    dif = ema12 - ema26
    dea = dif.ewm(span=9, adjust=False).mean()
    osc = dif - dea
    macd_dif = round_or_none(dif.iloc[-1], 3)
    macd_dea = round_or_none(dea.iloc[-1], 3)
    macd_osc = round_or_none(osc.iloc[-1], 3)
    macd_status = "紅柱多方" if (macd_osc is not None and macd_osc >= 0) else "綠柱空方"

    # 樂活五線譜（近 3.5 年約 850 交易日）
    lohas = calc_lohas_5line(close.iloc[-850:])

    return {
        "price": round(price, 2),
        "ma20": round_or_none(ma20, 2),
        "ma60": round_or_none(ma60, 2),
        "above_20ma": bool(ma20 and price >= ma20),
        "above_60ma": bool(ma60 and price >= ma60),
        "bias20": bias20,
        "bias60": bias60,
        "high_52w": round(high_52w, 2),
        "low_52w": round(low_52w, 2),
        "drawdown_52w": drawdown_52w,
        "vol_ratio_20d": vol_ratio,
        "k9": round(k_val, 2),
        "d9": round(d_val, 2),
        "kd_status": kd_status,
        "rsi14": rsi14,
        "macd_dif": macd_dif,
        "macd_dea": macd_dea,
        "macd_osc": macd_osc,
        "macd_status": macd_status,
        "lohas_zone": lohas["zone"],
        "lohas_z": lohas["z_score"],
        "lohas_tl": lohas["tl"],
        "lohas_bands": lohas["bands"],
    }


def evaluate_leopard_flags(fin: dict, is_fin_const: bool = False):
    """
    依獵豹財務長排雷標準評估四大面向，回傳各指標燈號（green/yellow/red/na）與總計。
    fin 為單檔股票整理後的財報與治理數據字典。
    """
    flags = []

    def add_flag(group, name, status, value_str, reason):
        flags.append({
            "group": group,
            "name": name,
            "status": status,  # green / yellow / red / na
            "value": value_str,
            "reason": reason
        })

    # --- 1. 現金流量表紅燈 ---
    ocf_ttm = safe_float(fin.get("ocf_ttm"))
    ni_ttm = safe_float(fin.get("net_income_ttm"))
    if ocf_ttm is not None and ni_ttm is not None:
        if ni_ttm > 0 and ocf_ttm < 0:
            add_flag("現金流量表", "有獲利卻無現金", "red", f"OCF {ocf_ttm:.1f}億 / 淨利 {ni_ttm:.1f}億", "近四季稅後淨利為正但營業現金流為負")
        elif ni_ttm > 0:
            ratio = (ocf_ttm / ni_ttm) * 100
            if ratio < 50:
                add_flag("現金流量表", "有獲利卻無現金", "red", f"含金量 {ratio:.1f}%", "營業現金流/稅後淨利低於 50%")
            elif ratio < 80:
                add_flag("現金流量表", "有獲利卻無現金", "yellow", f"含金量 {ratio:.1f}%", "營業現金流/稅後淨利介於 50%~80%")
            else:
                add_flag("現金流量表", "有獲利卻無現金", "green", f"含金量 {ratio:.1f}%", "營業現金流與獲利同步健康")
        else:
            add_flag("現金流量表", "有獲利卻無現金", "yellow", f"近四季淨利 {ni_ttm:.1f}億", "近四季本業虧損，須留意現金消耗")
    else:
        add_flag("現金流量表", "有獲利卻無現金", "na", "N/A", "缺少營業現金流或淨利數據")

    fcf_years = fin.get("fcf_annual", [])  # 近 3~5 年年度 FCF (億元)
    fcf_q = fin.get("fcf_quarterly", [])   # 近 4~8 季 FCF (億元)
    if fcf_years:
        neg_years = sum(1 for x in fcf_years[-5:] if safe_float(x, 0) < 0)
        fcf_ttm = sum(safe_float(x, 0) for x in fcf_q[-4:]) if len(fcf_q) >= 4 else safe_float(fin.get("fcf_ttm"))
        if neg_years >= 3:
            add_flag("現金流量表", "自由現金流長期為負", "red", f"近{len(fcf_years[-5:])}年有 {neg_years} 年為負", "長期燒錢無法自給自足")
        elif fcf_ttm is not None and fcf_ttm < 0:
            add_flag("現金流量表", "自由現金流長期為負", "yellow", f"近四季 FCF {fcf_ttm:.2f}億", "近期自由現金流轉負，需確認是否為高報酬擴產")
        elif len(fcf_q) >= 2 and safe_float(fcf_q[-1], 0) < 0 and safe_float(fcf_q[-2], 0) < 0:
            add_flag("現金流量表", "自由現金流長期為負", "yellow", f"連兩季微負 (近四季 {fcf_ttm:.2f}億)", "單季連兩季為負，列黃燈追蹤")
        else:
            val_txt = f"近四季 {fcf_ttm:.2f}億" if fcf_ttm is not None else "長期為正"
            add_flag("現金流量表", "自由現金流長期為負", "green", val_txt, "自由現金流健康")
    else:
        add_flag("現金流量表", "自由現金流長期為負", "na", "N/A", "缺少歷年自由現金流數據")

    cash_div = safe_float(fin.get("cash_dividend_paid"))
    if ocf_ttm is not None and cash_div is not None and cash_div > 0:
        if ocf_ttm < cash_div:
            add_flag("現金流量表", "舉債或增資發股利", "red", f"OCF {ocf_ttm:.1f}億 < 股利 {cash_div:.1f}億", "營運現金流不足以支應現金股利")
        else:
            add_flag("現金流量表", "舉債或增資發股利", "green", f"覆蓋率 {ocf_ttm/cash_div:.2f}x", "營運現金流足以支應現金股利")
    else:
        add_flag("現金流量表", "舉債或增資發股利", "na", "N/A", "無配息或缺少股利流出數據")

    # --- 2. 資產負債表紅燈 ---
    ar_days = safe_float(fin.get("ar_days"))
    ar_days_prev = safe_float(fin.get("ar_days_prev"))
    inv_days = safe_float(fin.get("inv_days"))
    inv_days_prev = safe_float(fin.get("inv_days_prev"))
    ar_yoy = safe_float(fin.get("ar_yoy"))
    inv_yoy = safe_float(fin.get("inv_yoy"))
    rev_yoy = safe_float(fin.get("rev_cum_yoy"))

    if ar_days is not None or inv_days is not None:
        ar_jump = (ar_days - ar_days_prev) if (ar_days is not None and ar_days_prev is not None) else 0
        inv_jump = (inv_days - inv_days_prev) if (inv_days is not None and inv_days_prev is not None) else 0
        ar_warn = (ar_yoy is not None and rev_yoy is not None and ar_yoy - rev_yoy > 20)
        inv_warn = (inv_yoy is not None and rev_yoy is not None and inv_yoy - rev_yoy > 25)
        txt = f"應收 {ar_days or '-'}天 / 存貨 {inv_days or '-'}天"
        if (ar_jump > 15 and ar_warn) or (inv_jump > 25 and inv_warn):
            add_flag("資產負債表", "應收與存貨異常暴增", "red", txt, "週轉天數大幅拉長且增幅遠高於營收，提防塞貨或跌價")
        elif ar_jump > 10 or inv_jump > 15 or (inv_days and inv_days > 100):
            add_flag("資產負債表", "應收與存貨異常暴增", "yellow", txt, "週轉天數偏高或拉長，須追蹤去化進度")
        else:
            add_flag("資產負債表", "應收與存貨異常暴增", "green", txt, "營運週轉天數維持穩定")
    else:
        add_flag("資產負債表", "應收與存貨異常暴增", "na", "N/A", "金融業或缺少週轉天數資料")

    curr_r = safe_float(fin.get("current_ratio"))
    quick_r = safe_float(fin.get("quick_ratio"))
    debt_r = safe_float(fin.get("debt_ratio"))
    icr = safe_float(fin.get("interest_coverage"))

    if curr_r is not None or debt_r is not None:
        debt_limit_red = 95 if is_fin_const else 65
        debt_limit_yel = 90 if is_fin_const else 55
        is_red = (curr_r is not None and curr_r < 100 and not is_fin_const) or \
                 (debt_r is not None and debt_r > debt_limit_red) or \
                 (icr is not None and icr < 5 and not is_fin_const)
        is_yel = (debt_r is not None and debt_r > debt_limit_yel) or \
                 (quick_r is not None and quick_r < 80 and not is_fin_const) or \
                 (icr is not None and icr < 10 and not is_fin_const)
        val_txt = f"負債比 {debt_r or '-'}% / 流動比 {curr_r or '-'}% / 利保 {icr or '-'}x"
        if is_red:
            add_flag("資產負債表", "流動性惡化與高槓桿", "red", val_txt, "償債防禦力觸及警戒線（金融/營建業請另看專屬指標）")
        elif is_yel:
            add_flag("資產負債表", "流動性惡化與高槓桿", "yellow", val_txt, "槓桿或短期償債指標略緊，持續觀察")
        else:
            add_flag("資產負債表", "流動性惡化與高槓桿", "green", val_txt, "財務結構與償債能力穩健")
    else:
        add_flag("資產負債表", "流動性惡化與高槓桿", "na", "N/A", "缺少資產負債結構數據")

    cash = safe_float(fin.get("cash_and_equiv"))
    st_debt = safe_float(fin.get("short_term_debt"))
    total_assets = safe_float(fin.get("total_assets"))
    if cash is not None and st_debt is not None and total_assets and total_assets > 0:
        cash_pct = cash / total_assets * 100
        debt_pct = st_debt / total_assets * 100
        if cash_pct > 25 and debt_pct > 25 and not is_fin_const:
            add_flag("資產負債表", "存貸雙高警訊", "red", f"現金佔資產 {cash_pct:.1f}% / 有息短債 {debt_pct:.1f}%", "帳面高現金同時背負高有息短債，提防假現金")
        elif st_debt > cash * 1.5 and not is_fin_const:
            add_flag("資產負債表", "存貸雙高警訊", "yellow", f"現金 {cash:.1f}億 / 短債 {st_debt:.1f}億", "短期有息負債明顯高於帳上現金")
        else:
            add_flag("資產負債表", "存貸雙高警訊", "green", f"現金 {cash:.1f}億 / 短債 {st_debt:.1f}億", "無存貸雙高異常")
    else:
        add_flag("資產負債表", "存貸雙高警訊", "na", "N/A", "缺少現金或短期有息負債資料")

    # --- 3. 損益表與營收動能紅燈 ---
    rev_ma3 = safe_float(fin.get("rev_ma3"))
    rev_ma12 = safe_float(fin.get("rev_ma12"))
    rev_mom_yoy = safe_float(fin.get("rev_latest_yoy"))
    if rev_yoy is not None:
        ma_broken = (rev_ma3 is not None and rev_ma12 is not None and rev_ma3 < rev_ma12)
        val_txt = f"累計YoY {rev_yoy:+.1f}%" + (f" / 最新月YoY {rev_mom_yoy:+.1f}%" if rev_mom_yoy is not None else "")
        if rev_yoy < 0 and ma_broken:
            add_flag("損益與營收", "營收短均線跌破長均線", "red", val_txt, "累計營收轉負且3個月均線低於12個月均線")
        elif rev_yoy < 0 or ma_broken:
            add_flag("損益與營收", "營收短均線跌破長均線", "yellow", val_txt, "營收動能放緩或均線轉弱")
        else:
            add_flag("損益與營收", "營收短均線跌破長均線", "green", val_txt, "累計營收正成長且短均線高於長均線")
    else:
        add_flag("損益與營收", "營收短均線跌破長均線", "na", "N/A", "缺少月營收數據")

    gm_hist = fin.get("gm_quarterly", [])
    opm_hist = fin.get("opm_quarterly", [])
    npm_hist = fin.get("npm_quarterly", [])
    if len(gm_hist) >= 3 and len(opm_hist) >= 3 and len(npm_hist) >= 3:
        g1, g2, g3 = gm_hist[-3], gm_hist[-2], gm_hist[-1]
        o1, o2, o3 = opm_hist[-3], opm_hist[-2], opm_hist[-1]
        n1, n2, n3 = npm_hist[-3], npm_hist[-2], npm_hist[-1]
        all_down_2q = (g3 < g2 < g1) and (o3 < o2 < o1) and (n3 < n2 < n1)
        all_down_1q = (g3 < g2) and (o3 < o2) and (n3 < n2)
        txt = f"毛利 {g3:.1f}% / 營益 {o3:.1f}% / 淨利 {n3:.1f}%"
        if all_down_2q:
            add_flag("損益與營收", "三率同步下滑", "red", txt, "毛利率、營益率、淨利率連續兩季同步走低")
        elif all_down_1q:
            add_flag("損益與營收", "三率同步下滑", "yellow", txt, "最新單季三率同步季減，須觀察後續趨勢")
        else:
            add_flag("損益與營收", "三率同步下滑", "green", txt, "三率維持穩定或向上")
    else:
        add_flag("損益與營收", "三率同步下滑", "na", "N/A", "缺少連續三季三率資料")

    non_op_ratio = safe_float(fin.get("non_op_ratio"))  # 業外損益 / 稅前淨利 (%)
    if non_op_ratio is not None:
        if non_op_ratio > 30:
            add_flag("損益與營收", "業外獲利佔比過高", "red", f"業外佔稅前 {non_op_ratio:.1f}%", "獲利過度依賴一次性業外收益")
        elif non_op_ratio > 15:
            add_flag("損益與營收", "業外獲利佔比過高", "yellow", f"業外佔稅前 {non_op_ratio:.1f}%", "業外佔比偏高，需檢視本業營益率")
        else:
            add_flag("損益與營收", "業外獲利佔比過高", "green", f"業外佔稅前 {non_op_ratio:.1f}%", "獲利由本業核心驅動")
    else:
        add_flag("損益與營收", "業外獲利佔比過高", "na", "N/A", "缺少業外佔比資料")

    # --- 4. 公司治理紅燈（半自動：自動抓董監質押） ---
    pledge = safe_float(fin.get("director_pledge_pct"))
    holding = safe_float(fin.get("director_holding_pct"))
    if pledge is not None:
        txt = f"董監質押 {pledge:.1f}%" + (f" / 持股 {holding:.1f}%" if holding is not None else "")
        if pledge >= 50:
            add_flag("公司治理", "大股東高質押警訊", "red", txt, "董監質押比率超過 50%，具高斷頭與治理風險")
        elif pledge >= 25:
            add_flag("公司治理", "大股東高質押警訊", "yellow", txt, "董監質押比率偏高（25%~50%）")
        else:
            add_flag("公司治理", "大股東高質押警訊", "green", txt, "董監質押比率低於 25%")
    else:
        add_flag("公司治理", "大股東高質押警訊", "na", "N/A", "尚無董監質押公開資料")

    counts = {
        "red": sum(1 for f in flags if f["status"] == "red"),
        "yellow": sum(1 for f in flags if f["status"] == "yellow"),
        "green": sum(1 for f in flags if f["status"] == "green"),
        "na": sum(1 for f in flags if f["status"] == "na"),
    }
    return flags, counts


def build_all_outputs(raw_stocks_path="data/raw_merged.json", out_dir="docs/data"):
    """讀取整合後的原始資料，產出全市場輕量篩選檔與個股詳情檔"""
    os.makedirs(f"{out_dir}/details", exist_ok=True)
    if not os.path.exists(raw_stocks_path):
        print(f"[WARN] 找不到 {raw_stocks_path}，跳過分析。")
        return []

    with open(raw_stocks_path, "r", encoding="utf-8") as f:
        raw_list = json.load(f)

    screener_rows = []
    updated_at = datetime.now().strftime("%Y-%m-%d %H:%M")

    for item in raw_list:
        code = str(item["code"]).strip()
        is_fin_const = bool(item.get("is_fin_const", False))
        tech = item.get("technicals", {})
        fin = item.get("financials", {})

        price = safe_float(tech.get("price") or item.get("price"))
        pb = safe_float(item.get("pb"))
        bvps = safe_float(fin.get("bvps"))
        if pb is None and price and bvps and bvps > 0:
            pb = round(price / bvps, 2)
        if bvps is None and price and pb and pb > 0:
            bvps = round(price / pb, 2)

        roe_ttm = safe_float(fin.get("roe_ttm"))
        kn = calc_kn(roe_ttm, pb)
        fair_10 = calc_fair_price(roe_ttm, bvps, 10.0)
        fair_8 = calc_fair_price(roe_ttm, bvps, 8.0)

        flags, counts = evaluate_leopard_flags(fin, is_fin_const=is_fin_const)

        row = {
            "code": code,
            "name": item.get("name", ""),
            "market": item.get("market", "TWSE"),
            "industry": item.get("industry", "其他"),
            "is_fin_const": is_fin_const,
            "price": price,
            "pb": round_or_none(pb, 2),
            "pe": round_or_none(item.get("pe"), 2),
            "bvps": round_or_none(bvps, 2),
            "roe": round_or_none(roe_ttm, 2),
            "kn": kn,
            "fair_price_10": fair_10,
            "fair_price_8": fair_8,
            "fcf_ttm": round_or_none(fin.get("fcf_ttm"), 2),
            "debt_ratio": round_or_none(fin.get("debt_ratio"), 2),
            "current_ratio": round_or_none(fin.get("current_ratio"), 2),
            "rev_yoy": round_or_none(fin.get("rev_cum_yoy"), 2),
            "pledge_pct": round_or_none(fin.get("director_pledge_pct"), 2),
            "red": counts["red"],
            "yellow": counts["yellow"],
            "green": counts["green"],
            # 技術面輕量欄位
            "above_20ma": tech.get("above_20ma"),
            "above_60ma": tech.get("above_60ma"),
            "bias20": tech.get("bias20"),
            "bias60": tech.get("bias60"),
            "lohas_zone": tech.get("lohas_zone", "N/A"),
            "lohas_z": tech.get("lohas_z"),
            "k9": tech.get("k9"),
            "d9": tech.get("d9"),
            "kd_status": tech.get("kd_status", "N/A"),
            "rsi14": tech.get("rsi14"),
            "macd_osc": tech.get("macd_osc"),
            "macd_status": tech.get("macd_status", "N/A"),
            "vol_ratio": tech.get("vol_ratio_20d"),
            "dd52w": tech.get("drawdown_52w"),
        }
        screener_rows.append(row)

        # 個股詳情檔 (docs/data/details/{code}.json)
        detail = {
            **row,
            "updated_at": updated_at,
            "technicals": tech,
            "financials": fin,
            "flags": flags,
            "mops_links": {
                "material_info": f"https://mops.twse.com.tw/mops/web/t05st01",
                "company_profile": f"https://mops.twse.com.tw/mops/web/t05st03",
                "goodinfo": f"https://goodinfo.tw/tw/StockDetail.asp?STOCK_ID={code}"
            }
        }
        with open(f"{out_dir}/details/{code}.json", "w", encoding="utf-8") as df_out:
            json.dump(detail, df_out, ensure_ascii=False, separators=(",", ":"))

    payload = {
        "updated_at": updated_at,
        "total_count": len(screener_rows),
        "stocks": screener_rows
    }
    with open(f"{out_dir}/screener_all.json", "w", encoding="utf-8") as sf:
        json.dump(payload, sf, ensure_ascii=False, separators=(",", ":"))

    print(f"[OK] 已完成 {len(screener_rows)} 檔全市場分析與分層 JSON 輸出。")
    return screener_rows


if __name__ == "__main__":
    build_all_outputs()
