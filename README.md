# 香橙派校园风险检测

本仓库提供香橙派 5 Pro 上的语音检测和毫米波雷达监测，以及 Windows 统一复核网页。语音使用 ESP32S3 麦克风，雷达使用 IWR6843AOP。两路可独立部署，上传的候选由中心人员复核。每个现场配置自己的 Tailscale 网络、设备凭据和数据目录。


## 语音检测流程

ESP32S3 USB 采音 → SenseVoice 转写与情绪 → RBT3 语义、脏话词表、愤怒指示三支路初筛 → 微调 Qwen3.5-2B Q8_0 复核 → 风险候选上传中心 → 网页人工复核。初筛要求加权分达到 0.610；未判愤怒且命中脏话时，RBT3 语义分还须达到 0.95。

### 语音运行原理图

```mermaid
flowchart LR
    A["麦克风 + ESP USB 固件"] --> B["香橙派持续监听<br/>VAD 触发并保存 WAV"]
    B --> C["SenseVoice：语音转文字<br/>同时给出情绪标签"]
    C --> D["RBT3<br/>文字语义风险分 0～1"]
    C --> E["本地脏话词表<br/>完整词或片段匹配<br/>取最高关键词分 0～1"]
    C --> F["愤怒指示<br/>识别为愤怒＝1，否则＝0"]
    D --> G["门控分＝0.60×RBT3<br/>＋0.20×关键词<br/>＋0.20×愤怒"]
    E --> G
    F --> G
    G -->|"低于 0.610"| H["跳过 Qwen<br/>结果留在板端"]
    G -->|"达到 0.610"| M{"未判愤怒且命中脏话时<br/>RBT3 语义分须达到 0.95"}
    M -->|"通过"| I["微调 Qwen3.5-2B Q8<br/>复核是否为风险内容"]
    M -->|"未通过"| H
    I -->|"否"| H
    I -->|"是"| J["打包候选事件与录音"]
    J --> K["通过 Tailscale<br/>上传到中心电脑"]
    K --> L["中心网页展示<br/>由人试听和复核"]
    classDef source fill:#eaf3ff,stroke:#477db3,color:#18324d
    classDef branch fill:#edf7f2,stroke:#579375,color:#183d2a
    classDef gate fill:#fff2d9,stroke:#c28a29,color:#573c12
    classDef output fill:#f2edff,stroke:#8067b3,color:#30234d
    class A,B,C source
    class D,E,F branch
    class G,I,M gate
    class H,J,K,L output
```

关键词支路是固定本地词表，不需另下载模型；完整词和片段分别计分，重复命中只取最高分。愤怒指示来自 SenseVoice 的情绪标签。旧融合分保留作诊断，不决定这套规则是否进入 Qwen。

当前硬件验证对象为香橙派 5 Pro 8 GB、Linux ARM64 / Ubuntu 22.04 / RK3588、同型号 XMOS+ESP32S3 麦克风。采音连接 ESP 的 USB，固件协议 RUSBAUT2。第二支麦克风已完成固件和现场讲话采集；新增麦克风仍需单独确认身份、刷写并绑定本机串口。

## 雷达监测与新板部署

IWR6843AOP 以 15 FPS 采集点云，香橙派并行运行 XRF55 适配模型与 RadHAR。两路均判断疑似风险时上报候选，一路判断疑似风险时上报待复核，两路均判断日常时结果留在板端。中心记录采集点、板端判定时间和点云证据。

### 雷达运行原理图

```mermaid
flowchart LR
    A["IWR6843AOP<br/>15 FPS 采集点云"] --> B["香橙派<br/>背景校验与人体存在判断"]
    B -->|"有人窗口"| C["每 30 帧评分一次<br/>约 2 秒一次"]
    C --> D["RadHAR<br/>连续 3 窗达到 0.50，投风险票"]
    C --> E["XRF55 适配模型<br/>任一窗达到 0.50，投风险票"]
    D --> F["按 5 个评分窗口分组结算"]
    E --> F
    F -->|"两路均投风险票"| G["一致 · 疑似风险<br/>达成一致即上报"]
    F -->|"仅一路投风险票"| H["分歧 · 待复核<br/>结算时上报"]
    F -->|"完整有人组均未投风险票"| I["一致日常<br/>结果留在板端"]
    G --> J["通过 Tailscale 上传候选<br/>采集点、判定时间与约 5 秒点云"]
    H --> J
    J --> K["Windows 统一复核页<br/>查看点云并保存人工结论"]
    classDef source fill:#eaf3ff,stroke:#477db3,color:#18324d
    classDef branch fill:#e6f4fb,stroke:#2c78a3,color:#17374d
    classDef gate fill:#fff2d9,stroke:#c28a29,color:#573c12
    classDef output fill:#f2edff,stroke:#8460a9,color:#30234d
    class A,B,C source
    class D,E branch
    class F gate
    class G,H,I,J,K output
```

### 新香橙派安装

1. 直接克隆仓库的 `main` 分支，在香橙派上进入仓库根目录。
2. 向项目组取得雷达模型包 `orangepi_radar_models.zip`，复制到新板后执行下列命令。GitHub 提供源码和模型校验清单，模型包单独交付。安装脚本会创建独立 Python 环境、安装固定版本采集器，并核验导入的模型。
3. 按[新香橙派雷达部署指南](docs/RADAR_ORANGEPI.md)登记设备、采集点与凭据，完成串口、空场、站立和候选上报验收。现场采集点1使用 `orangepi-1` / `site-1`，现场采集点2使用 `orangepi-2` / `site-2`。

```bash
bash deploy/install_radar_board.sh "$HOME/orangepi_radar_models.zip"
```

中心人员通过同一网页登录，在「语音检测」和「雷达监测」之间切换。[雷达复核页](http://127.0.0.1:8765/radar)可查看证据并保存人工结论。历史回放事件带专门标记，与现场语音事件的关联仅使用满足条件的现场记录。

## Windows 双模态中心

在新 Windows x64 电脑部署时，从 [Windows 双模态离线包](https://github.com/lyxnex/campus-risk-orangepi/releases/tag/v0.2.0-windows-bimodal-preview)下载 ZIP 和校验文件。安装人员按 [离线部署与重新打包](docs/WINDOWS_OFFLINE_PACKAGE.md)完成现场配对。使用者解压后双击 `校园风险中心.exe`，按提示选择数据存储位置并设置网页登录密码。

## 语音与中心部署

1. 克隆仓库。语音和中心模型的三份附件见 [v0.1.0-migration Release](https://github.com/lyxnex/campus-risk-orangepi/releases/tag/v0.1.0-migration)。
2. 先按 [跨局域网 Tailscale 配置](docs/TAILSCALE_CROSS_NETWORK.md)让 Windows 中心和每块板加入同一现场 tailnet；若板端使用北邮校园网，先看 [校园网接入](docs/CAMPUS_NETWORK.md)。
3. 在新 Windows 电脑按 [离线部署](docs/WINDOWS_OFFLINE_PACKAGE.md)安装中心，也可按 [中心与网页配置](docs/CENTER_WINDOWS.md)手动部署。
4. 如需新增同型号麦克风，按 [固件与连接](docs/MIC_FIRMWARE.md)验证设备身份并配置 RUSBAUT2；已配置好的麦克风无需重刷。
5. 每块香橙派按 [新板导入步骤](docs/NEW_BOARD_IMPORT.md)下载两份板端附件、核对哈希、绑定自己的麦克风和配对文件、安装 systemd 服务。
6. 按 [开发说明](docs/DEVELOPMENT.md)继续添加功能；[逐文件说明](docs/FILE_MAP.md)可定位入口和依赖。
7. 安装完成后按 [日常开机与故障恢复](docs/DAILY_STARTUP.md)检查中心、Tailscale、麦克风和板端服务。

香橙派部署需要对应的系统镜像、可用的 Ubuntu 软件源、设备网络地址与现场独立凭据。现场 token、密码、Tailscale 身份和原始录音由现场保管。
**代码请取 `main` 分支；`v0.1.0-migration` 页面用于取得模型附件。**该预发行版的自动源码 ZIP 对应较早的标签，不含后来补齐的中心/固件文档。
克隆后可先运行 `py -3.11 .\tools\verify_repository.py`（Windows）或 `python3 tools/verify_repository.py`（Linux），核对运行源码与随仓库发布的固件文件。

## 目录

```text
edge/campus_risk_deploy/  板端采音、推理、门控和上传源码
edge/radar/              雷达板端推理、配置模板和模型校验清单
center/                  当前网页、接收端与本地密码设置工具
center/radar/            Windows 雷达接收与独立复核服务
firmware/                ESP32S3 固件源码、四段已验证镜像、刷写工具与清单
config/                  无实际令牌、地址和麦克风身份的配置示例
deploy/                  systemd、Windows 中心启动/自启和受限防火墙脚本
packaging/windows/        Windows 桌面程序源码、离线打包及现场配对工具
deploy/install_radar_board.sh  新香橙派雷达依赖和模型安装
双击打开中心网页.bat   Windows 中心首次安装后的日常双击入口
tools/export_running_board.py  在旧板只读导出当前源码、依赖清单、模型校验信息
tools/package_board_assets.py  按已导出清单打包非 Qwen 模型与 ARM runtime，不复制录音或 Q8
tools/verify_assets.py   新板导入后逐文件核对 13 项模型与 runtime
tools/verify_repository.py 克隆后核对源码镜像与 ESP 固件
docs/MIGRATION.md        新板迁移的完整步骤和验收边界
docs/NEW_BOARD_IMPORT.md 同镜像新板的具体导入命令与独立配置步骤
docs/RADAR_ORANGEPI.md   新香橙派雷达配置、上报和现场验收
docs/DAILY_STARTUP.md    已部署设备每次开机的检查与故障恢复
docs/GITHUB_UPLOAD.md    GitHub 提交范围和大文件方案
docs/CENTER_WINDOWS.md   新 Windows 电脑上的中心与网页配置
docs/TAILSCALE_CROSS_NETWORK.md 跨局域网 Tailscale 注册、换账号与配对
docs/CAMPUS_NETWORK.md 北邮校园网 Portal 接入与可选重认证
docs/MIC_FIRMWARE.md     新麦克风固件和 ESP USB 连接
docs/FILE_MAP.md         每个仓库文件的职责
docs/DEVELOPMENT.md      后续开发入口与验证方法
requirements/README.md   旧板实际依赖导出位置及安装限制
requirements/edge.lock.txt 旧板 Python 3.10.12 环境的包版本快照
requirements/center-ced.txt Windows 中心 CED-mini 直接依赖
assets.lock.json          旧板 13 项模型、tokenizer、ARM runtime 资产的大小和 SHA256
release_assets.json       模型 Release 三个附件的大小和 SHA256
model_manifests/ced-mini.json 中心 CED-mini 模型附件与内部文件校验
docs/board-snapshot.json  旧板只读导出的源码哈希、平台和 runtime 动态库信息
source_manifest.json     当前整理源码的 SHA256 和已核验版本
```

`capture/auto_inference.py` 包含被新引擎继承的方法，尽管仍有旧模型相关类定义，也不能删除。当前服务使用 `with_macbert=false`，不加载旧 MacBERT。

## 语音新板所需资产

`git clone` 只能得到程序。还需要下载模型及 ARM runtime、重建匹配的 Python 环境、导入本现场的私密配对配置、绑定实际 ESP USB 串口并安装 systemd 服务。详见 [新板导入命令](docs/NEW_BOARD_IMPORT.md)和[迁移验收步骤](docs/MIGRATION.md)。

模型与 runtime 已放入[私人预发行版 v0.1.0-migration](https://github.com/lyxnex/campus-risk-orangepi/releases/tag/v0.1.0-migration)：板端非 Qwen 资产、当前 Q8 GGUF、中心 CED-mini 共三个附件。大小和 SHA256 见 `release_assets.json`；不能把 1.9 GB GGUF 直接普通 Git 提交。当前 Q8：

- 文件：`qwen35_2b_finetuned-Q8_0.gguf`
- 字节数：`2012012128`
- SHA256：`415e7a97c4b68ab42e6494d4c17bef887217632e644a206ee61408f2e0bcca98`
- llama.cpp commit：`aa75ff3239f9cc675b081697deda9e1b112345c6`

保留 2 线程、2048 上下文和已有温度/内存保护。部署时按当前配置示例设置三支路权重和 0.610 门槛；修改模型、词表或门槛后应另行评估。

## 数据和凭据

正式 `deployment_config.json`、中心上传令牌、网页密码哈希、Tailscale 状态、SSH 身份、历史录音、待传包和 `.venv` 均不提交 Git。示例文件不能原样作为生产配对文件使用。

每台新设备需独立设备编号、实际麦克风串口和新状态目录；不要克隆旧板的身份和录音队列。新现场使用新的中心配对凭据。

正式部署中 Windows 中心与多台香橙派可以位于不同局域网，项目通信使用同一现场 tailnet 内的 Tailscale 地址。中心地址和各板地址需在现场读取后填入私密配置及防火墙；人员使用各自获授权的账号，不沿用项目作者的 Tailscale 登录身份。

## CED-mini 辅助模型

CED-mini 保留在中心电脑上，源码为 `center/capture/ced_observer.py`，资产校验清单为 `model_manifests/ced-mini.json`，中心直接依赖版本为 `requirements/center-ced.txt`。Windows 双模态离线包已包含该模型；手动部署时从模型 Release 下载 `ced-mini-assets.zip` 并按清单校验。

CED 对收到的风险候选录音补算 Speech、Music、Shout 等声学事件分数，用于人工复核辅助，不参与板端三支路门控或 Qwen 判定。CED 部署在中心电脑上，无需在香橙派加载。

模型 ONNX 大小为 10,890,069 字节，SHA256 为 `2a86374dbe1fa03e96b0acf6a02618ac71852d12aa3d72a030b062ff1e5c5434`。附件四份模型文件均按清单核验。`tools/install_ced_assets.py` 将其放到 `assets/orangepi_ced/ced-mini`；新现场配置放在 `private/center_config.json` 时，生成器会正确写入相对模型路径。

中心离线包附带 Windows x64 Python 3.11 对应的 numpy 和 onnxruntime。ARM64 板端依赖见 [新板导入步骤](docs/NEW_BOARD_IMPORT.md)。
