# MCV 展开语音彩蛋

本目录的 4 个 MP3 来自本地 MisakaNet 项目的语音提示素材（Apache-2.0，见同目录 `LICENSE`）：

| 文件 | 原用途 | MCV 展开清单中的用途 |
| :--- | :--- | :--- |
| `connect-success.mp3` | MisakaNet 加载 lesson 成功 | 仓库就位 / 子代理派遣正常 |
| `pair-success.mp3` | MisakaNet 上报 usage 成功 | 本机环境就绪 / 第一任务门禁通过 |
| `lesson-found.mp3` | MisakaNet 搜索命中 | 系统自检通过 |
| `failure-warning.mp3` | MisakaNet 搜索无结果或错误 | 任一步骤失败 |

来源：`D:\work\MisakaNet-main\docs\assets\voice\`，对应上游仓库
`https://github.com/Ikalus1988/MisakaNet` 的 `docs/assets/voice/` 与 `docs/integrations/mcp-voice-hooks.md`。
上游许可见同目录 `LICENSE`（Apache License 2.0）。

播放方式：`mcv celebrate <step>` 会启动 detached 子进程，用 Windows WPF `MediaPlayer` 播放对应 MP3
（不同平台/环境不支持时静默失败，不影响主流程）。文字彩蛋通过系统通知（Windows Toast）显示。
所有彩蛋只在交互 TTY、非 `--json` / `--quiet` / CI 时出现；`MCV_EASTER_EGG=0` 全关。
