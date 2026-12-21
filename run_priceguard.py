#!/usr/bin/env python3
"""Run JD + Taobao one-click price protection sequentially on the asset phone."""

import datetime
import fcntl
import json
import os
import subprocess
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
LOGDIR = os.path.join(BASE, "logs")
PYTHON = sys.executable or "/usr/bin/python3"
SCRIPTS = [
    ("jd", os.path.join(BASE, "jd_priceguard.py")),
    ("taobao", os.path.join(BASE, "tb_priceguard.py")),
]


def main():
    os.makedirs(LOGDIR, exist_ok=True)
    lock_path = os.path.join(BASE, ".run.lock")
    lock = open(lock_path, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("priceguard: another run is in progress, skip", flush=True)
        return 0

    started = datetime.datetime.now().astimezone()
    report = {
        "started_at": started.isoformat(timespec="seconds"),
        "results": {},
    }
    for name, script in SCRIPTS:
        t0 = time.time()
        try:
            proc = subprocess.run(
                [PYTHON, script],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=240,
            )
            out = (proc.stdout or "").strip()
            err = (proc.stderr or "").strip()
            status = "exit_%d" % proc.returncode
            payload = None
            lines = [l for l in out.splitlines() if l.strip()]
            if lines:
                try:
                    payload = json.loads(lines[-1])
                    status = payload.get("status", status)
                except json.JSONDecodeError:
                    pass
            report["results"][name] = {
                "status": status,
                "returncode": proc.returncode,
                "duration_s": round(time.time() - t0, 1),
                "stdout": out[-2000:],
                "stderr": err[-2000:],
            }
            print(
                f"{started.strftime('%Y-%m-%d %H:%M:%S')} {name}: status={status} rc={proc.returncode} duration={time.time()-t0:.1f}s",
                flush=True,
            )
        except subprocess.TimeoutExpired:
            report["results"][name] = {
                "status": "timeout",
                "duration_s": round(time.time() - t0, 1),
            }
            print(f"{name}: timeout after {time.time()-t0:.1f}s", flush=True)
        except Exception as e:  # noqa: BLE001
            report["results"][name] = {"status": "runner_error", "error": repr(e)}
            print(f"{name}: runner error {e!r}", flush=True)

    report["finished_at"] = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    stamp = started.strftime("%Y%m%d-%H%M%S")
    with open(os.path.join(LOGDIR, f"runner-{stamp}.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    with open(os.path.join(LOGDIR, "runner-latest.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
