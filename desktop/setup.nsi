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
  IfSilent +2
  CreateShortcut "$SMPROGRAMS\Bluejay Desktop Preview.lnk" "$INSTDIR\Bluejay.exe"
SectionEnd
