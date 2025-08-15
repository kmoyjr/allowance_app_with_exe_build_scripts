
# Build Windows .exe (run in PowerShell)
python -m venv .venv
. .\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install pyinstaller
pyinstaller build\allowance.spec --clean --noconfirm
Write-Host "Done. Find the exe under dist\AllowanceApp.exe"
