# assets

`mcv_deploy.wav` 为 MCV 彩蛋音频：单声道、22050 Hz、16-bit、约 1.88 秒、83,054 字节，已随仓库提交（体积很小；大于 100MB 的二进制 / 模型 / 音频仍不入库）。
**首次 `mcv init` 正式展开完成**（实际创建骨架文件）后，交互 TTY 且非 JSON / quiet / CI 时由 `mcv` 打印横幅，并启动 detached 子进程同步播放后自动退出（父 CLI 不等待；避免 daemon 线程随短命 CLI 退出导致无声）；重复 init / 普通命令不重播。即使用 `--root` 指向新项目目录，音频仍取自 MCV 基础仓库的 `assets/mcv_deploy.wav`。文件缺失时仅在 Windows 用 `winsound.Beep` 短序列兜底，非 TTY / JSON / CI 一律静默。

环境开关：

- `MCV_EASTER_EGG=0`：关闭横幅 / 音频 / 彩蛋日志；
- `MCV_DEPLOY_AUDIO=1`：强制调度部署音频（仍不阻塞主流程）。
