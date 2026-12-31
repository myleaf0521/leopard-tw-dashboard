# 獵豹財務長投資邏輯 — 全市場台股排雷與估值儀表板

本專案採用 **GitHub Actions（全自動排程抓取＋雙重驗證）＋ GitHub Pages（靜態分層網頁）** 架構，涵蓋台灣全部上市與上櫃股票（約 1,800 檔），預設全數收錄並於篩選介面提供「一鍵排除金融／營建股」開關。

## 一、GitHub 雲端部署步驟（5 分鐘完成）

1. **建立 Repository**：於 GitHub 建立一個新的 Repository（例如 `leopard-tw-dashboard`），將本壓縮檔解壓縮後的全部檔案上傳至根目錄。
2. **設定 FinMind 免費 Token（強烈建議）**：
   - 至 [FinMind 官網](https://finmindtrade.com/) 免費註冊取得 API Token（每小時 600 次額度）。
   - 進入你的 GitHub Repo → `Settings` → `Secrets and variables` → `Actions` → `New repository secret`。
   - Name 填 `FINMIND_TOKEN`，Value 貼上你的 Token。
3. **開啟 GitHub Actions 寫入權限**：
   - 進入 `Settings` → `Actions` → `General` → 最下方 `Workflow permissions` 勾選 **Read and write permissions** → Save。
4. **開啟 GitHub Pages**：
   - 進入 `Settings` → `Pages` → `Build and deployment` → Source 選 `Deploy from a branch`，Branch 選 `main`、資料夾選 `/docs` → Save。
5. **首次手動觸發建庫**：
   - 進入 `Actions` 頁籤 → 點選左側「獵豹財務長全市場台股自動更新與驗證」→ `Run workflow`（預設 `fin_limit=120`）。
   - 之後每個交易日 15:15 台灣時間將自動增量更新，並在數日內自動補齊全市場 1,800 檔歷史財報快取，完全免人工維護。
