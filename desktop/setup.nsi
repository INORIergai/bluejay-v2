Unicode true
Name "Bluejay Desktop Preview"
OutFile "Bluejay-Desktop-x64.exe"
Icon "app\resources\app\dist\favicon.ico"
RequestExecutionLevel user
InstallDir "$LOCALAPPDATA\Programs\Bluejay Desktop Preview"
SetCompressor zlib
Page instfiles
Section
  SetOutPath "$INSTDIR"
  ; Remove known Alpha 4/5 assets before copying. New builds can reuse their hashes.
  Delete "$INSTDIR\resources\app\dist\assets\Desktop-DMvo1u3x.js"
  Delete "$INSTDIR\resources\app\dist\assets\index-CltHdSLY.js"
  Delete "$INSTDIR\resources\app\dist\assets\index-CxYHKDGb.css"
  Delete "$INSTDIR\resources\app\dist\assets\KnowledgeGraphVisualization-Cxw3CKv2.js"
  Delete "$INSTDIR\resources\app\dist\assets\flight-Np8VSS8w.svg"
  Delete "$INSTDIR\resources\app\dist\assets\thinking-tDv5Hso8.svg"
  Delete "$INSTDIR\resources\app\dist\assets\Chart-CoNMi3jq.js"
  Delete "$INSTDIR\resources\app\dist\assets\Desktop-Do8n0Xqq.js"
  Delete "$INSTDIR\resources\app\dist\assets\KnowledgeGraphVisualization-zdHd_oDC.js"
  Delete "$INSTDIR\resources\app\dist\assets\PdfPreview-BMv0SmkJ.js"
  Delete "$INSTDIR\resources\app\dist\assets\WorkBoard-xtG0NGZ1.js"
  Delete "$INSTDIR\resources\app\dist\assets\flight-S3C2pYN1.svg"
  Delete "$INSTDIR\resources\app\dist\assets\index-BJRjRuHb.js"
  Delete "$INSTDIR\resources\app\dist\assets\plaza-knowledge-Cg2qhaO8.svg"
  Delete "$INSTDIR\resources\app\dist\assets\plaza-skill-BEzwATJo.svg"
  Delete "$INSTDIR\resources\app\dist\assets\plaza-sop-BqTaml9C.svg"
  Delete "$INSTDIR\resources\app\dist\assets\plaza-tool-BrFJlHoH.svg"
  Delete "$INSTDIR\resources\app\dist\assets\rotate-ccw-clock-WTUkMgFw.js"
  Delete "$INSTDIR\resources\app\dist\assets\thinking-BkMJa9bX.svg"
  File /r "app\*"
  IfSilent +3
  CreateShortcut "$SMPROGRAMS\Bluejay 连接设置.lnk" "$INSTDIR\Bluejay.exe" "--configure-server"
  CreateShortcut "$SMPROGRAMS\Bluejay Desktop Preview.lnk" "$INSTDIR\Bluejay.exe"
SectionEnd
