@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "BOOTSTRAP="
if exist "%LocalAppData%\Programs\Python\Python313\pythonw.exe" set "BOOTSTRAP=%LocalAppData%\Programs\Python\Python313\pythonw.exe"
if defined CONDA_PREFIX if exist "%CONDA_PREFIX%\pythonw.exe" set "BOOTSTRAP=%CONDA_PREFIX%\pythonw.exe"
if defined VIRTUAL_ENV if exist "%VIRTUAL_ENV%\Scripts\pythonw.exe" set "BOOTSTRAP=%VIRTUAL_ENV%\Scripts\pythonw.exe"
if defined ETRA_PYTHON if exist "%ETRA_PYTHON%" (
    for %%P in ("%ETRA_PYTHON%") do (
        if /i "%%~nxP"=="pythonw.exe" set "BOOTSTRAP=%%~fP"
        if /i "%%~nxP"=="python.exe" if exist "%%~dpPpythonw.exe" set "BOOTSTRAP=%%~dpPpythonw.exe"
    )
)
if defined BOOTSTRAP (
    start "" "%BOOTSTRAP%" -E launcher.py
) else if exist "%LocalAppData%\Programs\Python\Launcher\pyw.exe" (
    start "" "%LocalAppData%\Programs\Python\Launcher\pyw.exe" -3 -E launcher.py
) else if exist "%SystemRoot%\pyw.exe" (
    start "" "%SystemRoot%\pyw.exe" -3 -E launcher.py
) else if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" -E launcher.py
) else if exist "%ETRA_PYTHON%" (
    start "" "%ETRA_PYTHON%" -E launcher.py
) else (
    echo Please set ETRA_PYTHON to the full path of a compatible python.exe.
    exit /b 1
)
