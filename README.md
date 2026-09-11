# Local Video Downloader · 影音下載器

在自己的 Windows 電腦，用瀏覽器管理 yt-dlp 下載。雙擊捷徑後會啟動本機程式並開啟網頁；影片直接存到你選擇的資料夾，無須租伺服器，也不會送到本專案的雲端。

這是獨立開發的操作介面，並非 yt-dlp、FFmpeg、Deno、YouTube 或 X 的官方產品。下載能力由上游工具提供，支援的網站及可用畫質會隨網站調整而改變。

## 安裝與第一次使用

需要 Windows 10 22H2 或更新版本、x64 電腦，以及 Edge、Chrome、Firefox 等現代瀏覽器。安裝包已包含介面所需的 Python 執行環境，不必另外安裝 Python。

1. 到本儲存庫的 **Releases**，下載 `LocalVideoDownloader-0.1.0-windows-x64-setup.exe`。
2. 執行安裝包。程式只安裝到目前帳號，不要求系統管理員權限。
3. 從桌面或開始功能表開啟「影音下載器」，瀏覽器會顯示本機介面。
4. 在介面選擇「安裝元件」，從上游下載 yt-dlp、FFmpeg／ffprobe 與 Deno。首次使用需要連網，下載元件與後續影片可能花費數分鐘。
5. 貼上影片網址或匯入 TXT，選擇畫質、下載模式及儲存位置，再加入佇列。

第一次安裝元件後，一般啟動不必重新下載元件。下載影片仍需要連線到來源網站。若網站下載失敗，可先檢查網址與登入需求，再更新下載元件。

另有 `LocalVideoDownloader-0.1.0-windows-x64-portable.zip` 免安裝版：完整解壓縮後，執行資料夾內的 `LocalVideoDownloader.exe`。請保留旁邊的 `_internal` 與 `licenses` 資料夾。免安裝指不建立安裝項目；設定與下載元件仍存在目前 Windows 帳號的資料目錄。

目前發布的安裝包尚未進行程式碼簽章，Windows 可能顯示來源或信譽提示。請核對下載來源與 SHA-256 校驗碼；也可以從公開原始碼自行建置。

```powershell
Get-FileHash .\LocalVideoDownloader-0.1.0-windows-x64-setup.exe -Algorithm SHA256
```

把輸出的雜湊值與同一個 Release 的 `SHA256SUMS.txt` 比對。雜湊可用於檢查檔案一致性，並非發布者的數位簽章。

## 功能

- 貼上一個或多個網址，或匯入每行一個網址的 TXT。
- 影片畫質與純音訊選項；實際格式依來源可提供的內容而定。
- 明確選擇單支影片或播放清單，設定儲存資料夾。
- 下載佇列、即時進度、速度與狀態，取消任務、重試失敗項目。
- 記住設定、保存下載紀錄，跳過已完成的重複影片。
- 需要登入時，自行指定 Netscape 格式的 cookies TXT。
- 從介面安裝或更新獨立下載元件。

同樣的 yt-dlp 選項及網路環境下，下載速度通常與命令列版本相近；網頁主要改善操作及狀態顯示。增加同時下載數或分段並行數不保證加速，來源網站與頻寬仍會限制速度。

## 資料與關閉方式

| 項目 | 位置／行為 |
| --- | --- |
| 已安裝程式 | `%LOCALAPPDATA%\Programs\LocalVideoDownloader` |
| 設定、紀錄及下載元件 | `%LOCALAPPDATA%\LocalVideoDownloader` |
| 影片／音訊 | 介面中選擇的下載資料夾 |
| 網頁服務 | 僅監聽本機 `127.0.0.1`，不提供區域網路或公開網站服務 |
| Cookies | 只在你指定後交給本機 yt-dlp，用於來源網站登入 |

關閉瀏覽器分頁不會中斷正在執行的下載。所有分頁關閉，且沒有下載或元件安裝時，背景程式會在約 90 秒後結束；也可使用介面的離開按鈕，取消下載並立即結束程式。更新或解除安裝前請先結束程式。未完成下載可能留有 `.part` 暫存檔，後續能否續傳取決於來源及 yt-dlp 支援。

解除安裝會移除程式與捷徑，保留影片、設定、紀錄和下載元件。若要清除個人資料，請在結束程式後自行刪除 `%LOCALAPPDATA%\LocalVideoDownloader`；這不會清除另存於下載資料夾的影片。

本程式沒有帳號系統或遙測服務。來源網址與 cookies 會供下載元件連線到你指定的網站，安裝元件會連線到上游 GitHub。不要把 cookies、個人下載清單、狀態紀錄或影片提交到 GitHub。

## 從原始碼執行

請使用 CPython 3.13 或 3.14。應用程式本身只依賴 Python 標準函式庫。

```powershell
python main.py
```

從介面安裝下載元件後即可使用。所有前端資源均隨專案提供，無需 npm 或外部字型服務。

開發時可使用 `--no-browser` 禁止自動開啟分頁，`--no-idle-exit` 保持背景服務，或用 `--port 8765` 指定連接埠。預設連接埠為系統自動分配。`--data-dir` 與 `--tools-dir` 可指定隔離的測試資料與元件目錄；服務仍只監聽 `127.0.0.1`。

## 自行建置 Windows 安裝包

在 Windows x64 建置；建議使用 [python.org 的正式 Python 3.13／3.14 安裝](https://www.python.org/downloads/windows/)，其 `LICENSE.txt` 同時包含 Windows runtime 所需的第三方告知。使用 [PyInstaller 6.22.2](https://pyinstaller.org/en/stable/) 與 [NSIS 3.12](https://nsis.sourceforge.io/Download)。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe build.py --nsis C:\Tools\nsis-3.12
```

`--nsis` 接受 NSIS 資料夾或 `makensis.exe` 完整路徑。若 NSIS 已加入 PATH，可省略。只建置免安裝版時使用：

```powershell
.\.venv\Scripts\python.exe build.py --skip-installer
```

產物位於 `dist`：安裝包、免安裝 ZIP，以及 `SHA256SUMS.txt`。建置器會加入本專案授權、第三方告知、實際 Python 執行環境授權，以及建置版本資料；若缺少必要 Python／OpenSSL 告知會停止建置。

安裝包不夾帶 yt-dlp、FFmpeg、Deno 或任何個人檔案。不要把原本下載工具資料夾的 `cookies.txt`、`link.txt`、影片或 EXE 複製到這個儲存庫。`.gitignore` 使用原始碼白名單並排除個人資料。

## GitHub 發布

工作流程會在 push、pull request 或手動執行時建置 Windows 版本並保留 Actions 產物。推送 `v0.1.0` 這類版本標籤時，另建立 GitHub Release 並附加安裝包、免安裝版及校驗碼。只有發布工作取得 `contents: write` 權限。

發布前，請同步 `build.py` 和 `installer.nsi` 的版本，執行測試，並在 Windows 實際確認啟動、安裝、下載與解除安裝。建置流程不會替產物進行程式碼簽章。首次版本發布也應確認 GitHub 帳號及儲存庫的 Actions 已啟用。

## 授權與上游專案

本專案自製的介面、程式碼及建置腳本使用 [MIT License](LICENSE)。yt-dlp、FFmpeg 與 Deno 各自保有原作者與授權；本專案不宣稱擁有它們，也不提供第三方官方背書。詳見 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

開源授權允許的使用範圍不等於影音內容的下載授權。請只下載你擁有權利或獲得允許的內容，並遵守來源網站條款與所在地法律。
