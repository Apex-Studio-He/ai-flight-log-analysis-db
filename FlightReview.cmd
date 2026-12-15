@echo off
cd /d "%~dp0"
python "%~dp0FlightReview.pyw" %*
if errorlevel 1 pause
