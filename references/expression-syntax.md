# 表达式语法与校验规则

## 1. 运算符

| 运算 | 可用写法 | 说明 |
|---|---|---|
| 取反 NOT | `~a`、`!a`、`¬a`、`a'`、`a′` | 一元，可叠加 `~~a` |
| 与 AND | `a & b`、`a * b`、`a · b`、`a ∧ b`、`a AND b` | 二元，可链式 `a & b & c` |
| 或 OR | `a \| b`、`a + b`、`a ∨ b`、`a OR b` | 二元，可链式 |
| 异或 XOR | `a ^ b`、`a ⊕ b`、`a XOR b` | 二元，可链式 `a ^ b ^ c` |

关键字 `AND OR NOT XOR` 大小写均可（`and`/`AND` 等价），但整体必须全大写或全小写；
混合大小写（`And`）会被当成变量名。

## 2. 优先级与结合性

从高到低：

```
()  >  NOT(前缀 ~ / 后缀 ')  >  AND  >  XOR  >  OR
```

`AND`/`OR`/`XOR` 左结合，且同层可写成 n 元链。等价关系示例：

```
a | b & c        ==  a | (b & c)
~a & b           ==  (~a) & b
a ^ b ^ c        ==  (a ^ b) ^ c
a' & b'          ==  (~a) & (~b)
```

## 3. 运算符必须显式

不支持隐式与。下面四条是最常踩的坑，前两条会直接报语法错误：

```
a'b       ->  写成 a' & b     （报 "missing operator before 'b'"）
a (b)     ->  写成 a & (b)    （报 "missing operator before '('"）
ab        ->  这不是 a 与 b，而是一个名为 ab 的变量：不报错，图上只有一个输入
a NAND b  ->  NAND 不是中缀运算符，写成 ~(a & b)
```

这是刻意设计：允许隐式与会让 `ab` 在"一个变量"和"a 与 b"之间产生歧义，
所以多字母名字一律当成单个变量，两个变量的与必须写 `&`。

## 4. 变量命名规范

| 规则 | 说明 |
|---|---|
| 首字符 | 字母或下划线 |
| 其余字符 | 字母、数字、下划线 |
| 长度 | ≤ 12 字符 |
| 数量 | ≤ 16 个不同变量 |
| 保留字 | `AND`、`OR`、`NOT`、`XOR`（全大写或全小写时视为运算符） |
| 大小写 | 敏感：`a` 与 `A` 是两个不同变量 |
| 推荐 | `a`、`b`、`sel0`、`cin` 这类短名，图里更清爽 |

`--var-case upper|lower` 可以在输出前统一改名（不改逻辑，只改显示）。

## 5. 常量

只支持 `0` 和 `1`。其他数字（`2`、`10`）报错：

```
position 0: only 0 and 1 are valid constants, got '2'
```

常量会被化简：`a & 0 → 0`、`a | 1 → 1`、`a ^ 1 → ~a`。整条表达式化简成常量时，
图中用一个常量框直接接到输出。

## 6. 常见报错与修复

| 报错 | 原因 | 修复 |
|---|---|---|
| `unexpected end of expression` | 表达式以运算符结尾，如 `a &` | 补全右操作数 |
| `'(' is never closed` | 括号未闭合 | 补 `)` |
| `unexpected ')'` | 多余的右括号 | 删除 |
| `missing operator before 'b'` | 隐式与 | 显式写 `&` |
| `NAND is not an infix operator` | 把 `NAND` 当二元运算符 | 写成 `~(a & b)` |
| `unexpected character '$'` | 非法字符 | 只用支持的符号 |
| `variable 'sel_very_long' is longer than 12 characters` | 变量名过长 | 缩短 |
| `expression is longer than 4000 characters` | 表达式过长 | 拆分子表达式 |

## 7. 化简语义

| 级别 | 做什么 | 什么时候用 |
|---|---|---|
| `none` | 完全按书写结构出图，只做括号还原 | 讲"原式长什么样" |
| `basic` | 常量折叠、双重否定、幂等、互补、吸收律；保留 XOR 结构 | 默认，结构贴近原式且去掉明显冗余 |
| `minimal` | 真值表 + Quine-McCluskey 精确最小覆盖，输出两级式 | 关心门数/深度，或要 SOP/POS 标准形 |

注意：`minimal` 会把 XOR 展开成 AND/OR，因此异或密集型表达式在 `minimal` 下门数
反而可能变多；这类表达式用 `basic` + `--gates XOR,...` 更省门。

## 8. 等价性保证

`minimal` 与 `basic` 都基于恒等式重写，不改变函数；工具在每次出图前用全部输入组合
做仿真比对（见 `logic_core.verify_circuit`），失配时以退出码 3 拒绝输出。
