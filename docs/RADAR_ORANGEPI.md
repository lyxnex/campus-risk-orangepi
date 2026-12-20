# 新香橙派雷达部署

适用设备为香橙派 5 Pro、Linux ARM64、IWR6843AOP 60 GHz。原部署使用 15 FPS、CFAR12、TI mmWave SDK 3.6 的 AOP 点云固件。板端以三线程运行两路模型。RadHAR 连续三窗投风险票，XRF55 适配模型一窗投风险票，按五窗结算。两路一致为疑似风险时自动上报，一路投风险票时上报待复核，一致日常留在板端。

## 1. 配置中心和设备身份

使新板和 Windows 中心加入同一现场 Tailscale 网络。登记新板实际的 Tailscale IPv4，现场采集点1用 `orangepi-1` / `site-1`，现场采集点2用 `orangepi-2` / `site-2`。同一编号只分配给该采集点的运行设备，替换设备时更新该项地址。如果旧板仍在使用，保留它的登记与凭据。 [Tailscale 配置](TAILSCALE_CROSS_NETWORK.md)

按[中心配置](CENTER_WINDOWS.md)启动或更新统一中心，保留已有私密配置及历史数据。已有 Windows 离线中心的现场可沿用[离线中心启动入口](WINDOWS_OFFLINE_PACKAGE.md)，现有网页密码仍可使用。

在 Windows PowerShell 的仓库根目录执行以下步骤。中心已经登记设备时，编辑现有 `boards.json`，保留原有设备条目。

```powershell
$data = Join-Path $env:LOCALAPPDATA 'CampusRisk/RadarReview'
New-Item -ItemType Directory -Force $data | Out-Null
if (-not (Test-Path "$data/boards.json")) {
    Copy-Item config/radar-boards.example.json "$data/boards.json"
}
notepad "$data/boards.json"
```

填入实际地址并移除尚未部署的示例条目。替换命令中的中心地址后启动雷达接收器。它会为缺少凭据的登记设备生成独立令牌并沿用现有数据库。Windows 如限制入站，在现场网络放行中心 Tailscale 地址上的 TCP 8766，来源限定到已登记香橙派的地址。

```powershell
$centerIp = '<Windows-Tailscale-IPv4>'
python -u center/radar/radar_review_center.py --ingest-ip $centerIp --boards "$data/boards.json" --data $data
```

统一网页为 [Windows 本机雷达页](http://127.0.0.1:8765/radar)，沿用原有网页登录。雷达接收走 8766。雷达库默认是 `%LOCALAPPDATA%/CampusRisk/RadarReview/review.sqlite3`，同时由统一中心读取。如果统一中心以不同 Windows 账号运行，在其现有配置的 `multimodal.radar_db` 中填写上述 SQLite 的绝对路径。现场点云采集时间与语音关联按设备映射和时间质量配置。样本回放记录会显示「历史回放」，并从跨模态时间关联中排除。

## 2. 安装新香橙派

在 ARM64 板上使用 Python 3.10 或 3.11 环境。先登录板端并确认具有雷达两个串口的读写权限，Linux 下通常由 `dialout` 组提供。向项目组取得雷达模型包 `orangepi_radar_models.zip`，传到香橙派的家目录，进入本仓库根目录。

```bash
sudo apt-get update
sudo apt-get install -y git python3-venv util-linux curl
bash deploy/install_radar_board.sh "$HOME/orangepi_radar_models.zip"
```

模型包内有 `radhar_frames.ts`、`radhar_embedding.ts`、`xrf55_sparse_source.ts`、`live_heads.npz` 和 `live_heads.json`。安装器逐个比对 [模型校验清单](../edge/radar/models.sha256)，通过后打印 `RADAR_MODELS_OK 5 files`。已有旧部署包 `orangepi_dual_radar_live.zip` 的现场也可将旧文件名作为参数，安装器只读取这五个模型文件。Python 依赖、模型及固定版本采集器放到 `~/.local/share/campus-risk-radar/`。有同仓旧环境时可用 `RADAR_STATE_DIR` 指定独立目录。

部署用 RadHAR 编码器由上游发布的预训练分类器转换。XRF55 适配编码器使用项目点云表示训练，风险分类层由项目实采拟合。公开仓库提供源码、固定雷达配置和模型 SHA-256。项目组保留现用模型包，统一向拟部署的设备提供。 [RadHAR 上游](https://github.com/nesl/RadHAR) · [XRF55 上游](https://github.com/airslab2020/XRF55-repo) · [串口采集项目](https://github.com/naive0409/mmWAVE_radar)

安装结束返回 `RADAR_INSTALL_OK`。确认雷达固件正确，且同一串口没有其他采集进程占用。将中心为这台板生成的令牌通过 SSH 安全复制到板端 `~/.config/dual-radar/radar.token`。仅把该设备自己的令牌复制过去。

```bash
mkdir -p -m 700 "$HOME/.config/dual-radar"
chmod 600 "$HOME/.config/dual-radar/radar.token"
CENTER_TAILSCALE_IP='<Windows-Tailscale-IPv4>'
curl -fsS --max-time 5 "http://$CENTER_TAILSCALE_IP:8766/healthz"
```

## 3. 现场验收

从仓库根目录依次执行。第一次先做短时运行检查，日志中的 `missing_frames` 和 `windows_over_2s` 用于检查连续采集与推理积压。

```bash
batch="$(mktemp -d "$HOME/radar-pilot.XXXXXX")"
bash edge/radar/radar_trial.sh "$batch" shadow 90
```

确认摆位后录两段空场和一段站立。每段结束后再执行下一段。每个采集点要使用自己的房间数据。

```bash
bash edge/radar/radar_trial.sh "$batch" empty-cal 30
bash edge/radar/radar_trial.sh "$batch" empty-check 30
bash edge/radar/radar_trial.sh "$batch" stand-check 30
```

把下列变量换成这台板登记的设备和采集点。背景检查通过后，脚本可按配置在 300 秒试运行中上报事件。候选含采集点、UTC 判定时间、两路投票和约 5 秒的点云。没有收到中心确认时，事件留在板端队列等待重传。

```bash
RADAR_DEVICE_ID=orangepi-1 RADAR_SITE_ID=site-1 \
    bash edge/radar/radar_trial.sh "$batch" live 300 \
    "http://$CENTER_TAILSCALE_IP:8766/api/radar/events" \
    "$HOME/.config/dual-radar/radar.token"
```

在统一雷达页确认正确的采集点，播放一条现场候选点云并保存复核。已验证香橙派-2 的历史实采回放、身份校验、模拟候选上传和统一网页复核。全新板的安装后串口、现场实时采集和持续负载需按本节验收。语音部署可独立按[语音新板导入](NEW_BOARD_IMPORT.md)完成。
