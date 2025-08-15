
import os
from app import app

if __name__ == "__main__":
    # Read optional PORT from env, default 5000
    port = int(os.environ.get("PORT", "5000"))
    # Ensure templates/static are found when frozen
    # PyInstaller sets _MEIPASS when bundled; Flask looks relative to app.root_path (which we keep intact)
    app.run(host="127.0.0.1", port=port, debug=False)
