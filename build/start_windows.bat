
@echo off
python -m venv .venv
call .venv\Scripts\activate
pip install -r requirements.txt
set FLASK_APP=app.py
python build\run_app.py
