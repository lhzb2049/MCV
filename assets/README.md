# assets

`mcv_deploy.wav` 为 MCV 彩蛋音频：单声道、22050 Hz、16-bit、约 1.88 秒、83,054 字节，已随仓库提交（体积很小；大于 100MB 的二进制 / 模型 / 音频仍不入库）。
**首次 `mcv init` 正式展开完成**（实际创建骨架文件）后，交互 TTY 且非 JSON / quiet / CI 时由 `mcv` 打印横幅，并启动 detached 子进程同步播放后自动退出（父 CLI 不等待；避免 daemon 线程随短命 CLI 退出导致无声）；重复 init / 普通命令不重播。即使用 `--root` 指向新项目目录，音频仍取自 MCV 基础仓库的 `assets/mcv_deploy.wav`。文件缺失时仅在 Windows 用 `winsound.Beep` 短序列兜底，非 TTY / JSON / CI 一律静默。

`assets/voice/*.mp3` 是 6 步展开清单的语音彩蛋（来自 MisakaNet voice cues，Apache-2.0；来源、映射与许可见 [assets/voice/README.md](voice/README.md)）。`mcv onboarding celebrate <step>` 播放语音并弹出系统通知；`mcv_deploy.wav` 对应 step=unfold。

`assets/checklist.json` 是 6 步展开清单的**唯一事实源**（文字与彩蛋映射）；`assets/play_cue.ps1` / `assets/notify.ps1` 是彩蛋的 PowerShell 助手（Windows 播放与通知）。

环境开关：

- `MCV_EASTER_EGG=0`：关闭横幅 / 音频 / 彩蛋日志；
- `MCV_EGG_FORCE=1`：显式允许 agent / 非 TTY 会话触发语音 + 系统通知（只放宽 TTY / CI；仍尊重 `--quiet` / `--json` 与 `MCV_EASTER_EGG=0`；横幅仍只在真实 TTY 打印）。
