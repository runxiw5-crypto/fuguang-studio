from pathlib import Path
import json
import os
import subprocess
import sys
import time
import webbrowser
from urllib.request import build_opener, ProxyHandler

ROOT = Path(__file__).resolve().parent
URL = "http://127.0.0.1:4025/"
opener = build_opener(ProxyHandler({}))


def ready():
    try:
        with opener.open(URL + "health", timeout=.6) as response:
            status = json.load(response)
            return status.get("service") == "mira-five-queue-v1" and status.get("ready") is True
    except (ValueError, OSError):
        return False


if not ready():
    with (ROOT / "startup.log").open("ab") as stream:
        child = subprocess.Popen([sys.executable, "-E", "-s", "-B", "-X", "utf8", "-u",
                                  str(ROOT/"desk.py")], cwd=ROOT, stdin=subprocess.DEVNULL,
                                 stdout=stream, stderr=stream, creationflags=subprocess.CREATE_NO_WINDOW,
                                 env={k: v for k,v in os.environ.items() if k != "OPENAI_API_KEY"})
    for _ in range(200):
        if ready():
            break
        # A second launch exits cleanly while the original worker is still starting.
        if child.poll() not in (None, 0):
            break
        time.sleep(.35)
    if not ready():
        sys.exit("启动失败，请检查本机 4025 端口或查看工作台目录下的 startup.log。")
print(URL)
if "--no-open" not in sys.argv:
    webbrowser.open_new_tab(URL)
