@echo off
REM 重新生成自包含的 because.exe（修改 because.py 后运行本脚本）
cd /d "%~dp0"
python -m PyInstaller --onefile --clean --noconfirm --noupx --console ^
  --name because --distpath . --workpath .build --specpath .build ^
  --add-data "%cd%\runtime;runtime" --add-data "%cd%\examples;examples" --add-data "%cd%\editor;editor" --add-data "%cd%\libs;libs" because.py
if errorlevel 1 ( echo 打包失败，请确认已安装 pyinstaller && pause ) else ( echo 完成: %~dp0because.exe && pause )
