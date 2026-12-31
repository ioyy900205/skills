# Skills

可复用的 AI Agent Skill 集合。每个 Skill 独立存放在自己的目录中，入口为 `SKILL.md`，详细原则、脚本和模板由该目录维护。

## Skills

| Skill | 用途 |
| --- | --- |
| [business-xray](business-xray/) | 企业价值穿透分析：纵、横、深、估，从财报事实到护城河、现金流与长期投资价值。 |
| [experiment-briefing](experiment-briefing/) | 将实验结果、项目进展和阶段复盘整理成可追溯的一页汇报。 |
| [notion-to-wiki-weekly](notion-to-wiki-weekly/) | Notion 规范化详录（强制标明更新日期）与 Confluence Wiki 极简周报提炼双端工作流。 |
| [project-orchestrator](project-orchestrator/) | 编排长期研发项目，协调 Agent、远程执行、GitHub、Linear 与 Notion。 |
| [timesheet-autofill](timesheet-autofill/) | 结合 Notion 日志与 Confluence Wiki 周报，自动脱敏填报、分周保存并确认后提交 Web 工时系统。 |
| [update-agent-clis](update-agent-clis/) | 更新 Claude Code、Codex 等 Agent CLI，支持在 macOS 上空闲时升级 Paseo 桌面版。 |
| [intranet-file-placement](intranet-file-placement/) | 通过 44 → 230 → 内网 taskwatch 安全、幂等地放置单个文件并核对结果。 |

## 安装

以 Claude Code 为例：

```bash
git clone https://github.com/ioyy900205/skills.git
cp -r skills/business-xray ~/.claude/skills/
```

需要其他 Skill 时，将 `business-xray` 换成对应目录名即可。仅在某个项目中使用时，可安装到该项目的 `.claude/skills/` 目录。

## 使用

直接描述任务，或明确指定 Skill，例如：

> 使用 business-xray 分析腾讯的长期盈利能力、护城河与当前估值。

具体用法与约束请阅读各目录的 `SKILL.md`；研究依据、资产和执行细节保留在 Skill 内，不在首页重复。
