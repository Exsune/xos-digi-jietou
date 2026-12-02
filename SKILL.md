---
name: xos-digi-jietou
description: >
  把布尔逻辑表达式画成可直接查看的逻辑电路图（SVG / Mermaid / 文本网表 / JSON），
  在不改变逻辑含义的前提下先化简再映射到门电路。适用于"画逻辑电路图"、"把表达式
  变成门电路"、"化简布尔表达式并出图"、"用 NAND/NOR 实现这个逻辑"、"数字逻辑作业
  图"、"full adder 电路图"等请求。支持限定门种类、控制输入反相、选择化简级别、
  限制门数/层级、变量命名规范化与明暗主题，并对结果做穷举真值表自检。
  支持教材式简写直接输入：`F=AB+CD`、`Y=A'B+AB'`、`(A+B)(C+D)`、`A̅B`、
  `S=A⊕B⊕Ci`，不必先改写成 `&`/`|`。
---

# xos-digi-jietou — 逻辑表达式 → 简洁电路图

## 这个 Skill 做什么

输入一条布尔表达式，输出一张**语义等价**、**标注完整**（输入、输出、门类型、连线与
汇合点）的逻辑电路图。整条链路是确定性的本地计算：

```
表达式文本 → 词法/语法分析 → 合法性校验 → 化简(可选) → 门级映射 → 布局布线 → SVG
```

关键点：**不会为了好看而改变逻辑**。生成后会把网表在全部输入组合上仿真一遍，与原始
表达式逐位比对，不一致直接报错而不是交付错图。

## 何时使用

- 用户给出布尔表达式/真值表文字描述，要一张能看的电路图
- 需要"化简 + 出图"一步完成（卡诺图/QMC 最小化）
- 指定工艺约束：只用 NAND、只用 NOR、不允许输入反相、门数/层级有上限
- 教学/作业/文档里需要可嵌入 GitHub 的 Mermaid 或矢量 SVG

## 何时不要用

| 不要用在这里 | 改用什么 |
|---|---|
| 只要求值或写真值表 | 直接算，不必出图 |
| 时序电路、触发器、时钟、状态机 | 本工具只做组合逻辑；时序部分用状态图或波形图 |
| PCB、网表仿真、时序分析 | 交给 EDA 工具；本工具不校验电气特性 |
| 规模超过「硬性边界」的变量上限 | 按子函数分块化简，再分别出图 |
| 要 `.v` / `.net` 门级网表文件 | 用 `-f json` 取网表自行转换，本工具不写 Verilog |

## 快速开始

```bash
python scripts/generate_circuit.py "a & b | c & d" -o circuit.svg
python scripts/generate_circuit.py "F = AB + CD" -o f.svg          # 教材式简写也能直接给
python scripts/generate_circuit.py "a ^ b ^ cin" --gates XOR,AND,OR --symbols ansi -o sum.svg
python scripts/generate_circuit.py "a&b|c&d" --gates NAND --simplify minimal -o nand.svg
python scripts/generate_circuit.py "a & b | c" -f mermaid          # 打印到 stdout

# 手上有真值表而不是表达式
python scripts/generate_circuit.py --minterms "1,3,5,7" --vars a,b,c -o y.svg

# 一个模块多个输出（共享的门只画一次）
python scripts/generate_circuit.py "sum = a ^ b ^ cin; carry = a & b | a & cin | b & cin" -o fa.svg
```

不给 `-o` 时结果打到标准输出，不落盘、不留临时文件。以上命令在 skill 目录下执行；
从其他目录调用时把脚本写成绝对路径。

## 工作流

1. **取表达式**。用户没给就追问一句，不要猜。**照抄用户的写法**即可：教材式的
   `F=AB+CD`、`Y=A'B+AB'`、`(A+B)(C+D)`、`S=A⊕B⊕Ci` 都能原样传入，脚本先归一化
   再解析（`--notation auto`，默认）。也接受 `& | ^ ~ ! ' + *` 与 `AND OR NOT XOR`。
   输入可以是三种形态：单条表达式；`名称 = 表达式; 名称 = 表达式`（多输出）；
   `--minterms "1,3,5,7" --vars a,b,c`（真值表，`--vars` 从左到右是高位到低位）。
   🛑 STOP：**不要替用户改写表达式**。把 `AB` 手动改成 `A & B`、把 `A'B` 拆错、
   把 `(A+B)(C+D)` 漏掉一个与——这些错都来自手改。只有真的缺内容（`A+`、
   括号没闭合、两套变量名混用）才停下来问，其余原样传，让脚本报位置。
2. **确认三个会改变结果的参数**（其余用默认值即可）：
   - `--gates`：门集合是否限定？默认全开（AND/OR/NOT/NAND/NOR/XOR/XNOR）
   - `--no-input-inversion`：是否禁止反相输入（默认允许）
   - `--simplify`：`none` 照画 / `basic` 代数整理（默认）/ `minimal` 最小两级式
   🔴 CHECKPOINT：用户说了门数或层级上限时，出图前必须核对 `--check` 报出的
   `gates`/`depth`；超了就先把这两个数字报给用户，再问是放宽预算还是改
   `--simplify minimal`，不要自己换参数硬画。
3. **先校验再出图**。不确定输入是否合法时加 `--check`，拿到 JSON 报告（变量表、
   门数、深度、告警）再决定怎么画。
4. **出图并自检**。退出码 0 才代表成功；非 0 时按错误信息调整参数，不要重复同样的调用。
   🔴 CHECKPOINT：交付前确认退出码是 0、目标文件确实生成了；`warnings` 非空时
   要在回复里复述那条告警（例如多输入门的扇入说明）。
5. **交付**。SVG 直接给用户看（≤4 变量时图下方已有卡诺图）；要贴 GitHub/PR 用
   `-f mermaid`；要程序化处理用 `-f json`。

## 图的读法

- **门符号**：`--symbols gb`（默认，国标/IEC）用矩形加限定符 `&`(与)、`≥1`(或)、
  `=1`(异或)、`1`(非)，取反画成输出端小圆圈；`--symbols ansi` 用 IEEE 特征形状
  （`ieee`、`us` 是同一选项的别名）。
- **端子**：左侧输入、右侧输出都是实心方块，旁边是信号名；默认输出写 `F = ...`，
  用户自己命名的输出（`F=AB+CD`、`carry=...`）直接写名字。
- **连线**：正交走线，扇出汇合处有实心圆点；**两条线交叉时横向那条画半圆跨线弧**，
  跨线不加点，所以"有点=连接、有弧=不连接"。
- **避让**：需要跨列的连线走门行之间的空档，不会从门体后面穿过（因此不会有"线断掉"的错觉）。
- **彩色**：`--wire-colors net` 时按网络着色——一个输入或一个门的整条扇出同色，跨线弧和
  汇合点也跟着所属网络变色。超过 6 个网络会退回单色并告警，不会循环用色骗人。
- **输入写法**：默认按教材习惯读——大写字母连写是相乘（`AB` = `A & B`），
  相邻操作数是相乘（`A'B`、`(A+B)(C+D)`），`+` 是或、`'` 是取反；含小写字母的
  名字（`cin`、`Cin`、`sel0`）整体是一个变量。完整规则见下节。
- **卡诺图**：变量数 ≤ 4 时默认附在电路图下方（`--kmap on` 强制到 6 变量，`--kmap off`
  关闭）。格子值来自网表仿真，与图上方的门必然一致；分组框对应当前式子的每一个乘积项
  （或与式则圈 0），跨边界的组画成两段，同色即同组。

## 输入写法：教材式简写直接可用

默认 `--notation auto`，下面这些写法都按左侧含义解析，不需要先改写：

| 用户写的 | 读作 | 规则 |
|---|---|---|
| `F = AB + CD` | `F = A & B \| C & D` | 全大写字母连写 = 相乘，`+` = 或 |
| `Y = A'B + AB'` | `A' & B \| A & B'` | `'` 是后缀取反，紧贴操作数 |
| `(A+B)(C+D)` | `(A \| B) & (C \| D)` | 括号相邻 = 相乘 |
| `A B`、`a'b` | `A & B`、`a' & b` | 空格/相邻也算相乘 |
| `A·B`、`A∧B`、`A∨B`、`A⊕B`、`¬A` | `A & B`、`A \| B`、`A ^ B`、`~A` | Unicode 运算符同义 |
| `A̅B`（字母带 U+0305） | `~A & B` | PDF 复制来的上划线 = 取反 |
| `cin`、`Cin`、`sel0` | 一个变量 | 含小写字母或数字 ⇒ 一个名字，不拆 |
| `EN & CLK` | `E & N & C & L & K` ⚠️ | 全大写多字母会被拆；这类信号名写成 `En`，或加 `--notation strict` 并显式写运算符 |

三档开关：

| `--notation` | 行为 |
|---|---|
| `auto`（默认） | 上面这张表；已有运算符的表达式一个字节都不改 |
| `textbook` | 连小写连写也拆：`ab` → `a & b`（此时多字母名字要自己避开） |
| `strict` | 关闭全部简写：`AB` 是一个变量，相邻操作数报错（旧行为，做回归时用） |

改写只发生在输入端，脚本会打印 `note: read 'AB+CD' as 'A & B | C & D'`；
图标题仍显示用户原来的写法。内部重新解析（自检、卡诺图）一律走严格模式，
所以归一化不可能悄悄改变逻辑。

## 参数速查

| 参数 | 取值 | 默认 | 作用 |
|---|---|---|---|
| `--gates` | `AND,OR,NOT,NAND,NOR,XOR,XNOR` / `all` | `all` | 可用门类型集合 |
| `--no-input-inversion` | flag | 关 | 关闭反相引脚，每次取反都要一个门 |
| `--simplify` | `none` / `basic` / `minimal` | `basic` | 化简级别 |
| `--form` | `auto` / `sop` / `pos` | `auto` | 两级式的目标形式 |
| `--max-gates` | 整数 | 不限 | 门数上限，超限报错 |
| `--max-levels` | 整数 | 不限 | 逻辑级数（深度）上限 |
| `--var-case` | `keep` / `upper` / `lower` | `keep` | 变量显示大小写规范化 |
| `--symbols` | `gb` / `ansi`（`ieee`、`us` 同义） | `gb` | 门符号体系：国标(GB/T 4728) / 国际通用(IEEE) |
| `--theme` | `light` / `dark` | `light` | 配色：纸面黑白 / 深色 |
| `--wire-colors` | `off` / `net` | `off` | 按网络给线路上色，最多 6 个网络 |
| `--notation` | `auto` / `textbook` / `strict` | `auto` | 表达式写法：教材式简写自动展开，见上节 |
| `--kmap` | `auto` / `on` / `off` | `auto` | 电路图下方附卡诺图：≤4 变量默认开，更多需 `on` |
| `--minterms` | `"1,3,5,7"` / `"Σm(1,3,5,7)"` | — | 用最小项定义函数，配 `--vars` |
| `--vars` | `a,b,c` | — | 最小项的变量表，最左为高位 |
| `-f/--format` | `svg,text,mermaid,json` | `svg` | 可用逗号组合，配合 `-o DIR` |
| `-o/--out` | 文件或目录 | stdout | 输出位置 |
| `--check` | flag | 关 | 只校验，输出 JSON 报告 |
| `--show-nets` | flag | 关 | 在图上标注内部网络名 |

参数细节和边界条件见 `references/parameters.md`。

## 结果怎么判断对不对

- **退出码**：0 成功；1 约束不可满足（门数/层级/门集合冲突）；2 表达式非法；3 读写失败。
- **看统计**：`gates` / `depth` 打在 stderr 和 SVG 标题区；门数膨胀说明该用
  `--simplify minimal`。

## 失败了怎么办

| 现象 | 动作 |
|---|---|
| 退出码 1 `gate/level budget exceeded` | 照提示改 `--simplify minimal`，或放宽 `--max-gates` / `--max-levels`；仍不行就换门集合 |
| 退出码 2 `invalid expression: position N: ...` | 按位置修表达式，或读 `references/expression-syntax.md`；同一调用别重试 |
| 退出码 2 `missing operator before ...` | 只有在 `--notation strict` 下才会出现；去掉该参数即可用简写 |
| 退出码 3 | 输出路径不可写：写到用户目录，别写进 skill 目录 |
| 退出码 0 但图不对 | 用 `--check` 看 `simplified` 与 `gates`，再换 `--symbols` / `--simplify` 重出 |
| `can't open file 'scripts/...'` | 没在 skill 目录下执行：`cd` 过去，或用绝对路径 |
| 放宽预算仍报约束错误 | 门集合表达不了该函数（如只有 XOR/NOT），换集合 |

## 资源路由

| 文件 | 什么时候读 |
|---|---|
| `references/expression-syntax.md` | 用户表达式报语法错，或用了不支持的写法 |
| `references/parameters.md` | 需要精确语义、默认值、报错条件、退出码 |
| `references/output-formats.md` | 要解析 SVG/JSON 输出，或接入自动化流程 |
| `examples/expressions.txt` | 想找可复制的样例表达式与推荐参数 |

## 硬性边界

- 组合逻辑 only，无反馈环、无时钟。
- 输入变量 ≤ 16；`minimal` 化简 ≤ 12 变量（2^12 真值表）。
- 门为 2 输入（NOT 1 输入）；NAND/NOR 两级实现里的合并门按项数取扇入。
- 变量名：字母或 `_` 开头，仅字母数字下划线，≤ 12 字符，`AND/OR/NOT/XOR` 为保留字。
- 只写用户要求的那几个文件；不要在工作区留 `.pyc`、`__pycache__`、日志或草稿图。
