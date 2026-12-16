# assets

`mcv_deploy.wav` 为本地彩蛋音频，**不进 Git**（大文件 / 非必要二进制）。
缺失时仅在 Windows 交互 TTY 下用 `winsound.Beep` 短序列兜底；非 TTY / JSON / CI 一律静默。

环境开关：

- `MCV_EASTER_EGG=0`：关闭横幅 / 音频 / 彩蛋日志；
- `MCV_DEPLOY_AUDIO=1`：强制调度部署音频（仍不阻塞主流程）。
