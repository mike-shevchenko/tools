:: Copyright 2018-present Network Optix, Inc. Licensed under MPL 2.0: www.mozilla.org/MPL/2.0/

@echo off
setlocal %= Reset errorlevel and prohibit changing env vars of the parent shell. =%

set BASE_DIR_WITH_BACKSLASH=%~dp0
set HELPER_PY=python "%BASE_DIR_WITH_BACKSLASH%generate_vcvars_helper.py"
:: This script must work reasonably when called without arguments, hence such a default value.
set DEFAULT_VCVARS_SH="%BASE_DIR_WITH_BACKSLASH%vcvars.sh"

set VCVARS_BAT="C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
if exist %VCVARS_BAT% goto :vcvars_bat_found
set VCVARS_BAT="C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat"
if exist %VCVARS_BAT% goto :vcvars_bat_found
echo Cannot find vcvars64.bat. Fix the installation path of Visual Studio or Build Tools hard-coded
echo in this script as the value of VCVARS_BAT.
(call) %= Set ERRORLEVEL to 1 (failure). =%
goto :exit
:vcvars_bat_found

if [%1] == [/?] goto :show_usage
if [%1] == [-h] goto :show_usage
if [%1] == [--help] goto :show_usage
goto :skip_show_usage
:show_usage
    echo This is a Windows tool which generates vcvars.sh - a script that sets all needed env vars
    echo for 64-bit MSVC, to be used in Cygwin/GitBash/MinGW, like the following MSVC .bat script:
    echo %VCVARS_BAT%
    echo:
    echo Usage: %~n0%~x0 [XX.YY^|- [%DEFAULT_VCVARS_SH%]]
    echo     XX.YY is an MSVC toolset version to be supplied to -vcvars_ver= arg of vcvars64.bat.
    echo     If not needed, "-" can be specified to allow the second argument.
    echo:
    echo ATTENTION: Run this script in a "clean" Windows command prompt with no MSVC env vars - not
    echo in a Developer Command Prompt.
    echo:
    echo ATTENTION: On Cygwin, create GitBash/MinGW-compatible symlinks for the drives involved:
    echo ln -s /cygdrive/c /c
    goto :exit
:skip_show_usage

if [%1] == [] goto :skip_toolset_version
if [%1] == [-] (shift /1 & goto :skip_toolset_version)
    set TOOLSET_VERSION_ARG=-vcvars_ver=%1
    shift /1
:skip_toolset_version

if [%1] == [] (set VCVARS_SH=%DEFAULT_VCVARS_SH%) else (set VCVARS_SH=%1)

%HELPER_PY% save-vars || goto :exit
@echo on
    call %VCVARS_BAT% %TOOLSET_VERSION_ARG% || @goto :exit
@echo off
echo:
echo VCToolsVersion=%VCToolsVersion%
echo:
%HELPER_PY% generate-sh %VCVARS_SH% || goto :exit
%HELPER_PY% clean-up || goto :exit

:exit
    @pause %= Keeping the terminal window open when called from Windows Explorer. =%
    @exit /b %ERRORLEVEL% %= Needed for a proper cmd.exe exit status. =%
