# 在豆包对话中发送 CAXA，领取 CAD

## 给同事的两句话

在豆包「工作」开启任务。首次在对话中发送这句，等待该账号的技能安装结果。

> 请从 https://github.com/Leon-lee-L1hanG/packaging-model-to-cad/releases/latest/download/packaging-model-to-cad-doubao.zip 下载并安装 packaging-model-to-cad 技能。安装好后等我发 CAXA 模型。

在同一对话附上真实的 `.ics` 文件，再发这句。可以一并写明只画哪些件、材料及数量。

> 用我刚发的 CAXA 模型生成包装打样 DWG，把可下载的 CAD 文件发回这条对话。如果影响下料的信息不足，请直接在这里问我。

豆包官方说明可在工作任务中上传文件、使用自定义技能和下载生成的成果。不同账号及任务模式可用的工具以当前客户端为准。安装成功应以账号可调用该技能为准，交付成功应以能点击领取并用 CAD 打开本次结果为准。[技能管理](https://www.doubao.com/work/docs/zh-cn/articles/081010973544-skills) · [工作任务说明](https://www.doubao.com/work/docs/zh-cn/articles/047323472965-work-task-mode) · [成果下载](https://www.doubao.com/work/docs/zh-cn/articles/805094220666-faqs)

## 执行环境

| 使用位置 | 原生 ICS 在哪里读取 |
| --- | --- |
| 已装 CAXA 3D 的 Windows 电脑 | 在豆包工作选择「本地电脑」，允许当前任务访问模型、技能和成果目录。该电脑需有可用的 Python 出图环境，生成 DWG 另需 AutoCAD Core Console 或 ODA File Converter。 |
| 使用手机，已在豆包工作连接自己的 CAD 电脑 | 选择连接到该电脑的任务，电脑和豆包工作须在线；由授权的 Windows 环境实际读模型、出图。跨端附件和成果能否完整同步应在自己的账号试收一次。 |
| 网页、独立手机或未安装 CAXA 的电脑，只使用豆包云电脑 | 文件可以作为附件提交。当前公开技能读取原生 ICS 需要已授权的原生转换环境；单独安装这个 ZIP 无法给云电脑提供 CAXA 许可证或原生读取服务。 |

## 用原创模型核对

将[四实体 CAXA 样件](https://github.com/Leon-lee-L1hanG/packaging-model-to-cad/releases/download/v1.0.7/public-four-body.ics)作为附件发送，再说：

> 请读取附件，只画第 4 个实体的带孔挡板，用 3 mm 测试板材，数量 1 件，按轮廓出一份新的打样 DWG，直接把文件发给我。

收到的新 DWG 应是一张 50 × 32 mm 挡板图，带通孔和半圆缺口，右下角为第1页、共1页。原生 CAD 测量应得到 7 个尺寸。用成果附件打开文件，能选中刀线、圆弧及尺寸对象，即可与同事核对同一次运行。
