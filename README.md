# 轻舟（Qingzhou）

极简 Windows 桌面代理客户端，基于 **Mihomo** 内核与纯 Python 标准库后端，开箱即用：
- 一键启停 Mihomo 内核与 Windows 系统代理（退出时自动关闭并还原网络设置）
- 规则 / 全局 / 直连模式切换、策略组节点切换与单节点测速
- 一键导入 Clash / Mihomo YAML 订阅，支持局域网共享与开机自启
- 内置检查更新接口（读取 `latest.json` 并比对版本号）

## 使用说明（普通用户）

1. 前往仓库 **Releases** 页面或官方下载页，下载并安装：
   - **标准安装包（推荐）：** `Qingzhou-Setup-v<版本>.exe`（自动创建桌面/开始菜单快捷方式与卸载入口）
   - **绿色便携包：** `Qingzhou-Windows-x64-v<版本>.zip`（解压后运行 `Qingzhou.exe`）
2. **无需手动下载内核：** 发行包内已内置 `mihomo.exe`，安装打开后直接导入你自己的 YAML 订阅即可使用。
3. 下载后可对比 `SHA256SUMS.txt` 校验文件完整性；Windows 若因未签名提示“已保护你的电脑”，核验校验值后点击「更多信息 → 仍要运行」即可。

## 目录结构

```text
vpn/
├─ app.py                        # 后端主程序（进程管理、系统代理、API 与检查更新）
├─ start.bat                     # 开发模式双击启动
├─ build.bat                     # 一键调用 build_exe.py 本地打包
├─ build_exe.py                  # 目录模式打包脚本（--onedir, 关闭 UPX, 生成校验与清单）
├─ qingzhou.spec                 # PyInstaller 配置文件（相对路径）
├─ install.bat / uninstall.bat   # 开发模式创建/卸载桌面快捷方式
├─ installer/
│  └─ qingzhou.iss               # Inno Setup 简体中文安装向导脚本
├─ website/
│  └─ index.html                 # 静态官网下载页（自动读取 latest.json）
├─ ui/
│  ├─ index.html                 # 客户端控制台界面（含「检查更新」）
│  └─ qingzhou.ico               # 应用图标
├─ core/                         # 运行时内核目录（Git 已忽略，CI 打包时自动拉取）
├─ config/                       # 本地开发配置目录（Git 已忽略，永不打进发行包）
└─ .github/workflows/
   └─ release.yml                # GitHub Actions 自动打包、发版与官网部署工作流
```

## 配置文件位置与环境变量

- **标准安装版：** 自动保存至 `%APPDATA%\Qingzhou`（升级或重装不丢配置）。
- **源码运行 / 绿色便携版：** 如果程序同级目录存在 `config\config.yaml`（或从源码启动），继续使用 `./config`。
- **可选环境变量：**
  - `QINGZHOU_CONFIG_DIR`：自定义配置目录路径
  - `QINGZHOU_UPDATE_URL`：指定 `latest.json` 地址，供客户端「检查更新」使用（也可写入 `user_prefs.json` 的 `update_url` 字段）

## 本地打包

1. 确保本地 `core/mihomo.exe` 存在，双击运行 `build.bat`（或执行 `python build_exe.py`）。
2. 构建产物会输出到 `dist/`：
   - `dist\Qingzhou\Qingzhou.exe`（目录版）
   - `dist\Qingzhou-Windows-x64-v1.4.0.zip`（便携包）
   - `dist\SHA256SUMS.txt` 与 `dist\latest.json`
3. 如需在本地生成标准安装包 `Setup.exe`，先安装 **Inno Setup 6** 并将简体中文语言包 `ChineseSimplified.isl` 放入其 `Languages\` 目录，再运行：

```powershell
& "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" /DAppVersion="1.4.0" installer\qingzhou.iss
```

## GitHub Actions 自动发版

1. 首次使用前，在 GitHub 仓库进入 **Settings → Pages**，将 **Source** 设为 **GitHub Actions**。
2. 每次发版前修改 `app.py` 顶部的 `APP_VERSION`（如 `"1.4.0"`），然后提交并推送标签：

```bash
git add .
git commit -m "release: v1.4.0"
git push
git tag v1.4.0
git push origin v1.4.0
```

工作流会自动下载 `mihomo.exe` 与简体中文语言包，打包标准安装包与便携包，生成 `SHA256SUMS.txt` 和 `latest.json`，发布到 **GitHub Releases**，并将 `website/` 与 `latest.json` 同步部署到 **GitHub Pages**。

## 开源与合规说明

- 轻舟仅分发空客户端工具，不包含或内置任何节点与订阅信息。
- 内置代理核心 **Mihomo** 遵循 **GPL-3.0** 开源协议。
