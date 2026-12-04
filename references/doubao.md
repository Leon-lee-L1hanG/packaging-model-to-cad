# 在豆包工作发送 STEP，领取 DXF

## 安装和使用

在豆包「工作」任务中先发这句话。已装旧版时同样使用豆包专用 ZIP 更新。

> 请从 https://github.com/Leon-lee-L1hanG/packaging-model-to-cad/releases/latest/download/packaging-model-to-cad-doubao.zip 下载或更新 packaging-model-to-cad 技能。装好后等我发 STEP 模型。

随后在同一任务附上 `.step` 或 `.stp` 模型。示例指令如下。

> 用刚上传的 STEP 模型生成包装打样图，把可下载的 DXF 发回这条对话。

手里只有 CAXA 的 `.ics` 时，可在 CAXA 3D 中打开模型，通过“另存为”或“导出”选择 STEP 实体模型，再把生成的 `.step` 或 `.stp` 发到原对话。直接改文件名不会转换模型。

也可以写明只画哪些分件、每套数量、材料和已知加工条件。手机或电脑都通过工作任务上传附件并下载成果，实际计算在该任务的执行环境内完成。[技能管理](https://www.doubao.com/work/docs/zh-cn/articles/081010973544-skills) · [工作任务说明](https://www.doubao.com/work/docs/zh-cn/articles/047323472965-work-task-mode) · [成果下载](https://www.doubao.com/work/docs/zh-cn/articles/805094220666-faqs)

## 执行流程

1. 先按本次选定模型的附件后缀分流。有对应的 STEP/STP 时，用宿主附件工具取得真实文件；只有 ICS 时，立即说明上面的导出步骤，等用户补发。对 STEP 使用可运行随包依赖的 Python 3.11 或以上环境，按 `requirements.txt` 安装缺少的 CAD 库。依赖已就绪时直接复用。读取及出图均使用同一个 STEP。
2. 在技能目录执行 `python scripts/draw.py inspect "<收到的模型.step>"`。对照对话、模型与测得的实体清单，由 Agent 在任务内准备 `job.json`，写入本次 `step_sha256`。已有同一附件的已核作业单可直接复用。只有选件或下料方式存在实际歧义时才向用户补问。[作业单字段](job.md) · [制图规则](drawing-conventions.md)
3. 执行 `python scripts/doubao_step.py "<收到的模型.step>" "<本单job.json>" "<成果目录>"`。命令用附件原名生成 `模型名_打样图.dxf`。将结果中 `drawing` 指向的文件通过豆包的成果交付工具附回任务；若该界面以 ZIP 回传，则在 ZIP 中装入实际 DXF 并说明其文件名。可下载卡片就绪后再报告完成。

若任务无法读取原始附件、安装所缺依赖或附回文件，告知用户具体受限的步骤。验收时打开下载的 DXF，抽查一个外形尺寸和一个孔槽或折位，并确认所画分件、图幅数与本次模型相符。
