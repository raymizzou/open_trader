# pr-reviewer 评估题

本目录存放 [agent_harness](https://github.com/raymizzou/agent_harness) 中 `pr-reviewer` Skill 的评估题。它用来比较两组评审：现行评审流程（对照组），以及现行流程加载该 Skill（对比组）。考试脚本在 agent_harness 仓库；本目录只放题目、答案和对照组的定义。

| 文件 | 内容 |
| --- | --- |
| `cases/<题号>/case.yaml` | 仓库、base 与 head 的完整 SHA、题型 |
| `cases/<题号>/brief.md` | 交给评审员的任务单，两组相同 |
| `cases/<题号>/answer.yaml` | 必须抓到、不该报、不计分三类 |
| `process-files.txt` | 现行评审流程的文件，每行一个路径 |
| `review-prompt.md` | 现行流程给评审员的指示，两组相同 |

规则：

- 只给有定论的项目计分。没有定论的项目列为“不计分”。
- 答案依据业务事实和人的判断，不以被考 Skill 自己的规则为依据。
- 题目的 head 通常早于现行流程。考试时，`process-files.txt` 所列文件取自本目录所在的提交，覆盖到 head 上，两组相同。
- 评审员不能看到答案。考试在新建的空仓库中进行，只拉取 base 与 head 两个提交，并断网运行。
