---
name: packaging-model-to-cad
description: 在豆包工作中用 CAXA ICS 或 STEP/STP 生成包装打样 DWG/DXF，支持改稿、重发、设置题签和生成按件的机用刀压路径。
---

# 豆包工作出包装打样图

在含 `scripts`、`examples` 的技能根目录执行。豆包专包解压后即为该目录。只有宿主成功附回用户可领取的文件，才算完成交付。

| 本次请求 | 处理方式 |
| --- | --- |
| 仅安装或看样 | 安装或更新按宿主注册技能。看样直接回传预制的 `examples/fixture.dwg` 或 `.dxf`，说明这是随包样图。无需准备出图环境。 |
| 调整题签、修旧图字体 | “以后使用”在后续绘图的同一执行账户运行 `python scripts/draw.py title-profile --set 制图人 张工`。“仅本单”用该单 `title_values`。旧图双击可见中文的，可用 AutoCAD 的 `SCRIPT` 运行随包 `scripts/repair-sheet-fonts.scr` 并另存。 |
| 重发刚生成的图 | 在原任务目录用 `python scripts/draw.py verify-delivery "<对应STEP>" "<原作业单>" "<已有CAD>"`。成功即附回返回的 `drawing`。无需装库或重画。报告过旧、文件被手改或版本不符时辨明用户要的稿件。 |
| 修改上一版 | 保留手改稿和已确认工艺，以用户选定的版次为准。沿用同版 STEP，复制原作业单，只改所指字段，再出一版。 |

## 发送本次模型并领取 CAD

1. 取得原始附件，核对任务实际执行命令的位置。STEP/STP 默认出 DXF，云电脑和本地电脑均可。原生 ICS 在有 CAXA 3D 的授权 Windows 读取，DWG 由 AutoCAD Core Console 或 ODA 写出。云端只有 ICS 时，说明可切至上述本地环境或从 CAXA 导出 STEP 再上传。用户已指定 DWG 时先取得同意才改交 DXF。文件后缀、OLE 文件头或缩略图不能确定材料。
2. 真实制图前运行 `python scripts/runtime.py status` 核对所需组件。有指定的 `--acad` 或 `--oda` 路径时对探测和写图使用同一参数。匹配后才执行 `python scripts/runtime.py ensure`。后续 CAD 命令中的 `python` 使用返回的解释器。[设备与离线安装](../../references/doubao.md)
3. 每份方案使用独立工作目录。ICS 运行 `python scripts/draw.py prepare-attachment "<原始ICS>" "<本单工作目录>"`，保留返回的 STEP 和清单。STEP/STP 将原附件按模型名保存在本单目录，运行 `python scripts/draw.py inspect "<本单STEP>" --output "<本单目录>/inventory.json"`。后续保持同一份 STEP 和原文件名。由 Agent 绑定本次 `step_sha256` 编制作业单。如有 `source_product_name` 用它辅助定位，再核对结构、数量与材料来源。用户已说无法补资料时，能确定的包装件先出审图，逐件写明影响下料的缺项。[选件与作业单](../../references/job.md)
4. 常规 DXF 用 `python scripts/doubao_step.py "<STEP>" "<本单作业单>" "<成果目录>"`，同名新稿自动取 `_v2` 等后缀。要 DWG、指定名称或机用文件时，用 `python scripts/draw.py build "<STEP>" "<作业单>" "<新成果路径.dwg或.dxf>"`，机用另加 `--machine-paths "<新目录>"`。机用受阻且用户也要审图时，单独生成工程图，说明哪些件缺什么依据。
5. 检查返回的报告、分件、数量、各页尺寸冲突及待核项。附回实际 `drawing`，名字以命令返回为准，平台仅收 ZIP 时把该 CAD 放入 ZIP。请求机用的核对 `manifest.json`，一并交付对应的单件 DXF 和清单。用户只要求审图时交对应的工程 CAD。

从 `source_assembly_paths`、本单装配和 BOM 核对每个包装实体，被包产品及采购扣件留作参考；最终说明 `unresolved_parts`。有摇盖的整箱按当前成型与原生平展逐板对应。Windows 可用随包脚本从副本取得 Plano，云端需要本单原生平展 STEP 才能验证该类展开。手挽扣实体或安装干涉不等于纸板有通孔；先查该板自身的中面、内切口及同版刀图。[分件、手孔和整箱平展](../../references/job.md)

纸箱件排首行，整托栈板接在行末，珍珠棉另排一行。整托及每种棉件附三视、轴测，栈板同页有每托明细。线性尺寸下方、右方外标，切割白实、压痕红实。围框默认左钉条，整张生产展开长 > 2500 mm 或宽 > 1700 mm 时做两片接，按实际单片标尺寸和每套片数。[制图与打样规则](../../references/drawing-conventions.md)
