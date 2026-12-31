"""
獵豹財務長儀表板 — 每日異動 Gmail 自動寄報程式 (send_email.py)
讀取 docs/data/diff_log.json 與 docs/data/verification_report.json，
寄送 HTML 摘要信並附上 UTF-8 BOM CSV 異動明細（Excel 開啟不亂碼）。
"""
import os
import csv
import io
import json
import smtplib
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders

GMAIL_USER = "".join(os.environ.get("GMAIL_USER", "").split())
GMAIL_APP_PASSWORD = "".join(os.environ.get("GMAIL_APP_PASSWORD", "").split())
MAIL_TO = os.environ.get("MAIL_TO", "").strip() or GMAIL_USER
DASHBOARD_URL = os.environ.get(
    "DASHBOARD_URL",
    "https://myleaf0521.github.io/leopard-tw-dashboard/"
)


def load_json(path, default):
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return default


def build_table_html(title, rows, empty_msg):
    if not rows:
        return f"<h3>{title}</h3><p style='color:#64748b;'>{empty_msg}</p>"
    tr_list = []
    for r in rows:
        sev = r.get("severity", "")
        color = "#dc2626" if sev == "high" else ("#16a34a" if sev == "good" else "#334155")
        tr_list.append(
            f"<tr>"
            f"<td style='padding:6px 10px;border:1px solid #cbd5e1;'><b>{r['code']}</b></td>"
            f"<td style='padding:6px 10px;border:1px solid #cbd5e1;'>{r['name']}</td>"
            f"<td style='padding:6px 10px;border:1px solid #cbd5e1;'>{r['before']}</td>"
            f"<td style='padding:6px 10px;border:1px solid #cbd5e1;color:{color};font-weight:bold;'>{r['after']}</td>"
            f"<td style='padding:6px 10px;border:1px solid #cbd5e1;'>{r['note']}</td>"
            f"</tr>"
        )
    return f"""
    <h3 style="margin-top:18px;color:#0f172a;">{title}（共 {len(rows)} 檔）</h3>
    <table style="border-collapse:collapse;width:100%;font-size:13px;">
      <thead>
        <tr style="background:#f1f5f9;text-align:left;">
          <th style="padding:6px 10px;border:1px solid #cbd5e1;">代號</th>
          <th style="padding:6px 10px;border:1px solid #cbd5e1;">名稱</th>
          <th style="padding:6px 10px;border:1px solid #cbd5e1;">前期狀態</th>
          <th style="padding:6px 10px;border:1px solid #cbd5e1;">本期狀態</th>
          <th style="padding:6px 10px;border:1px solid #cbd5e1;">異動說明</th>
        </tr>
      </thead>
      <tbody>{''.join(tr_list)}</tbody>
    </table>
    """


def make_csv_bytes(changes):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["代號", "名稱", "異動類型", "嚴重度", "前期狀態", "本期狀態", "說明"])
    for c in changes:
        writer.writerow([
            c.get("code", ""), c.get("name", ""), c.get("type", ""),
            c.get("severity", ""), c.get("before", ""), c.get("after", ""), c.get("note", "")
        ])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def main():
    if not GMAIL_USER or not GMAIL_APP_PASSWORD:
        print("[SKIP] 未設定 GMAIL_USER 或 GMAIL_APP_PASSWORD，跳過寄信。")
        return

    diff = load_json("docs/data/diff_log.json", {})
    verify = load_json("docs/data/verification_report.json", {})
    changes = diff.get("changes", [])

    kn_in = [c for c in changes if c.get("type") == "Kn 達標突破"]
    red_chg = [c for c in changes if c.get("type") == "排雷燈號異動"]
    lohas_in = [c for c in changes if c.get("type") == "樂活位階轉折"]

    cov = verify.get("market_coverage", {})
    today_str = datetime.now().strftime("%Y-%m-%d")
    subject = f"【獵豹排雷日報 {today_str}】Kn達標 +{len(kn_in)}｜紅燈異動 {len(red_chg)}｜樂活悲觀 +{len(lohas_in)}"

    html_body = f"""
    <html><body style="font-family:'Microsoft JhengHei',Arial,sans-serif;color:#1e293b;line-height:1.6;">
      <h2 style="color:#0369a1;margin-bottom:6px;">🐆 獵豹財務長全市場台股異動日報（{today_str}）</h2>
      <p style="font-size:13px;color:#475569;margin-top:0;">
        比對區間：{diff.get('prev_snapshot_at', '首次')} → {diff.get('curr_snapshot_at', '最新')}<br/>
        系統驗證：<b>{verify.get('overall_status', 'N/A')}</b>（{verify.get('passed_count', 0)}/{verify.get('total_tests', 0)} 通過）｜
        收錄總家數：{cov.get('total_stocks', '-')} 檔｜
        Kn 覆蓋率：{cov.get('kn_coverage_pct', '-')}%｜
        目前 Kn≥8% 且 0 紅燈（非金融營建）：<b>{cov.get('kn_ge8_zero_red_non_fc', '-')} 檔</b>
      </p>
      <p><a href="{DASHBOARD_URL}" style="background:#0284c7;color:#fff;padding:8px 14px;text-decoration:none;border-radius:6px;font-weight:bold;">開啟全市場排雷儀表板</a></p>
      <hr style="border:none;border-top:1px solid #e2e8f0;margin:16px 0;"/>
      {build_table_html("一、新進入 Kn ≥ 8% 安全邊際名單", kn_in, "今日無新增 Kn 達標標的。")}
      {build_table_html("二、排雷紅燈異動警示（惡化／改善）", red_chg, "今日無排雷紅燈數變動。")}
      {build_table_html("三、樂活五線譜進入悲觀折價區", lohas_in, "今日無新進入悲觀區標的。")}
      <p style="font-size:12px;color:#94a3b8;margin-top:24px;">※ 本報表由 GitHub Actions 自動產出，完整明細請見附件 CSV 或點擊上方儀表板連結。</p>
    </body></html>
    """

    msg = MIMEMultipart()
    msg["From"] = GMAIL_USER
    msg["To"] = MAIL_TO
    msg["Subject"] = subject
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    if changes:
        part = MIMEBase("application", "octet-stream")
        part.set_payload(make_csv_bytes(changes))
        encoders.encode_base64(part)
        part.add_header("Content-Disposition", f'attachment; filename="leopard_diff_{today_str}.csv"')
        msg.attach(part)

    with smtplib.SMTP("smtp.gmail.com", 587, timeout=30) as server:
        server.ehlo()
        server.starttls()
        server.ehlo()
        server.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        server.sendmail(GMAIL_USER, [m.strip() for m in MAIL_TO.split(",")], msg.as_string())
    print(f"[OK] 已成功寄出日報至 {MAIL_TO}（主旨：{subject}）")


if __name__ == "__main__":
    main()
