@echo off
rem Runs the board 1.9 measuring check (2026-11-29-v19-measure.py) with the Python of this computer.
rem Keep this file and the .py in the harness folder (the one that has .harness in it).
rem   2026-11-29-v19-measure.cmd 1      segment 1, unit prices (needs no board)
rem   2026-11-29-v19-measure.cmd 2      then 3, 4, 5 (these need the board with board.core = hub)
rem   2026-11-29-v19-measure.cmd cleanup   remove what an interrupted run left
setlocal
set "HERE=%~dp0"
cd /d "%HERE%"
set "PY=python"
where python >/dev/null 2>/dev/null || set "PY=py -3"
%PY% "%HERE%2026-11-29-v19-measure.py" %*
exit /b %errorlevel%
