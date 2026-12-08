"""Single-container supervisor for the tracker and authenticated dashboard."""
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from dashboard.server import configured_port

APP = Path(__file__).resolve().parent
DATA = Path(os.getenv("TRACKER_DATA", "/data"))
STOP = False


def stop_signal(signum, frame):
    global STOP
    STOP = True


def prepare_data(data=DATA, app=APP):
    data.mkdir(parents=True, exist_ok=True)
    (data / "private-feeds").mkdir(exist_ok=True)
    config = data / "config-v4.json"
    if not config.exists():
        # Exclusive creation; never overwrite a user's existing settings.
        with (app / "config-v4.json").open(encoding="utf-8") as seed, config.open("x", encoding="utf-8") as f:
            shutil.copyfileobj(seed, f)
        config.chmod(0o600)
    return config


def terminate_all(children):
    for p in children:
        if p.poll() is None:
            p.terminate()
    deadline = time.monotonic() + 10
    for p in children:
        if p.poll() is None:
            try:
                p.wait(timeout=max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()


def main():
    if len(os.getenv("DASHBOARD_PASSWORD", "")) < 16:
        raise SystemExit("Set a unique DASHBOARD_PASSWORD of at least 16 characters in the private template")
    configured_port()
    cfg = prepare_data()
    # Fail before launching either process on invalid config.
    import parts_v4
    parts_v4.validate(json.loads(cfg.read_text(encoding="utf-8")))
    signal.signal(signal.SIGTERM, stop_signal)
    signal.signal(signal.SIGINT, stop_signal)
    children = []
    try:
        tracker_env = os.environ.copy()
        tracker_env.pop("DASHBOARD_PASSWORD", None)
        tracker_env["TRACKER_EDITABLE"]="1"
        children.append(subprocess.Popen([sys.executable, "-u", str(APP/"parts_v4.py"),
            "--config", str(cfg), "--source-base", str(APP), "--data", str(DATA), "watch"],
            env=tracker_env, cwd=APP))
        # The dashboard has no need for retailer credentials.
        dashboard_env = {k: v for k,v in os.environ.items() if k in (
            "PATH","HOME","LANG","LC_ALL","TZ","DASHBOARD_PASSWORD","DASHBOARD_PORT")}
        dashboard_env.update(TRACKER_EDITABLE="1",TRACKER_DB=str(DATA/"prices-v4.sqlite3"),TRACKER_CONFIG=str(cfg))
        children.append(subprocess.Popen([sys.executable,"-u","-m","dashboard.server"],
            env=dashboard_env,cwd=APP))
        while not STOP:
            for p in children:
                status = p.poll()
                if status is not None:
                    print("A service exited; stopping the other service", flush=True)
                    return status or 1
            time.sleep(0.5)
        return 0
    finally:
        terminate_all(children)


if __name__ == "__main__":
    raise SystemExit(main())
