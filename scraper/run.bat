@echo off
cd /d %~dp0

py -V:3.12 --version
py -V:3.12 -m pip --version

py -V:3.12 -m pip install --upgrade pip
py -V:3.12 -m pip install -r requirements.txt
py -V:3.12 -m playwright install chromium

py -V:3.12 main.py
pause