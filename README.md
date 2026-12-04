# 包装模型出 CAD 打样图

从包装模型生成可编辑的 DWG 或 DXF。箱体、天地盖、刀卡、隔板等包装分件排在第一行，栈板以整托为单位接在行末，珍珠棉分件另起一行。栈板与珍珠棉各有带尺寸的主、俯、右视图和轴测总视图，栈板页另附每托用料明细表。每个模型空间图框根据本件内容选取大小，页码先上后下、逐行从左到右。刀线、折位和尺寸保留 1:1 毫米坐标。右下题签含优纳伯 UNI-PACKING 标识及可在本机保存的图幅信息。

可直接下载[原创示例 DWG](examples/fixture.dwg)。[源模型](examples/fixture.step)含六个实体。[作业单](examples/job.json)选择挡板、围框、开槽盖、阶梯衬垫和手挽孔侧板，排成五框。每框的制造说明可双击一个多行文本整体编辑。开槽盖下方依次标 16、6、100、6、16 mm，右方标 19、74、19 mm，总宽 144 mm、总高 112 mm。在件内，围框和箱体侧板显示竖向楞纹，盖片显示万向符号 `#!`。手挽孔宽 44 mm、高 12 mm。水平尺寸从两端各自最下方的外轮廓引出，垂直尺寸从最右方的外轮廓引出。

## 给同事的用法

在 CAD 中打开“模型”，即可并排查看各件图框的实际大小，按 1:1 毫米检查刀线、压痕和原生尺寸。查看或打印单页时，选择底部的“图纸01”“图纸02”等 A4 横向布局。纸面上的题签沿用统一模板，每个视口按对应分件调整显示比例。

在豆包「工作」的新任务中发送以下安装指令，随后在同一对话附上包装模型。可以同时说明已知材料、数量和工艺。

> 请从 https://github.com/Leon-lee-L1hanG/packaging-model-to-cad/releases/latest/download/packaging-model-to-cad-doubao.zip 下载或更新 packaging-model-to-cad 技能。

- **ICS → DWG**　豆包 Windows 电脑版选择「本地电脑」，使用能够运行 CAXA 3D 和 AutoCAD Core Console 或 ODA File Converter 的电脑。附上 ICS 并说“用这个模型生成包装打样 DWG，把文件发给我”。中间模型和作业单由 Agent 在后台处理。
- **STEP → DXF**　在豆包云电脑或本地工作任务附上 STEP/STP，并说“把这份模型的 DXF 打样图发给我”。云电脑尚未接入原生 CAD 引擎时，CAXA 模型可以先导出为 STEP。详见[豆包操作说明](references/doubao.md)。

下载[最新技能 ZIP](https://github.com/Leon-lee-L1hanG/packaging-model-to-cad/releases/latest/download/packaging-model-to-cad.zip) 后解压，或执行下面的命令。支持目录式技能的 Agent 可把仓库根目录作为名为 `packaging-model-to-cad` 的技能安装。例如在 Codex 中复制到个人技能目录下的同名子目录。使用其他可运行本地命令的 Agent 时，将整个文件夹提供给它，并让它先读根目录的 [SKILL.md](SKILL.md)。

```sh
git clone https://github.com/Leon-lee-L1hanG/packaging-model-to-cad.git
cd packaging-model-to-cad
python -m pip install -r requirements.txt
python scripts/draw.py build examples/fixture.step examples/job.json output/example.dxf --machine-paths output/paths
```

这条命令同时生成五框工程图和四个可展开件的机用 DXF。工程图上的半径在弧旁标注，尺寸用宋体。给打样机导入 `output/paths` 里的单件 DXF，并对照同目录的 `manifest.json` 核对数量和毫米单位。切刀对应白色实线层 `CUT`（ACI 7），压轮对应红色实线层 `FOLD`（ACI 1），两者均使用 CONTINUOUS 线型。成型剖视、图框、尺寸及楞向留在工程图中。

可以这样告诉 Agent

> 使用 packaging-model-to-cad 读取我的包装模型，按实际包装件出一份打样 DWG。以后制图人用张工，保存到本机。从这份图开始使用这个名字。备注留空。

同事可直接告诉 Agent 更新或清空某栏。每次出图都会读取当前用户的最新设置。只用于一份订单的客户名或图号可以填进作业单。[题签字段和命令](references/job.md)

STEP/STP 走本地几何引擎。ICS 原生读取需要 Windows 和已安装的 CAXA 3D。DWG 输出需要 AutoCAD Core Console 或 ODA File Converter。依赖、其他输入方式和验图步骤见 [SKILL.md](SKILL.md)。
