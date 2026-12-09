---
name: packaging-model-to-cad
description: 在豆包工作中用 CAXA ICS 或 STEP/STP 生成包装打样 DWG/DXF，支持改稿、重发、设置题签和生成按件的机用刀压路径。
---

# 豆包工作出包装打样图

在含 `scripts`、`examples` 的技能根目录执行。豆包专包解压后即为该目录。只有宿主成功附回用户可领取的文件，才算完成交付。

每次调用先运行 `python scripts/check_update.py`，包括只看样图、改题签和重发的请求。结果为 `update_available` 时在本次对话提示一次当前版、新版和返回的发行页，说明可下载豆包包 `packaging-model-to-cad-doubao.zip`，接着处理原请求。用户主动查新版时加 `--refresh`，若查不到则如实说明。由用户选择是否更新账号内的技能。

要在新对话重复调用，请通过豆包「插件 · 技能 · 伙伴 → 技能 → 添加 → 上传技能」安装 ZIP；仅将 ZIP 解压在当前云电脑时，向用户说明生效范围为本任务。

| 本次请求 | 处理方式 |
| --- | --- |
| 仅安装或看样 | 安装或更新按宿主注册技能。看样直接回传预制的 `examples/fixture.dwg` 或 `.dxf`，说明这是随包样图。无需准备出图环境。 |
| 调整题签、修旧图字体 | “以后使用”在后续绘图的同一执行账户运行 `python scripts/draw.py title-profile --set 制图人 张工`。“仅本单”用该单 `title_values`。旧图双击可见中文的，可用 AutoCAD 的 `SCRIPT` 运行随包 `scripts/repair-sheet-fonts.scr` 并另存。 |
| 重发刚生成的图 | 在原任务目录用 `python scripts/draw.py verify-delivery "<对应STEP>" "<原作业单>" "<已有CAD>"`。成功即附回返回的 `drawing`。无需装库或重画。报告过旧、文件被手改或版本不符时辨明用户要的稿件。 |
| 修改上一版 | 保留手改稿和已确认工艺，以用户选定的版次为准。沿用同版 STEP，复制原作业单，只改所指字段，再出一版。 |

## 成批发送模型

多套 STEP 一起发来时，把本批原始模型放在同一输入目录。每套一个主模型，可选平展用相同主名加 `-flat.step`。运行 `python scripts/doubao_step.py "<模型目录>" "<成果目录>"`，用命令返回的 `archive` 附回整个 ZIP。打开其中的 `results.json` 逐案说明张数、件数及失败原因。程序读取模型并生成 CAD，宿主负责运行脚本与回传文件。

## 发送本次模型并领取 CAD

成型件的规格用毫米数值写成 `长*宽*高`，平板写成 `长*宽`。保留常规三视与轴测几何，省去视图名称。半页箱从最后一道竖压线量到自由刀边，核对按工艺或模型已有退让调整后的末段和单片总长。

标准箱槽缺宽度时使用执行设备本机工艺配置的 `default_slot_mm`。交付列明实测槽、工单值或本机默认值，以及仍待确认的槽形和深度。验收使用用户的实际模型和对应版工程师图。

要用厂内生产规则出图，选择工艺参数所在的本地电脑。保持配置文件在本机，勿要求用户把材料表或系数贴进聊天、上传到云电脑或随 CAD 回传。云端没有对应工艺时可出核对图，说明受影响的分件。单独试算可在本地运行 `python scripts/draw.py production-sizes KIND MATERIAL L W H --datum inner`。[尺寸基准、本机配置与虚构示例](../../references/production-sizes.md)

1. 取得原始附件，核对任务实际执行命令的位置。STEP/STP 默认出 DXF，云电脑和本地电脑均可。原生 ICS 在有 CAXA 3D 的授权 Windows 读取，DWG 由 AutoCAD Core Console 或 ODA 写出。云端只有 ICS 时，说明可切至上述本地环境或从 CAXA 导出 STEP 再上传。用户已指定 DWG 时先取得同意才改交 DXF。文件后缀、OLE 文件头或缩略图不能确定材料。
2. 真实制图前运行 `python scripts/runtime.py status` 核对所需组件。有指定的 `--acad` 或 `--oda` 路径时对探测和写图使用同一参数。匹配后才执行 `python scripts/runtime.py ensure`。后续 CAD 命令中的 `python` 使用返回的解释器。[设备与离线安装](../../references/doubao.md)
3. 将本次原附件保存到独立任务目录。新模型直接执行 `python scripts/draw.py auto "<原始ICS或STEP>" "<成果目录>/模型名_包装核对图.dwg或.dxf"`。云端 STEP 另外取得同版平展时可加 `--flat "<平展.step>"`。程序按装配树、真实几何和接触关系自动选件与出图，保存本次实测清单和作业单。产品归属由程序判断，材质未给出时留空。只有实际加工方式缺依据时，再向用户要对应的工艺尺寸或参考图。[自动选件与适用范围](../../references/job.md)
4. 读取返回的 `status` 和 `drawing`。状态为 `no_packaging` 时说明可识别的包装件为空。重画或应用已确认的生产资料时，复用返回的 `step`、`job`，将改动写入作业单副本，运行 `python scripts/draw.py build "<STEP>" "<作业单>" "<新成果路径.dwg或.dxf>"`。本单另外要求机用文件时加 `--machine-paths "<新目录>"` 并核对工艺。
5. 检查返回的报告、分件、数量、各页尺寸冲突及待核项。分别看整框视图与逐页纸面，尺寸数字按本页空间调到可读，核对数字间距及外标位置。附回实际 `drawing`，名字以命令返回为准，平台仅收 ZIP 时把该 CAD 放入 ZIP。请求机用的核对 `manifest.json`，一并交付对应的单件 DXF 和清单。用户只要求审图时交对应的工程 CAD。

从 `source_assembly_paths`、本单装配和 BOM 核对每个包装实体，被包产品及采购扣件留作参考；最终说明 `unresolved_parts`。有摇盖的整箱按当前成型与原生平展逐板对应。Windows 可用随包脚本从副本取得 Plano，云端需要本单原生平展 STEP 才能验证该类展开。手挽扣实体或安装干涉不等于纸板有通孔；先查该板自身的中面、内切口及同版刀图。[分件、手孔和整箱平展](../../references/job.md)

纸箱件排首行，整托栈板接在行末，珍珠棉另排一行。整托及每种棉件附三视、轴测，栈板同页有每托明细。品名等五项信息在图形右侧同一文本框内逐项换行。线性尺寸下方、右方外标，切割白实、压痕红实。围框默认左钉条，整张生产展开任一方向超出本机幅面即两片接，每片各扣末段一次，按实际单片标尺寸和每套片数。交付时逐件核对报告中的 `production_status` 及待核项。[制图与打样规则](../../references/drawing-conventions.md)
