@echo off
chcp 65001 >nul
setlocal
set "SRC=%~dp0shandian_nest"
set "DST=%APPDATA%\Adobe\CEP\extensions\com.zhibanhome.shandian.nest"

echo === 闪电拼版 CEP 安装 ===
echo 源: %SRC%
echo 目标: %DST%

if not exist "%SRC%\CSXS\manifest.xml" (
  echo [错误] 找不到插件目录
  exit /b 1
)

if exist "%DST%" (
  echo 移除旧版本...
  rmdir /s /q "%DST%"
)

mkdir "%APPDATA%\Adobe\CEP\extensions" 2>nul
mklink /J "%DST%" "%SRC%"
if errorlevel 1 (
  echo 联接失败，改为复制...
  xcopy /E /I /Y "%SRC%" "%DST%"
)

echo.
echo 开启 CEP 调试模式 (CSXS 8-11)...
for %%V in (8 9 10 11) do (
  reg add "HKCU\Software\Adobe\CSXS.%%V" /v PlayerDebugMode /t REG_SZ /d 1 /f >nul 2>&1
)

echo.
echo 安装完成。请重启 Adobe Illustrator，菜单面板中打开「闪电拼版」。
echo 若看不到面板: 窗口 ^> 扩展 ^> 闪电拼版
pause
