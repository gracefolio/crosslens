@echo off
chcp 65001 >nul
title CrossLens
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe python -m venv .venv
.venv\Scripts\python -c "import fastapi, uvicorn, multipart, PIL, pptx, requests" 2>nul || .venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -X utf8 server.py
pause
