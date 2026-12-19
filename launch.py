"""Create a local virtual environment, install dependencies once and launch Streamlit."""

import hashlib
import os
import struct
import subprocess
import sys
import venv
from pathlib import Path


def main():
    if not (3, 12) <= sys.version_info[:2] <= (3, 14) or struct.calcsize("P") != 8:
        sys.exit("Please use 64-bit Python 3.12, 3.13 or 3.14.")
    root = Path(__file__).resolve().parent
    os.chdir(root)
    env = root / ".venv"
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.exists():
        print("Creating a private Python environment…", flush=True)
        venv.create(env, with_pip=True)
    requirements = root / "requirements.txt"
    fingerprint = hashlib.sha256(requirements.read_bytes()).hexdigest()
    marker = env / ".datawash-installed"
    if not marker.exists() or marker.read_text().strip() != fingerprint:
        print("Installing the required packages. First launch needs internet access.", flush=True)
        subprocess.run(
            [
                str(python),
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "-r",
                str(requirements),
            ],
            check=True,
        )
        marker.write_text(fingerprint)
    print("Opening DataWash on this computer. Press Ctrl+C here to stop.", flush=True)
    return subprocess.call(
        [
            str(python),
            "-m",
            "streamlit",
            "run",
            "app.py",
            "--server.address=127.0.0.1",
            "--server.headless=false",
            "--browser.serverAddress=127.0.0.1",
            "--browser.gatherUsageStats=false",
        ]
    )


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        pass
