---
name: packaging-model-to-cad
description: 在豆包工作中，把 CAXA 原生 ICS 或 STEP 包装模型做成 CAD 打样图。授权的 Windows 本地电脑用 CAXA 读取 ICS、用 AutoCAD 或 ODA 写 DWG；云电脑读取 STEP/STP 并返回 DXF。
---

# 包装模型出 CAD 打样图

用户要求安装或更新时，解压并按宿主方式注册即可。用户想看效果时，直接把 `examples/fixture.dwg` 或 `examples/fixture.dxf` 作为预制样图附回对话。只有用户明确要求现场生成示例或上传模型出图时，才准备 CAD 依赖。

先看用户指定的输入、输出和本次任务实际执行命令的位置。附件后缀大小写通用。

| 本次附件与执行环境 | 读取模型及默认成果 |
| --- | --- |
| CAXA `.ics`，豆包电脑版「本地电脑」可在有 CAXA 3D 和 DWG 写入程序的 Windows 上执行 | 使用原始 ICS，从下方的本地入口生成 DWG。中间 STEP 和作业单由 Agent 在任务目录内处理。 |
| 只有 `.ics`，当前为云电脑 | 立即说明可在具备上述软件的 Windows 电脑版切换到「本地电脑」继续；留在云电脑时，请用户在 CAXA 3D 中导出 STEP 后补发，云端交付 DXF。 |
| `.step` 或 `.stp` | 直接读取。默认交回 DXF；用户明确要 DWG 时，使用可调用 DWG 写入程序的环境。 |

桌面上打开了豆包并不代表命令就在 Windows 上执行。通过当前任务的本地命令工具操作已授权目录。若技能只在云端安装，可在已获准的本地任务目录解压同一豆包专包后从那里执行。用户已指定成果格式时，改变格式前先取得同意。OLE 文件头、共享流名和预览不足以单独确定建模软件或材料。

真实出图时先运行 `python scripts/runtime.py status`，根据 `inputs_after_setup` 和 `outputs_after_setup` 核对环境。满足本次格式要求后运行 `python scripts/runtime.py ensure`。后文命令中的 `python` 均用返回的解释器路径。缓存可复用，离线准备方式见[豆包操作说明](references/doubao.md)。

1. 取得这次的原始附件，在对应执行环境使用独立工作目录和随包的 Python 依赖。**读取本地 ICS** 时执行 `python scripts/draw.py prepare-attachment "<本次模型.ics>" "<本单新工作目录>"`。使用返回的 `step` 路径、`step_sha256` 和实体清单。**读取 STEP** 时执行 `python scripts/draw.py inspect "<本次模型.step>"`。已有和当前输入核对过的作业单可复用。
2. Agent 在任务内写 `job.json`，绑定本次实测的 STEP 哈希。结合实体、部件名及对话，选取包装件、数量和工艺。材料缺乏依据时标为待核；只有缺失信息会改变选件或加工方式时才补问。[作业单字段](references/job.md) · [制图规则](references/drawing-conventions.md)
3. **DWG** 执行 `python scripts/draw.py build "<上一步的STEP>" "<本单job.json>" "<成果目录>/模型名_打样图.dwg"`。写入器使用本机 AutoCAD Core Console 或 ODA File Converter，可用 `--acad` 或 `--oda` 指定已安装程序。**DXF** 执行 `python scripts/doubao_step.py "<本单的STEP>" "<本单job.json>" "<成果目录>"`。
4. 读取成功结果中的 `drawing`，将此实际文件通过宿主的文件交付功能附回对话。DWG 已经写出并回读才可交付。界面只接受 ZIP 时，把该份 CAD 原件放入 ZIP。若遇到设备未授权、原生导出失败、DWG 写入或回传受限，说明失败步骤和已完成的成果。

矩形围框的整张下料长含单钉条和补偿后面板跨度，宽取补偿后的片高。长 > 2500 mm 或宽 > 1700 mm 即按两片接加工，两边均在限内可整片。默认左钉条，两片各带一条；相同片共图，标真实单片下料尺寸及每套片数。分片后单片仍超限时保留楞向并提示核对排料。

每套纸箱及其他普通包装件排首行，栈板整托接在行末。珍珠棉从新行起排，单独绘各分件。整托和珍珠棉都附主、俯、右三视和轴测总视图，栈板同页附每托明细。按件选取合适图幅并协调同套图的大小，页码按阅读顺序连续填写。工程图使用毫米。白色连续实线为刀线，红色连续实线为压痕，尺寸线在各视图下方和右方从最外侧边引出。只在用户要求时另行导出按件的机用路径。

交付前按当前附件和作业单核实分件、件数、孔槽、工艺及标题栏。用户明确要求运行示例时，可使用随包 `examples/fixture.step` 及配套作业单；收到其他模型时使用该次附件。
