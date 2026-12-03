# 包装模型出 CAD 打样图

将三维包装模型分件，输出一个可编辑的 DWG 或 DXF。各件横向并排，保留刀线、折线和原生尺寸。右下题签保留框线、格子及“客户名称、图纸编码、版本”等固定栏名。所有填写值留空，使用者可在 CAD 中补填。

可直接下载[原创示例 DWG](examples/fixture.dwg)。[源模型](examples/fixture.step)含六个实体。[作业单](examples/job.json)选择挡板、围框、开槽盖、阶梯衬垫和手挽孔侧板，排成五框。每框的制造说明可双击一个多行文本整体编辑。开槽盖下方依次标 16、6、100、6、16 mm，右方标 19、74、19 mm，总宽 144 mm、总高 112 mm。在件内，围框和箱体侧板显示竖向楞纹，盖片显示万向符号 `#!`。手挽孔宽 44 mm、高 12 mm，规格与定位在侧板内就近标。

## 给同事的用法

下载[最新技能 ZIP](https://github.com/Leon-lee-L1hanG/packaging-model-to-cad/releases/latest/download/packaging-model-to-cad.zip) 后解压，或执行下面的命令。支持目录式技能的 Agent 可把仓库根目录作为名为 `packaging-model-to-cad` 的技能安装。例如在 Codex 中复制到个人技能目录下的同名子目录。使用其他可运行本地命令的 Agent 时，将整个文件夹提供给它，并让它先读根目录的 [SKILL.md](SKILL.md)。

```sh
git clone https://github.com/Leon-lee-L1hanG/packaging-model-to-cad.git
cd packaging-model-to-cad
python -m pip install -r requirements.txt
python scripts/draw.py build examples/fixture.step examples/job.json output/example.dxf --machine-paths output/paths
```

这条命令同时生成五框工程图和四个可展开件的机用 DXF。工程图上的半径在弧旁标注，尺寸用宋体。给打样机导入 `output/paths` 里的单件 DXF，并对照同目录的 `manifest.json` 核对数量和毫米单位。切刀对应白色实线层 `CUT`，压轮对应红色虚线层 `FOLD`。成型剖视、图框、尺寸及楞向留在工程图中。

可以这样告诉 Agent

> 使用 packaging-model-to-cad 读取我的包装模型，按实际包装件出一份打样 DWG。常规尺寸标在下方和右方，手挽孔在板内就近标。每个瓦楞件按工艺依据在件内标出楞向。保留图框和固定栏名，题签填写值留空。核对刀线端点、孔槽、压线和尺寸。

STEP/STP 走本地几何引擎。ICS 原生读取需要 Windows 和已安装的 CAXA 3D。DWG 输出需要 AutoCAD Core Console 或 ODA File Converter。依赖、其他输入方式和验图步骤见 [SKILL.md](SKILL.md)。
