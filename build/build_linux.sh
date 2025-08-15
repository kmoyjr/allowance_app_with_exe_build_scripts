
#!/usr/bin/env bash
set -euo pipefail
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install pyinstaller
pyinstaller build/allowance.spec --clean --noconfirm
echo "Done. Find the binary in dist/AllowanceApp"
