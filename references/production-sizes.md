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
| `materials` | 按材料代号分行。`aliases` 为本机同义名，需能唯一匹配。`thickness_mm` 为板厚，`seam_mm` 为钉条宽，`end_trim_mm` 为每张纸板的末段缩减量。缩减栏空白用 `null` 或省略，按零处理。 |
| `corrugated` | 已确认瓦楞材料填 `true`，已确认其他材料填 `false`，未知则省略。 |
| `kinds` | 箱型键为 `sleeve` 围框、`half_box` 半页箱、`full_box` 全页箱、`top_cap` 天盖、`bottom_cap` 地盖。只配置本地已有依据的项目。材料行内的 `kinds` 可覆盖该材料对应箱型的个别规则。 |
| `outer_from_inner_t`、`production_from_inner_t` | 长、宽、高三个方向的板厚倍数。先把外尺寸还原为内尺寸，再由内尺寸求生产尺寸。每一方向按“内尺寸 + 本方向系数 × 板厚”计算。 |
| 箱体摇盖 | 箱型的 `flap_width_factor` 乘箱内宽得到基数。配置 `use_material_flap_allowance: true` 且该材料有 `flap_allowance_mm: [最小加量, 最大加量]` 时，在区间内从小端取可达到的整毫米数；上下限相同则直接加该固定值。其余情形使用 `flap_thickness_factor × 板厚` 作为加量。没有可达整数的区间返回待核。 |
| 配套盖 | 以围框净尺寸起算时，`body_to_cap_inner_t` 给长、宽的围框板厚倍数，`cap_clearance_mm` 给两方向额外间隙，再用盖自身材料换算生产尺寸。实测盖自身内外尺寸时可直接从该尺寸换算。 |

## 试算并核对图形

在配置所在的执行账户运行。三个尺寸按长、宽、高排列，单位 mm。下例与上方虚构配置配套。

```sh
python scripts/draw.py production-sizes sleeve Q-test 149 51 66 --datum inner
```

结果应为两片。每片从左至右为钉条 17.8 mm、长面 150.8 mm、末段宽面 50.8 mm，单片下料 219.4 × 69.3 mm。用于判断是否分片的原始生产展开为 424.4 × 69.3 mm。两片各扣一次；刀线和压线按实际单片尺寸绘制。

可选基准 `--datum inner`、`outer`、`production` 分别表示本件内尺寸、外尺寸、尚未缩减的生产压线跨度。配套盖可用 `--datum body_inner --body-thickness N`，此时长、宽取配套围框的净长、净宽，高取盖本身的内深，`N` 为围框板厚。已确认的成品刀图可直接复用，避免对末段重复扣减。

实际出图使用 `draw.py auto` 或 `draw.py build`。逐件核对成品报告内的 `production_status`。状态 `calculated` 表示已按本机规则计算，`verified_drawing` 表示采用本单已核实的工艺尺寸或刀图，`review` 表示仍需核对。用分件的 `blank_size_mm` 对照最终刀线外包，再量取末段及相邻压线。品名、规格、材质、数量和备注显示在图形右侧；未知材质留空。机用路径还须分别核对孔槽、接头与压线端点。
