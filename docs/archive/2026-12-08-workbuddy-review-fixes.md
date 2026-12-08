# 2026-12-08 WorkBuddy 评审整改（真实模型 / 验证副作用 / 文档计数）

## 目标与背景

用户用 WorkBuddy 对 MOSS-Lite 工作区做了一次评审（分享页 `查看并评价工作区`）。
评审结论：工程纪律强，但 ①真实模型路径缺验证 ②`verify.sh` 声称零副作用与实际不符
③文档计数有盲区 ④结构偏重。本轮按优先级处理前三条。

## 做了什么

| 变更 | 文件 | 行为 |
| --- | --- | --- |
| 真实模型零依赖化 | `adapters/llm_adapter.py`、`requirements.txt` | `DeepSeekAdapter` 改为标准库 `urllib` 直连 OpenAI 兼容端点；不再需要 `openai` SDK；错误信息不含 Key |
| 契约测试 | `tests/test_smoke.py`、`docs/VERIFY.md` | 本地假 HTTP 服务测试往返/usage/缓存/401/缺 Key（不联网） |
| verify 副作用 | `core/dsh_bridge.py`、`core/delegation.py` | 委派会话目录跟随 `settings.paths.memory`；`ledger_dir()` 支持指定目录；桥的测试不再写真实 `memory/delegation` |
| 文档计数盲区 | `scripts/check_docs.py` | 新增「N 个主测试」校验（与总数区分）；支持 `N+` 写法；把 `AGENTS.md` 纳入检查 |
| 计数修正 | `README.md`、`AGENTS.md`、`docs/VERIFY.md` | 主测试 152→182，总用例 →191；验证章节补 adapter 行 |

## 证据（真实命令输出）

- 真实 `provider=openai`（用户提供的 Key，仅经环境变量传入，未落盘）：
  `provider=openai steps=2 llm_calls=6 elapsed=8.36s`
  `usage: prompt=12104 completion=1050 cache_hit=5632 cache_rate=0.465`，审查 pass，经验 id=49。
- `bash scripts/verify.sh`：`Ran 191 tests ... OK`；插件冒烟全过；文档检查
  `13 个文件，测试数量 191，主测试 182`。
- 副作用复核：verify 前后 `memory/` 文件数差值为 **0**（修复前每次多 4 个委派会话文件）。
- 文档盲区复核：修复前 README 的主测试计数是 152、AGENTS 写「162+ 用例」
  （实际分别为 182 与 191），`check_docs.py` 均未抓到；现已纳入规则。

## 未做 / 未验证 / 风险

- 未处理评审第 ④ 条：`core/main.py`/`core/dsh_bridge.py` 巨型 `main()`、测试单文件过大、
  缺 LICENSE/lint 配置——属于结构重构，需单独排期。
- `openai` 真实调用只验证了 1 次系统信息任务；未验证长上下文、限流重试、非 200 以外的
  协议错误细节。
- 用户 Key 已在对话中明文出现，建议轮换；本项目不保存任何 Key。
- WorkBuddy 分享页的会话可能包含其自身工作区数据，本轮只读取其评审结论，未修改该会话。

## 下一步与入口

- 入口：`python -m core.main --provider openai "..."`（设 `MOSS_API_KEY`）。
- 建议：先轮换 Key；再审 ④ 的结构项（拆 `main()`、拆测试文件、加 ruff 配置）。
