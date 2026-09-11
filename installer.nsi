Unicode true
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "WinVer.nsh"
!include "x64.nsh"

!ifndef VERSION
  !define VERSION "0.1.0"
!endif
!ifndef PAYLOAD
  !define PAYLOAD "dist\LocalVideoDownloader"
!endif
!ifndef OUTFILE
  !define OUTFILE "dist\LocalVideoDownloader-${VERSION}-windows-x64-setup.exe"
!endif
!ifndef UNINSTALL_MANIFEST
  !define UNINSTALL_MANIFEST "build\uninstall-files.nsh"
!endif

!define APPNAME "Local Video Downloader"
!define APPDIR "LocalVideoDownloader"
!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APPDIR}"

Name "${APPNAME} 影音下載器"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\${APPDIR}"
RequestExecutionLevel user
ManifestDPIAware true
SetCompressor /SOLID lzma
ShowInstDetails show
ShowUninstDetails show
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "${APPNAME}"
VIAddVersionKey "FileDescription" "${APPNAME} per-user installer"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "Copyright 2026 Local Video Downloader contributors"

!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "安裝影音下載器"
!define MUI_WELCOMEPAGE_TEXT "將本機網頁下載介面安裝到目前的 Windows 帳號。首次使用時，請在介面按下安裝元件，從上游下載 yt-dlp、FFmpeg 與 JavaScript 執行環境。$\r$\n$\r$\n安裝或更新前，請先在下載器介面結束程式。"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "LICENSE"
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\${APPDIR}.exe"
!define MUI_FINISHPAGE_RUN_TEXT "開啟影音下載器"
!insertmacro MUI_PAGE_FINISH
!define MUI_UNCONFIRMPAGE_TEXT_TOP "解除安裝會移除程式與捷徑。已下載的影片，以及目前帳號的設定、紀錄和下載元件會保留。$\r$\n$\r$\n請先在下載器介面結束程式，再繼續解除安裝。"
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_UNPAGE_FINISH
!insertmacro MUI_LANGUAGE "TradChinese"
!insertmacro MUI_LANGUAGE "English"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "需要 Windows x64。"
    Abort
  ${EndIf}
  ${IfNot} ${AtLeastWin10}
    MessageBox MB_OK|MB_ICONSTOP "需要 Windows 10 或更新版本。"
    Abort
  ${EndIf}
  SetShellVarContext current
  SetRegView 64
  ; Keep the install location fixed, including silent /D invocations.
  StrCpy $INSTDIR "$LOCALAPPDATA\Programs\${APPDIR}"
FunctionEnd

Section "影音下載器" SEC_MAIN
  SetOutPath "$INSTDIR"
  SetOverwrite on
  File /r "${PAYLOAD}\*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateDirectory "$SMPROGRAMS\${APPNAME}"
  CreateShortcut "$SMPROGRAMS\${APPNAME}\影音下載器.lnk" "$INSTDIR\${APPDIR}.exe"
  CreateShortcut "$SMPROGRAMS\${APPNAME}\解除安裝.lnk" "$INSTDIR\Uninstall.exe"
  CreateShortcut "$DESKTOP\影音下載器.lnk" "$INSTDIR\${APPDIR}.exe"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayName" "${APPNAME} 影音下載器"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "Publisher" "Local Video Downloader contributors"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "UninstallString" '$\"$INSTDIR\Uninstall.exe$\"'
  WriteRegStr HKCU "${UNINSTALL_KEY}" "QuietUninstallString" '$\"$INSTDIR\Uninstall.exe$\" /S'
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\${APPDIR}.exe"
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoRepair" 1
SectionEnd

Function un.onInit
  SetShellVarContext current
  SetRegView 64
  GetFullPathName $0 "$INSTDIR"
  GetFullPathName $1 "$LOCALAPPDATA\Programs\${APPDIR}"
  StrCmp $0 $1 safe_uninstall
  MessageBox MB_OK|MB_ICONSTOP "安裝路徑不符，已停止解除安裝。"
  Abort
  safe_uninstall:
FunctionEnd

Section "Uninstall"
  ; This generated manifest never uses recursive directory deletion.
  !include "${UNINSTALL_MANIFEST}"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  Delete "$DESKTOP\影音下載器.lnk"
  Delete "$SMPROGRAMS\${APPNAME}\影音下載器.lnk"
  Delete "$SMPROGRAMS\${APPNAME}\解除安裝.lnk"
  RMDir "$SMPROGRAMS\${APPNAME}"
  DeleteRegKey HKCU "${UNINSTALL_KEY}"
  ; Never remove $LOCALAPPDATA\LocalVideoDownloader or user-selected media.
SectionEnd
