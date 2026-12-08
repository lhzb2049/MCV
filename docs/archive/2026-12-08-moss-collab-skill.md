# 2026-12-08 整合为 moss-collab skill（复杂协作 / 日常检索）

## 目标与背景

把 MOSS-Lite 整合成 dsh skill：复杂任务时启用多 Agent 协作（委派 / 任务板 / 审查），
日常只用 MisakaNet 教训检索与记忆读写。按 `dsh-skill-adapter` 的约定安装到
`.dsh/skills/<name>/SKILL.md`。

## 做了什么

| 产物 | 位置 | 内容 |
| --- | --- | --- |
| 轻量外部大脑 | `scripts/moss_brain.py`（仓库内，已提交） | `knowledge` / `recall` / `remember` / `stats` / `handoff`，零依赖；支持 `MOSS_MEMORY_DIR`、`MOSS_MEMORY_DB`、`MOSS_HOME` |
| 测试 | `tests/test_smoke.py::TestMossBrain` | 检索隔离（不写仓库 hits）、remember→recall 往返、handoff 写读 |
| skill | `D:/.dsh/skills/moss-collab/SKILL.md` | 模式选择（默认轻 / 复杂重）、轻模式命令、两段式委派流程、Team 映射、质量闸门、反模式 |
| skill 参考 | `D:/.dsh/skills/moss-collab/reference.md` | 命令速查、dsh 工具、报告格式、退出码、真实成本基线、常见问题 |
| 文档 | `README.md`、`docs/DSH_INTEGRATION.md` §3.17、`docs/VERIFY.md` | 外部大脑命令、skill 位置与触发说明 |

说明：`D:/.dsh/skills` 是指向 `.dsh-pack/skills/smoother-deepseek-harness` 的符号链接，
写进该目录即当前 profile 的个人技能目录。

## 证据（真实输出）

- skill 目录被 dsh 发现：会话 skill 目录里出现 `moss-collab`，`skill(name="moss-collab")` 可加载；
- `python scripts/moss_brain.py knowledge "UnicodeDecodeError" --detail`
  命中 `win-subprocess-hidden-decode-error`（applied），含触发/修复/落地路径；
- `recall "系统信息"` 命中 3 条 L4 经验；`stats` 返回 54 条（当时库内数量）；
- `remember` → `recall` 往返在隔离目录实测通过；
- `bash scripts/verify.sh`：201 用例 OK、插件冒烟 51 PASS、文档检查 15 文件、隔离自检通过。

## 未做 / 未验证 / 风险

- skill 本身在用户级目录（不进仓库），没有自动化测试覆盖“skill 触发是否合理”；
- 重模式（委派/任务板）本轮没有重新端到端跑；流程沿用已验证的 §3.13/§3.16；
- reference 里的成本数据来自小样本真实 bench（方差大），只作预算参考；
- skill 依赖仓库绝对路径 `D:/MOSS-Lite`；换机器需改 `MOSS_HOME` 或调整 SKILL.md。

## 下一步与入口

- 入口：`D:/.dsh/skills/moss-collab/SKILL.md`；日常命令 `python scripts/moss_brain.py ...`。
- 验证方式：拿一个真实复杂任务（≥2 步、需审查）走重模式，确认 skill 的触发与预算建议合适；
  再用一个简单问答确认不会误触发重模式。
