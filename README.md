# xos-digi-jietou

把布尔逻辑表达式画成**可直接查看、语义不变**的逻辑电路图。

输入一行表达式，得到一张标注了输入、输出、门类型与连线的 SVG；支持化简、限定门种类、
控制是否允许反相输入、限制门数与层级。纯 Python 标准库实现，零依赖，可离线运行。

> Turn a boolean expression into a readable, semantics-preserving logic circuit diagram.
> Pure standard library, no dependencies. Outputs SVG / Mermaid / text netlist / JSON.

## 为什么不是"画个图"那么简单

- **逻辑不变**：每次出图前，把生成的网表在全部 `2^n` 种输入组合上仿真，与原始表达式
  逐位比对，不一致直接报错，不会交付错图。
- **真的化简**：内置 Quine–McCluskey 精确最小覆盖（不是启发式），`--simplify minimal`
  给出最小两级与或式 / 或与式。
- **尊重工艺约束**：只用 NAND、只用 NOR、禁止反相引脚、门数/层级上限，都会在合成阶段
  生效，超限直接失败而不是悄悄违反。
- **画得像教科书**：正交走线、按到达高度排布的布线通道（线多时通道自动加宽）、扇出汇合点、
  **交叉处半圆跨线弧**；引脚高度对齐驱动线以减少无谓折角，跨列连线走门行空档而不从门体
  后面穿过；国标（GB/T 4728）与国际通用（IEEE）两套门符号。
- **两种符号体系**：`--symbols gb`（默认）矩形门 + `&`/`≥1`/`=1`/`1`；`--symbols ansi`
  特征形状。
- **按纸上的写法输入**：`F = AB + CD`、`Y = A'B + AB'`、`(A+B)(C+D)`、`S = A⊕B⊕Ci`
  都能原样传入——大写连写是相乘、相邻操作数是相乘、`+` 是或、`'` 是取反，
  含小写字母的名字（`cin`、`Cin`）整体保留。脚本会打印 `note: read 'AB+CD' as
  'A & B | C & D'`，图标题仍是你原来的写法。
- **卡诺图**：4 变量以内默认把卡诺图附在电路图下方（Gray 码坐标轴、跨边界分组、分组图例），
  格值取自网表仿真而不是抄表达式，所以与图上方的门必然一致。

## 环境

- Python 3.9+（开发与验证使用 3.13）
- 无第三方依赖，无网络访问

## 快速开始

```bash
git clone <repo-url> xos-digi-jietou
cd xos-digi-jietou

# 1. 基本出图（教材式写法也可以：F = AB + CD）
python scripts/generate_circuit.py "a & b | c & d" -o circuit.svg
python scripts/generate_circuit.py "F = AB + CD" -o f.svg

# 2. 全加器 Sum，保留异或门，国际通用符号
python scripts/generate_circuit.py "a ^ b ^ cin" --gates XOR,AND,OR --symbols ansi -o fa-sum.svg

# 3. 全加器 Carry，只用 NAND 做两级实现，国标符号（默认）
python scripts/generate_circuit.py "a & b | a & cin | b & cin" \
    --gates NAND --simplify minimal -o fa-carry.svg

# 4. 嵌入 GitHub 的 Mermaid
python scripts/generate_circuit.py "(a | b) & (c | d)" -f mermaid

# 5. 只校验，不出图
python scripts/generate_circuit.py "a & ~a | b" --check

# 6. 全加器一次画两个输出，共享的门只出现一次
python scripts/generate_circuit.py \
    "sum = a ^ b ^ cin; carry = a & b | a & cin | b & cin" -o fa.svg

# 7. 手上是真值表：Σm(1,3,5,7) over a,b,c
python scripts/generate_circuit.py --minterms "1,3,5,7" --vars a,b,c -o y.svg
```

不传 `-o` 时结果直接写到标准输出，不落盘。

## 表达式写法

```
运算符  ~ ! '   (NOT)      & *   (AND)      | +   (OR)      ^   (XOR)
关键字  AND  OR  NOT  XOR（大小写均可）
优先级  NOT > AND > XOR > OR，可用括号改变
```

默认（`--notation auto`）还接受教材式简写，直接照抄不用改写：

```
F = AB + CD        ->  F = A & B | C & D        大写连写 = 相乘
Y = A'B + AB'      ->  A' & B | A & B'          ' 是后缀取反
(A+B)(C+D)         ->  (A | B) & (C | D)        相邻操作数 = 相乘
S = A ⊕ B ⊕ Ci     ->  S = A ^ B ^ Ci           Unicode 运算符同义
A̅B + AB̅           ->  ~A & B | A & ~B          从 PDF 复制来的上划线也算取反
cin、Cin、sel0     ->  一个变量                  含小写字母/数字的名字整体保留
```

规则只有三条：全大写连写是相乘、两个操作数相邻补 `&`、含小写字母的名字不拆。
所以 `EN`、`CLK` 这类全大写信号名会被拆开，请写成 `En`，或加 `--notation strict`
（关闭全部简写）并显式写运算符；`--notation textbook` 连 `ab` 也拆成 `a & b`。
变量名以字母或 `_` 开头，仅含字母数字下划线，长度 ≤ 12，最多 16 个变量。
细节见 [`references/expression-syntax.md`](references/expression-syntax.md)。

## 参数

| 参数 | 取值 | 默认 | 作用 |
|---|---|---|---|
| `--gates` | `AND,OR,NOT,NAND,NOR,XOR,XNOR` / `all` | `all` | 可用门类型 |
| `--no-input-inversion` | flag | 关 | 禁止反相引脚，每次取反都要一个门 |
| `--simplify` | `none` / `basic` / `minimal` | `basic` | 化简级别 |
| `--form` | `auto` / `sop` / `pos` | `auto` | 两级式目标形式 |
| `--max-gates` | 整数 | 不限 | 门数上限 |
| `--max-levels` | 整数 | 不限 | 逻辑深度上限 |
| `--var-case` | `keep` / `upper` / `lower` | `keep` | 变量名大小写规范化 |
| `--symbols` | `gb` / `ansi`（`ieee`、`us` 同义） | `gb` | 门符号：国标(GB/T 4728) / 国际通用(IEEE) |
| `--theme` | `light` / `dark` | `light` | 纸面黑白 / 深色 |
| `-f/--format` | `svg,text,mermaid,json` | `svg` | 输出格式，可逗号组合 |
| `-o/--out` | 路径 | stdout | 输出文件或目录 |
| `--check` | flag | 关 | 只校验，打印 JSON 报告 |
| `--show-nets` | flag | 关 | 在图上标注内部网络名 |

完整语义、报错条件与退出码见 [`references/parameters.md`](references/parameters.md)。

## 输出

| 格式 | 用途 |
|---|---|
| `svg` | 默认，自包含矢量图，浏览器直接打开 |
| `text` | 稳定行序的网表，适合 code review / diff |
| `mermaid` | GitHub、GitLab、Notion 原生渲染 |
| `json` | 程序消费，含完整约束配置与每条连线 |

字段说明见 [`references/output-formats.md`](references/output-formats.md)。

## 两种门符号

| | `--symbols gb`（默认，GB/T 4728 / IEC） | `--symbols ansi`（IEEE 特征形状） |
|---|---|---|
| 与 | 矩形 + `&` | D 形 |
| 或 | 矩形 + `≥1` | 弧形 |
| 异或 | 矩形 + `=1` | 弧形 + 前弧 |
| 非 | 矩形 + `1` + 输出小圆 | 三角形 + 小圆 |
| 与非/或非/同或 | 上述符号 + 输出小圆 | 上述符号 + 输出小圆 |

两种体系共用同一套布局与布线，切换只影响门的外观。

图的读法：左侧输入、右侧输出都是实心方块；扇出汇合处画实心圆点；
两条线交叉时，横向那条画半圆跨线弧且**不加点**，所以"有点=连接，有弧=不连接"。

## 卡诺图

`--kmap auto`（默认）在变量数 ≤ 4 时自动附一张卡诺图；5 变量及以上默认不画，
需要时用 `--kmap on`（最多 6 变量，再多就不值得看了），`--kmap off` 彻底关闭。

```bash
python scripts/generate_circuit.py "a & b | c & d" -o km.svg        # 默认带卡诺图
python scripts/generate_circuit.py "a&b|c&d&e" --kmap on -o km5.svg # 5 变量：两块 4x4 面板
python scripts/generate_circuit.py "a&b|c&d" --kmap off -o plain.svg
```

读法：坐标轴按 Gray 码排（`00 01 11 10`），5、6 变量时分面也按 Gray 码排，所以
"相邻"始终等于"只差一位"。分组框对应当前式子的每一项——与或式圈 1、或与式圈 0；
跨越首尾边界的组会画成两段，同色即同组。想让分组正好是最小覆盖，配
`--simplify minimal`。分组超过 6 个时不再画框（颜色不够区分），只在图下说明。

## 目录结构

```
xos-digi-jietou/
├── SKILL.md                     # Agent Skill 说明（能力、工作流、边界）
├── README.md
├── LICENSE
├── agents/openai.yaml           # Skill 的 UI 元数据
├── scripts/
│   ├── generate_circuit.py      # 命令行入口（参数解析、编排、退出码）
│   ├── logic_core.py            # 解析 / 校验 / 化简 / 门级映射 / 网表仿真
│   ├── svg_render.py            # 分层布局、正交走线、门符号、主题
│   ├── kmap_render.py           # 卡诺图：格值、分组、面板排版
│   └── text_render.py           # 文本网表 / Mermaid / JSON
├── references/
│   ├── expression-syntax.md
│   ├── parameters.md
│   └── output-formats.md
├── examples/expressions.txt
├── tests/test_logic_core.py     # python -m unittest discover -s tests
└── evals/evals.json             # 触发与边界用例
```

## 设计与实现要点

1. **词法 → 语法**：手写递归下降，逐字符带位置报错（`position 7: ...`）。
2. **校验**：括号平衡、保留字、变量命名与数量、表达式长度，全部在解析期拒绝。
3. **化简**：`basic` 走恒等式重写；`minimal` 走真值表 + Quine–McCluskey，
   用精确最小覆盖（先取本质质蕴涵，再分支定界），不是贪心近似。
4. **门级映射**：按可用门集合选合成策略（与或 / NAND-NAND / NOR-NOR / De Morgan 兜底），
   相同子表达式自动共享（hash-consing）。
5. **布局与布线**：最长路径分层 → 重心法排序 → 逐列堆叠 → 引脚避让与对齐。门内引脚
   按驱动线的高度从上到下编号（与/或/异或可交换，编号不影响逻辑），扇入因此成为一束
   互不相交的嵌套线；引脚若与驱动线只差几个像素，移动门体使线一次直连；仍差一截的，
   才在通道里做一次可见的台阶。每个网络按进入通道时的高度分配独立通道，最上面的引脚
   用最靠门的通道，所以引脚行的横段很短、彼此也不交叉；通道宽度随线数增长，不会把线
   挤成栅格。跨列连线先试"一次台阶"直连，被门体挡住才走门行之间的空档；交叉点在横向
   线段上插入半圆跨线弧，只有真正的 T 形汇合才画圆点。
6. **卡诺图**：格值不是从表达式文本重新解释，而是把网表在全部 `2^n` 种输入上仿真，
   所以图与门永远同源；分组框来自实际实现的两级式（`as_sop_terms` / `as_pos_sums`
   给出的乘积项与和项），因此每一圈都能在图里找到对应的门。跨边界的组按"循环连续段"
   切开，画成两段而不是一个横跨整行的框。
7. **自检**：运行期把网表在 `2^n` 输入上仿真，与化简前函数比对；布线连通性由
   `tests/` 保证——每条连线的两端都必须有线段落点。

## 限制

- 仅组合逻辑：不支持触发器、时钟、反馈环。
- 输入 ≤ 16 个变量；`minimal` 化简 ≤ 12 变量。
- 门按 2 输入绘制（NOT 为 1 输入）；NAND/NOR 两级实现的合并门按项数取扇入。
- 不输出网表级时序/扇出分析。

## 许可

MIT，见 [LICENSE](LICENSE)。
