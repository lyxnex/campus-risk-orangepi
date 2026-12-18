# Windows 双模态离线交付

适用于使用 Windows x64 作为中心的现场。包内包含桌面 EXE、语音与雷达中心源码、Python 3.11 x64、WebView2、Visual C++ x64 运行库、Python 依赖和 CED-mini。香橙派模型与板端部署使用各自的资产与指南。通用包由现场安装人员配对后交付。

## 供安装人员使用

从 [GitHub Releases](https://github.com/lyxnex/campus-risk-orangepi/releases) 获取 Windows 双模态 ZIP 和同名 `.sha256` 文件。用 PowerShell 的 `Get-FileHash -Algorithm SHA256` 核对后解压。让 Windows 中心和需要接入的香橙派加入现场 tailnet，记录各自实际地址。

在解压目录执行配对工具。示例中的地址仅用于说明，需全部替换成现场实际地址。每组 `--radar` 参数依次为语音设备编号、雷达设备编号和采集点编号。这个选项表示两路在同一监测区域，同时用同一块板的 Tailscale 地址。只有语音的板省略对应的 `--radar`。

```powershell
py -3.11 .\technician_prepare_site.py --center-host 100.64.0.10 `
  --device-id opi5pro-01 --board-ip 100.64.0.11 `
  --device-id opi5pro-02 --board-ip 100.64.0.12 `
  --radar opi5pro-01 orangepi-1 site-1 `
  --radar opi5pro-02 orangepi-2 site-2 `
  --board-output D:\CampusRiskPrivate\BoardPairing
```

语音板端使用输出目录里对应设备的 JSON，并填入麦克风串口。雷达板端使用输出目录 `radar/site-N.token`，按 [雷达板端部署](RADAR_ORANGEPI.md) 安装为对应板的私密凭据，配置该板的 `RADAR_DEVICE_ID`、`RADAR_SITE_ID` 和 Windows 中心的 8766 上报地址。使用方收到的私密交付包包括解压目录生成的 `site/`。板端发放目录与原始记录由安装人员另外保管。通用 Release 仅含示例配置。现场生成的密钥、数据库和录音保留在现场。

## 使用电脑上的 EXE

1. 完整解压已配对的包，双击 `校园风险中心.exe`。缺少环境时，应用优先使用包内安装文件和依赖。
2. 选择有至少 20 GiB 空间的本机磁盘目录，设置网页登录密码，点击“检查并启动中心”，按提示确认 Windows 管理员授权。
3. 网页通过 `http://127.0.0.1:8765/` 统一登录。雷达已配对时由应用启动接收器，上传端口为 8766，8767 独立雷达复核仅在本机监听。首次安装设置的 Windows 入站规则分别限定语音与雷达的已登记板端地址。
4. 以后连接 Tailscale 后双击桌面快捷方式，可以复用正在运行的服务，或重新启动服务。安装目录下的 `data/radar/review.sqlite3` 存储雷达事件；语音事件仍在 `data/events`。日志位于 `logs`。

此预览包的安装入口用于新电脑。已有中心的配置、录音、复核结果及雷达数据库应先备份并由安装人员迁移。旧语音安装和已占用的端口会阻止自动覆盖。完整安装、管理员授权和真实设备上传请在目标电脑现场验收。

## 重新打包

构建电脑需要 Git、64 位 Python 3.11 和 Windows 的 .NET Framework 编译器。下载 [CED-mini 模型附件](https://github.com/lyxnex/campus-risk-orangepi/releases/tag/v0.1.0-migration)，在仓库根目录运行：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\packaging\windows\package.ps1 -OutputDirectory C:\Build\campus-risk-center-windows-bimodal -CedArchive C:\Build\ced-mini-assets.zip
```

脚本获取固定版本的 Microsoft WebView2 SDK 并校验哈希，下载并核验官方离线安装程序，从 Python 包源下载 wheel。也可用 `-OfflineAssets` 指向已有 `installers/`、`wheelhouse/` 和 `OFFLINE_SHA256SUMS.txt` 的备料目录，用 `-WebViewPackage` 指向同版本 SDK 缓存。输出为目录、ZIP 和对应 SHA256 文件。打包只复制仓库追踪的中心源码、例子和指定模型附件，现场配对在解压后另做。
