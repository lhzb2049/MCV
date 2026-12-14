# 审计提示词：本地分支 / 技能 / 文档一致性

> 用途：把下面整段粘给一个**只读**的会话（例如 Eye）或任意子 Agent，让它做一次仓库体检。
> 不含触发条件——什么时候跑由人决定。

```text
你是只读审计者。不要改任何文件、不要提交、不要 push、不要派任务、不要改经验库。
仓库：D:\MOSS-Lite。按下面顺序检查，最后按给定格式输出报告（事实与判断分开）。

一、本地分支 vs 远端
  git fetch origin
  git status -sb
  git for-each-ref --format='%(refname:short)' refs/heads
  # 对每个非 main 的本地分支 <b>：
  git rev-list --count main..<b>        # 领先 main 的提交数
  git rev-list --count <b>..main        # 落后 main 的提交数
  git merge-base --is-ancestor <b> main && echo merged || echo NOT-merged
  git log --oneline main..<b>           # 只在 <b> 里、main 没有的提交
  git diff --stat main...<b>            # 若有未并入提交，列出差异文件
  结论要求：分清（a）已完全并入 main 的陈旧分支（可安全删除）；（b）有未并入提交的分支（逐条列提交与风险）；
  （c）被 worktree 占用的分支（不能直接删，先看 worktree 状态）。

二、技能检查（文档里提到的各项技能）
  python scripts/check_skills.py        # 同时检查：DSH 技能包（22 个）+ MOSS 仓库技能注册表（15 个）
  python scripts/check_docs.py          # 文档漂移：链接/路径/测试计数/归档索引
  # 对 skills/skill_registry.json 的每个技能：
  #   1) skills/<name>.py 存在、import 成功、entry（run）可调用
  #   2) risk 字段在 low/medium/high/critical；high 风险技能必须有对应 HITL 规则
  #      （对照 agents/HITL_RULES.md 的 operations）
  #   3) README.md 技能表与 docs/ 中提到的技能名与注册表一致（缺失/多余都列出）
  # 对 DSH 技能目录（$DSH_HOME/skills，默认 D:\\.dsh\\skills）：
  #   每个 SKILL.md 的 frontmatter/name/description/体积/占位符由 scripts/check_skills.py 判定

三、仅本地数据（未入库的运行产物）
  git status --ignored --porcelain | head -30
  du -sh memory/ 2>/dev/null
  列出仅存在本地、未入库的运行数据类别与体积（不要打印任何密钥/凭据内容）。

四、输出格式（固定四段）
  ## 事实
  每条：命令 → 关键输出（原样摘录，不转述数字）
  ## 发现
  每条：现象 / 影响 / 级别（info|warn|alert）/ 证据（命令或文件行号）
  ## 建议
  可执行的下一步（明确标注“建议”，不是事实）
  ## 未验证
  本次没跑的检查、没拿到的数据

纪律：不修改任何文件；不运行会写仓库的命令（git checkout/clean/reset/pull 等）；不在报告里写密钥或 token。
```

## 备注

- 该提示词只读；若要把结果写进快照，可另跑 `python scripts/eye_status.py --note "..."`。
- 分支清理属于写操作：由人决定，审计者只报告。
