@echo off
REM 优先使用自包含的 because.exe，没有时退回 Python 源码
if exist "%~dp0..\because.exe" (
  "%~dp0..\because.exe" %*
) else (
  python "%~dp0..\because.py" %*
)
