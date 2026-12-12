# R-01 实物试跑

在项目根目录使用 Python 3.10 或更新版本运行。脚本使用本地营养表和 Python 自带库。

## 填写四份样本

本机直接编辑 `r01/samples/pilot.json`。新检出代码时用下面的命令从[原模板](samples/pilot.template.json)准备本地填写副本和配置。已有文件会自动跳过。

```bash
cp -n r01/samples/pilot.template.json r01/samples/pilot.json
cp -n r01/.env.example r01/.env
chmod 600 r01/.env
```

建议按下表准备。可以替换手边能称量的食物，修改对应的食材名称、做法和简述。

| 编号 | 食物 | 需要你记录的内容 |
| --- | --- | --- |
| 01 | 熟白米饭 | 去碗后的克重，单品的总重和食材克重相同 |
| 02 | 全脂原味酸奶 | 盛出来的克重、包装标签照片和每 100 克标注值 |
| 03 | 生番茄与水煮鸡蛋 | 去壳后的鸡蛋、番茄和实际加入该份的油分别称重，再称总重 |
| 04 | 米饭、烤鸡胸肉和水煮西兰花 | 按熟食装盘状态分别称重，记录入盘油量和整份重量 |

| 要放的内容 | 位置 | 填写方式 |
| --- | --- | --- |
| 一份食物的一张照片 | `r01/samples/photos/` | 默认文件名为 `01.jpg` 到 `04.jpg`。可用 JPG 或 PNG，换名时同步修改 `image`。照片只拍待估算的可食部分，秤、标签、配方留在照片外 |
| 称重和实际配方 | `r01/samples/pilot.json` | `measured_g` 填去掉盘子后的整份可食克重。每项食材的 `grams` 填实际装盘克数 |
| 包装营养标签照片 | `r01/samples/evidence/` | 酸奶默认放 `02-label.jpg`。换名时修改酸奶的 `label.file` |
| 每 100 克的包装营养值 | 酸奶的 `label` 对象 | 中文包装的能量通常用千焦，照填 `energy_kj`，保留 `kcal` 为 `null`。若只标千卡，则填写 `kcal`。蛋白质、脂肪、碳水分别填 `protein_g`、`fat_g`、`carbs_g` |

`null` 是待填写或未知，`0` 表示确实没有。两份复合菜若没加油，油的 `grams` 填 `0`。加了油就填写确实进入整份的克数，油种也按实际修改。称重、食材做法和标签照片可以用 `notes` 补充。若标签按「每份」或「每 100 毫升」标注，先把包装照片留在证据目录，交给我核对换算口径。若整份只有总重量，程序可以评估份量，营养误差需要额外参考证据。

尽量保留两个单品（`single`）及两个复合菜（`mixed`）。`raw` 是生，`cooked` 是熟，`as_is` 是可直接食用的成品或油。默认发给模型的样本内容为 `caption` 和食物照片。描述按日常习惯写，例如“一份鸡肉饭”。称重数字、完整配方和标签留给本地评分。预检能识别部分带数字的单位，照片中的文字需要拍摄时自行避开。

## 本地设置百炼 API Key

1. 在百炼的 **华北2（北京）** 地域创建或取得按量付费 API Key，使用有权调用 Qwen3.7 Flash 的业务空间。[百炼 API Key 官方说明](https://help.aliyun.com/zh/model-studio/get-api-key/)
2. 用 VS Code 打开项目下的 `r01/.env`，在 `DASHSCOPE_API_KEY=` 等号后粘贴完整 Key。保存即可。此文件已加入 Git 忽略规则。
3. 默认接入地址用北京共享域名。若控制台给你的是北京业务空间专属地址，把相应的 OpenAI 兼容 Base URL 填在 `DASHSCOPE_BASE_URL=` 后面。代码会自行追加 `/chat/completions`。[百炼接入地址](https://help.aliyun.com/zh/model-studio/base-url)

## 本地检查与实际试跑

在项目根目录运行：

```bash
python3 -m r01.run --check
```

预检检查照片文件名、文件头和重复内容，列出未填的必要字段及每份参考证据类型。它只显示 Key 是否已配置，不请求百炼。看到「四份样本通过本地检查」时，还要看上一行是否有缺项提醒。只有总重的样本可以评估份量，对热量配对数没有贡献。

默认使用图片加描述。若想测试模型在没有菜名提示时的表现，在预检和实际命令末尾都加 `--image-only`。这个选项会让两组忽略 `caption`。每批选择一种输入方式即可。

四份样本准备好并确认可以试跑后，实际命令使用 `python3 -m r01.run --run`。脚本会提交两轮照片输入，最多 8 次计划请求及 2 次必要重试。每次请求及结果会记录到新的 `r01/results/pilot-*.json`。模型回复、配对误差、用量、失败原因、估算范围和成分表版本都在同一报告中。

## 看一次报告

1. 看 `status` 和 `summary`。每组的 `complete_rate` 是给出四项营养结果的比例。请求失败、食材缺失和未运行会分别记录。实际账单以平台为准，`estimated_cny` 是按返回用量估算的短请求费用。
2. 看 `nutrition_pairs` 中有哪几份可以比较，再到 `paired_metrics_by_reference` 按证据来源查误差和范围覆盖。按单品或复合菜查 `paired_metrics_by_kind`。
3. 看 `cases` 里的单份记录。B 的 `weight_check` 记录食材合计与整份估重之间的差值，`matched` 列出条目和近似假设，`missing` 解释缺项。详细判读见[研究日志](../RESEARCH.md)。

## 数据来源与报告口径

本地小表保留 USDA FoodData Central SR Legacy 2018-04 的 FDC 食材 ID、名称、四项每百克营养值、版本及实际下载文件的 SHA-256。当前使用公开衍生 CSV 中的 SR Legacy 行，保留上游条目链接。米饭用具体的熟白米饭条目，准备其它食物时可先按 [本地条目与别名](data/sr_legacy_pilot.json) 选择。[USDA 数据](https://fdc.nal.usda.gov/download-datasets/) · [CSV 实际下载来源](https://github.com/DavidArthur2/food-nutrition-dataset)

报告分别标注 `package_label`（独立包装标签）、`shared_sr_legacy`（称重配合同一成分表计算）和 `weighed_only`（只有重量证据）。同源成分参考主要用来检查份量和拆解。B 组遇到未知食材、状态或克数时保留小计和原因，整份营养误差留空。
