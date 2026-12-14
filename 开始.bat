@echo off
cd /d "%~dp0"
title 知到助手

set "CMD=zda.exe"
if exist "zda.exe" goto hascmd
set "CMD=python zda.py"
:hascmd

set "FROMARG="
set "c=%~1"
if not "%c%"=="" set "FROMARG=1"
if defined FROMARG goto dispatch

:menu
cls
echo ==================================================
echo               知到 AI 课程 助手
echo ==================================================
echo.
echo    1  登录（第一次用，弹出二维码，手机知到扫码）
echo    2  刷课（视频/课件进度刷到 100%%）
echo    3  做作业（全自动，不用你答）
echo    4  看进度（哪个知识点没满、哪份作业几分）
echo    5  出成绩报告
echo    0  退出
echo.
echo   建议顺序：1  然后  2  然后  3  最后  4
echo.
set "c="
set /p "c=输入数字后回车："
if "%c%"=="" goto menu

:dispatch
if "%c%"=="1" goto do_login
if "%c%"=="2" goto do_play
if "%c%"=="3" goto do_auto
if "%c%"=="4" goto do_list
if "%c%"=="5" goto do_report
if "%c%"=="0" exit /b 0
echo.
echo 没有这个选项：%c%
if defined FROMARG exit /b 1
ping -n 3 127.0.0.1 >nul
goto menu

:do_login
%CMD% login
goto back

:do_play
%CMD% play
goto back

:do_auto
%CMD% auto
goto back

:do_list
%CMD% list
goto back

:do_report
%CMD% report
goto back

:back
if defined FROMARG exit /b 0
echo.
echo --------------------------------------------------
echo 做完了，按任意键回菜单。
pause >nul
goto menu