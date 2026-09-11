# Third-party notices / 第三方軟體告知

Local Video Downloader 是獨立的本機操作介面。本儲存庫內的原創應用程式、網頁及建置腳本使用 MIT；該授權不會取代第三方軟體的授權。本專案未獲下列專案或影音網站官方背書，也未修改下列上游專案的原始碼。

## 由使用者裝置另外取得的下載元件

本儲存庫及本專案發布的安裝包／免安裝 ZIP **不內含** yt-dlp、FFmpeg、ffprobe 或 Deno 執行檔。使用者在介面選擇安裝或更新元件後，程式才從各上游發布位置下載至使用者電腦，以獨立子程序執行。上游軟體與其依賴仍適用各自的授權。請保留下載元件隨附的授權、著作權及來源資訊。

### yt-dlp

- 專案與作者：[yt-dlp contributors](https://github.com/yt-dlp/yt-dlp)。
- 原始碼：[yt-dlp/yt-dlp](https://github.com/yt-dlp/yt-dlp)，含可對應發布版本的標籤。
- 執行檔來源：[上游 GitHub Releases](https://github.com/yt-dlp/yt-dlp/releases)，Windows x64 的 `yt-dlp.exe`。
- yt-dlp 的 Git 儲存庫、PyPI source distribution 與 wheel 使用 [Unlicense](https://github.com/yt-dlp/yt-dlp/blob/master/LICENSE)。
- **官方 PyInstaller 打包的 Windows EXE 含 GPLv3+ 依賴，合併產物為 GPLv3+**，不能僅憑 yt-dlp 原始碼的 Unlicense 就把 EXE 當成無條件再散布。以[上游的 release licensing 說明](https://github.com/yt-dlp/yt-dlp#licensing)及[完整第三方告知](https://github.com/yt-dlp/yt-dlp/blob/master/THIRD_PARTY_LICENSES.txt)為準。
- 完整 YouTube 支援使用的 [yt-dlp-ejs](https://github.com/yt-dlp/ejs) 亦包含 MIT／ISC 元件；請查閱其[授權](https://github.com/yt-dlp/ejs/blob/main/LICENSE)與 yt-dlp 的第三方清單。

### FFmpeg / ffprobe

- 專案與作者：[FFmpeg developers](https://ffmpeg.org/)。
- 原始碼：[FFmpeg 官方來源](https://ffmpeg.org/download.html#get-sources)及[官方 GitHub mirror](https://github.com/FFmpeg/FFmpeg)。
- Windows 二進位來源：[BtbN/FFmpeg-Builds](https://github.com/BtbN/FFmpeg-Builds/releases)。BtbN 是 [FFmpeg 官方下載頁列出的 Windows build 供應者](https://ffmpeg.org/download.html#build-windows)，並非 FFmpeg 專案自行發布的二進位。
- 本工具選取 Windows x64 **GPL** build。FFmpeg 本身通常為 LGPL 2.1+，啟用 GPL 元件及 version3 選項後，本次所用 GPL build 適用 GPLv3+，其中第三方函式庫另有自己的告知。應以實際 build 的 `LICENSE.txt`、`ffmpeg -L` 與編譯設定為準，參見 [FFmpeg 授權說明](https://ffmpeg.org/legal.html)與 [BtbN build 變體說明](https://github.com/BtbN/FFmpeg-Builds#targets-variants-and-addins)。
- build scripts 與依賴來源位於 [BtbN 原始碼及 scripts.d](https://github.com/BtbN/FFmpeg-Builds)。若自行改成再散布 FFmpeg 二進位，應對應實際 build 準備完整可重建來源、授權及要求的告知；一個指向最新版的連結不等於完成所有散布義務。

### Deno

- 專案與作者：[Deno authors](https://github.com/denoland/deno)。
- Windows x64 執行環境從 [denoland/deno Releases](https://github.com/denoland/deno/releases) 取得，供 yt-dlp 執行 JavaScript challenge solver。
- Deno 使用 [MIT License](https://github.com/denoland/deno/blob/main/LICENSE.md)，並包含採其他授權的第三方元件。請連同上游[第三方授權資訊](https://github.com/denoland/deno/blob/main/third_party/README.md)及下載元件的告知一起保留。

## 隨本專案應用程式打包的執行環境

### CPython 與原生依賴

Windows 發布包包含未修改的 CPython 執行環境，由 PyInstaller 收集應用程式所需的標準函式庫與 DLL。Python 使用 [PSF License Version 2 及歷史授權](https://docs.python.org/3/license.html)，部分附帶元件使用各自授權。

`build.py` 會從實際建置用的官方 Python Windows 安裝複製完整 `LICENSE.txt` 到發布包的 `licenses/CPython-LICENSE.txt`，並保留可找到的其他 runtime 告知。該文件包含 Python 與隨附 OpenSSL、壓縮等第三方元件條款；請與應用程式一起保留。實際 Python／OpenSSL／PyInstaller 版本記錄在 `licenses/BUILD-RUNTIME.json`。本專案沒有修改 CPython 本身，只作應用程式封裝。

如果更換 Python 發行版或額外加入原生依賴，發布者需要重新核對其授權，不應假設原本告知自動涵蓋新產物。

v0.1.0 使用 CPython 3.14.3。儲存庫的 `licenses` 另保留該 Windows runtime 所用 OpenSSL 3.0.18、libffi 3.4.4、bzip2 1.0.8、XZ 5.2.5、zlib-ng 2.2.4、Zstandard 1.5.7、mpdecimal 4.0.0 的上游授權原文與來源，建置時一併放入安裝包。CPython 安裝目錄的 `LICENSE.txt` 不一定已包含所有外部 DLL 的條款。

### PyInstaller

建置工具：[PyInstaller](https://pyinstaller.org/)。PyInstaller 採 GPL 2.0（附建置應用程式的例外）及適用部分檔案的 Apache 2.0。其[授權例外](https://pyinstaller.org/en/stable/license.html)允許依自選授權散布打包後的應用程式，但仍須遵守應用程式內各依賴的授權。建置器會一併保留可取得的 PyInstaller 授權檔。

### NSIS

Windows 安裝器由 [NSIS](https://nsis.sourceforge.io/) 產生。NSIS 核心使用 zlib/libpng license；編譯器內其他元件與可選外掛依其各自條款。此安裝腳本只使用官方標準功能。詳細條款見 [NSIS 官方授權說明](https://nsis.sourceforge.io/License)。NSIS 是建置工具，不隨本專案安裝到使用者電腦。

## 再散布與內容權利

本文件是本專案的依賴及來源說明，不是對所有未來封裝方式的授權保證。若將第三方 EXE 加入自己的 Release、修改上游程式碼、添加商標或新增依賴，請重新依該版本授權檢查來源提供、著作權告知及其他義務。

影音內容的著作權、網站使用條款及個人資料，與工具原始碼的開源授權分開處理。本專案不授權使用者下載原本沒有權利取得或重製的內容。
