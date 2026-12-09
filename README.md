# 包装模型出 CAD 打样图

用 `packaging-model-to-cad` 从包装模型生成可编辑的打样图。纸箱类分件排在第一行，栈板以整托为单位接在行末，珍珠棉分件另起一行。栈板与每种珍珠棉都有带尺寸的主、俯、右视图和轴测总视图，栈板页另附每托用料明细表。图框按件选幅，页码逐行从左到右，生产轮廓以毫米原大绘制。

## 同事在豆包安装或看样

带版本检查的技能在调用时读取 GitHub 最新正式版，发现新版会显示发行页。只想查更新时可对豆包说“检查包装 CAD 技能更新”。临时断网仍可使用已安装的技能。

维护者在源码仓库中可用 `python tools/package_skill.py output` 构建两个本地安装包。准备正式发行时，先把根目录 `VERSION` 改成对应的正式版本号，再用 `--release-tag v主.次.修订` 核对标签。该命令只生成 ZIP。

在豆包「插件 · 技能 · 伙伴 → 技能 → 添加 → 上传技能」选择豆包 ZIP，可将技能装在账号里。团队可转发同一安装包。只需临时看样时，也可把 ZIP 附在「工作」对话并发送下面这句话。安装和看现成样图都无需准备 CAD 运行环境。[下载豆包技能 ZIP](https://github.com/Leon-lee-L1hanG/packaging-model-to-cad/releases/latest/download/packaging-model-to-cad-doubao.zip)

> 请在当前任务使用附件中的 packaging-model-to-cad，把随包的示例 DWG 和 DXF 原文件发给我。

也可以直接下载样图或解压 ZIP，在 CAD 中打开。模型空间里可按 1:1 毫米检查，打印时选择底部的“图纸01”“图纸02”等横向 A4 布局。[示例 DWG](examples/fixture.dwg) · [示例 DXF](examples/fixture.dxf)

## 用自己的模型出图

| 同事要交付的文件 | 在豆包选哪里 | 可以直接发送的话 |
| --- | --- | --- |
| 原生 ICS → DWG | Windows 电脑版「工作 → 本地电脑」，该机有可运行的 CAXA 3D，以及 AutoCAD Core Console 或 ODA File Converter | “用刚上传的 ICS 生成包装打样 DWG，把文件发给我。” |
| STEP/STP → DXF | 豆包云电脑，或本地电脑 | “用刚上传的 STEP 生成包装打样 DXF，把文件发给我。” |
| 多套 STEP → 一包 DXF | 豆包云电脑，或本地电脑 | “用这个技能批量处理附件里的模型，同名的 -flat 是箱体平展，把各套 DXF 和回执打包发给我。” |

用 `python scripts/draw.py auto "模型.ics" "成果/包装核对图.dwg"` 可直接处理本地附件。云端把输入、输出换成 `.step`、`.dxf`，如有同版箱体平展可另附 `--flat 平展.step`。安装好 CAD 依赖后，出图脚本可离线运行。它根据模型的装配树、箱片及接触几何选件，自动保存本单作业单。资料缺失时材质留空。[豆包操作说明](references/doubao.md)

右下题签保留优纳伯 UNI-PACKING 标识。“以后制图人用张工”保存到当前绘图账户；“只改这张的制图人”仅作用于本单。若需要重发已经生成的图，同事可说“重发刚才那一版”，Agent 会核对原模型、作业单和成果后重新附上。修改同一份模型再出 DXF 时，豆包保留两份稿件。[题签与本单字段](references/job.md)

### 执行环境与离线复用

用可运行本地命令的其他 Agent 时，将通用 ZIP 解压到其技能目录下的 `packaging-model-to-cad` 文件夹，让 Agent 读取根目录的技能说明。[下载通用 ZIP](https://github.com/Leon-lee-L1hanG/packaging-model-to-cad/releases/latest/download/packaging-model-to-cad.zip) · [SKILL.md](SKILL.md)

首次实际绘图时，在技能目录先运行 `python scripts/runtime.py status`。它离线检查已有 Python 依赖、原生 ICS 读取及 DWG 写入程序。具备本次格式所需原生程序后，运行 `python scripts/runtime.py ensure`。它优先复用兼容的 Python，缺包时准备当前用户的专用环境。后续制图命令用返回的 `python` 路径。Windows 推荐 64 位 Python 3.12。临时云电脑能否跨任务复用取决于平台是否保留该目录。

多位同事使用相同操作系统、处理器架构和 Python 主次版本（例如 Windows x64、Python 3.12）时，可由一台联网电脑提前下载依赖。转发整个 `wheelhouse` 目录，接收电脑即可离线安装。原生 CAXA 和 DWG 写入程序由执行电脑提供。

```sh
# 联网电脑
python scripts/runtime.py wheels wheelhouse
# 接收电脑，在技能目录中运行，将路径指向收到的完整目录
python scripts/runtime.py ensure --wheelhouse "wheelhouse"
```

## 样图和生产尺寸

样图的六实体模型选出五件，分别为挡板、围框、开槽盖、阶梯衬垫和手挽孔侧板。开槽盖的下方尺寸链为 16、6、100、6、16 mm，右方为 19、74、19 mm，总宽 144 mm、总高 112 mm。手挽孔宽 44 mm、高 12 mm，圆弧旁标半径。围框和侧板图内画向上楞纹，盖片画万向符号 `#!`。[示例模型](examples/fixture.step) · [示例作业单](examples/job.json)

CAD 按生产尺寸出图。已识别的纸箱用本机工艺将模型内尺寸或外尺寸换算为生产压线跨度。整张板长含左钉条，以扣减前的展开长、宽对照本机幅面，任一方向超过即分片，恰好等于限值仍可做一片。每片仅扣末段，材料行的缩减栏空白时照原段长绘制。相同片型共图并标每套用量，孔槽位置有差异的分开绘。品名、规格、材质、数量、备注集中在图形右侧，与图并列。[计算规则和虚构试算](references/production-sizes.md)

真实材料参数保存在出图账户的本机配置目录。豆包处理厂内工艺时选择配置所在的本地电脑。公共云电脑没有工厂配置时，可以出核对图，待核原因按件列明。整箱带摇盖时，优先使用同版成型与原生平展逐板核对，按实际孔槽及接舌生成对应箱片。设备导入前还要核对当前工艺、刀压线和每套片数。[整箱平展与选件说明](references/job.md)

重新生成示例时，以 `ensure` 返回的解释器执行 `scripts/draw.py build examples/fixture.step examples/job.json output/example.dxf --machine-paths output/paths`。工程图可双击编辑制造备注。机用文件取 `output/paths` 下的单件 DXF，按 `manifest.json` 核对数量和单位。切割为白色实线 CUT（ACI 7），压痕为红色实线 FOLD（ACI 1）。

## 旧版 CAD 中文显示为问号

新版题签、制造说明和尺寸统一使用宋体，并写入简体中文字符集。若旧版样图在 AutoCAD 中出现 `????`，打开旧图，运行 `SCRIPT`，选择下面的修复脚本，重生成后另存副本。脚本更新两种文字样式，适用于原文字仍保存在图中的情况。若电脑缺少宋体，可在 Windows 可选功能安装“简体中文补充字体”，再重启 CAD 检查屏幕和打印预览。[旧图字体修复脚本](scripts/repair-sheet-fonts.scr)
