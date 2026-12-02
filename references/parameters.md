# 参数参考

所有参数都可以组合使用。命令行入口：

```bash
python scripts/generate_circuit.py "<expression>" [options]
```

## 1. 表达式输入

| 参数 | 说明 |
|---|---|
| `expression`（位置参数） | 表达式字符串，或 `名称 = 表达式; 名称 = 表达式` 的多输出写法 |
| `--expr-file PATH` | 从 UTF-8 文本文件读取（首尾空白会被去除，空文件报错） |
| `--minterms LIST` | 用最小项定义函数，见 §11 |
| `--vars A,B,C` | 最小项的变量表，最左为高位 |
| `--notation MODE` | 表达式写法：`auto`（默认）/ `textbook` / `strict`，见 §14 |

位置参数与 `--expr-file` 互斥；`--minterms` 与这两者互斥；都不给时报 "no expression given"。

三种输入形态：

```bash
"a & b | c"                                     # 单输出，输出名默认 y
"sum = a ^ b ^ cin; carry = a & b | a & cin"    # 多输出，见 §12
--minterms "1,3,5,7" --vars a,b,c               # 真值表，见 §11
```

## 2. 门类型集合 `--gates`

```
--gates all                      # 默认：NOT,AND,OR,NAND,NOR,XOR,XNOR 全开
--gates AND,OR,NOT               # 经典与或式
--gates NAND                     # 只用 NAND（两级 NAND-NAND）
--gates NOR --form pos           # 只用 NOR（两级 NOR-NOR，自动转 POS）
--gates XOR,AND,OR               # 保留异或门
```

大小写不敏感；`&`、`|`、`^`、`!`、`AND2` 等别名也接受。未知门名报错并列出合法集合。

### 各集合的合成策略

| 可用门 | 合成方式 | 说明 |
|---|---|---|
| 含 AND 与 OR | 与或式：每个乘积项一棵 AND 树，再用 OR 汇总 | 最直观，默认 |
| 仅 NAND | 两级 NAND-NAND：每项先 NAND 得到 `~乘积`，末端 NAND 汇总 | 合并门扇入 = 项数 |
| 仅 NOR | 两级 NOR-NOR，需要 POS 形式，`--form auto` 会自动切成 `pos` | 合并门扇入 = 和项数 |
| AND + NOT（无 OR） | 用 De Morgan：`a|b = ~(~a & ~b)` | 门数增加 |
| OR + NOT（无 AND） | 用 De Morgan：`a&b = ~(~a | ~b)` | 门数增加 |
| 仅 XOR/NOT | 无法合成与/或 | 报 constraint error |

`XNOR` 只在门集合里出现，语法中没有 XNOR 运算符；需要同或时写 `~(a ^ b)`。

## 3. 输入反相 `--no-input-inversion`

控制**反相引脚（bubble）**是否允许：

| 模式 | 行为 | 门数影响 |
|---|---|---|
| 默认（允许） | 任何需要取反的信号可以直接在消费端画成反相引脚，不消耗门 | 最省门 |
| `--no-input-inversion` | 每次取反都必须实例化一个门：优先 NOT，否则 `NAND(x,x)` / `NOR(x,x)` | 门数增加，图更长 |

关闭后如果门集合里既没有 NOT 也没有 NAND/NOR，取反无法实现，报约束错误：

```
constraint error: need an inversion for literal ~a, but the gate set {AND} has no NOT/NAND/NOR
```

## 4. 化简 `--simplify`

| 值 | 行为 |
|---|---|
| `none` | 不重写结构，按书写层次出图（`--form` 被忽略） |
| `basic` | 常量折叠 / 双重否定 / 幂等 / 互补 / 吸收律，保留 XOR |
| `minimal` | 真值表 + Quine-McCluskey 精确最小覆盖，输出两级式（XOR 会被展开） |

`minimal` 上限 12 变量（2^12 行真值表）。超过时报：

```
constraint error: two-level minimisation supports at most 12 variables, got 13
```

## 5. 目标形式 `--form`

| 值 | 结果 |
|---|---|
| `auto` | `minimal` 出 SOP；门集合只有 NOR 时自动切 `pos` |
| `sop` | 最小与或式（乘积项之和） |
| `pos` | 最小或与式（和项之积），用 `negate_nnf` 从补函数推出 |

显式指定 `sop`/`pos` 意味着做最小两级化，`--simplify basic` 也会被提升为
最小化（因为任意多级树无法在不重构的情况下变成 POS）。`--simplify none` 时
该参数被忽略。

## 6. 规模约束

| 参数 | 语义 | 超限表现 |
|---|---|---|
| `--max-gates N` | 门数上限（不含输入/输出/常量） | `gate budget exceeded: 7 gates > --max-gates 5` 退出码 1 |
| `--max-levels N` | 逻辑深度上限（输入到输出经过的门数） | `level budget exceeded: depth 3 > --max-levels 2` 退出码 1 |

深度定义：直接连到输入的信号深度为 0，每个门在其最晚输入的基础上 +1。

## 7. 命名与外观

| 参数 | 说明 |
|---|---|
| `--var-case keep\|upper\|lower` | 输出前统一变量名大小写，`keep` 保持原样 |
| `--symbols gb\|ansi` | 门符号体系，见下 |
| `--theme light\|dark` | `light` 为纸面黑白（黑线、白底、衬线字），`dark` 为深色版 |
| `--title TEXT` | 覆盖图标题（默认 `Logic circuit: <表达式>`） |
| `--show-nets` | 在门输出旁标注内部网络名（`n1`、`n2`…） |

### 门符号体系 `--symbols`

| 类型 | `gb`（默认，GB/T 4728 ≈ IEC 60617） | `ansi`（IEEE / 国际通用特征形状） |
|---|---|---|
| AND | 矩形 + `&` | D 形 |
| OR | 矩形 + `≥1` | 弧形 |
| XOR | 矩形 + `=1` | 弧形 + 前一条弧 |
| NOT | 矩形 + `1` + 输出小圆 | 三角形 + 小圆 |
| NAND / NOR / XNOR | 同 AND/OR/XOR，加输出小圆 | 同左 |

两种符号只影响外观，网表、门数、深度完全一致。几何尺寸也一致，所以同一张图
换符号不会改变布局。别名：`ieee`、`us` 等价于 `ansi`。

## 8. 输出控制

| 参数 | 说明 |
|---|---|
| `-f/--format` | `svg`、`text`、`mermaid`、`json`，可逗号组合；默认 `svg` |
| `-o/--out` | 单个文件，或目录（多格式 / 无扩展名时按目录处理） |
| `--check` | 只校验并打印 JSON 报告，不写图 |
| `--kmap` | `auto`（默认）/ `on` / `off`，见 §13 |
| `-q/--quiet` | 不打印 stderr 摘要 |

不传 `-o` 时结果写到 stdout；多格式必须配 `-o DIR`，否则报错。

写到目录时，文件名由表达式推导：运算符换成单词（`&`→`and`、`|`→`or`、
`^`→`xor`、`~`→`not`），其余非字母数字压成 `-`，最长 60 字符，
例如 `a & b | c` 写成 `a-and-b-or-c.svg`。同一个表达式重复出图会覆盖同名文件，
不同表达式不会互相覆盖。用 `--title` 时优先用标题做文件名。

## 9. 退出码

| 码 | 含义 | 典型原因 |
|---|---|---|
| 0 | 成功 | — |
| 1 | 约束不可满足 | 门数/层级超限、门集合无法合成、反相策略冲突 |
| 2 | 表达式或参数非法 | 语法错误、变量名过长、未知门名、未知格式 |
| 3 | 内部自检/IO 失败 | 网表与表达式不等价、文件读不出/写不进 |

`--check` 成功时同样返回 0，失败返回 1 或 2，适合放进 CI。

## 10. 线路配色 `--wire-colors`

| 值 | 行为 |
|---|---|
| `off`（默认） | 所有线路同一个颜色，纸面黑白/深色两套主题各自定义 |
| `net` | 每个网络一个颜色；同一个输入或同一个门驱动的整条扇出同色 |

- **分配顺序**：输入按表达式里出现的顺序，其次常量，最后按门的生成顺序（`G1`、`G2`…）。
  同一表达式每次运行的配色完全一致，不会因为字典顺序漂移。
- **上限 6 个网络**（`MAX_COLORED_NETS`）。超过时自动退回单色，并在 stderr 打一条
  `warning: --wire-colors net handles at most 6 nets …`，同时建议改用 `--show-nets`。
  不循环复用颜色——复用的颜色会让人以为两条线是同一个网络。
- **跨线弧与汇合点**：弧是横线路径的一部分，自动同色；汇合点取"穿过该点的线段数最多
  的那个网络"的颜色，因此蓝线分叉处的点也是蓝的。
- **主题**：`light` 与 `dark` 各有一套调色板，色相相同、明度不同。两套都按 OKLCH
  生成，两两色差 ≥ 14（light）/ ≥ 15（dark），对比度 ≥ 3.6:1（light）/ ≥ 5.4:1（dark）。
- **不是标准**：国标/IEC 不规定线路颜色，彩色只用于阅读，不要当作电气含义。
  黑白打印或归档请用默认的 `off`。
- 只影响 `-f svg`。`text` / `mermaid` / `json` 不受影响（mermaid 无法稳定地按网络着色）。

## 11. 最小项输入 `--minterms` / `--vars`

手上是真值表而不是表达式时用这组参数：

```bash
python scripts/generate_circuit.py --minterms "1,3,5,7" --vars a,b,c -o y.svg
python scripts/generate_circuit.py --minterms "Σm(0,2,4,6)" --vars x,y,z --check
```

- `--vars` 是变量表，**最左边是高位**：`--vars a,b,c` 里 `a` 是 bit2，`c` 是 bit0，
  所以最小项 5（`101`）表示 `a=1, b=0, c=1`。
- `--minterms` 接受 `1,3,5,7`、`1 3 5 7`、`Σm(1,3,5,7)`、`m(1,3,5,7)` 几种写法。
  重复的最小项会被去掉，不做告警。
- 非法输入都会以退出码 2 结束并指明位置：非整数、越界（≥ 2^n）、`--minterms` 缺
  `--vars`、`--vars` 没有配 `--minterms`。
- 空列表表示常 0，全集表示常 1，两者都会画成常量端子。
- 走的是与表达式相同的化简链路，所以 `Σm(1,3,5,7)` 配 `a,b,c` 会直接化简成 `c`，
  图上只出现真正用到的输入。

## 12. 多输出 `名称 = 表达式; 名称 = 表达式`

一个模块有多个输出时（全加器、译码器、ALU 片段），写成赋值列表：

```bash
python scripts/generate_circuit.py \\
  "sum = a ^ b ^ cin; carry = a & b | a & cin | b & cin" -o fa.svg
```

- 分隔符是 `;`。每段 `名称 = 表达式`，名称必须是合法标识符、不能重复、
  不能与输入变量同名（否则图上分不清端子）。
- 不给名称的段按顺序叫 `y1`、`y2`；整条命令只有一个表达式时仍叫 `y`。
- **共享逻辑只画一次**：两个输出用到同一个 `a & b` 时，画面上只有一个与门，
  它的输出同时接到两处。
- 输出端子的名字就是 `名称`；`--check` 的 `outputs` 字段会给出 `name` 与 `net`
  （网络被改名时两者相同，共享网络时 `name` 是端子名、`net` 是实际网络）。
- 每个输出仍然独立做穷举等价校验，失配信息会指明是哪个输出、哪组输入。

## 13. 卡诺图 `--kmap`

`--kmap` 把卡诺图附在电路图下方，和门电路共用一张 SVG。

| 取值 | 行为 |
|---|---|
| `auto`（默认） | 变量数 1–4 时画，5 个及以上不画 |
| `on` | 总是画，1–6 变量；超过 6 个变量报错（退出码 1） |
| `off` | 从不画 |

```bash
python scripts/generate_circuit.py "a & b | c & d"                  # 4 变量：默认带图
python scripts/generate_circuit.py "a & b | c & d & e" --kmap on    # 5 变量：两块面板
python scripts/generate_circuit.py "a & b | c & d" --kmap off       # 只要电路
```

- **格值**：把网表在全部 `2^n` 种输入上仿真得到，不是重新解释表达式文本，
  所以与图上方的门永远一致（化简、反相输出、共享门都不会让两者分叉）。
- **坐标轴**：Gray 码顺序 `00 01 11 10`；3 变量是 2×4，4 变量是 4×4。
  5、6 变量在 4×4 之上按 Gray 码分面（`e=0 / e=1`，`ef=00/01/11/10`），每面下方标注取值。
- **分组框**：来自当前式子的两级形态——与或式圈 1（每个乘积项一个框），或与式圈 0
  （每个和项一个框）。想要最小覆盖，配 `--simplify minimal`。
  跨越首尾边界的组画成两段，同色即同组；超过 6 个组时不再画框（颜色不够区分），
  图下会说明。
- **多输出**：每个输出一张卡诺图，标题写明输出名（`Karnaugh map — carry`）。
- 只影响 SVG：`--kmap on` 配 `-f text` 之类的组合会报错（退出码 2），
  `--kmap off` 与 `auto` 对其它格式无影响。
- `--check` 的报告里 `kmap` 字段回显该取值，不实际画图。

## 14. 表达式写法 `--notation`

输入端先把纸上的写法归一化成显式运算符，再交给严格的解析器。三档：

| 取值 | 全大写连写 `AB` | 小写连写 `ab` | 相邻操作数 `a'b` | 适用 |
|---|---|---|---|---|
| `auto`（默认） | 拆成 `A & B` | 保持 `ab` 一个变量 | 补 `&` | 教材式写法；已有的显式写法一个字节都不改 |
| `textbook` | 拆 | 拆成 `a & b` | 补 `&` | 连小写连写也按乘积读；多字母名字须自己避开 |
| `strict` | 保持 `AB` 一个变量 | 保持 | 报 `missing operator` | 旧行为、逐字节回归、变量名是大写缩写 |

```bash
python scripts/generate_circuit.py "F = AB + CD"                 # A & B | C & D
python scripts/generate_circuit.py "Y = A'B + AB'"              # A' & B | A & B'
python scripts/generate_circuit.py "(A+B)(C+D)"                 # (A | B) & (C | D)
python scripts/generate_circuit.py "EN & CLK" --notation strict # EN、CLK 两个变量
```

- 只补 `&`。`+ * · ∧ ∨ ⊕ ¬ !` 与关键字本来就有含义，含义不变；改写后的文本统一
  写成 `& | ^ ~`，并在 stderr 打印 `note: read 'AB+CD' as 'A & B | C & D'`。
- 含小写字母、数字或下划线的标识符（`cin`、`Cin`、`sel0`、`a_1`）整体是一个变量名，
  只有 `textbook` 才会拆。
- 归一化只发生在读取表达式这一步；自检、卡诺图、JSON 等内部重解析都走 `strict`，
  所以不会出现二次改写。
- `--check` 的报告里 `notation` 字段回显该取值。
- 语法细节与规则来源见 [`expression-syntax.md`](expression-syntax.md) §3。
