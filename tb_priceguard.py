#!/usr/bin/env python3
"""Taobao one-click price protection via Android UI automation over ADB.

Flow: 淘宝 -> 我的淘宝 -> 专属客服 -> 官方自助服务 -> 价保中心 -> 一键价保.
The Taobao result sheet is a UC WebView whose text is not exposed by
uiautomator, so the script detects the poplayer, closes it, and compares the
price-protection success counter/amount before and after the click.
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
TB_PKG = "com.taobao.taobao"
REMOTE_XML = "/sdcard/priceguard_tb_ui.xml"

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
                "bounds": (x1, y1, x2, y2),
                "center": ((x1 + x2) // 2, (y1 + y2) // 2),
            }
        )
    return nodes


def dump_raw(retries=3, prefer_normal=False):
    for _ in range(retries):
        try:
            adb("shell", f"rm -f {REMOTE_XML}", timeout=10)
            if prefer_normal:
                out = shell(f"uiautomator dump {REMOTE_XML}", timeout=20)
                if "dumped to" not in out:
                    out = shell(f"uiautomator dump --compressed {REMOTE_XML}", timeout=20)
            else:
                out = shell(f"uiautomator dump --compressed {REMOTE_XML}", timeout=20)
                if "dumped to" not in out:
                    out = shell(f"uiautomator dump {REMOTE_XML}", timeout=20)
            if "dumped to" not in out:
                time.sleep(1.2)
                continue
            xml_text = shell(f"cat {REMOTE_XML}", timeout=15)
            adb("shell", f"rm -f {REMOTE_XML}", timeout=10)
            if "<?xml" in xml_text:
                return xml_text
        except subprocess.TimeoutExpired:
            pass
        time.sleep(1.2)
    return ""


def nodes_now(retries=2):
    return parse_nodes(dump_raw(retries=retries))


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


def popup_close(nodes):
    for name in ("关闭按钮", "跳过", "跳过广告", "以后再说", "暂不更新", "暂不升级", "关闭"):
        n = find_exact(nodes, name)
        if n:
            tap(n)
            return True
    return False


def parse_stats(labels_here):
    count = None
    amount = None
    for i, label in enumerate(labels_here):
        if label == "累计价保成功" and i > 0:
            count = labels_here[i - 1]
        if label == "累计价保金额" and i > 0:
            amount = labels_here[i - 1]
    return {"success_count": count, "success_amount": amount}


def is_result_modal(raw, nodes):
    """The result sheet is a UC WebView poplayer with no accessible text;
    the price-center page itself exposes 一键价保/累计价保成功 labels."""
    if "poplayer_inner_view" not in raw:
        return False
    for n in nodes:
        label = n["text"] or n["desc"]
        if "一键价保" in label or "累计价保成功" in label or "累计价保金额" in label:
            return False
    return True


def main():
    dry_run = "--dry-run" in sys.argv
    started = datetime.datetime.now().astimezone()
    result = {
        "platform": "taobao",
        "started_at": started.isoformat(timespec="seconds"),
        "dry_run": dry_run,
        "status": "unknown",
        "message": "",
        "stats_before": {},
        "stats_after": {},
        "screenshot": None,
    }

    def finish(status, message, shot_prefix=None):
        result["status"] = status
        result["message"] = message
        result["finished_at"] = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        if shot_prefix:
            try:
                result["screenshot"] = screenshot(shot_prefix)
            except Exception as e:  # noqa: BLE001
                result["screenshot_error"] = repr(e)
        try:
            shell("input keyevent KEYCODE_HOME", timeout=10)
            shell(f"am force-stop {TB_PKG}", timeout=10)
            shell("input keyevent KEYCODE_SLEEP", timeout=10)
        except Exception:
            pass
        os.makedirs(LOGDIR, exist_ok=True)
        stamp = started.strftime("%Y%m%d-%H%M%S")
        with open(os.path.join(LOGDIR, f"tb-{stamp}.json"), "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        with open(os.path.join(LOGDIR, "tb-latest.json"), "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if status in ("applied", "no_change", "clicked", "cooldown", "dry_run", "login_required", "verification") else 1

    global SCREEN_W, SCREEN_H
    if not ensure_connected():
        return finish("adb_offline", "adb device not connected")
    SCREEN_W, SCREEN_H = get_screen_size()

    shell("input keyevent KEYCODE_WAKEUP")
    shell("wm dismiss-keyguard")
    time.sleep(0.5)
    shell(f"input swipe {SCREEN_W // 2} {int(SCREEN_H * 0.82)} {SCREEN_W // 2} {int(SCREEN_H * 0.25)} 300")
    time.sleep(1.0)
    shell(f"am force-stop {TB_PKG}")
    time.sleep(0.8)
    shell(f"monkey -p {TB_PKG} -c android.intent.category.LAUNCHER 1", timeout=15)

    # 1) Wait for Taobao home (bottom tabs visible), dismiss popups.
    home = None
    deadline = time.time() + 50
    while time.time() < deadline:
        nodes = nodes_now()
        if not nodes:
            time.sleep(1.5)
            continue
        if popup_close(nodes):
            continue
        my_tab = find_exact(nodes, "我的淘宝", pred=lambda n: n["center"][1] > int(SCREEN_H * 0.88))
        if my_tab:
            home = nodes
            break
        time.sleep(1.5)
    if not home:
        return finish("ui_error", "Taobao home not reached", "tb-error-home")

    # 2) 我的淘宝
    my_tab = find_exact(home, "我的淘宝", pred=lambda n: n["center"][1] > int(SCREEN_H * 0.88))
    if not my_tab:
        return finish("ui_error", "我的淘宝 tab not found", "tb-error-my")
    tap(my_tab)
    cust = None
    deadline = time.time() + 25
    while time.time() < deadline:
        nodes = nodes_now()
        if not nodes:
            time.sleep(1.2)
            continue
        if popup_close(nodes):
            continue
        cust = find_exact(nodes, "专属客服")
        if cust:
            break
        time.sleep(1.2)
    if not cust:
        return finish("ui_error", "专属客服 entry not found", "tb-error-cs")

    # 3) 专属客服 -> 官方自助服务
    tap(cust)
    center = None
    deadline = time.time() + 40
    while time.time() < deadline:
        nodes = nodes_now()
        if not nodes:
            time.sleep(1.5)
            continue
        if find_exact(nodes, "价保中心"):
            center = find_exact(nodes, "价保中心")
            break
        if find_sub(nodes, ["登录", "请先登录"]):
            return finish("login_required", "Taobao login required", "tb-login")
        time.sleep(1.5)
    if not center:
        return finish("ui_error", "官方自助服务/价保中心 not reached", "tb-error-selfservice")

    # 4) 价保中心
    tap(center)
    page_nodes = []
    deadline = time.time() + 40
    while time.time() < deadline:
        nodes = nodes_now()
        if not nodes:
            time.sleep(1.5)
            continue
        if find_exact(nodes, "一键价保") or find_sub(nodes, ["累计价保成功"]):
            page_nodes = nodes
            break
        if find_sub(nodes, ["登录", "请先登录", "验证码", "滑块", "安全验证"]):
            return finish("login_required", "Taobao login/verification required", "tb-login")
        time.sleep(1.5)
    if not page_nodes:
        return finish("ui_error", "价保中心 page not loaded", "tb-error-center")

    stats_before = parse_stats(labels(page_nodes))
    result["stats_before"] = stats_before
    cooldown = find_sub(page_nodes, ["一键价保", "后再"], exclude=["累计"])
    if cooldown and ("后" in cooldown["text"] or "重试" in cooldown["text"]) and not find_exact(page_nodes, "一键价保"):
        return finish("cooldown", cooldown["text"], "tb-cooldown")

    button = find_exact(page_nodes, "一键价保", pred=lambda n: n["center"][1] > int(SCREEN_H * 0.70))
    if not button:
        cands = [
            n
            for n in page_nodes
            if "一键价保" in (n["text"] or n["desc"]) and n["center"][1] > int(SCREEN_H * 0.70)
        ]
        button = cands[-1] if cands else None
    if not button:
        return finish("ui_error", "一键价保 button not found", "tb-error-button")
    if dry_run:
        return finish("dry_run", "dry run: stopped before tapping 一键价保", "tb-dry-run")

    tap(button)
    modal = False
    deadline = time.time() + 18
    while time.time() < deadline:
        time.sleep(1.5)
        raw = dump_raw(retries=2, prefer_normal=True)
        if is_result_modal(raw, parse_nodes(raw)):
            modal = True
            break
    if not modal:
        return finish("unknown", "no Taobao result poplayer detected after tap", "tb-result-unknown")

    # Capture the result sheet for the record.
    result_shot = None
    try:
        result_shot = screenshot("tb-result-modal")
    except Exception:
        pass

    # Close the sheet with its 我知道了 button; fall back to the sheet's X.
    # (BACK would close the whole TMS page and land on 淘小蜜 chat.)
    shell(f"input tap {SCREEN_W // 2} {int(SCREEN_H * 0.912)}")
    time.sleep(2)
    raw = dump_raw(retries=2)
    if is_result_modal(raw, parse_nodes(raw)):
        shell(f"input tap {int(SCREEN_W * 0.934)} {int(SCREEN_H * 0.221)}")
        time.sleep(2)
        raw = dump_raw(retries=2)
    if is_result_modal(raw, parse_nodes(raw)):
        return finish("ui_error", "could not close Taobao result sheet", "tb-result-close-failed")

    # Wait for the price-center page to come back and compare counters.
    after_nodes = []
    deadline = time.time() + 25
    while time.time() < deadline:
        nodes = nodes_now()
        if nodes and (find_exact(nodes, "一键价保") or find_sub(nodes, ["累计价保成功"])):
            after_nodes = nodes
            break
        time.sleep(1.5)
    stats_after = parse_stats(labels(after_nodes)) if after_nodes else {}
    result["stats_after"] = stats_after
    if result_shot:
        result["screenshot"] = result_shot

    if stats_before and stats_after and (
        stats_before.get("success_count") != stats_after.get("success_count")
        or stats_before.get("success_amount") != stats_after.get("success_amount")
    ):
        return finish(
            "applied",
            f"一键价保已提交，统计变化: {stats_before} -> {stats_after}",
        )
    if after_nodes:
        return finish(
            "no_change",
            "一键价保已点击，统计未变化（可能当前无差价/无可保订单，详见结果截图）",
        )
    return finish("clicked", "一键价保已点击并关闭结果弹窗，但统计页面未能重新读取")


if __name__ == "__main__":
    sys.exit(main())
