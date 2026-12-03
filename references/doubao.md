# 在豆包使用包装 CAD 出图技能

## 豆包工作电脑版

在提供对话安装技能的豆包工作中，可以直接发送这一句：

> 帮我从 https://github.com/Leon-lee-L1hanG/packaging-model-to-cad 安装 packaging-model-to-cad 技能，用随包模型出一份打样 DXF，把文件给我。

也可以下载专用包，自己选择要导入的版本。

1. 下载[豆包专用 ZIP](https://github.com/Leon-lee-L1hanG/packaging-model-to-cad/releases/latest/download/packaging-model-to-cad-doubao.zip)。打开电脑端的豆包工作，在“技能·连接器·伙伴”的技能管理中选择本地导入，选中下载的 ZIP。该包打开即为 `SKILL.md`，可直接用于导入。[豆包工作技能管理说明](https://www.feishu.cn/content/article/7677519271848610746)
2. 在可以访问本机文件和命令的工作环境里，先发送下面这句话。首次试跑使用随包示例，无需提供公司的模型。

   > 使用 packaging-model-to-cad，用随包的 fixture.step 和 job.json 生成一份新的打样 DXF。把生成的 CAD 文件给我，并读取每个图框右下角的页码。

3. 示例应得到 5 个横排图框，左到右分别写“第1页”至“第5页”，总页数都是 5。再选择自己的 STEP 模型，请豆包核对包装件、材料和工艺后出图。Windows 上读取 ICS 需要 CAXA 3D；生成 DWG 需要可用的 AutoCAD Core Console 或 ODA File Converter。运行环境安装的 Python 依赖见 [requirements.txt](../requirements.txt)。

## 普通豆包对话配合 Windows 本地出图

1. 下载[通用 ZIP](https://github.com/Leon-lee-L1hanG/packaging-model-to-cad/releases/latest/download/packaging-model-to-cad.zip)，完整解压，双击目录里的 `start-windows.cmd`。建议使用 64 位 Python 3.12。首次缺少 CAD 库时，按提示选择是否安装到当前用户的独立环境。选 **3** 可以用原创样例直接出图。
2. 处理自己的模型时选 **1**，选择 STEP/STP 或 ICS 和一个新的 TXT 保存位置。助手读取实体编号、包围盒、体积和模型校验值，生成给豆包的清单。选了 ICS 时，同时在本机导出对应的 STEP。原始模型留在本机。
3. 把 TXT 发给豆包，说明哪些实体是包装件、品名和材料，以及已知的工艺，并让它返回完整作业单 JSON。清单里的尺寸、实体编号会随 TXT 一起分享。

   > 请按附件中的实体编号和我的选件要求整理作业单。影响下料的材料、槽宽或折压补偿不清楚时先问我。确认后返回完整 JSON。

4. 回到 `start-windows.cmd` 选 **2**，选择刚才对应的 STEP，再选择保存的 JSON/TXT 或粘贴豆包回复的完整 JSON，最后选一个新的 DXF 或 DWG 文件名。要出单件机用 DXF 时按提示选择。CAD 和回读报告保存在电脑上的目标位置。
