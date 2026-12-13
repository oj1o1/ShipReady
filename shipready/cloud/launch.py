"""Start one release of an app as its own process.

    python -m shipready.cloud.launch <release_dir> <entry.py> <flask|fastapi> <app_var> <port>
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path


def main() -> None:
    release, entry, framework, var, port = sys.argv[1:6]
    sys.path.insert(0, release)
    os.chdir(release)
    spec = importlib.util.spec_from_file_location("shipready_app", Path(release) / entry)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    app = getattr(mod, var)
    if framework == "flask":
        app.run(host="127.0.0.1", port=int(port), debug=False, use_reloader=False)
    else:
        import uvicorn
        uvicorn.run(app, host="127.0.0.1", port=int(port), log_level="warning")


if __name__ == "__main__":
    main()
