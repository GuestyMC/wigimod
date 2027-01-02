Target amd64-unicode
Unicode True
!define NAME "WigiMod for WigiDash Manager"
!define VERSION "1.1.0"
!define GUID "7d2e2b7e-6f6e-4d1e-9f2a-3a6c1f0b9a11"
!define WIDGETS "$APPDATA\G.SKILL\WigiDashManager\Widgets\${GUID}"
Name "${NAME}"
OutFile "..\..\dist\WigiMod-Setup-${VERSION}.exe"
InstallDir "$LOCALAPPDATA\WigiMod"
RequestExecutionLevel user
Page directory
Page instfiles
UninstPage uninstConfirm
UninstPage instfiles

Section "Install"
  ; Control panel configurator + shared default config
  SetOutPath "$INSTDIR"
  File "stage\wigimod-gui.exe"
  File "stage\default-dashboard.json"
  File "stage\README-Windows.txt"
  File "stage\LICENSE"
  File "stage\THIRD_PARTY_NOTICES.md"
  File "stage\preview_5x4.png"
  CreateDirectory "$APPDATA\WigiMod"
  IfFileExists "$APPDATA\WigiMod\dashboard.json" done_cfg
    CopyFiles "$INSTDIR\default-dashboard.json" "$APPDATA\WigiMod\dashboard.json"
  done_cfg:

  ; WigiDash Manager widget: GUID.dll + previews + self-contained engine/
  CreateDirectory "${WIDGETS}"
  SetOutPath "${WIDGETS}"
  File "stage\widget\7d2e2b7e-6f6e-4d1e-9f2a-3a6c1f0b9a11.dll"
  File "stage\widget\preview_5x4.png"
  File "stage\widget\thumb.png"
  File "stage\widget\default-dashboard.json"
  SetOutPath "${WIDGETS}\engine"
  File /r "stage\widget\engine\*.*"

  CreateShortCut "$DESKTOP\WigiMod Control Panel.lnk" "$INSTDIR\wigimod-gui.exe"
  CreateDirectory "$SMPROGRAMS\WigiMod"
  CreateShortCut "$SMPROGRAMS\WigiMod\WigiMod Control Panel.lnk" "$INSTDIR\wigimod-gui.exe"
  CreateShortCut "$SMPROGRAMS\WigiMod\README.lnk" "$INSTDIR\README-Windows.txt"
  WriteUninstaller "$INSTDIR\uninstall.exe"
SectionEnd

Section "Uninstall"
  Delete "$DESKTOP\WigiMod Control Panel.lnk"
  Delete "$SMPROGRAMS\WigiMod\WigiMod Control Panel.lnk"
  Delete "$SMPROGRAMS\WigiMod\README.lnk"
  RMDir "$SMPROGRAMS\WigiMod"
  Delete "$INSTDIR\wigimod-gui.exe"
  Delete "$INSTDIR\default-dashboard.json"
  Delete "$INSTDIR\README-Windows.txt"
  Delete "$INSTDIR\LICENSE"
  Delete "$INSTDIR\THIRD_PARTY_NOTICES.md"
  Delete "$INSTDIR\preview_5x4.png"
  Delete "$INSTDIR\uninstall.exe"
  RMDir "$INSTDIR"
  ; Remove the installed widget folder (but keep the user's dashboard.json).
  RMDir /r "${WIDGETS}"
SectionEnd
