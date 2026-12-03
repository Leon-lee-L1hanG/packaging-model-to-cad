# 包装模型出 CAD 打样图

将三维包装模型分件，输出一个可编辑的 DWG 或 DXF。各件横向并排，保留刀线、折线和原生尺寸。右下题签保留框线、格子及“客户名称、图纸编码、版本”等固定栏名。所有填写值留空，使用者可在 CAD 中补填。

可直接下载[原创示例 DWG](examples/fixture.dwg)。[源模型](examples/fixture.step)含五个实体。[作业单](examples/job.json)选择挡板、围框、开槽盖和阶梯衬垫，排成四框，共 34 个原生尺寸。可抽查挡板的 R6 半圆缺口和 54 mm 定位，以及开槽盖同侧的 16、6、100、6、16 mm 尺寸链。

## 给同事的用法

下载[最新技能 ZIP](https://github.com/Leon-lee-L1hanG/packaging-model-to-cad/releases/latest/download/packaging-model-to-cad.zip) 后解压，或执行下面的命令。支持目录式技能的 Agent 可把仓库根目录作为名为 `packaging-model-to-cad` 的技能安装。例如在 Codex 中复制到个人技能目录下的同名子目录。使用其他可运行本地命令的 Agent 时，将整个文件夹提供给它，并让它先读根目录的 [SKILL.md](SKILL.md)。

```sh
git clone https://github.com/Leon-lee-L1hanG/packaging-model-to-cad.git
cd packaging-model-to-cad
python -m pip install -r requirements.txt
python scripts/draw.py build examples/fixture.step examples/job.json output/example.dxf
```

给 Agent 的一句话指令：

> 使用 packaging-model-to-cad 读取我提供的包装模型，按实际包装件出一份打样 DWG。保留图框、格线和固定栏名，题签填写值留空。图形旁照常写零件信息。核对刀线端点、孔槽、压线与实际标注，告诉我哪些尺寸或工艺还需确认。

STEP/STP 走本地几何引擎。ICS 原生读取需要 Windows 和已安装的 CAXA 3D。DWG 输出需要 AutoCAD Core Console 或 ODA File Converter。依赖、其他输入方式和验图步骤见 [SKILL.md](SKILL.md)。
