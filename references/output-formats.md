# 输出格式与约定

四种格式共享同一份网表，语义完全一致，只是呈现方式不同。

## 1. SVG（默认，`-f svg`）

- 单文件、自包含、无外部字体或脚本依赖，可以直接双击在浏览器里看，也可以嵌进 HTML。
- 布局：输入在最左（按表达式里出现的顺序自上而下），每级门一列，输出在右。
- 标注：输入/输出名、每个门体内的门类型、反相引脚的小圆圈、多路扇出的汇合点。
- 顶部信息区：原表达式、化简后的表达式（`F = ...`）、门数/类型统计/深度/化简级别/门集合。
- 底部脚注：门的扇入说明，或第一条告警。
- 尺寸由内容决定，`width`/`height` 与 `viewBox` 一致，可无损缩放。

配色由 `--theme` 控制，两套主题都只使用内联属性，不依赖 CSS：

| 元素 | light | dark |
|---|---|---|
| 背景 | `#ffffff` | `#0d1117` |
| 门体填充 | `#f8fafc` | `#161b22` |
| 门体描边 | `#1f2937` | `#c9d1d9` |
| 连线 | `#475569` | `#8b949e` |
| 输入/输出强调色 | `#1d4ed8` | `#79c0ff` |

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
    a(["a"])
    b(["b"])
    G1["AND"]
    G2["OR"]
    a --> G1
    b --> G1
    G1 --> G2
    G2 --> y(["y"])
```

- 输入/输出用胶囊形 `(["..."])`，门用矩形 `["TYPE"]`，常量用 `[["1"]]`。
- 反相引脚写成边标签：`a -->|"~a"| G1`。
- 内部网络直接用网名做节点 id，不做额外包装。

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
