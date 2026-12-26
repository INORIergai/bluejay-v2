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
  File /r "app\*"
  ; Only retire superseded Alpha 4 distribution assets. Keep user state and other files.
  Delete "$INSTDIR\resources\app\dist\assets\Desktop-DMvo1u3x.js"
  Delete "$INSTDIR\resources\app\dist\assets\index-CltHdSLY.js"
  Delete "$INSTDIR\resources\app\dist\assets\index-CxYHKDGb.css"
  Delete "$INSTDIR\resources\app\dist\assets\KnowledgeGraphVisualization-Cxw3CKv2.js"
  Delete "$INSTDIR\resources\app\dist\assets\flight-Np8VSS8w.svg"
  Delete "$INSTDIR\resources\app\dist\assets\thinking-tDv5Hso8.svg"
  IfSilent +3
  CreateShortcut "$SMPROGRAMS\Bluejay 连接设置.lnk" "$INSTDIR\Bluejay.exe" "--configure-server"
  CreateShortcut "$SMPROGRAMS\Bluejay Desktop Preview.lnk" "$INSTDIR\Bluejay.exe"
SectionEnd
