# assets

`mcv_deploy.wav` 为 MCV 彩蛋音频：单声道、22050 Hz、16-bit、约 1.88 秒、83,054 字节，已随仓库提交（体积很小；大于 100MB 的二进制 / 模型 / 音频仍不入库）。
交互 TTY 且非 JSON / quiet / CI 时由 `mcv` 启动横幅后台播放；文件缺失时仅在 Windows 用 `winsound.Beep` 短序列兜底，非 TTY / JSON / CI 一律静默。

环境开关：

- `MCV_EASTER_EGG=0`：关闭横幅 / 音频 / 彩蛋日志；
- `MCV_DEPLOY_AUDIO=1`：强制调度部署音频（仍不阻塞主流程）。
