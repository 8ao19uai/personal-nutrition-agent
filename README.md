# 个性化长期陪伴式减脂 Agent

面向大学生食堂等非标准化饮食场景。用户通过聊天记录照片或文字，通过管理面板查看饮食和营养摄入。长期目标是让系统记住用户常吃的具体菜品，提供在其生活环境里能执行的建议，并跟踪改善目标。

当前在做 **R-01 营养估算对照实验**。同一份食物，A 组由模型直接估算，B 组由模型拆解食材、程序查表换算。现有成果是命令行试跑工具，真实模型效果待四份实物样本验证。

## 先在本地验收

### VS Code

用 VS Code 直接打开 `personal-nutrition-agent` 文件夹，安装 Microsoft 的 Python 和 Python Debugger 扩展。项目使用 Python 3.10 或更高版本的标准库。首次在新的 Linux 环境中检出时，在仓库根目录执行下列命令。

```bash
python3 -m venv .venv
cp -n r01/samples/pilot.template.json r01/samples/pilot.json
```

工作区默认使用 `.venv/bin/python`。左侧「测试」面板可以运行所有离线测试。打开「运行和调试」，选择「R-01 · 本地样本预检」或「R-01 · 全部离线测试」后按 F5。两项配置都在本地执行。

### 终端

在项目根目录使用 Python 3.10 及以上版本。以下命令均只使用标准库，第一条可在没有样本和密钥时运行。

```bash
python3 -m unittest discover -s tests -v
python3 -m r01.run --check
```

测试通过会显示 `OK`。预检会列出缺少的照片和称重数据。新检出项目时，先按 [试跑说明](r01/README.md) 创建本机填写副本。当前验收记录见 [研究日志](RESEARCH.md)。

## 文档导航

| 文档 | 用途 |
| --- | --- |
| [PRODUCT.md](PRODUCT.md) | 产品需求原文，记录目标、业务规则和阶段范围 |
| [AGENTS.md](AGENTS.md) | 项目协作、开发、测试和汇报规则 |
| [DECISIONS.md](DECISIONS.md) | 查阅已确认的项目边界和待确认的技术决策 |
| [ROADMAP.md](ROADMAP.md) | 查看需求状态、阶段进度和验收思路 |
| [ARCHITECTURE.md](ARCHITECTURE.md) | 查看当前实现状态、候选模块边界和数据流 |
| [RESEARCH.md](RESEARCH.md) | 查看研究问题、公开来源、实验计划和结果 |
| [LEARNING.md](LEARNING.md) | 查看知识依赖、当前学习要点和待学习池 |

项目负责人提出产品需求、协作规则并作出关键决策。配套文档、实验程序和离线测试由 AI 辅助完成。后续实物采集和结果复核按实际完成情况记录。
