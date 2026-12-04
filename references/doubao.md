# 在豆包工作里发送模型、领取打样图

## 安装和使用

团队内可直接转发 `packaging-model-to-cad-doubao.zip`。同事把这个小包附在豆包「工作」任务里，发下面这句话即可同时安装和看样。

> 请安装或更新附件中的 packaging-model-to-cad 技能，把随包的预制 DWG 样图发回这里。

只想查看样图也可以解压直接打开 `examples/fixture.dwg` 或 `examples/fixture.dxf`。未收到团队转发包时，也可用下面的 GitHub 链接。

> 请从 https://github.com/Leon-lee-L1hanG/packaging-model-to-cad/releases/latest/download/packaging-model-to-cad-doubao.zip 下载或更新 packaging-model-to-cad 技能。

**发送 CAXA 的 ICS，领取 DWG。** 在豆包 Windows 电脑版的「工作」任务选择「本地电脑」，使用已安装并可运行 CAXA 3D 和 AutoCAD Core Console 或 ODA File Converter 的电脑。让任务能够读取本次附件、运行本地命令并写入成果目录。附上原始 ICS，发下面这句话。

> 用本地电脑读取这份 CAXA 的 ICS，生成包装打样 DWG，把文件发回这里。

**发送 STEP，领取 DXF。** 在同一任务附上 `.step` 或 `.stp`。这个流程也适用于豆包云电脑。

> 用刚上传的 STEP 模型生成包装打样图，把可下载的 DXF 发回这条对话。

只有 ICS 且当前仅能使用云电脑时，可在 CAXA 3D 中打开模型，另存或导出为 STEP，再发到原对话。手机和网页的独立云端任务需要接入具备原生 CAD 能力的设备或服务，才能直接完成 ICS → DWG。

也可以写明只画哪些分件、每套数量、材料和已知加工条件。手机或电脑都通过工作任务上传附件并下载成果，实际计算在该任务的执行环境内完成。[技能管理](https://www.doubao.com/work/docs/zh-cn/articles/081010973544-skills) · [工作任务说明](https://www.doubao.com/work/docs/zh-cn/articles/047323472965-work-task-mode) · [成果下载](https://www.doubao.com/work/docs/zh-cn/articles/805094220666-faqs)

## 执行流程

1. 取得本次原始附件。先运行 `python scripts/runtime.py status` 核对当前执行环境支持的输入和输出；具备本次格式所需组件后，运行 `python scripts/runtime.py ensure`。后续命令都用其返回的 `python` 路径。本地 ICS 运行 `python scripts/draw.py prepare-attachment "<原始模型.ics>" "<新工作目录>"`，CAXA 导出 STEP 后返回实体清单。已有 STEP 时运行 `python scripts/draw.py inspect "<收到的模型.step>"`。
2. 对照对话、模型与实测清单，由 Agent 在任务内准备 `job.json`，写入本次 `step_sha256`，复用该次 STEP。只有选件或下料方式存在实际歧义时才向用户补问。[作业单字段](job.md) · [制图规则](drawing-conventions.md)
3. DWG 运行 `python scripts/draw.py build "<本单的STEP>" "<本单job.json>" "<成果目录>/模型名_打样图.dwg"`，默认自动查找写入程序，也可通过 `--acad` 或 `--oda` 指定。DXF 运行 `python scripts/doubao_step.py "<本单的STEP>" "<本单job.json>" "<成果目录>"`。读取成功结果中的 `drawing`，将该文件通过豆包的成果工具附回任务；若界面以 ZIP 回传则在 ZIP 内包含实际 CAD。

只需重发时，保留原任务的 STEP、作业单、CAD 和相邻报告，运行 `python scripts/draw.py verify-delivery "<原STEP>" "<原作业单>" "<已有CAD>"`。三份文件的 SHA-256 均与出图报告一致后，直接把该文件附回原对话。用户改动了字段或要求更新输出时，复制原作业单，以新文件名生成。豆包 DXF 入口自动避开已有图和报告，第二稿使用 `_v2`。旧报告无法核对作业单时，辨明需要的是历史文件、人工改稿还是按当前工单重出。

若任务无法读取原始附件或附回文件，告知用户受限的步骤并保留已生成文件。验收时打开所交 CAD，抽查一个外形尺寸和一个孔槽或折位，确认所画分件、图幅数和待核项与本次模型相符。

## 多位同事共用依赖

只在实际出图的执行环境准备依赖。`status` 可离线检查，`ensure` 复用现有环境或在当前用户目录安装。再次使用技能时仍可复用该目录；临时云任务能否跨任务复用取决于宿主是否保留磁盘。

在一台联网机器运行 `python scripts/runtime.py wheels <共享目录>`，把包含 `.whl` 的目录转给相同操作系统、架构和 Python 小版本的同事。在目标机器运行 `python scripts/runtime.py ensure --wheelhouse <解压后的whl目录>`，即可离线准备 CAD 依赖。有 Python 3.12 x64 的 Windows 同事也可使用团队预制离线包的双击入口。CAXA 和 DWG 写入程序使用各自设备上已有的授权安装。
