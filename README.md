# Mini Mihomo 极简代理客户端

零第三方依赖（仅需 Python 3.8+），基于 Mihomo 内核的桌面代理控制工具，支持：
- 一键启动 / 停止 Mihomo 内核
- 一键开关 Windows 系统代理（即时生效，退出时自动关闭还原）
- 规则 / 全局 / 直连模式切换
- 策略组节点一键切换与单节点测速
- 一键导入 Clash / Mihomo YAML 订阅

## 目录结构
```
vpn/
├─ app.py               # 纯 Python 标准库后端（进程管理 + 系统代理 + API 转发）
├─ start.bat            # Windows 双击启动脚本
├─ ui/
│  └─ index.html        # 单页控制台界面
├─ core/
│  └─ mihomo.exe        # 需自行下载放入（见下方步骤 1）
└─ config/
   └─ config.yaml       # 默认配置 / 订阅保存位置
```

## 快速使用（3 步）
1. 前往 Mihomo 官方 GitHub Releases 下载 Windows 版（如 `mihomo-windows-amd64-xxx.zip`），解压后重命名为 `mihomo.exe`，放到 `core/` 目录下。
2. 将你的 Clash / Mihomo 配置文件保存为 `config/config.yaml`（或在启动后的网页里直接粘贴订阅链接点击「导入订阅」）。
3. 双击 `start.bat`，浏览器会自动打开本地控制台 `127.0.0.1:8765`。先点「启动内核」，再点「系统代理」即可使用。

> 提示：关闭黑框控制台窗口时，程序会自动停止 `mihomo.exe` 并关闭 Windows 系统代理，避免出现“关掉软件后上不了网”的情况。
