# 維大力體育 V4.0｜隔離測試

以本分支建立獨立測試專案，專案根目錄為 repository 根，Python 3.12，保留預設安裝及建置設定，依 pyproject.toml 的 vercel_entry:app 啟動。選本分支 commit 建立 Preview，不改正式網域或原 Streamlit 站。禁止載入 production 的環境變數；不要把 secrets 放入 repo。測試站用 Vercel 的部署保護限制存取。

- 預設不需金鑰：僅透過 MLB Stats、ESPN NBA、ESPN 歐足查台灣今日／明日賽程。無法連線要明示，沒有資料不等於沒有賽事。無會員、預測、歷史或正式寫入。
- 完整模式只供獨立、空白並已預備好相同結構的測試資料庫。限 Preview 環境設定 VIDALI_MODE=staging、STAGING_SUPABASE_URL、STAGING_SUPABASE_SECRET_KEY、STAGING_APP_ADMIN_PASSWORD。需由管理人核對專案與正式站不同，禁止填正式憑證。可選 STAGING_ODDS_API_KEY、STAGING_API_FOOTBALL_KEY，先確認測試額度及提供商授權。不要用正式帳號驗收。設定後重新部署 Preview。
- 不在 WebSocket 程序中排程。原 GitHub Actions 不變，沒有新增正式寫入工作。測試人員必須獨立確認 Vercel 上的連線、斷線重連、第三方 API、PDF 讀取工具及完整模式的會員裝置流程。Serverless 環境不保證有 pdftotext，讀不到時傷停為未知，不等於沒傷兵。
- python preview_probe.py：只在無機密的環境執行，使用公開來源與一次性 SQLite，核對隔日日期、原快照保存、重新開啟、訪客投影及重複執行。無賽事標記 not_exercised，無法確認的傷停不計通過。摘要不代表 Supabase／付費 API 或 Vercel 端到端已通過。
- 驗收時先看是否真的出現賽事卡及日期切換；再用隔離測試帳號從 V4 驗收查 API 額度，經許可才測實盤、儲存、讀回、人工版優先與回測。餘額或 HTTP 200 不等於已取得有效盤口。維持 PASS。
- 回退：移除測試部署即可，勿操作正式資料或重新執行正式快照。
