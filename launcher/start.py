"""Ouvre cette copie de VanOffice ; ne confond pas deux serveurs sur un port."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.error import URLError, HTTPError
from urllib.request import urlopen
import webbrowser

ROOT = Path(__file__).resolve().parent.parent


def main():
    try:
        port = int(os.environ.get("VANOFFICE_PORT", os.environ.get("ORCHESTRATOR_PORT", "8765")))
        if not 1024 <= port <= 65535:
            raise ValueError()
    except ValueError:
        print("VANOFFICE_PORT doit être un port entre 1024 et 65535.", file=sys.stderr)
        return 1
    url = f"http://127.0.0.1:{port}"
    identity = hashlib.sha256(str(ROOT).encode()).hexdigest()[:16]

    def ready():
        try:
            with urlopen(url + "/api/health", timeout=1) as response:
                data = json.load(response)
        except HTTPError as exc:
            raise RuntimeError(f"Port {port} occupé par un autre service. Choisis VANOFFICE_PORT.") from exc
        except URLError:
            return False
        except ValueError as exc:
            raise RuntimeError(f"Port {port} occupé par un autre service.") from exc
        if not isinstance(data, dict) or data.get("app") != "VanOffice":
            raise RuntimeError(f"Port {port} occupé par un autre service. Choisis VANOFFICE_PORT.")
        if data.get("workspace") != identity:
            raise RuntimeError(f"Port {port} occupé par une autre copie. Choisis VANOFFICE_PORT.")
        return True

    try:
        if not ready():
            (ROOT / "runs").mkdir(exist_ok=True)
            with (ROOT / "runs" / "serve.log").open("a") as log:
                child = subprocess.Popen([sys.executable, "-m", "orchestrator", "serve", "--port", str(port)],
                    cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
            for _ in range(40):
                time.sleep(.25)
                if ready():
                    break
                if child.poll() is not None:
                    raise RuntimeError("Le serveur s’est arrêté. Consulte runs/serve.log.")
            else:
                raise RuntimeError("Le serveur ne répond pas. Consulte runs/serve.log.")
        print(f"VanOffice : {url}")
        webbrowser.open(url)
        return 0
    except (RuntimeError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
