
# PyInstaller spec file for Allowance App
# Build examples:
#   pyinstaller build/allowance.spec --clean --noconfirm
# Outputs:
#   dist/AllowanceApp/AllowanceApp (folder) or dist/AllowanceApp.exe (onefile)
import os
from PyInstaller.utils.hooks import collect_submodules
from PyInstaller.utils.hooks import collect_data_files

block_cipher = None

# Gather Flask templates/static and CSV/config files
datas = []
def add_dir(relpath):
    p = os.path.join(os.getcwd(), relpath)
    if not os.path.isdir(p):
        return
    for root, dirs, files in os.walk(p):
        for f in files:
            src = os.path.join(root, f)
            # Target path inside the bundle mirrors source relative path
            # so Flask can find templates/static by relative lookup
            datas.append((src, os.path.relpath(root, os.getcwd())))

add_dir('templates')
add_dir('static')
for extra in ['config.json','rates.csv','sessrate.csv','roster_rates.csv','paycycle.csv','holidays.csv','payroll.csv','user_prefs.json']:
    if os.path.exists(extra):
        datas.append((extra, '.'))

# Hidden imports (Flask extensions, Google libs may need these)
hiddenimports = collect_submodules('google') + collect_submodules('flask') + collect_submodules('werkzeug')

a = Analysis(
    ['build/run_app.py'],
    pathex=[os.getcwd()],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

# Choose onefile or onedir
onefile = True

if onefile:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.zipfiles,
        a.datas,
        [],
        name='AllowanceApp',
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        console=False,   # set True if you want console window
        disable_windowed_traceback=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon=None
    )
else:
    coll = COLLECT(
        exe,
        a.binaries,
        a.zipfiles,
        a.datas,
        strip=False,
        upx=True,
        upx_exclude=[],
        name='AllowanceApp'
    )
