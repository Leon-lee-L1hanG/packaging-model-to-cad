# 为自己的模型填写作业单

参考 [examples/job.json](../examples/job.json)。从同一份 STEP 的 `inspect` 输出复制 `step_sha256`。每条 `parts` 记录使用唯一的 `id`、`role: "packaging"`、从 1 开始的 `solid_indices`、`name` 和 `method`。未选实体由报告列出。可附 `material`、`notes`、`quantity` 和 `quantity_basis`。多块相同平板共用一框时须给 `group_basis` 并确认方向、内孔、材料及加工正反面。

| method | 用途 | 应提供的依据 |
| --- | --- | --- |
| profile | 等截面平板、开槽刀卡、含通孔的衬板 | 程序从实体提取截面并核对反拉伸。需要指定观察面或材料方向时，提供装配坐标中的三维方向 `profile_normal` 和 `profile_x_axis`。盲孔、阶梯等不同深度结构宜用剖视。 |
| sleeve | 两片拼成的等厚矩形围框 | 在 `process` 给出 `seam_mm`。两方向压线跨度用 `panel_spans_mm` 或 `panel_adjust_mm`，片高用 `height_mm` 或 `height_adjust_mm`。缺补偿数据按名义中面处理，标为待核。每个围框默认两片。 |
| cap | 等厚矩形盖，带四条开口槽 | 给 `process.slot_mm`、两方向压线跨度、`flap_mm` 或 `flap_adjust_mm`。折边形式与模板相符才选用。每个盖默认一片。 |
| views | 成型件或组件的第三角法正投影 | 使用装配坐标。多实体选择会给出一套组件的主、俯、右视图。可见边与隐藏边分层。 |
| section | 三视图并附准确平面截面 | 给 `section.axis`（x/y/z）、装配坐标 `coordinate_mm`、选择理由 `basis` 和 `confirmed: true`。剖切线应穿过待说明的腔、台阶或盲槽。 |

围框和盖的绝对跨度与调整量按同一对面板顺序给出，两者择一。依据当前模型核对程序报告中的 `outside_mm`、`midplane_mm`、`applied_panel_spans_mm` 及实际尺寸。工艺有来源时，把来源写入 `process.basis` 并用 `confirmed` 表示该来源是否已确认。分件数与模型实例不同，须说明每套实际用量。

## 局部标注与排版

尺寸用毫米。在平板展开的本地二维坐标中，外接范围左下角归零。主视、俯视和剖视的位置见几何报告的 `views[].origin_mm`。需先看到分件几何时，在独立工作目录运行：

```sh
python scripts/model_geometry.py scene.step job.json work/parts.dxf --report work/geometry.json
```

程序会标注平板外形、可识别的圆孔和孔位、位于边缘的半圆缺口，以及有几何依据的矩形槽宽深、边距、槽间净距和压线位置。投影件的尺寸运用各自视图的局部轮廓。核对每一种特征的定位基准、阵列和工艺要求后，在部件的 `dimensions` 数组补充关键尺寸。

| type | 取点和参数 |
| --- | --- |
| x、y | `p1`、`p2` 取实际特征点。水平尺寸的 `side` 可选 top/bottom，垂直可选 left/right，`row` 从 1 开始向外分层。 |
| aligned | `p1`、`p2` 取实际端点，`offset_mm` 为带符号的法向偏移。尺寸沿两点连线测真实距离。 |
| diameter | 给出圆孔的 `center`；多个同心圆时用 `radius` 指定。 |
| radius | 用 `center`、`radius` 选择真实圆弧，`angle` 为与水平轴的角度，取该弧实际覆盖的方向。 |

排版后坐标已平移，回到源零件时减去报告中的 `translation_mm`。

默认题签保留格线和固定栏名，填写值由下载者自行补全。历史作业若显式设了 `"title_labels": false`，改为 `true` 或删除该项即可恢复栏名。公共题签不带企业 Logo。图形旁的品名、材料、数量和工艺备注照常生成。
