"""Standalone server entrypoint. No Codex or MCP process is involved."""
import os
import sys
import socket
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'backend'))


def port_in_use(host, port):
    target = '127.0.0.1' if host in ('0.0.0.0', '') else '::1' if host == '::' else host
    try:
        with socket.create_connection((target, int(port)), timeout=2):
            return True
    except OSError:
        return False


if __name__ == '__main__':
    import uvicorn
    from config import HOST, PORT
    if port_in_use(HOST, PORT):
        print(f'NOT STARTED: port {PORT} already has a running server.', flush=True)
        print('Stop the older LeadGen server with Ctrl+C in its original terminal, then run start.bat again.', flush=True)
        print('The existing server has NOT loaded the updated scraping code.', flush=True)
        raise SystemExit(1)
    os.chdir(ROOT / 'backend')
    # Reload is for development: it interrupts long scraping jobs on file edits.
    uvicorn.run('main:app', host=HOST, port=PORT, reload=False, workers=1)
