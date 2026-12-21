#!/usr/bin/env python3
"""JD one-click price protection via Android UI automation over ADB.

Default: navigate JD -> 我的 -> 客户服务 -> 价格保护 -> 一键价保, tap it and
record the result modal. --dry-run stops right before tapping 一键价保.
"""

import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

BASE = os.path.dirname(os.path.abspath(__file__))
LOGDIR = os.path.join(BASE, "logs")
ADB = (
    os.environ.get("ADB_BIN")
    or shutil.which("adb")
    or os.path.expanduser("~/tools/platform-tools/adb")
)
JD_PKG = "com.jingdong.app.mall"
REMOTE_XML = "/sdcard/priceguard_jd_ui.xml"

SERIAL = os.environ.get("ANDROID_SERIAL", "").strip()
SCREEN_W, SCREEN_H = 1440, 3168


def run_adb(args, timeout=25):
    return subprocess.run(
        [ADB] + list(args),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=timeout,
    )


def adb(*args, timeout=25):
    return run_adb(["-s", SERIAL] + list(args), timeout=timeout)


def txt(res):
    return res.stdout.decode("utf-8", errors="replace")


def shell(cmd, timeout=25):
    return txt(adb("shell", cmd, timeout=timeout))


def _device_serials(out):
    devices = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            devices.append(parts[0])
    return devices


def _connect_and_wait(candidate):
    run_adb(["connect", candidate], timeout=15)
    time.sleep(1)
    out = txt(run_adb(["devices"], timeout=15))
    return candidate in _device_serials(out)


def ensure_connected():
    global SERIAL
    run_adb(["start-server"], timeout=20)
    for _ in range(3):
        out = txt(run_adb(["devices"], timeout=15))
        devices = _device_serials(out)
        if SERIAL:
            if SERIAL in devices:
                return True
            if _connect_and_wait(SERIAL):
                return True
            ip = SERIAL.split(":")[0]
            mdns = txt(run_adb(["mdns", "services"], timeout=10))
            for m in re.finditer(r"_adb-tls-connect\._tcp\s+(\d+\.\d+\.\d+\.\d+:\d+)", mdns):
                cand = m.group(1)
                if cand.split(":")[0] == ip and _connect_and_wait(cand):
                    SERIAL = cand
                    return True
            time.sleep(1)
            continue
        if devices:
            ip_devs = [d for d in devices if re.match(r"^\d+\.\d+\.\d+\.\d+:\d+$", d)]
            SERIAL = (ip_devs or devices)[0]
            return True
        mdns = txt(run_adb(["mdns", "services"], timeout=10))
        for m in re.finditer(r"_adb-tls-connect\._tcp\s+(\d+\.\d+\.\d+\.\d+:\d+)", mdns):
            cand = m.group(1)
            if _connect_and_wait(cand):
                SERIAL = cand
                return True
        time.sleep(1)
    out = txt(run_adb(["devices"], timeout=15))
    return bool(SERIAL and SERIAL in _device_serials(out))


def get_screen_size():
    try:
        out = shell("wm size", timeout=10)
        matches = re.findall(r"(\d+)x(\d+)", out)
        if matches:
            w, h = map(int, matches[-1])
            if w > 0 and h > 0:
                return w, h
    except Exception:
        pass
    return 1440, 3168


def parse_nodes(xml_text):
    if not xml_text:
        return []
    idx = xml_text.find("<?xml")
    if idx < 0:
        return []
    try:
        root = ET.fromstring(xml_text[idx:])
    except ET.ParseError:
        return []
    nodes = []
    for el in root.iter("node"):
        a = el.attrib
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", a.get("bounds", ""))
        if not m:
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        text = a.get("text", "") or ""
        desc = a.get("content-desc", "") or ""
        if not text and not desc:
            continue
        nodes.append(
            {
                "text": text,
                "desc": desc,
                "id": a.get("resource-id", ""),
                "cls": a.get("class", ""),
                "clickable": a.get("clickable") == "true",
                "bounds": (x1, y1, x2, y2),
                "center": ((x1 + x2) // 2, (y1 + y2) // 2),
            }
        )
    return nodes


def dump_nodes(retries=3):
    for _ in range(retries):
        try:
            adb("shell", f"rm -f {REMOTE_XML}", timeout=10)
            out = shell(f"uiautomator dump --compressed {REMOTE_XML}", timeout=20)
            if "dumped to" not in out:
                out = shell(f"uiautomator dump {REMOTE_XML}", timeout=20)
            if "dumped to" not in out:
                time.sleep(1.2)
                continue
            xml_text = shell(f"cat {REMOTE_XML}", timeout=15)
            adb("shell", f"rm -f {REMOTE_XML}", timeout=10)
            nodes = parse_nodes(xml_text)
            if nodes:
                return nodes
        except subprocess.TimeoutExpired:
            pass
        time.sleep(1.2)
    return []


def labels(nodes):
    return [n["text"] or n["desc"] for n in nodes]


def find_exact(nodes, label, pred=None):
    for n in nodes:
        if (n["text"] == label or n["desc"] == label) and (pred is None or pred(n)):
            return n
    return None


def find_sub(nodes, needles, pred=None, exclude=()):
    for n in nodes:
        label = n["text"] or n["desc"]
        if any(s in label for s in needles) and not any(x in label for x in exclude):
            if pred is None or pred(n):
                return n
    return None


def find_cooldown(nodes):
    for n in nodes:
        label = n["text"] or n["desc"]
        if re.search(r"一键价保可在.*后重试|后再使用一键价保功能", label):
            return n
    return None


def tap(n):
    shell(f"input tap {n['center'][0]} {n['center'][1]}")
    time.sleep(1.3)


def screenshot(name):
    os.makedirs(LOGDIR, exist_ok=True)
    path = os.path.join(LOGDIR, name + ".png")
    res = adb("exec-out", "screencap", "-p", timeout=30)
    with open(path, "wb") as f:
        f.write(res.stdout)
    return path


def handle_popups(nodes):
    """Dismiss only known non-destructive popups. Returns True if tapped."""
    labels_here = labels(nodes)
    if any("开启定位服务" in x or "快速开启定位" in x for x in labels_here):
        close = find_exact(nodes, "关闭")
        if close:
            tap(close)
            return True
    skip = find_exact(nodes, "跳过")
    if skip:
        tap(skip)
        return True
    return False


def find_my_tab(nodes):
    min_y = int(SCREEN_H * 0.78)
    cands = [n for n in nodes if (n["text"] == "我的" or n["desc"] == "我的") and n["center"][1] > min_y]
    return max(cands, key=lambda n: n["center"][1]) if cands else None


def main():
    dry_run = "--dry-run" in sys.argv
    started = datetime.datetime.now().astimezone()
    result = {
        "platform": "jd",
        "started_at": started.isoformat(timespec="seconds"),
        "dry_run": dry_run,
        "status": "unknown",
        "message": "",
        "result_texts": [],
        "screenshot": None,
    }
    final_texts = []

    def finish(status, message, nodes=None, shot_prefix=None):
        result["status"] = status
        result["message"] = message
        result["finished_at"] = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        if nodes is not None:
            result["result_texts"] = labels(nodes)[:80]
        if shot_prefix:
            try:
                result["screenshot"] = screenshot(shot_prefix)
            except Exception as e:  # noqa: BLE001
                result["screenshot_error"] = repr(e)
        try:
            shell("input keyevent KEYCODE_HOME", timeout=10)
            shell(f"am force-stop {JD_PKG}", timeout=10)
            shell("input keyevent KEYCODE_SLEEP", timeout=10)
        except Exception:
            pass
        os.makedirs(LOGDIR, exist_ok=True)
        stamp = started.strftime("%Y%m%d-%H%M%S")
        path = os.path.join(LOGDIR, f"jd-{stamp}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        with open(os.path.join(LOGDIR, "jd-latest.json"), "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if status in ("applied", "no_diff", "none_eligible", "cooldown", "dry_run", "login_required", "verification") else 1

    global SCREEN_W, SCREEN_H
    if not ensure_connected():
        return finish("adb_offline", "adb device not connected")
    SCREEN_W, SCREEN_H = get_screen_size()

    # Wake device and dismiss a non-secure keyguard.
    shell("input keyevent KEYCODE_WAKEUP")
    shell("wm dismiss-keyguard")
    time.sleep(0.5)
    shell(f"input swipe {SCREEN_W // 2} {int(SCREEN_H * 0.82)} {SCREEN_W // 2} {int(SCREEN_H * 0.25)} 300")
    time.sleep(1.0)

    shell(f"am force-stop {JD_PKG}")
    time.sleep(0.8)
    shell(f"monkey -p {JD_PKG} -c android.intent.category.LAUNCHER 1", timeout=15)

    # 1-3) Navigate to 价格保护. JD may reopen on home, 我的, 客户服务 or an
    # intermediate customer-service page, so handle each state instead of
    # assuming launch always lands on home.
    nodes = []
    deadline = time.time() + 75
    last_progress = time.time()
    while time.time() < deadline:
        nodes = dump_nodes(retries=2)
        if not nodes:
            time.sleep(1.5)
            continue
        if handle_popups(nodes):
            last_progress = time.time()
            continue
        if find_exact(nodes, "一键价保") or find_cooldown(nodes):
            break
        my_tab = find_my_tab(nodes)
        home_tab = find_exact(nodes, "首页", pred=lambda n: n["center"][1] > int(SCREEN_H * 0.78))
        cust = find_exact(nodes, "客户服务") if my_tab else None
        if cust:
            tap(cust)
            time.sleep(1.5)
            last_progress = time.time()
            continue
        if my_tab and home_tab:
            tap(my_tab)
            time.sleep(1.5)
            last_progress = time.time()
            continue
        price = find_exact(nodes, "价格保护")
        if price:
            tap(price)
            time.sleep(1.5)
            last_progress = time.time()
            continue
        if find_sub(nodes, ["请先登录", "登录后"]):
            return finish("login_required", "JD login required", nodes, "jd-login")
        if find_sub(nodes, ["滑块", "验证码", "安全验证"]):
            return finish("verification", "verification challenge shown", nodes, "jd-verification")
        # Unknown/restored sub-page: press BACK after a pause to get back to a known page.
        if time.time() - last_progress > 8:
            shell("input keyevent KEYCODE_BACK")
            time.sleep(1.5)
            last_progress = time.time()
        time.sleep(1.2)

    if not nodes or not (find_exact(nodes, "一键价保") or find_cooldown(nodes)):
        deadline = time.time() + 12
        while time.time() < deadline:
            nodes = dump_nodes(retries=2)
            if nodes and (find_exact(nodes, "一键价保") or find_cooldown(nodes)):
                break
            time.sleep(1.2)
    if not nodes:
        return finish("ui_error", "price protection page UI unavailable", [], "jd-error-ui")
    if not (find_exact(nodes, "一键价保") or find_cooldown(nodes)):
        return finish("ui_error", "价格保护 page not reached", nodes, "jd-error-price-page")

    # 4) Price protection page: cooldown / login / 一键价保
    cooldown = find_cooldown(nodes)
    if cooldown:
        return finish("cooldown", f"JD cooldown active: {cooldown['text']}", nodes, "jd-cooldown")
    if find_sub(nodes, ["请先登录", "登录后"]):
        return finish("login_required", "JD login required", nodes, "jd-login")
    if find_sub(nodes, ["滑块", "验证码", "安全验证"]):
        return finish("verification", "verification challenge shown", nodes, "jd-verification")

    button = find_exact(nodes, "一键价保", pred=lambda n: n["center"][1] > int(SCREEN_H * 0.70))
    if not button:
        cands = [
            n
            for n in nodes
            if "一键价保" in (n["text"] or n["desc"]) and n["center"][1] > int(SCREEN_H * 0.70)
        ]
        button = cands[-1] if cands else None
    if not button:
        return finish("ui_error", "一键价保 button not found", nodes, "jd-error-button")

    if dry_run:
        return finish("dry_run", "dry run: stopped before tapping 一键价保", nodes, "jd-dry-run")

    before_texts = set(labels(nodes))
    tap(button)

    # 5) Collect result modal text.
    status = "unknown"
    message = ""
    result_nodes = []
    deadline = time.time() + 18
    while time.time() < deadline:
        time.sleep(1.5)
        cur = dump_nodes(retries=2)
        if not cur:
            continue
        new_texts = [x for x in labels(cur) if x not in before_texts]
        joined_new = " ".join(new_texts)
        joined_all = " ".join(labels(cur))
        if "无差价" in joined_new or "较划算的价格" in joined_new:
            status, message, result_nodes = "no_diff", "当前无差价", cur
            break
        if find_cooldown(cur) or "后再使用一键价保功能" in joined_all:
            cd = find_cooldown(cur)
            status, message, result_nodes = "cooldown", (cd["text"] if cd else "cooldown"), cur
            break
        if "验证码" in joined_new or "滑块" in joined_new or "安全验证" in joined_new:
            status, message, result_nodes = "verification", "verification challenge shown", cur
            break
        if "登录" in joined_new and ("失效" in joined_new or "请" in joined_new or "重新" in joined_new):
            status, message, result_nodes = "login_required", "JD login required", cur
            break
        if any(("成功" in x and ("价保" in x or "申请" in x or "退" in x)) for x in new_texts):
            status, message, result_nodes = "applied", " / ".join(new_texts)[:400], cur
            break
        if any(k in joined_new for k in ("暂不支持", "暂无可", "无符合", "没有可", "不支持价保")):
            status, message, result_nodes = "none_eligible", " / ".join(new_texts)[:400], cur
            break
        if "系统繁忙" in joined_new or "失败" in joined_new:
            status, message, result_nodes = "failed", " / ".join(new_texts)[:400], cur
            break
        # Modal with a close button usually means a result; keep last nodes for diagnostics.
        if find_exact(cur, "关闭") and new_texts:
            result_nodes = cur

    if status == "unknown":
        last = dump_nodes(retries=2)
        return finish("unknown", "no recognized result modal text", last or nodes, "jd-result-unknown")

    # 6) Close modal with its 关闭 control if present, else BACK, then go home.
    if result_nodes:
        close = find_exact(result_nodes, "关闭")
        if close:
            tap(close)
        else:
            shell("input keyevent KEYCODE_BACK")
        time.sleep(0.8)
    shell("input keyevent KEYCODE_HOME")
    return finish(status, message, result_nodes, "jd-result-" + status)


if __name__ == "__main__":
    sys.exit(main())
