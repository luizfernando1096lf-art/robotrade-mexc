"""RoboTrade launcher.

Uso:
    python run.py                          # http://127.0.0.1:8090
    $env:PORT="9000"; python run.py       # outra porta

Variaveis de ambiente tambem podem ser definidas em um arquivo .env
na raiz do projeto (veja .env.example).
"""

from __future__ import annotations

import os
import sys
import threading
import webbrowser
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _load_env() -> None:
    """Carrega KEY=VALUE de .env sem depender de bibliotecas externas."""
    path = BASE_DIR / ".env"
    if not path.exists():
        return
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _fix_console() -> None:
    """Evita acentuacao quebrada no console do Windows."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def main() -> None:
    _load_env()
    _fix_console()

    import uvicorn

    host = os.environ.get("HOST", "127.0.0.1")
    try:
        port = int(os.environ.get("PORT", "8090"))
    except ValueError:
        port = 8090

    open_browser = os.environ.get("OPEN_BROWSER", "1") not in ("0", "false", "False")
    if open_browser:
        url = f"http://{host if host != '0.0.0.0' else '127.0.0.1'}:{port}"
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()

    print(f"\n  RoboTrade MEXC  ->  http://{host}:{port}\n", flush=True)
    uvicorn.run(
        "app.main:app",
        host=host,
        port=port,
        reload=False,
        log_level="info",
        access_log=False,
    )


if __name__ == "__main__":
    main()
