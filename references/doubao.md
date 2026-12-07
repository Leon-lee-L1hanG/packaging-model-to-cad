# 在豆包工作里发送模型、领取打样图

## 安装和使用

团队内可直接转发 `packaging-model-to-cad-doubao.zip`。要在账号里保存技能，打开豆包「插件 · 技能 · 伙伴 → 技能 → 添加 → 上传技能 → 选择文件」，上传这个 ZIP 并按页面提示完成。只在当前任务临时试用时，可将 ZIP 附在「工作」对话中，再发送下面这句话。

> 请在当前任务使用附件中的 packaging-model-to-cad 技能，把随包的预制 DWG 样图发给我。

只想查看样图也可以解压直接打开 `examples/fixture.dwg` 或 `examples/fixture.dxf`。未收到团队转发包时，也可用下面的 GitHub 链接。

> 请从 https://github.com/Leon-lee-L1hanG/packaging-model-to-cad/releases/latest/download/packaging-model-to-cad-doubao.zip 下载或更新 packaging-model-to-cad 技能。

**发送 CAXA 的 ICS，领取 DWG。** 在豆包 Windows 电脑版的「工作」任务选择「本地电脑」，使用已安装并可运行 CAXA 3D 和 AutoCAD Core Console 或 ODA File Converter 的电脑。让任务能够读取本次附件、运行本地命令并写入成果目录。附上原始 ICS，发下面这句话。

> 用本地电脑读取这份 CAXA 的 ICS，生成包装打样 DWG，把文件发回这里。

**发送 STEP，领取 DXF。** 在同一任务附上 `.step` 或 `.stp`。这个流程也适用于豆包云电脑。

> 用刚上传的 STEP 模型生成包装打样图，把可下载的 DXF 发回这条对话。

多套可一起发，请把输入 ZIP 解压到单独目录。例：`箱甲.step`、`箱甲-flat.step`、`箱乙.stp` 表示两套模型。执行 `python scripts/doubao_step.py "<输入目录>" "<成果目录>"`，把返回的 `archive` 附回。压缩包中每份 DXF 带随图报告，`results.json` 记录各套输入指纹和产生的图纸。收到单套无包装或文件损坏时，也要转达该套状态。再次运行会另存一版。

只有 ICS 且当前仅能使用云电脑时，可在 CAXA 3D 中打开模型，另存或导出为 STEP，再发到原对话。手机和网页的独立云端任务需要接入具备原生 CAD 能力的设备或服务，才能直接完成 ICS → DWG。

可以指定分件、每套用量和已知材质。厂内生产换算在装有工艺配置的本地执行账户完成。请在该电脑编辑本地配置，勿将材料参数表上传豆包。云端未配置时，按件说明哪些图仍为尺寸核对稿。[配置与试算方法](production-sizes.md)

手机或电脑都通过工作任务上传附件并下载成果，实际计算在该任务的执行环境内完成。[技能管理](https://www.doubao.com/work/docs/zh-cn/articles/081010973544-skills) · [工作任务说明](https://www.doubao.com/work/docs/zh-cn/articles/047323472965-work-task-mode) · [成果下载](https://www.doubao.com/work/docs/zh-cn/articles/805094220666-faqs)

## 执行流程

1. 取得本次原始附件。运行 `python scripts/runtime.py status` 核对当前执行环境；具备所需原生组件后运行 `python scripts/runtime.py ensure`。后续命令使用其返回的解释器。
2. 新单直接执行 `python scripts/draw.py auto "<本次附件>" "<成果目录>/模型名_包装核对图.dwg或.dxf"`。纯 STEP 的云端任务可用 `python scripts/doubao_step.py "<收到的模型.step>" "<成果目录>"`。有同版原生平展时可附 `--flat "<平展.step>"`。选件、箱片配对、开孔核对和分件工单均由本地程序完成。[识别范围与作业单字段](job.md)
3. 将成功结果中 `drawing` 指向的实际文件附回任务。平台只支持 ZIP 时放入该 CAD。保存 `step` 和 `job` 供改稿。用户给出同版工艺、数量或题签后，可在该单副本中补齐，再按 `build` 命令另存。

只需重发时，保留原任务的 STEP、作业单、CAD 和相邻报告，运行 `python scripts/draw.py verify-delivery "<原STEP>" "<原作业单>" "<已有CAD>"`。三份文件的 SHA-256 均与出图报告一致后，直接把该文件附回原对话。用户改动了字段或要求更新输出时，复制原作业单，以新文件名生成。豆包 DXF 入口自动避开已有图和报告，第二稿使用 `_v2`。旧报告无法核对作业单时，辨明需要的是历史文件、人工改稿还是按当前工单重出。

若任务无法读取原始附件或附回文件，告知用户受限的步骤并保留已生成文件。验收时打开所交 CAD，抽查一个外形尺寸和一个孔槽或折位，确认所画分件、图幅数和待核项与本次模型相符。

## 多位同事共用依赖

只在实际出图的执行环境准备依赖。`status` 可离线检查，`ensure` 复用现有环境或在当前用户目录安装。再次使用技能时仍可复用该目录；临时云任务能否跨任务复用取决于宿主是否保留磁盘。

在一台联网机器运行 `python scripts/runtime.py wheels <共享目录>`，把包含 `.whl` 的目录转给相同操作系统、架构和 Python 小版本的同事。在目标机器运行 `python scripts/runtime.py ensure --wheelhouse <解压后的whl目录>`，即可离线准备 CAD 依赖。有 Python 3.12 x64 的 Windows 同事也可使用团队预制离线包的双击入口。CAXA 和 DWG 写入程序使用各自设备上已有的授权安装。
