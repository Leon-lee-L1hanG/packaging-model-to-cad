---
name: packaging-model-to-cad
description: 从包装三维模型制作可编辑的 CAD 打样图。读取 STEP 或 CAXA 3D 场景，按包装件绘制刀线、压线、孔槽、尺寸及空白图签，把各件横向排入一个 DWG 或 DXF。适用于纸板、刀卡、衬垫及成型组件核对。
---

# 包装模型出 CAD 打样图

交付一份毫米制工程图，每种件独占一个横幅双框。右下题签保留样图的格线和固定栏名，客户名称、图号、版本等填写值全部留空，供下载者补填。公共题签无企业 Logo。图形旁单列当前件的品名、材料、数量和工艺说明。尺寸、刀线和折线均可在 CAD 中编辑。

## 运行

在本技能目录执行命令。需要可运行 Python 的 Agent。推荐 Python 3.12 和独立虚拟环境，依赖见 [requirements.txt](requirements.txt)。

```sh
python -m pip install -r requirements.txt
python scripts/draw.py inspect examples/fixture.step --output inventory.json
python scripts/draw.py build examples/fixture.step examples/job.json output/example.dxf
```

对自己的模型，按下列步骤选件和出图。输出文件使用新名称。

1. **取得实体。** 直接使用 STEP/STP。Windows 已安装并注册 CAXA 3D 时，可执行 `python scripts/draw.py export-ics source.ics scene.step`。其他环境可从建模软件导出保留实体及孔槽的 STEP。保留原装配坐标、源文件和版次。
2. **由 Agent 制作选件清单。** 用 `inspect` 得到实体编号、包围盒、体积和哈希，结合模型分件树、图形及当前 BOM 确认哪些是有效包装件。排除被包产品、压制状态、历史方案及重复表示。身份不清且会改变图纸时，向提供者询问具体件。把本次哈希和选中实体写入工作目录中的作业单。按照[作业单说明](references/job.md)选轮廓、围框、盖、三视或剖面。示例的材料、工艺和件号仅属于示例。
3. **核对工艺与标注。** 对照[制图规则](references/drawing-conventions.md)确认轮廓、起终点、孔径、槽边净距及压线位置。核对板厚、楞向、接头、拼片方式、折压补偿、每套数量。现有样图的显示尺寸与测量值不一致时记录两者和来源。能从实体直接取得的尺寸由 Agent 测量。影响刀版的缺项应在图上标为待核，或先出该件的成型参考视图。
4. **生成图纸。** 执行 `python scripts/draw.py build scene.step job.json output/sample.dwg`。DWG 需要本机可用的 AutoCAD Core Console 或 ODA File Converter，通过 `--acad`、`--oda` 传入程序路径，或设置 `ACCORECONSOLE`、`ODA_FILE_CONVERTER`。只装 Python 时可用相同命令输出 `.dxf`。原生 DWG 经重新转读后才交付。相邻的 `.dwg.json` 或 `.dxf.json` 记录输入哈希、选中与排除的实体、图幅、尺寸测量值和待核项。
5. **看图验收。** 打开最终文件，按框复核实际件数、孔位、槽宽深、折位和加工面。点选独立刀线查看起终点，查压线与槽底是否重叠，复核圆或弧的类型。抽取一个局部尺寸和一个总尺寸，用定义点复测，检查红色尺寸线与箭头、ACI 7 数字和白底/黑底下的文字可读性。检查题签无预填值、备注及文字不压线。对照报告逐项处理开口、尺寸冲突或未核工艺，再判定是否可交样。

当前几何程序支持等截面板件、两片式矩形围框、四槽直壁盖，以及实体三视图和指定平面剖切。遇到其他折叠拓扑，先取得其刀版、折叠顺序和补偿依据，再独立展开或交付成型参考图。图纸与实物打样分别验收。
