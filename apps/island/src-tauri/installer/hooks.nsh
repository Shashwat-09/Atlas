; Atlas installer hooks (Tauri's NSIS template includes this file; see tauri.atlas.conf.json).
;
; - Welcome page: a "Start Atlas when Windows starts" checkbox (on by default). Silent installs
;   leave it off unless /AUTOSTART is given.
; - Install: only into a new or empty folder, or over an Atlas install (atlas-install.json). A folder
;   with other things in it is refused, so uninstalling can never take the user's own files with it.
; - Uninstall: the folders the app's resources live in are removed whole, but only in a folder that had
;   atlas-install.json when the uninstall started. The data folder (%LOCALAPPDATA%\AtlasData: settings,
;   history, the Python runtime and downloaded models) is kept unless "Also delete my data" is ticked (or
;   /DELETEDATA with /S), and even then only when it has atlas-data.json (written by the app). Its backups\
;   folder goes only after a second question (silent: /DELETEBACKUPS too). Upgrades never touch it.
; - The data folder is never taken from an environment variable: the dev copy's folder
;   (%LOCALAPPDATA%\AtlasDev, and %LOCALAPPDATA%\Buddy from before the rename) is never deleted, whatever BUDDY_DATA_DIR says.
; - Upgrade (installing over an older copy): the old core\buddy and apps\ folders are replaced whole.

; The installed copy's data folder; the app's install.rs has the same one (INSTALLED_DATA_FOLDER).
!define ATLAS_DATA_FOLDER "AtlasData"
!define ATLAS_DATA_MARKER "atlas-data.json"
!define ATLAS_RUN_KEY "Software\Microsoft\Windows\CurrentVersion\Run"

Var AtlasAutostart
Var AtlasAutostartBox
Var AtlasOwnsDir

; The welcome page is the first MUI page after this file: these attach to it.
!define MUI_PAGE_CUSTOMFUNCTION_SHOW AtlasWelcomeShow
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE AtlasWelcomeLeave

Function AtlasWelcomeShow
  ${NSD_CreateCheckbox} 120u 170u 195u 12u "$(atlasAutostart)"
  Pop $AtlasAutostartBox
  SetCtlColors $AtlasAutostartBox "" "ffffff"
  ${NSD_Check} $AtlasAutostartBox
  StrCpy $AtlasAutostart ${BST_CHECKED}
FunctionEnd

Function AtlasWelcomeLeave
  ${NSD_GetState} $AtlasAutostartBox $AtlasAutostart
FunctionEnd

!macro NSIS_HOOK_PREINSTALL
  ; Upgrade in place: drop the old core's code and web app first, so a file the new version
  ; no longer has can't linger and shadow a new one. Only in a folder that is an Atlas install.
  ${If} ${FileExists} "$INSTDIR\atlas-install.json"
    RMDir /r "$INSTDIR\core\buddy"
    RMDir /r "$INSTDIR\apps"
  ${Else}
    ; Not an Atlas install: the folder must be new or empty (uninstalling removes Atlas's folders in it).
    StrCpy $1 0
    FindFirst $2 $3 "$INSTDIR\*.*"
    ${DoWhile} $3 != ""
      ${If} $3 != "."
      ${AndIf} $3 != ".."
        StrCpy $1 1
      ${EndIf}
      FindNext $2 $3
    ${Loop}
    FindClose $2
    ${If} $1 = 1
      ${IfNot} ${Silent}
        MessageBox MB_OK|MB_ICONEXCLAMATION "$(atlasFolderNotEmpty)"
      ${EndIf}
      SetErrorLevel 2
      Abort "$(atlasFolderNotEmpty)"
    ${EndIf}
  ${EndIf}
!macroend

!macro NSIS_HOOK_POSTINSTALL
  ${If} $UpdateMode <> 1
    ${If} ${Silent}
    ${OrIf} $PassiveMode = 1
      StrCpy $AtlasAutostart ${BST_UNCHECKED}
      ClearErrors
      ${GetOptions} $CMDLINE "/AUTOSTART" $0
      ${IfNot} ${Errors}
        StrCpy $AtlasAutostart ${BST_CHECKED}
      ${EndIf}
    ${EndIf}
    ${If} $AtlasAutostart == ${BST_CHECKED}
      WriteRegStr HKCU "${ATLAS_RUN_KEY}" "${PRODUCTNAME}" '"$INSTDIR\${MAINBINARYNAME}.exe"'
    ${Else}
      DeleteRegValue HKCU "${ATLAS_RUN_KEY}" "${PRODUCTNAME}"
    ${EndIf}
  ${EndIf}
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  ; /DELETEDATA with /S ticks "Also delete my data" (before Tauri's own app-data cleanup reads it).
  ClearErrors
  ${GetOptions} $CMDLINE "/DELETEDATA" $0
  ${IfNot} ${Errors}
    StrCpy $DeleteAppDataCheckboxState 1
  ${EndIf}
  ; Whether this folder is an Atlas install: looked at now, before the app's own files are removed.
  StrCpy $AtlasOwnsDir 0
  ${If} $INSTDIR != ""
  ${AndIf} ${FileExists} "$INSTDIR\atlas-install.json"
    StrCpy $AtlasOwnsDir 1
  ${EndIf}
!macroend

!macro NSIS_HOOK_POSTUNINSTALL
  ; The app's own folders inside the install folder (files Python added there too). Only in an Atlas
  ; install: never in a folder that didn't carry atlas-install.json.
  ${If} $INSTDIR != ""
  ${AndIf} $AtlasOwnsDir = 1
    RMDir /r "$INSTDIR\core"
    RMDir /r "$INSTDIR\models"
    RMDir /r "$INSTDIR\bin"
    RMDir /r "$INSTDIR\apps"
    Delete "$INSTDIR\atlas-install.json"
    RMDir "$INSTDIR"
  ${EndIf}

  ${If} $DeleteAppDataCheckboxState = 1
  ${AndIf} $UpdateMode <> 1
    ; Only Atlas's own data folder, and only when the app marked it as Atlas's.
    StrCpy $1 "$LOCALAPPDATA\${ATLAS_DATA_FOLDER}"
    ${If} ${FileExists} "$1\${ATLAS_DATA_MARKER}"
      ; The backups of your history go only after a second yes (silent: /DELETEBACKUPS as well).
      StrCpy $4 0
      ${If} ${Silent}
        ClearErrors
        ${GetOptions} $CMDLINE "/DELETEBACKUPS" $0
        ${IfNot} ${Errors}
          StrCpy $4 1
        ${EndIf}
      ${ElseIf} ${FileExists} "$1\backups\*.*"
        ${If} ${Cmd} `MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 "$(atlasDeleteBackups)" IDYES`
          StrCpy $4 1
        ${EndIf}
      ${Else}
        StrCpy $4 1
      ${EndIf}
      DetailPrint "Deleting $1"
      FindFirst $2 $3 "$1\*.*"
      ${DoWhile} $3 != ""
        ${If} $3 != "."
        ${AndIf} $3 != ".."
          ${If} $3 == "backups"
          ${AndIf} $4 = 0
            DetailPrint "Keeping $1\backups"
          ${ElseIf} ${FileExists} "$1\$3\*.*"
            ; Python's folders go deeper than 260 characters, which RMDir can't remove: rd with \\?\ can.
            nsExec::Exec '"$SYSDIR\cmd.exe" /c rd /s /q "\\?\$1\$3"'
            Pop $0
            RMDir /r "$1\$3"
          ${Else}
            Delete "$1\$3"
          ${EndIf}
        ${EndIf}
        FindNext $2 $3
      ${Loop}
      FindClose $2
      RMDir "$1"
    ${Else}
      DetailPrint "Not deleting $1: it isn't marked as Atlas's data folder"
    ${EndIf}
  ${EndIf}
!macroend
