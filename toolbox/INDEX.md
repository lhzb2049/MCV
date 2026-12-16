# Toolbox Index（只收稳定尺规，不收草稿）

（空。候选级工具须经门禁通过率、复用次数、跨项目达标 + 人工 HITL 才可毕业。）

### 登记格式

每个工具占一个 `## <name>` 小节，只放名称 + 一句话摘要 + 适用场景；
入围候选后必须能用 `full_ref` 回读完整说明，不得只凭一句话调用。

```text
## <name>
- summary: <一句话：做什么、何时用>
- full: <toolbox/<name>/SKILL.md>
- entry: <入口命令/函数>
- support: <依赖/辅助工具，逗号分隔>
- check: <建议门禁/断言，逗号分隔>
- avoid: <常见失败模式，逗号分隔>
```

检索：`mcv retrieve "<需求>" --scope skills`；回读：`mcv retrieve --full <ref>`。
