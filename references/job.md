# 为自己的模型填写作业单

装配中若有独立的壳或曲面，`inspect` 和 `prepare-attachment` 会在 `reference_shapes` 中逐个列出编号、拓扑和装配坐标包围盒。将这些位置与原生装配树及有效包装件对照：属于被包装产品的参考面可排除，在作业单的 `reference_exclusions` 写明每个编号及理由，例如 `{"1":"该开放面位于已排除的产品门锁组件内"}`。实体编号独立从 1 开始。若某个面可能就是需要制作的片件，应先取得其厚度或相应实体，再给该件出制造图。出图报告保留逐个排除的依据。

参考 [examples/job.json](../examples/job.json)。从同一份 STEP 的 `inspect` 输出复制 `step_sha256`。每条 `parts` 记录使用唯一的 `id`、`role: "packaging"`、从 1 开始的 `solid_indices`、`name` 和 `method`。未选实体由报告列出。可附 `material`、`notes`、`quantity` 和 `quantity_basis`。多块相同平板共用一框时须给 `group_basis` 并确认方向、内孔、材料及加工正反面。

| method | 用途 | 应提供的依据 |
| --- | --- | --- |
| profile | 等截面平板、开槽刀卡、含通孔的衬板 | 程序从实体提取截面并核对反拉伸。需要指定观察面或材料方向时，提供装配坐标中的三维方向 `profile_normal` 和 `profile_x_axis`。盲孔、阶梯等不同深度结构宜用剖视。 |
| sleeve | 两片拼成的等厚矩形围框 | 在 `process` 给出 `seam_mm`。两方向压线跨度用 `panel_spans_mm` 或 `panel_adjust_mm`，片高用 `height_mm` 或 `height_adjust_mm`。缺补偿数据按名义中面处理，标为待核。每个围框默认两片。 |
| cap | 等厚矩形盖，带四条开口槽 | 给 `process.slot_mm`、两方向压线跨度、`flap_mm` 或 `flap_adjust_mm`。折边形式与模板相符才选用。每个盖默认一片。 |
| views | 成型件或组件的第三角法正投影 | 使用装配坐标。多实体选择会给出一套组件的主、俯、右视图。可见边与隐藏边分层。 |
| section | 三视图并附准确平面截面 | 给 `section.axis`（x/y/z）、装配坐标 `coordinate_mm`、选择理由 `basis` 和 `confirmed: true`。剖切线应穿过待说明的腔、台阶或盲槽。 |

装配位置总览可在 `views` 或 `section` 行设 `"assembly_reference":true`。同一包装实体可在总览出现，再在自己的零件图出现。总览作为成型参考视图，不参与机用路径输出；实体在两张加工件图之间重复仍会报错。

围框和盖的绝对跨度与调整量按同一对面板顺序给出，两者择一。依据当前模型核对程序报告中的 `outside_mm`、`midplane_mm`、`applied_panel_spans_mm` 及实际尺寸。工艺有来源时，把来源写入 `process.basis` 并用 `confirmed` 表示该来源是否已确认。分件数与模型实例不同，须说明每套实际用量。

同一护角等成型件在装配内转向安装时，可以在 `views` 或 `section` 指定 `representative_rotations_z_deg`。每个数是将对应实体绕装配 Z 轴转到第一件朝向的角度，首项为 0；同时写明 `group_basis`。程序旋转并平移后逐个进行完整双向实体差核对，成功时只绘第一件、用量包含列出的所有实例。保留角度和各件差值，超过容差即停止归并。没有该字段时继续按装配位置出组合视图。

## 局部标注与排版

尺寸用毫米。在平板展开的本地二维坐标中，外接范围左下角归零。主视、俯视和剖视的位置见几何报告的 `views[].origin_mm`。需先看到分件几何时，在独立工作目录运行：

```sh
python scripts/model_geometry.py scene.step job.json work/parts.dxf --report work/geometry.json
```

程序会标注平板外形、可识别的圆孔和孔位、位于边缘的半圆缺口，以及有几何依据的矩形槽宽深、边距、槽间净距和压线位置。平板上闭合的手挽孔按真实孔边取宽、高，按可用的板边或压线取定位净距。已成型箱壳若含侧壁开孔，须先核对各面到展开片的映射，或提供相应的平板件；现有围框与盖片模板只自动展开能通过完整实体核对的结构。投影件使用各自视图的局部轮廓。核对定位基准、阵列和工艺要求后，在部件的 `dimensions` 数组补充关键尺寸。

| type | 取点和参数 |
| --- | --- |
| x、y | `p1`、`p2` 取实际特征点。外部水平尺寸标在下方，外部垂直尺寸标在右方，`row` 从 1 开始向外分层。旧作业的 top/left 自动归入下/右。为同一闭合内孔的实际特征点指定 `"placement": "inside"` 可申请局部标注。 |
| aligned | `p1`、`p2` 取实际端点，`offset_mm` 为带符号的法向偏移。尺寸沿两点连线测真实距离。 |
| diameter | 给出圆孔的 `center`；多个同心圆时用 `radius` 指定。 |
| radius | 用 `center`、`radius` 选择真实圆弧，`angle` 为与水平轴的角度，取该弧实际覆盖的方向。 |

排版后坐标已平移，回到源零件时减去报告中的 `translation_mm`。

对成型件的孔槽或台阶，线性标注可指定 `"view":"front"`、`"top"`、`"right"` 或 `"section"`。此时 `p1` 和 `p2` 均以所选单视图左下角为原点，必须命中真实图线；这样剖面尺寸随该视图布局一起移动。未指定 `view` 时沿用整件视图组坐标。

半径尺寸的箭头取真实圆弧上的点，文字在弧旁短引出。尺寸文字按图框的最终大小计算，报告的 `dimension_text_height_mm` 是模型空间字高，`dimension_paper_height_mm` 是按 A4 横向图框换算的纸面字高。

## 导出打样路径

在同一条 `build` 命令末尾加上 `--machine-paths <新目录>`。每种可展开件生成一个本地原点的毫米 DXF，`manifest.json` 将文件映射到作业单件号、每套数量、展开尺寸及图元数。围框与盖片的模板及补偿需有确认依据。成型视图与剖面在 `skipped` 中列出。打开单件 DXF 核对外形尺寸，再在打样机软件中确认 `CUT` 层选切刀、`FOLD` 层选压轮，检查孔槽和折位预览。

手挽孔有工艺指定的定位基准时，可在 `dimensions` 中指定板内水平或垂直尺寸。一个取点在孔的实际边缘，另一个取点在对齐的指定板边或折线上。这样能按工程图的基准标定位净距。例如，孔到右板边的水平净距用 `type: "x"`、`placement: "inside"`，两个取点使用相同的 y 坐标。异形手孔的总高由孔边最高点与最低点量取。

## 瓦楞纸板的方向

先确认材料为瓦楞板。件型可由作业单的 `part_type` 指定；内部件号或名称有歧义时填写此项。常规默认值如下。

| 件型 | `part_type` | 图内楞向 |
| --- | --- | --- |
| 围框、各类箱型（含箱体侧板）、刀卡 | `sleeve`、`box`、`divider` | 向上，平行纹线沿展开图局部 +Y |
| 天盖、地盖、天地盖、平卡 | `cap`、`flat_pad` | 万向，椭圆内标 `#!` |

件型已有规则时可以省略 `flute`。当前件的工艺单或同版设计明确指定其他方向时，用完整的 `flute` 覆盖默认值并填写依据。纹线角 `angle_deg` 在最终展开图或选定视图中量取，水平向右为 0°，逆时针为正，按 180° 周期处理。

```json
{"flute": {"symbol": "triangle", "angle_deg": 90, "basis": "工艺单明确楞纹沿本片高度"}}
```

`symbol` 可填 `triangle`、`circle` 或 `omni`。前两种填写纹向角度。`omni` 表示万向。显式指定方向时在 `basis` 写清依据。仅要调整默认符号的位置时，可在 `flute` 里只给 `center_mm` 及适用的 `view`。常见瓦楞材料说明可自动识别；自定义材料可用 `corrugated: true` 明确，明确使用其他板材时可标 `false`。混合件须按实际用料与工艺分开核实。

平板与展开图在材料内部自动选择避开孔、切口、折线和标注的位置。需要指定位置时，`flute.center_mm` 为展开图的局部平面坐标。多视或剖面图还要在 `flute.view` 中选定 `front`、`top`、`right` 或 `section`，并给出相对于该视图左下角的 `center_mm`，以明确符号所在的实际材料面。报告中的 `flute_mark` 记录符号、角度、依据、图层和排版平移前的中心。裁切导出只选加工图层。

## 题签和本机设置

每框使用原图的优纳伯矢量 Logo 和固定栏名。可填客户名称、产品型号、图纸名称、图纸编码、制图人、审核人、业务员、单位、比例、版本，以及变更1至变更3。页码默认开启，以最终实际生成的图框数为总页数，从左向右显示“第1页、第2页……”。单框显示“共1页、第1页”。需要留空时可设 `--set 页码 关闭`，用 `--clear 页码` 恢复默认自动编号。仅本次留空可在作业单的 `title_values` 中填写 `"页码": ""`。比例按用户提供的值填写。历史作业中的 `"title_labels": false` 可改为 `true` 或删除，以恢复固定栏名。

```sh
python scripts/draw.py title-profile
python scripts/draw.py title-profile --set 制图人 张工 --set 页码 自动
python scripts/draw.py title-profile --clear 制图人
```

命令返回本机配置路径及当前值。Windows 默认保存于 `%LOCALAPPDATA%/packaging-model-to-cad/title-profile.json`，macOS 使用当前用户的 Application Support，Linux 使用用户配置目录。需要在同一账户下区分工作环境时，可将 `PACKAGING_CAD_CONFIG_DIR` 指向独立目录的绝对路径。更新后的字段从下次生成起生效。已有 DWG 如需采用新值，可按原作业单生成新版本。

仅本次使用的值写在作业单顶层。例如下面的设置在本次图上填写图号并将审核人留空，之后的作业继续读取本机设置。

```json
{"title_values": {"图纸编码": "PK-012", "审核人": ""}}
```

图形旁的制造备注独立于右下题签。同一件的 `notes` 可写一段文字或多行数组，省略时“备注：”一栏留空。瓦楞方向在材料内部以图形符号表示。
