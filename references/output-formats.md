# 输出格式与约定

四种格式共享同一份网表，语义完全一致，只是呈现方式不同。

## 1. SVG（默认，`-f svg`）

- 单文件、自包含、无外部字体或脚本依赖，可以直接双击在浏览器里看，也可以嵌进 HTML。
- 布局：输入在最左（按表达式里出现的顺序自上而下），每级门一列，输出在右。
- 标注：输入/输出用实心方块端子 + 信号名（默认输出为 `F = ...`，命名输出直接写名字），
  门体内部是符号限定符
  （`&` / `≥1` / `=1` / `1`，见 `--symbols`），反相引脚画成小圆，扇出汇合处画实心圆点。
- 走线：正交，每个网络有自己的布线通道；跨列连线走门行之间空档，不会从门体后面穿过；
  两条线交叉时横向那条画半圆跨线弧，且该处不加圆点——**有点=连接，有弧=不连接**。
- 顶部信息区：原表达式、化简后的表达式（`F = ...`，斜体）、门数/类型/深度/化简级别/门集合。
  标题整体位于图形上方，走线不会压到标题。
- 底部脚注：门的扇入说明、符号体系，或第一条告警。
- 卡诺图面板：`--kmap auto` 且变量 ≤ 4 时，电路下方再加一块卡诺图（Gray 码坐标轴、
  格值、分组框、分组图例），多输出时每个输出一块。它与电路同处一张 SVG，分隔线以上是门、
  以下是格子。详见 [`parameters.md`](parameters.md) §13。
- 尺寸由内容决定，`width`/`height` 与 `viewBox` 一致，可无损缩放。

`--wire-colors net` 时每条网络一个颜色（≤6 个网络），跨线弧与汇合点跟随所属网络；
默认 `off` 是单色。详见 [`parameters.md`](parameters.md) §10。

配色由 `--theme` 控制，只用内联属性，不依赖 CSS：

| 元素 | light（纸面） | dark |
|---|---|---|
| 背景 | `#ffffff` | `#0d1117` |
| 线条 / 门轮廓 | `#111111` | `#e6edf3` |
| 门体填充 | `#ffffff` | `#0d1117` |
| 端子方块 | `#111111` | `#c9d1d9` |
| 说明文字 | `#6b6b6b` | `#8b949e` |

字体：`Times New Roman / Songti SC / SimSun` 衬线族，接近实验报告插图；线宽 2.0，
门轮廓 2.2，跨线弧半径 9。

## 2. 文本网表（`-f text`）

面向 diff 和 code review，行序稳定：

```
expression : a&b|c
simplified : c | a & b
stats      : 2 gates (ANDx1 ORx1), depth 2, 3 inputs
gate set   : NOT, AND, OR, NAND, NOR, XOR, XNOR
simplify   : basic / form auto

inputs     : a, b, c

GATE  TYPE  INPUTS                        OUTPUT
------------------------------------------------
G1    AND   a, b                          n1
G2    OR    c, n1                         y

output     : y
```

## 3. Mermaid（`-f mermaid`）

GitHub / GitLab / Notion 原生渲染，适合放进 README 或 PR 描述：

```mermaid
flowchart LR
    in_a(["a"])
    in_b(["b"])
    in_c(["c"])
    g_G1["AND"]
    g_G2["OR"]
    net_n1(["n1"])
    in_a --> g_G1
    in_b --> g_G1
    g_G1 --> net_n1
    in_c --> g_G2
    net_n1 --> g_G2
    g_G2 --> out_y(["y"])
```

- 输入/输出用胶囊形 `(["..."])`，门用矩形 `["TYPE"]`，常量用 `[["1"]]`。
- 节点 id 带命名空间：输入 `in_<名>`、门 `g_G1`、内部网 `net_<名>`、输出 `out_<名>`。
  因此变量名取 `G1`、`n1`，或踩到 mermaid 关键字 `end`/`graph`/`style` 都不会撞 id。
- 中间网络也是节点：`g_G1 --> net_n1 --> g_G2`，不会出现"门没有输出边"的断图。
- 反相引脚写成边标签：`in_a -->|"~a"| g_G1`。

## 4. JSON 网表（`-f json`）

给程序消费，也是唯一包含完整约束配置的格式：

```json
{
  "expression": "a&b|c",
  "simplified": "c | a & b",
  "inputs": ["a", "b", "c"],
  "outputs": [{ "net": "y", "inverted": false }],
  "constants": {},
  "gates": [
    { "id": "G1", "type": "AND",
      "inputs": [{ "net": "a", "inverted": false },
                 { "net": "b", "inverted": false }],
      "output": "n1" }
  ],
  "stats": { "gates": 2, "gate_types": { "AND": 1, "OR": 1 },
             "levels": 2, "inputs": 3, "outputs": 1 },
  "config": { "simplify": "basic", "form": "auto",
              "gates_allowed": ["NOT","AND","OR","NAND","NOR","XOR","XNOR"],
              "input_inversion": true },
  "warnings": []
}
```

字段约定：

| 字段 | 含义 |
|---|---|
| `inputs` | 输入顺序，即图中自上而下的顺序 |
| `outputs[].inverted` | 输出端是否取反（画成输出气泡） |
| `gates[].inputs[].inverted` | 该引脚是否反相（画成输入气泡） |
| `gates[].output` | 该门驱动的内部网络名，或输出名 `y` |
| `stats.levels` | 最长门链长度 = 逻辑深度 |
| `warnings` | 化简/门集合导致的提示（如 XOR 被展开） |

网络命名规则：内部网 `n1..nk` 按门的创建顺序编号，最终输出统一改名为 `y`，
常量网为 `k1..km`。

## 5. `--check` 报告

只校验不出图，字段是上面 JSON 的子集加 `valid`：

```json
{
  "valid": true,
  "expression": "a^b",
  "simplified": "a ^ b",
  "variables": ["a", "b"],
  "stats": { "gates": 1, "gate_types": { "XOR": 1 }, "levels": 1, ... },
  "gate_set": ["NOT", "AND", "OR", "NAND", "NOR", "XOR", "XNOR"],
  "simplify": "basic",
  "form": "auto",
  "warnings": []
}
```

## 6. 等价性校验

出图前会在全部 `2^n` 输入组合上仿真网表，与**化简前**的表达式逐位比对；
不一致时以退出码 3 终止并报 `internal error`，不会写出错误的图。
