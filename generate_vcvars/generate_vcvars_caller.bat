:: Copyright 2018-present Network Optix, Inc. Licensed under MPL 2.0: www.mozilla.org/MPL/2.0/

:: Calls generate_vcvars.bat with arguments from the file generate_vcvars_args.txt - this is needed
:: because when a .bat script is called from linux-tool.sh in a "clean" cmd.exe without MSVC env
:: vars, there is no way to pass command-line arguments.

@echo off
setlocal %= Reset errorlevel and prohibit changing env vars of the parent shell. =%

set BASE_DIR_WITH_BACKSLASH=%~dp0
set GENERATE_VCVARS_BAT="%BASE_DIR_WITH_BACKSLASH%generate_vcvars.bat"
set ARGS_FILE="%BASE_DIR_WITH_BACKSLASH%generate_vcvars_args.txt"
set RUNNING_FLAG_FILE="%BASE_DIR_WITH_BACKSLASH%generate_vcvars_running.flag"

if not exist %ARGS_FILE% goto :skip_args_file
    set /p ARGS=<%ARGS_FILE%
    @echo on
        del %ARGS_FILE% || @goto :exit
    @echo off
:skip_args_file

@echo on
    call %GENERATE_VCVARS_BAT% %ARGS% || @goto :exit
@echo off

:exit
    del %RUNNING_FLAG_FILE%
    @exit /b %ERRORLEVEL% %= Needed for a proper cmd.exe exit status. =%
