# 从模型尺寸换算纸板生产尺寸

在保存工艺参数的电脑上运行换算。技能包提供计算程序。工厂用的材料表、补偿系数和机台幅面保存在该电脑，随包示例使用虚构材料。

## 本机参数文件

将 `production-profile.json` 放在运行出图命令的账户配置目录，与 `title-profile.json` 同级。Windows 用 `%LOCALAPPDATA%/packaging-model-to-cad/`，macOS 用 `~/Library/Application Support/packaging-model-to-cad/`，Linux 用 `$XDG_CONFIG_HOME/packaging-model-to-cad/` 或 `~/.config/packaging-model-to-cad/`。已设置 `PACKAGING_CAD_CONFIG_DIR` 时，直接使用它指定的绝对目录。请在本地编辑器填写工艺数据，豆包云端可使用无参数的核对流程。不要将厂内配置放入模型附件、技能目录、公开仓库或云端对话。

下面这份配置可直接试算一个虚构围框，各数值只用于演示文件格式。

```json
{
  "schema_version": 1,
  "sheet_limit_mm": [378, 173],
  "materials": {
    "Q-test": {
      "aliases": ["demo sleeve board"],
      "thickness_mm": 2.4,
      "seam_mm": 17.8,
      "end_trim_mm": 1.7,
      "corrugated": true
    }
  },
  "kinds": {
    "sleeve": {
      "outer_from_inner_t": [1.5, 1.25, 2.75],
      "production_from_inner_t": [0.75, 0.625, 1.375]
    }
  }
}
```

| 字段 | 如何填写 |
| --- | --- |
| `sheet_limit_mm` | 机台接受的整片长、宽，单位 mm。 |
| `default_slot_mm` | 配置顶层的标准开槽宽度，单位 mm。适用于缺少单独槽宽的标准纸箱摇盖和开槽盖。已确定的本单槽宽填写在作业单 `process.slot_mm`。 |
| `materials` | 按材料代号分行。`aliases` 为本机同义名，需能唯一匹配。`thickness_mm` 为板厚，`seam_mm` 为钉条宽，`end_trim_mm` 为每张纸板的末段缩减量。缩减栏空白用 `null` 或省略，按零处理。 |
| `corrugated` | 已确认瓦楞材料填 `true`，已确认其他材料填 `false`，未知则省略。 |
| `kinds` | 箱型键为 `sleeve` 围框、`half_box` 半页箱、`full_box` 全页箱、`top_cap` 天盖、`bottom_cap` 地盖。只配置本地已有依据的项目。材料行内的 `kinds` 可覆盖该材料对应箱型的个别规则。 |
| `outer_from_inner_t`、`production_from_inner_t` | 长、宽、高三个方向的板厚倍数。先把外尺寸还原为内尺寸，再由内尺寸求生产尺寸。每一方向按“内尺寸 + 本方向系数 × 板厚”计算。 |
| 箱体摇盖 | 有同版平展时，沿各端实测摇盖，保留长短差及槽口。矩形简化模型有本单已核的 `process.flap_mm` 时取工单值。半页箱有已确认的 `flap_allowance_mm` 时，以内宽的一半为基数，在允许的加量范围内凑整。固定加量按所列数值。缺这项依据时，半页箱按生产宽的一半出参考图，全页箱交成型核对图。 |
| 配套盖 | 单件盖按实测盖壁和板厚计算。用围框净尺寸配盖时，`body_to_cap_inner_t` 是围框板厚倍数，`cap_clearance_mm` 为长、宽两方向的额外配合量。`body_cap_height_basis` 默认为 `inner`。若配套表的高度已经是生产折深，则设为 `production`，该高度直接用于画图。 |

## 试算并核对图形

在配置所在的执行账户运行。三个尺寸按长、宽、高排列，单位 mm。下例与上方虚构配置配套。

```sh
python scripts/draw.py production-sizes sleeve Q-test 149 51 66 --datum inner
```

结果应为两片。每片从左至右为钉条 17.8 mm、长面 150.8 mm、末段宽面 50.8 mm，单片下料 219.4 × 69.3 mm。用于判断是否分片的原始生产展开为 424.4 × 69.3 mm。两片各扣一次；刀线和压线按实际单片尺寸绘制。

先用未扣减的整张展开判断分片。再用每片实际排在末尾的那一面计算余长。已有正缩减量且余长尾数为 0.5 mm 时，在上下 0.5 mm 内取能维持正退让的整数。两个整数都可用时优先留料较多者。材料缩减栏空白或为零时保留原段长。同版签认刀图依原刀边绘制。校验时量取末条竖压线至自由刀边，再核算单片总长；钉条本身带 0.5 mm 时，总长仍可能带 0.5 mm。

云端缺材料参数时，若四壁半页箱的同版平展能证明末段相对其对面已有退让，可按上述原则微调核对稿。用该单报告记录原末段、调整后末段和待核原因。保留槽宽、其余箱面和原工单的机用条件。

可选基准 `--datum inner`、`outer`、`production` 分别表示本件内尺寸、外尺寸、尚未缩减的生产压线跨度。配套盖可用 `--datum body_inner --body-thickness N`，此时长宽取围框净长、净宽，高按本机的配套盖高基准填写，`N` 为围框板厚。已确认的成品刀图可直接复用，避免对末段重复扣减。

半页箱按各面压线中心距、摇盖深度、箱高及整张下料尺寸核对。居中且同宽的槽只需标一次槽宽。偏心槽单独定位。生产尺寸保留有效小数，读数应与 CAD 实体一致。回执中 `flap_basis=reference` 表示摇盖为参考值。

实际出图使用 `draw.py auto` 或 `draw.py build`。逐件核对成品报告内的 `production_status`。状态 `calculated` 表示已按本机规则计算，`verified_drawing` 表示采用本单已核实的工艺尺寸或刀图，`review` 表示仍需核对。用分件的 `blank_size_mm` 对照最终刀线外包，再量取末段及相邻压线。品名、规格、材质、数量和备注显示在图形右侧；未知材质留空。机用路径还须分别核对孔槽、接头与压线端点。
