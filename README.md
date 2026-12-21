# Android PriceGuard

用一台 Android 手机，通过 ADB + UI 自动化，在**本人账号**上执行京东、淘宝的每日「一键价保」。

> **重要：使用前请先阅读 [DISCLAIMER.md](DISCLAIMER.md)（免责声明）。**
> 本项目与京东、淘宝/天猫、一加等公司没有任何关联，也未获得其授权；自动化操作可能违反平台用户协议并带来账号风险，使用即表示你理解并自行承担全部后果。

## 功能

- 京东：`我的 → 客户服务 → 价格保护 → 一键价保`
- 淘宝：`我的淘宝 → 专属客服 → 官方自助服务 → 价保中心 → 一键价保`
- 自动处理首页弹窗、页面跳转、结果弹窗，保存 JSON 日志和结果截图
- 支持 `--dry-run`：只导航到价保页面，不点击提交
- 单脚本运行，也提供 `run_priceguard.py` 顺序执行两个平台
- 仅使用 Python 标准库；通过 ADB 操作，无需 root，无需修改系统

## 环境要求

- Python 3.9+
- Android platform-tools（`adb`）
- 一台用于自动化的 Android 手机，已安装并登录京东、淘宝 App
- 已开启 USB 调试或无线调试，电脑能通过 `adb devices` 看到设备
- 建议使用闲置手机：保持充电和联网；屏幕不设安全锁（或可滑动解锁），脚本会尝试唤醒并上滑解锁

测试环境：OnePlus 8 Pro（Android 11 / Hydrogen OS）、京东 16.2.85、淘宝 10.70.10。其他机型/版本可能需要调整，App 改版后 UI 自动化可能失效。

## 快速开始

```bash
git clone https://github.com/<your-account>/android-priceguard.git
cd android-priceguard

# 可选：指定 adb 路径（不设置时依次尝试 PATH 中的 adb、~/tools/platform-tools/adb）
export ADB_BIN=/path/to/adb

# 可选：指定设备序列号；多设备时建议设置（USB 序列号或 IP:端口）
export ANDROID_SERIAL=192.168.1.100:5555

# 先干跑，确认能打开价保页面，不会点击提交
python3 jd_priceguard.py --dry-run
python3 tb_priceguard.py --dry-run

# 正式执行一次
python3 jd_priceguard.py
python3 tb_priceguard.py

# 或顺序执行两家
python3 run_priceguard.py
```

### 设备连接说明

- 未设置 `ANDROID_SERIAL` 时，脚本会自动选择 `adb devices` 中第一个在线设备；如果没有设备，会尝试通过 `adb mdns services` 发现无线调试服务并 `adb connect`。
- 手机重启后，无线调试通常需要手动重新打开，端口也可能变化；重新开启后脚本可自动重连。
- 如果手机设置了锁屏密码，自动化无法解锁，请使用无安全锁的专用设备，或自行改造解锁步骤。

## 定时执行

用你喜欢的调度器（cron、systemd timer、DSH 等）定时运行：

```bash
# crontab 示例：每天 07:00、19:00
0 7,19 * * * /usr/bin/python3 /path/to/android-priceguard/run_priceguard.py >> /path/to/android-priceguard/logs/cron.log 2>&1
```

建议加锁避免重叠运行，例如：

```bash
0 7,19 * * * /usr/bin/flock -n /path/to/android-priceguard/.run.lock /usr/bin/python3 /path/to/android-priceguard/run_priceguard.py >> /path/to/android-priceguard/logs/cron.log 2>&1
```

## 输出与状态

运行日志和截图保存在 `logs/`（已在 `.gitignore` 中排除）：

- `jd-latest.json`、`tb-latest.json`：最近一次结果
- `runner-latest.json`：组合运行结果
- `*.png`：结果弹窗截图

常见 `status`：

| status | 含义 |
|---|---|
| `applied` | 检测到价保申请提交/成功（以平台实际结果为准） |
| `no_diff` | 京东：当前无差价 |
| `no_change` | 淘宝：已点击并关闭结果弹窗，累计统计未变化（通常为无差价/无可保订单，见截图） |
| `clicked` | 淘宝：已点击并关闭弹窗，但未能重新读取统计 |
| `cooldown` | 京东处于 10 分钟冷却期，本次未点击 |
| `dry_run` | 干跑，未点击 |
| `login_required` / `verification` | 需要登录或遇到验证码/滑块，脚本停止，不绕过 |
| `ui_error` | 页面未按预期出现（App 改版/弹窗/网络等） |
| `adb_offline` | 找不到 ADB 设备 |

## 已知限制

- **淘宝结果弹窗**：结果面板是 UC WebView，`uiautomator` 读不到其中的文字。脚本会检测弹层、截图，并用「我知道了」按钮的坐标关闭，再对比累计价保统计。按钮坐标按屏幕尺寸比例计算，但 App 改版后可能需要调整。
- **京东冷却**：点击一次后约 10 分钟内不能再次使用「一键价保」，脚本会识别冷却提示并跳过。
- **登录与风控**：账号未登录、出现验证码/滑块/风控页面时，脚本会停止并记录 `login_required` / `verification`，不会尝试绕过。
- **UI 自动化天然脆弱**：App 更新、弹窗样式变化、系统差异都可能导致失败；失败时查看 `logs/` 下的截图。
- **隐私**：日志和截图可能包含订单号、商品名等个人信息，请只在本地保存，不要提交到 Git 或公开分享。
- **不保证结果**：脚本只负责触发平台的「一键价保」入口，是否成功、退差金额等完全以平台判断为准。

## 省电建议（专用机）

- 关闭 **设置 → 显示 → 息屏显示（AOD）**，避免熄屏后持续点亮屏幕和持有 Doze 锁。
- 有分辨率/刷新率选项的机型，设为 **FHD+ / 60Hz**（如 OnePlus 8 Pro：设置 → 显示 → 专业设置），可明显降低显示与 GPU 功耗。
- 关闭自动亮度并固定在较低亮度（自动化不依赖亮度）；把窗口/过渡/动画时长设为 0；关闭触感反馈、双击亮屏与通知亮屏。
- 可按需关闭蓝牙、定位、自动旋转；开启系统省电模式。
- 手机只靠 Wi-Fi 联 ADB 时，可关闭移动数据（保留移动网络仍可收发短信验证码、接打电话）。
- 本脚本每次结束都会强制停止京东/淘宝并让屏幕休眠；手动测试后也建议不要把它们常驻后台。
- 专用机保持插电（可用充电器，或 USB 接电脑/服务器供电；无线调试下 USB 数据不稳定也不影响充电）。
- 不建议开启自动同步、定位常驻或长期挂着未关闭的商店/视频 App。

## 免责声明

请阅读 [DISCLAIMER.md](DISCLAIMER.md)。简而言之：

- 非官方项目，与京东、淘宝/天猫及其关联公司无任何关系，未获授权；
- 仅限本人账号、个人学习与日常使用，禁止批量、商业、黑产、他人账号、绕过验证码/风控；
- 自动化可能违反平台协议并导致账号风险，作者不承担任何责任；
- 软件按“现状”提供，不保证可用性、成功率或任何收益，不承担任何直接或间接损失。

## License

MIT，见 [LICENSE](LICENSE)。
