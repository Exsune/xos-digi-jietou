"""Boolean expression core: parse, validate, simplify, and map to gates.

Pure standard library, no third-party dependencies.

Pipeline
--------
text  --parse-->  AST  --simplify-->  AST  --map-->  Circuit (gate netlist)

Public API
----------
parse(text)                     -> Node
variables_of(node)              -> list[str]      (order of appearance)
evaluate(node, assignment)      -> int
simplify(node, level, form)     -> Node
build_circuit(node, ...)        -> Circuit
node_to_text(node)              -> str
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Sequence

GATE_TYPES: tuple[str, ...] = ("NOT", "AND", "OR", "NAND", "NOR", "XOR", "XNOR")

GATE_ALIASES: dict[str, str] = {
    "NOT": "NOT", "INV": "NOT", "INVERTER": "NOT", "!": "NOT",
    "AND": "AND", "AND2": "AND", "&": "AND",
    "OR": "OR", "OR2": "OR", "|": "OR",
    "NAND": "NAND", "NAND2": "NAND",
    "NOR": "NOR", "NOR2": "NOR",
    "XOR": "XOR", "XOR2": "XOR", "^": "XOR",
    "XNOR": "XNOR", "XNOR2": "XNOR",
}

SIMPLIFY_LEVELS = ("none", "basic", "minimal")
FORMS = ("auto", "sop", "pos")

# Operators accepted in input text, mapped to canonical tokens.
_OPERATOR_ALIASES = {
    "&": "AND", "*": "AND", "\u00b7": "AND", "\u2227": "AND", "&&": "AND",
    "|": "OR", "+": "OR", "\u2228": "OR", "||": "OR",
    "^": "XOR", "\u2295": "XOR",
    "~": "NOT", "!": "NOT", "\u00ac": "NOT",
}


class LogicError(Exception):
    """Expression is malformed, or refers to something that does not exist."""


class ConstraintError(LogicError):
    """Expression is valid, but cannot be built inside the given constraints."""


# --------------------------------------------------------------------------
# AST
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Node:
    """Immutable expression node.

    op is one of VAR, CONST, NOT, AND, OR, XOR.
    """

    op: str
    args: tuple["Node", ...] = ()
    name: str = ""


TRUE = Node("CONST", (), "1")
FALSE = Node("CONST", (), "0")


def var(name: str) -> Node:
    return Node("VAR", (), name)


def const(value: int) -> Node:
    return TRUE if value else FALSE


def NOT(a: Node) -> Node:  # noqa: N802 - operator-like helper
    if a.op == "CONST":
        return const(1 - int(a.name))
    if a.op == "NOT":
        return a.args[0]
    return Node("NOT", (a,))


def mk_and(parts: Iterable[Node]) -> Node:
    out: list[Node] = []
    for p in parts:
        if p.op == "CONST":
            if p.name == "0":
                return FALSE
            continue
        if p.op == "AND":
            out.extend(p.args)
        else:
            out.append(p)
    if not out:
        return TRUE
    uniq: dict[Node, None] = {}
    for p in out:
        uniq.setdefault(p, None)
    out = list(uniq)
    for p in out:
        if NOT(p) in uniq:
            return FALSE
    if len(out) == 1:
        return out[0]
    return Node("AND", tuple(sorted(out, key=_sort_key)))


def mk_or(parts: Iterable[Node]) -> Node:
    out: list[Node] = []
    for p in parts:
        if p.op == "CONST":
            if p.name == "1":
                return TRUE
            continue
        if p.op == "OR":
            out.extend(p.args)
        else:
            out.append(p)
    if not out:
        return FALSE
    uniq: dict[Node, None] = {}
    for p in out:
        uniq.setdefault(p, None)
    out = list(uniq)
    for p in out:
        if NOT(p) in uniq:
            return TRUE
    if len(out) == 1:
        return out[0]
    return Node("OR", tuple(sorted(out, key=_sort_key)))


def mk_xor(parts: Iterable[Node]) -> Node:
    seq = [p for p in parts if not (p.op == "CONST" and p.name == "0")]
    if not seq:
        return FALSE
    acc = seq[0]
    for p in seq[1:]:
        acc = _xor2(acc, p)
    return acc


def _xor2(a: Node, b: Node) -> Node:
    if a == b:
        return FALSE
    if a.op == "CONST":
        return NOT(b) if a.name == "1" else b
    if b.op == "CONST":
        return NOT(a) if b.name == "1" else a
    if a.op == "NOT" and a.args[0] == b:
        return TRUE
    if b.op == "NOT" and b.args[0] == a:
        return TRUE
    return Node("XOR", (a, b))


def _sort_key(n: Node) -> tuple:
    rank = {"CONST": 0, "VAR": 1, "NOT": 2, "AND": 3, "OR": 4, "XOR": 5}
    if n.op == "VAR":
        return (1, n.name)
    if n.op == "NOT":
        return (2, _sort_key(n.args[0]))
    return (rank.get(n.op, 9), n.op, tuple(_sort_key(a) for a in n.args))


# --------------------------------------------------------------------------
# Lexer / parser
# --------------------------------------------------------------------------

_TOKEN_RE = re.compile(
    r"""
      (?P<space>\s+)
    | (?P<ident>[A-Za-z_][A-Za-z0-9_]*)
    | (?P<num>[0-9]+)
    | (?P<op>\&\&|\|\||\S)
    """,
    re.VERBOSE,
)

_KEYWORDS = {"AND", "OR", "NOT", "XOR", "NAND", "NOR", "XNOR"}


@dataclass(frozen=True)
class Token:
    kind: str  # IDENT NUM OP LPAREN RPAREN POSTNOT
    value: str
    pos: int


def tokenize(text: str) -> list[Token]:
    tokens: list[Token] = []
    for m in _TOKEN_RE.finditer(text):
        kind = m.lastgroup or ""
        raw = m.group()
        pos = m.start()
        if kind == "space":
            continue
        if kind == "ident":
            upper = raw.upper()
            if upper in _KEYWORDS and raw.isupper():
                tokens.append(Token("OP", upper, pos))
            elif upper in _KEYWORDS and raw.lower() == raw:
                # allow lowercase "and"/"or"/"not" as operators too
                tokens.append(Token("OP", upper, pos))
            else:
                tokens.append(Token("IDENT", raw, pos))
            continue
        if kind == "num":
            if raw not in ("0", "1"):
                raise LogicError(
                    f"position {pos}: only 0 and 1 are valid constants, got {raw!r}"
                )
            tokens.append(Token("NUM", raw, pos))
            continue
        if raw == "(":
            tokens.append(Token("LPAREN", raw, pos))
        elif raw == ")":
            tokens.append(Token("RPAREN", raw, pos))
        elif raw in ("'", "\u2032"):
            tokens.append(Token("POSTNOT", raw, pos))
        elif raw in _OPERATOR_ALIASES:
            tokens.append(Token("OP", _OPERATOR_ALIASES[raw], pos))
        else:
            raise LogicError(
                f"position {pos}: unexpected character {raw!r} "
                "(allowed: letters, digits, _ ( ) and operators & | ^ ~ ! ' + *)"
            )
    return tokens


class _Parser:
    """Recursive descent: OR < XOR < AND < unary NOT < primary."""

    def __init__(self, tokens: Sequence[Token], text: str) -> None:
        self.tokens = tokens
        self.text = text
        self.i = 0

    def peek(self) -> Token | None:
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def take(self) -> Token:
        tok = self.peek()
        if tok is None:
            raise LogicError("unexpected end of expression")
        self.i += 1
        return tok

    def parse(self) -> Node:
        if not self.tokens:
            raise LogicError("expression is empty")
        node = self.parse_or()
        tok = self.peek()
        if tok is not None:
            raise LogicError(
                f"position {tok.pos}: unexpected {tok.value!r} "
                "(check for a missing operator or an unbalanced parenthesis)"
            )
        return node

    def parse_or(self) -> Node:
        parts = [self.parse_xor()]
        while (tok := self.peek()) and tok.kind == "OP" and tok.value == "OR":
            self.take()
            parts.append(self.parse_xor())
        return parts[0] if len(parts) == 1 else Node("OR", tuple(parts))

    def parse_xor(self) -> Node:
        parts = [self.parse_and()]
        while (tok := self.peek()) and tok.kind == "OP" and tok.value == "XOR":
            self.take()
            parts.append(self.parse_and())
        return parts[0] if len(parts) == 1 else Node("XOR", tuple(parts))

    def parse_and(self) -> Node:
        parts = [self.parse_unary()]
        while True:
            tok = self.peek()
            if tok and tok.kind == "OP" and tok.value == "AND":
                self.take()
                parts.append(self.parse_unary())
            elif tok and tok.kind in ("IDENT", "NUM", "LPAREN"):
                # Operators are mandatory; juxtaposition such as "a'b" is rejected
                raise LogicError(
                    f"position {tok.pos}: missing operator before {tok.value!r}; "
                    'write the operator explicitly, e.g. "a & b"'
                )
            elif tok and tok.kind == "OP" and tok.value in ("NAND", "NOR", "XNOR"):
                raise LogicError(
                    f"position {tok.pos}: {tok.value} is not an infix operator; "
                    "write its negation with ~, e.g. ~(a & b)"
                )
            else:
                break
        return parts[0] if len(parts) == 1 else Node("AND", tuple(parts))

    def parse_unary(self) -> Node:
        tok = self.peek()
        if tok and tok.kind == "OP" and tok.value in ("NAND", "NOR", "XNOR"):
            raise LogicError(
                f"position {tok.pos}: {tok.value} is not an infix operator; "
                "write its negation with ~, e.g. ~(a & b)"
            )
        if tok and tok.kind == "OP" and tok.value == "NOT":
            self.take()
            return NOT(self.parse_unary())
        node = self.parse_primary()
        while (tok := self.peek()) and tok.kind == "POSTNOT":
            self.take()
            node = NOT(node)
        return node

    def parse_primary(self) -> Node:
        tok = self.take()
        if tok.kind == "LPAREN":
            node = self.parse_or()
            closing = self.peek()
            if closing is None or closing.kind != "RPAREN":
                raise LogicError(f"position {tok.pos}: '(' is never closed")
            self.take()
            return node
        if tok.kind == "RPAREN":
            raise LogicError(f"position {tok.pos}: unexpected ')'")
        if tok.kind == "NUM":
            return const(int(tok.value))
        if tok.kind == "IDENT":
            return var(tok.value)
        raise LogicError(f"position {tok.pos}: unexpected {tok.value!r}")


def parse(text: str) -> Node:
    """Parse *text* into an AST, raising LogicError on any problem."""
    tokens = tokenize(text)
    return _Parser(tokens, text).parse()


# --------------------------------------------------------------------------
# Notation: read what people actually write on paper
# --------------------------------------------------------------------------
#
# ``parse`` is strict on purpose (see references/expression-syntax.md): with
# implicit AND, "ab" could be one name or two variables, and no rule can tell
# them apart. This pass resolves that by convention instead of by guessing, and
# it is opt-in at the edges, so every internal re-parse stays byte-exact.

NOTATION_MODES = ("auto", "textbook", "strict")

_SCAN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|[0-9]+|&&|\|\||\s+|.")
# textbooks print negation as an overline; a PDF copy hands it over as a
# combining macron after the letter (A + U+0305)
_OVERLINE_RE = re.compile("([A-Za-z0-9_])[\u0304\u0305]")
_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_ALPHA_RUN_RE = re.compile(r"[A-Za-z]+")
_CAPITAL_RUN_RE = re.compile(r"[A-Z]+")

# a piece that ends an operand, and one that begins one: these are the two
# sides of a juxtaposition, the place where a missing AND has to be inserted
_TAIL_CHARS = {")", "'", "\u2032"}
_HEAD_CHARS = {"(", "~", "!", "\u00ac"}

# rewritten text is printed back to the user, so it is spelled one way only
_CHAR_CANON = {
    "+": "|", "\u2228": "|", "||": "|",
    "*": "&", "\u00b7": "&", "\u2227": "&", "&&": "&",
    "\u2295": "^",
    "!": "~", "\u00ac": "~",
}
_WORD_CANON = {"AND": "&", "OR": "|", "XOR": "^", "NOT": "~"}


def _is_word_operator(word: str) -> bool:
    """Mirror what :func:`tokenize` treats as a keyword, and nothing else."""
    upper = word.upper()
    return upper in _KEYWORDS and (word.isupper() or word == word.lower())


def _expand_word(word: str, known: set[str], mode: str) -> list[str]:
    """Split a glued run of letters into single-letter variables.

    The convention is the one on paper: capitals are single-letter variables,
    so ``AB`` is ``A & B``. A name that is not all capitals (``Cin``, ``sel0``)
    or one listed in *known* keeps its spelling, which leaves a way out for
    names such as ``EN`` that really are one signal.
    """
    if word in known or len(word) < 2:
        return [word]
    if mode == "textbook" and _ALPHA_RUN_RE.fullmatch(word):
        return list(word)
    if _CAPITAL_RUN_RE.fullmatch(word):
        return list(word)
    return [word]


def _ends_operand(kind: str, text: str) -> bool:
    return kind in ("IDENT", "NUM") or (kind == "CHAR" and text in _TAIL_CHARS)


def _starts_operand(kind: str, text: str) -> bool:
    if kind in ("IDENT", "NUM"):
        return True
    if kind == "WORDOP":
        return text.upper() == "NOT"  # "A NOT B" reads as "A & NOT B"
    return kind == "CHAR" and text in _HEAD_CHARS


def normalize_notation(text: str, names: Iterable[str] = (), mode: str = "auto") -> str:
    """Rewrite textbook shorthand as explicit operators, or return *text* as is.

    ``mode`` is one of :data:`NOTATION_MODES`:

    ``strict``
        no change; ``AB`` stays a single variable and juxtaposition is an
        error, exactly like :func:`parse`.
    ``auto``
        an all-capital run of letters is a product (``AB`` -> ``A & B``), and
        two operands side by side are ANDed (``A'B``, ``A(B)``, ``(A+B)(C+D)``).
        Anything with a lowercase letter or a digit keeps its spelling.
    ``textbook``
        as ``auto``, but any run of letters is split, so ``ab`` is ``a & b``
        too; multi-letter names then have to be listed in *names*.

    Only ``&`` is ever inserted; ``+``, ``*``, ``'``, ``^`` and the keywords
    already mean what they mean to :func:`parse`. When nothing changes the
    original string is returned untouched, so error positions stay exact and
    re-parsing a canonical expression is a no-op.

    An overline (a letter followed by U+0305 or U+0304, which is what copying
    from a PDF gives) becomes ``~``. Overlines only appear in textbook writing,
    so one of them also turns on the ``textbook`` reading of glued lowercase.
    """
    if mode not in NOTATION_MODES:
        raise LogicError(
            f"unknown notation {mode!r}; use one of {', '.join(NOTATION_MODES)}"
        )
    if mode == "strict":
        return text
    known = set(names)

    flat = _OVERLINE_RE.sub(lambda m: "~" + m.group(1), text)
    # an overline only ever appears in a textbook, where variables are single
    # letters: seeing one is proof enough to read glued lowercase as a product
    effective = "textbook" if flat != text else mode
    pieces: list[tuple[str, str]] = []
    split = False
    for m in _SCAN_RE.finditer(flat):
        raw = m.group()
        if raw.isspace():
            continue
        if _IDENT_RE.fullmatch(raw):
            if _is_word_operator(raw):
                pieces.append(("WORDOP", raw))
                continue
            parts = _expand_word(raw, known, effective)
            split = split or len(parts) > 1
            pieces.extend(("IDENT", part) for part in parts)
        elif raw.isdigit():
            pieces.append(("NUM", raw))
        else:
            pieces.append(("CHAR", raw))

    out = ""
    joined = False
    prefix = False  # a "~" hugs the operand it negates
    prev: tuple[str, str] | None = None
    for kind, raw in pieces:
        if prev is not None and _ends_operand(*prev) and _starts_operand(kind, raw):
            out += " &"
            joined = True
        token = _WORD_CANON.get(raw.upper(), raw) if kind == "WORDOP" else _CHAR_CANON.get(raw, raw)
        if out and (token in _TAIL_CHARS or prefix):
            out += token  # a postfix ' and a negated operand stay attached
        else:
            out += " " + token
        prefix = token == "~"
        prev = (kind, raw)
    if not (split or joined):
        return flat if flat != text else text
    # brackets close up against what they hold, the rest stays spaced
    return out.replace("( ", "(").replace(" )", ")").strip()


# --------------------------------------------------------------------------
# Evaluation / inspection
# --------------------------------------------------------------------------


def variables_of(node: Node) -> list[str]:
    """Variables in order of first appearance (left to right)."""
    seen: dict[str, None] = {}

    def walk(n: Node) -> None:
        if n.op == "VAR":
            seen.setdefault(n.name, None)
        for a in n.args:
            walk(a)

    walk(node)
    return list(seen)


def evaluate(node: Node, assignment: dict[str, int]) -> int:
    op = node.op
    if op == "CONST":
        return int(node.name)
    if op == "VAR":
        try:
            return assignment[node.name]
        except KeyError as exc:
            raise LogicError(f"variable {node.name!r} has no assigned value") from exc
    if op == "NOT":
        return 1 - evaluate(node.args[0], assignment)
    if op == "AND":
        return int(all(evaluate(a, assignment) for a in node.args))
    if op == "OR":
        return int(any(evaluate(a, assignment) for a in node.args))
    if op == "XOR":
        acc = 0
        for a in node.args:
            acc ^= evaluate(a, assignment)
        return acc
    raise LogicError(f"unknown node op {op!r}")


def truth_table(node: Node, variables: Sequence[str]) -> list[tuple[tuple[int, ...], int]]:
    rows: list[tuple[tuple[int, ...], int]] = []
    n = len(variables)
    for index in range(1 << n):
        bits = tuple((index >> (n - 1 - k)) & 1 for k in range(n))
        assignment = dict(zip(variables, bits))
        rows.append((bits, evaluate(node, assignment)))
    return rows


def node_to_text(node: Node) -> str:
    """Render an AST back to a readable expression string."""
    op = node.op
    if op == "CONST":
        return node.name
    if op == "VAR":
        return node.name
    if op == "NOT":
        inner = node.args[0]
        text = node_to_text(inner)
        if inner.op in ("VAR", "CONST"):
            return f"~{text}"
        return f"~({text})"
    symbol = {"AND": " & ", "OR": " | ", "XOR": " ^ "}[op]
    parts = []
    for a in node.args:
        text = node_to_text(a)
        needs_parens = _prec(a) < _prec(node)
        parts.append(f"({text})" if needs_parens else text)
    return symbol.join(parts)


def _prec(node: Node) -> int:
    return {"CONST": 4, "VAR": 4, "NOT": 3, "AND": 2, "XOR": 1, "OR": 0}.get(node.op, 0)


# --------------------------------------------------------------------------
# Simplification
# --------------------------------------------------------------------------


def _contains(container: Node, target: Node) -> bool:
    """True if *target* appears as an operand of the AND/OR node *container*."""
    return any(a == target for a in container.args)


def _simplify_basic(node: Node) -> Node:
    op = node.op
    if op in ("VAR", "CONST"):
        return node
    if op == "NOT":
        return NOT(_simplify_basic(node.args[0]))

    args = [_simplify_basic(a) for a in node.args]

    if op == "XOR":
        return mk_xor(args)

    if op == "AND":
        flat: list[Node] = []
        for a in args:
            if a.op == "CONST" and a.name == "0":
                return FALSE
            if a.op == "AND":
                flat.extend(a.args)
            else:
                flat.append(a)
        # absorption: a & (a | x) = a ; a & (~a | x) = a & x
        reduced: list[Node] = []
        for term in flat:
            if term.op == "OR" and any(_contains(term, other) for other in flat if other is not term):
                continue
            reduced.append(term)
        out: list[Node] = []
        for term in reduced:
            if term.op == "OR":
                # a & (~a | x) -> a & x
                for operand in term.args:
                    if NOT(operand) in reduced:
                        rest = [t for t in term.args if t != operand]
                        out.append(mk_or(rest))
                        break
                else:
                    out.append(term)
            else:
                out.append(term)
        return mk_and(out)

    if op == "OR":
        flat = []
        for a in args:
            if a.op == "CONST" and a.name == "1":
                return TRUE
            if a.op == "OR":
                flat.extend(a.args)
            else:
                flat.append(a)
        reduced = []
        for term in flat:
            if term.op == "AND" and any(_contains(term, other) for other in flat if other is not term):
                continue
            reduced.append(term)
        out = []
        for term in reduced:
            if term.op == "AND":
                # a | (~a & x) -> a | x
                for operand in term.args:
                    if NOT(operand) in reduced:
                        rest = [t for t in term.args if t != operand]
                        out.append(mk_and(rest))
                        break
                else:
                    out.append(term)
            else:
                out.append(term)
        return mk_or(out)

    raise LogicError(f"unknown node op {op!r}")


def simplify_basic(node: Node) -> Node:
    """Algebraic cleanup: constants, idempotence, complements, absorption."""
    current = node
    for _ in range(24):
        nxt = _simplify_basic(current)
        if nxt == current:
            return current
        current = nxt
    return current


def _combine(a: tuple[int, int], b: tuple[int, int], nvars: int):
    """Combine two implicants (value, mask); return the merged one or None."""
    va, ma = a
    vb, mb = b
    if ma != mb:
        return None
    diff = (va ^ vb) & ~ma & ((1 << nvars) - 1)
    if diff and (diff & (diff - 1)) == 0:
        return (va & ~diff, ma | diff)
    return None


def _covers(imp: tuple[int, int], minterm: int, nvars: int) -> bool:
    value, mask = imp
    full = (1 << nvars) - 1
    return (minterm & ~mask & full) == (value & ~mask & full)


def prime_implicants(minterms: Sequence[int], nvars: int) -> list[tuple[int, int]]:
    """Quine-McCluskey: all prime implicants of the given on-set."""
    current: set[tuple[int, int]] = {(m, 0) for m in minterms}
    primes: set[tuple[int, int]] = set()
    while current:
        items = sorted(current)
        merged: set[tuple[int, int]] = set()
        used: set[tuple[int, int]] = set()
        for i, a in enumerate(items):
            for b in items[i + 1 :]:
                c = _combine(a, b, nvars)
                if c is not None:
                    merged.add(c)
                    used.add(a)
                    used.add(b)
        primes.update(current - used)
        current = merged
    return sorted(primes, key=lambda t: (bin(t[1]).count("1"), t[0]))


def minimal_cover(minterms: Sequence[int], nvars: int) -> list[tuple[int, int]]:
    """Exact minimum cover of *minterms* by prime implicants (SOP)."""
    if not minterms:
        return []
    primes = prime_implicants(minterms, nvars)
    covers = {m: {i for i, p in enumerate(primes) if _covers(p, m, nvars)} for m in minterms}
    missing = [m for m, c in covers.items() if not c]
    if missing:
        raise LogicError(f"internal error: minterms not covered: {missing}")

    chosen: set[int] = set()
    uncovered = set(minterms)
    while True:
        forced = None
        for m in sorted(uncovered):
            avail = covers[m] - chosen
            if len(avail) == 1:
                forced = next(iter(avail))
                break
        if forced is None:
            break
        chosen.add(forced)
        uncovered = {m for m in uncovered if forced not in covers[m]}

    best: set[int] | None = {i for i in range(len(primes))} if len(primes) <= 32 else None
    budget = [40000]

    def search(rest: set[int], picked: set[int]) -> None:
        nonlocal best
        budget[0] -= 1
        if budget[0] < 0:
            return
        if not rest:
            if best is None or len(picked) < len(best):
                best = set(picked)
            return
        if best is not None and len(picked) >= len(best):
            return
        target = min(rest, key=lambda m: len(covers[m] - picked))
        for i in sorted(covers[target] - picked):
            search({m for m in rest if i not in covers[m]}, picked | {i})
            if budget[0] < 0:
                return

    search(uncovered, chosen)

    result = best if best is not None else chosen
    return [primes[i] for i in sorted(result)]


def _implicant_to_product(imp: tuple[int, int], variables: Sequence[str], nvars: int) -> Node:
    value, mask = imp
    lits: list[Node] = []
    for idx, name in enumerate(variables):
        bit = (value >> (nvars - 1 - idx)) & 1
        if (mask >> (nvars - 1 - idx)) & 1:
            continue
        lits.append(var(name) if bit else NOT(var(name)))
    return mk_and(lits)


def sop_from_minterms(minterms: Sequence[int], variables: Sequence[str]) -> Node:
    nvars = len(variables)
    implicants = minimal_cover(minterms, nvars)
    if not implicants:
        return FALSE
    return mk_or([_implicant_to_product(i, variables, nvars) for i in implicants])


def has_xor(node: Node) -> bool:
    return node.op == "XOR" or any(has_xor(a) for a in node.args)


def expand_xor(node: Node) -> Node:
    """Rewrite XOR using AND / OR / NOT only (used when XOR is unavailable)."""
    op = node.op
    if op in ("VAR", "CONST"):
        return node
    if op == "NOT":
        return NOT(expand_xor(node.args[0]))
    if op == "XOR":
        args = [expand_xor(a) for a in node.args]
        acc = args[0]
        for b in args[1:]:
            acc = mk_or([mk_and([acc, NOT(b)]), mk_and([NOT(acc), b])])
        return acc
    return mk_and([expand_xor(a) for a in node.args]) if op == "AND" else mk_or(
        [expand_xor(a) for a in node.args]
    )


def rename_vars(node: Node, fn) -> Node:
    """Return a copy of *node* with variable names transformed by *fn*."""
    if node.op == "VAR":
        return var(fn(node.name))
    if not node.args:
        return node
    return Node(node.op, tuple(rename_vars(a, fn) for a in node.args), node.name)


def negate_nnf(node: Node) -> Node:
    """Equivalent of NOT(node) with negations pushed down to the literals."""
    op = node.op
    if op == "CONST":
        return const(1 - int(node.name))
    if op == "VAR":
        return NOT(node)
    if op == "NOT":
        return node.args[0]
    if op == "AND":
        return mk_or([negate_nnf(a) for a in node.args])
    if op == "OR":
        return mk_and([negate_nnf(a) for a in node.args])
    if op == "XOR":
        parts = [negate_nnf(a) for a in node.args]
        return mk_xor(parts)
    raise LogicError(f"unknown node op {op!r}")


def simplify(node: Node, level: str = "basic", form: str = "auto") -> Node:
    """Simplify *node* according to *level* ('none' | 'basic' | 'minimal').

    ``form`` selects the two-level target shape:
      auto    keep the shape produced by the level (SOP for 'minimal')
      sop     minimum sum of products
      pos     minimum product of sums

    Requesting an explicit form implies a minimum two-level result, because a
    product of sums cannot be derived from an arbitrary multi-level tree
    without rebuilding it. Level 'none' never rewrites the tree, so ``form`` is
    ignored there (the builder then reports a constraint error if the gate set
    cannot realise the structure).
    """
    if level not in SIMPLIFY_LEVELS:
        raise LogicError(f"unknown simplify level {level!r}")
    if form not in FORMS:
        raise LogicError(f"unknown form {form!r}")
    if level == "none":
        return node
    if level == "basic" and form == "auto":
        return simplify_basic(node)

    variables = variables_of(node)
    if len(variables) > 12:
        raise ConstraintError(
            f"two-level minimisation supports at most 12 variables, got {len(variables)}"
        )
    rows = truth_table(node, variables)
    ones = [i for i, (_, value) in enumerate(rows) if value == 1]
    zeros = [i for i, (_, value) in enumerate(rows) if value == 0]

    if form == "pos":
        return negate_nnf(sop_from_minterms(zeros, variables))
    return sop_from_minterms(ones, variables)


# --------------------------------------------------------------------------
# Gate-level netlist
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Pin:
    """A gate input: a signal, optionally consumed inverted (bubble)."""

    sig: str
    inv: bool = False


@dataclass
class Gate:
    gid: str
    type: str
    inputs: tuple[Pin, ...]
    output: str


@dataclass
class Circuit:
    expression: str           # as given by the user
    simplified: str           # text of the realised function
    inputs: list[str]
    outputs: list[Pin]
    gates: list[Gate]
    constants: dict[str, int]  # net -> 0/1
    simplify_level: str
    form: str
    gates_allowed: tuple[str, ...]
    input_inversion: bool
    warnings: list[str] = field(default_factory=list)
    output_names: list[str] = field(default_factory=list)
    trees: list[Node] = field(default_factory=list)  # realised function per output

    def output_label(self, index: int) -> str:
        """Name shown next to the terminal; falls back to the net name."""
        if index < len(self.output_names):
            return self.output_names[index]
        return self.outputs[index].sig

    # -- derived statistics -------------------------------------------------
    @property
    def gate_count(self) -> int:
        return len(self.gates)

    @property
    def gate_histogram(self) -> dict[str, int]:
        hist: dict[str, int] = {}
        for g in self.gates:
            hist[g.type] = hist.get(g.type, 0) + 1
        return dict(sorted(hist.items()))

    @property
    def levels(self) -> int:
        """Longest path length from any input to any output, in gates."""
        depth: dict[str, int] = {name: 0 for name in self.inputs}
        for g in self.gates:
            depth[g.output] = 1 + max((depth.get(p.sig, 0) for p in g.inputs), default=0)
        return max(depth.values(), default=0)

    def stats(self) -> dict:
        return {
            "gates": self.gate_count,
            "gate_types": self.gate_histogram,
            "levels": self.levels,
            "inputs": len(self.inputs),
            "outputs": len(self.outputs),
        }


class _Mapper:
    """Turns an AST into a netlist of 2-input gates from an allowed set."""

    def __init__(
        self,
        gates_allowed: Sequence[str],
        allow_input_inversion: bool,
        allow_constants: bool = True,
        reserved: Sequence[str] = (),
    ) -> None:
        self.allowed = set(gates_allowed)
        # internal nets must not shadow a user variable: "n1" is a legal name
        self.reserved = set(reserved)
        self.input_inversion = allow_input_inversion
        self.allow_constants = allow_constants
        self.gates: list[Gate] = []
        self.constants: dict[str, int] = {}
        self._cache: dict[tuple, str] = {}
        self._const_nets: dict[int, str] = {}
        self._counter = 0
        self._const_counter = 0

    # -- primitives ---------------------------------------------------------
    def _fresh(self) -> str:
        while True:
            self._counter += 1
            name = f"n{self._counter}"
            if name not in self.reserved:
                return name

    def emit(self, gtype: str, pins: Sequence[Pin], reuse: bool = True) -> str:
        key = (gtype, tuple(pins))
        if reuse and key in self._cache:
            return self._cache[key]
        sig = self._fresh()
        self.gates.append(Gate(f"G{len(self.gates) + 1}", gtype, tuple(pins), sig))
        if reuse:
            self._cache[key] = sig
        return sig

    def constant(self, value: int) -> str:
        if not self.allow_constants:
            raise ConstraintError(
                "constant logic levels are disabled but the expression needs one"
            )
        if value not in self._const_nets:
            while True:
                self._const_counter += 1
                name = f"k{self._const_counter}"
                if name not in self.reserved:
                    break
            self._const_nets[value] = name
            self.constants[name] = value
        return self._const_nets[value]

    def invert(self, pin: Pin, why: str) -> Pin:
        """Logical negation of *pin*, honouring the input-inversion policy."""
        if pin.inv:
            return Pin(pin.sig, False)
        if self.input_inversion:
            return Pin(pin.sig, True)
        return Pin(self._make_not(pin.sig, why), False)

    def _make_not(self, sig: str, why: str) -> str:
        if "NOT" in self.allowed:
            return self.emit("NOT", (Pin(sig, False),))
        if "NAND" in self.allowed:
            return self.emit("NAND", (Pin(sig, False), Pin(sig, False)))
        if "NOR" in self.allowed:
            return self.emit("NOR", (Pin(sig, False), Pin(sig, False)))
        raise ConstraintError(
            f"need an inversion for {why}, but the gate set "
            f"{{{', '.join(sorted(self.allowed))}}} has no NOT/NAND/NOR"
        )

    def _need(self, gtype: str, why: str) -> None:
        if gtype not in self.allowed:
            raise ConstraintError(
                f"{why} requires a {gtype} gate, but the gate set is "
                f"{{{', '.join(sorted(self.allowed))}}}"
            )

    # -- gate builders with graceful fallbacks ------------------------------
    def and2(self, a: Pin, b: Pin) -> Pin:
        if "AND" in self.allowed:
            return Pin(self.emit("AND", (a, b)), False)
        if "NAND" in self.allowed:
            sig = self.emit("NAND", (a, b))
            return self.invert(Pin(sig, False), "AND built from NAND")
        if "NOR" in self.allowed:
            # NOR(~a, ~b) = a & b, already the wanted polarity
            na = self.invert(a, "AND built from NOR")
            nb = self.invert(b, "AND built from NOR")
            return Pin(self.emit("NOR", (na, nb)), False)
        if "OR" in self.allowed:
            # OR(~a, ~b) = ~(a & b), so one more inversion is needed
            na = self.invert(a, "AND built from OR (De Morgan)")
            nb = self.invert(b, "AND built from OR (De Morgan)")
            return self.invert(Pin(self.emit("OR", (na, nb)), False), "AND built from OR")
        self._need("AND", "conjunction")

    def or2(self, a: Pin, b: Pin) -> Pin:
        if "OR" in self.allowed:
            return Pin(self.emit("OR", (a, b)), False)
        if "NOR" in self.allowed:
            sig = self.emit("NOR", (a, b))
            return self.invert(Pin(sig, False), "OR built from NOR")
        if "NAND" in self.allowed:
            # NAND(~a, ~b) = a | b, already the wanted polarity
            na = self.invert(a, "OR built from NAND")
            nb = self.invert(b, "OR built from NAND")
            return Pin(self.emit("NAND", (na, nb)), False)
        if "AND" in self.allowed:
            # AND(~a, ~b) = ~(a | b), so one more inversion is needed
            na = self.invert(a, "OR built from AND (De Morgan)")
            nb = self.invert(b, "OR built from AND (De Morgan)")
            return self.invert(Pin(self.emit("AND", (na, nb)), False), "OR built from AND")
        self._need("OR", "disjunction")

    def xor2(self, a: Pin, b: Pin) -> Pin:
        if "XOR" in self.allowed:
            return Pin(self.emit("XOR", (a, b)), False)
        raise ConstraintError(
            "the expression keeps an XOR operation but the gate set has no XOR; "
            "use --simplify minimal (expands XOR into AND/OR) or add XOR to --gates"
        )

    def fold(self, pins: Sequence[Pin], builder) -> Pin:
        acc = pins[0]
        for p in pins[1:]:
            acc = builder(acc, p)
        return acc

    def literal(self, name: str, negated: bool) -> Pin:
        if not negated:
            return Pin(name, False)
        if self.input_inversion:
            return Pin(name, True)
        return Pin(self._make_not(name, f"literal ~{name}"), False)

    # -- two-level fast paths ----------------------------------------------
    def two_level_nand(self, terms: list[list[tuple[str, bool]]], out: str) -> Pin:
        # Each term builds ~product (NAND chain); the closing NAND sums them.
        partials: list[Pin] = []
        for term in terms:
            pins = [self.literal(name, neg) for name, neg in term]
            if len(pins) == 1:
                partials.append(self.invert(pins[0], "single-literal term"))
            else:
                partials.append(Pin(self.emit("NAND", pins), False))
        if len(partials) == 1:
            return self.invert(partials[0], "single-product output")
        return Pin(self.emit("NAND", partials), False)

    def two_level_nor(self, sums: list[list[tuple[str, bool]]], out: str) -> Pin:
        # Each sum builds ~sum (NOR chain); the closing NOR multiplies them.
        partials: list[Pin] = []
        for s in sums:
            pins = [self.literal(name, neg) for name, neg in s]
            if len(pins) == 1:
                partials.append(self.invert(pins[0], "single-literal sum"))
            else:
                partials.append(Pin(self.emit("NOR", pins), False))
        if len(partials) == 1:
            return self.invert(partials[0], "single-sum output")
        return Pin(self.emit("NOR", partials), False)


def as_sop_terms(node: Node) -> list[list[tuple[str, bool]]] | None:
    """If *node* is a sum of products of literals, return it; else None."""
    sums = node.args if node.op == "OR" else (node,)
    terms: list[list[tuple[str, bool]]] = []
    for term in sums:
        factors = term.args if term.op == "AND" else (term,)
        lits: list[tuple[str, bool]] = []
        for f in factors:
            if f.op == "VAR":
                lits.append((f.name, False))
            elif f.op == "NOT" and f.args[0].op == "VAR":
                lits.append((f.args[0].name, True))
            else:
                return None
        terms.append(lits)
    return terms


def as_pos_sums(node: Node) -> list[list[tuple[str, bool]]] | None:
    """If *node* is a product of sums of literals, return it; else None."""
    products = node.args if node.op == "AND" else (node,)
    sums: list[list[tuple[str, bool]]] = []
    for product in products:
        operands = product.args if product.op == "OR" else (product,)
        lits: list[tuple[str, bool]] = []
        for o in operands:
            if o.op == "VAR":
                lits.append((o.name, False))
            elif o.op == "NOT" and o.args[0].op == "VAR":
                lits.append((o.args[0].name, True))
            else:
                return None
        sums.append(lits)
    return sums


def build_circuit(
    tree: Node,
    *,
    expression: str,
    gates_allowed: Sequence[str],
    allow_input_inversion: bool = True,
    allow_constants: bool = True,
    simplify_level: str = "basic",
    form: str = "auto",
    out_name: str = "y",
    max_gates: int | None = None,
    max_levels: int | None = None,
    variables: Sequence[str] | None = None,
) -> Circuit:
    """Map *tree* onto a gate netlist that respects the given constraints.

    ``variables`` fixes the input order (declaration order of the original
    expression); without it the order follows first appearance in *tree*.
    """
    return build_multi(
        [(out_name, tree)],
        expression=expression,
        gates_allowed=gates_allowed,
        allow_input_inversion=allow_input_inversion,
        allow_constants=allow_constants,
        simplify_level=simplify_level,
        form=form,
        max_gates=max_gates,
        max_levels=max_levels,
        variables=variables,
    )


def build_multi(
    items: Sequence[tuple[str, Node]],
    *,
    expression: str,
    gates_allowed: Sequence[str],
    allow_input_inversion: bool = True,
    allow_constants: bool = True,
    simplify_level: str = "basic",
    form: str = "auto",
    max_gates: int | None = None,
    max_levels: int | None = None,
    variables: Sequence[str] | None = None,
) -> Circuit:
    """Map several named functions onto one shared netlist.

    A single :class:`_Mapper` is used for every output, so gates that serve
    more than one function (``a & b`` feeding both a sum and a carry) are
    emitted once instead of being duplicated per output.
    """
    if not items:
        raise LogicError("no functions to build")
    allowed = [g for g in GATE_TYPES if g in set(gates_allowed)]
    if not allowed:
        raise LogicError("the gate set is empty; allow at least one gate type")

    order: list[str] = []
    for _, node in items:
        for name in variables_of(node):
            if name not in order:
                order.append(name)
    inputs = list(variables) if variables is not None else order

    mapper = _Mapper(
        allowed, allow_input_inversion, allow_constants, reserved=order
    )

    pins = [_map_function(mapper, node, name) for name, node in items]

    # Rename the gate that drives an output, so the terminal reads `carry`
    # instead of `n7`. Only when the net feeds nothing else: a shared net keeps
    # its name and the terminal borrows the output name as a label.
    consumed = {pin.sig for gate in mapper.gates for pin in gate.inputs}
    renames: dict[str, str] = {}
    for (name, _), pin in zip(items, pins):
        current = renames.get(pin.sig, pin.sig)
        if current in consumed or current in renames.values() or name in order:
            continue
        gate = next((g for g in mapper.gates if g.output == current), None)
        if gate is None:
            continue  # driven by an input or a constant
        gate.output = name
        renames[current] = name

    outputs = [Pin(renames.get(pin.sig, pin.sig), pin.inv) for pin in pins]
    names = [name for name, _ in items]
    if len(items) == 1:
        simplified = node_to_text(items[0][1])
    else:  # several functions are only readable with their names attached
        simplified = "; ".join(f"{name} = {node_to_text(node)}" for name, node in items)

    circuit = Circuit(
        expression=expression,
        simplified=simplified,
        inputs=inputs,
        outputs=outputs,
        gates=mapper.gates,
        constants=mapper.constants,
        simplify_level=simplify_level,
        form=form,
        gates_allowed=tuple(allowed),
        input_inversion=allow_input_inversion,
        output_names=names,
        trees=[node for _, node in items],
    )

    _check_limits(circuit, max_gates, max_levels)
    return circuit


def _map_function(mapper: "_Mapper", tree: Node, out_name: str) -> Pin:
    """One output: prefer a two-level shape when the gate set makes it natural."""
    sop_terms = as_sop_terms(tree)
    pos_sums = as_pos_sums(tree)
    has_and, has_or = "AND" in mapper.allowed, "OR" in mapper.allowed

    if sop_terms is not None and has_and and has_or:
        products = []
        for term in sop_terms:
            terms = [mapper.literal(n, neg) for n, neg in term]
            products.append(mapper.fold(terms, mapper.and2))
        return products[0] if len(products) == 1 else mapper.fold(products, mapper.or2)
    if sop_terms is not None and "NAND" in mapper.allowed and not has_and and not has_or:
        return mapper.two_level_nand(sop_terms, out_name)
    if pos_sums is not None and "NOR" in mapper.allowed and not has_and and not has_or:
        return mapper.two_level_nor(pos_sums, out_name)
    return _map_tree(mapper, tree)


def _map_tree(mapper: _Mapper, node: Node) -> Pin:
    if node.op == "VAR":
        return Pin(node.name, False)
    if node.op == "CONST":
        return Pin(mapper.constant(int(node.name)), False)
    if node.op == "NOT":
        inner = _map_tree(mapper, node.args[0])
        return mapper.invert(inner, f"~{node_to_text(node.args[0])}")
    if node.op == "AND":
        pins = [_map_tree(mapper, a) for a in node.args]
        return mapper.fold(pins, mapper.and2)
    if node.op == "OR":
        pins = [_map_tree(mapper, a) for a in node.args]
        return mapper.fold(pins, mapper.or2)
    if node.op == "XOR":
        pins = [_map_tree(mapper, a) for a in node.args]
        return mapper.fold(pins, mapper.xor2)
    raise LogicError(f"unknown node op {node.op!r}")


def _eval_gate(gtype: str, values: Sequence[int]) -> int:
    if gtype == "NOT":
        return 1 - values[0]
    if gtype == "AND":
        return int(all(values))
    if gtype == "OR":
        return int(any(values))
    if gtype == "NAND":
        return 0 if all(values) else 1
    if gtype == "NOR":
        return 0 if any(values) else 1
    if gtype == "XOR":
        acc = 0
        for v in values:
            acc ^= v
        return acc
    if gtype == "XNOR":
        acc = 0
        for v in values:
            acc ^= v
        return 1 - acc
    raise LogicError(f"unknown gate type {gtype!r}")


def simulate_outputs(circuit: Circuit, assignment: dict[str, int]) -> list[int]:
    """Evaluate every output of the netlist for one input assignment."""
    values: dict[str, int] = dict(circuit.constants)
    values.update(assignment)
    for g in circuit.gates:
        pins = []
        for p in g.inputs:
            if p.sig not in values:
                raise LogicError(f"net {p.sig!r} is used before it is driven")
            pins.append(1 - values[p.sig] if p.inv else values[p.sig])
        values[g.output] = _eval_gate(g.type, pins)
    if not circuit.outputs:
        raise LogicError("the circuit has no output")
    result = []
    for out in circuit.outputs:
        if out.sig not in values:
            raise LogicError(f"output net {out.sig!r} is never driven")
        value = values[out.sig]
        result.append(1 - value if out.inv else value)
    return result


def simulate(circuit: Circuit, assignment: dict[str, int]) -> int:
    """Evaluate the first output for one input assignment."""
    return simulate_outputs(circuit, assignment)[0]


def verify_multi(circuit: Circuit, trees: Sequence[Node]) -> tuple[bool, str]:
    """Exhaustively compare every output against the function it came from."""
    variables = list(circuit.inputs)
    for tree in trees:  # simplification may have dropped an input entirely
        for name in variables_of(tree):
            if name not in variables:
                variables.append(name)
    if len(trees) != len(circuit.outputs):
        return False, f"{len(trees)} functions but {len(circuit.outputs)} outputs"
    if len(variables) > 16:
        return True, "skipped: more than 16 variables"
    for index in range(1 << len(variables)):
        assignment = {
            name: (index >> (len(variables) - 1 - k)) & 1
            for k, name in enumerate(variables)
        }
        actual = simulate_outputs(circuit, assignment)
        for slot, tree in enumerate(trees):
            expected = evaluate(tree, assignment)
            if expected != actual[slot]:
                bits = "".join(str(assignment[v]) for v in variables)
                label = circuit.output_label(slot)
                return False, (
                    f"mismatch for {','.join(variables)}={bits} at output "
                    f"{label}: expected {expected}, got {actual[slot]}"
                )
    return True, "all input combinations match"


def verify_circuit(circuit: Circuit, tree: Node) -> tuple[bool, str]:
    """Exhaustively compare the netlist against the expression it came from."""
    return verify_multi(circuit, [tree])


def _check_limits(circuit: Circuit, max_gates: int | None, max_levels: int | None) -> None:
    if max_gates is not None and circuit.gate_count > max_gates:
        hint = "try --simplify minimal" if circuit.simplify_level != "minimal" else \
               "the function genuinely needs this many gates; relax --max-gates"
        raise ConstraintError(
            f"gate budget exceeded: {circuit.gate_count} gates > --max-gates {max_gates} "
            f"({hint})"
        )
    if max_levels is not None and circuit.levels > max_levels:
        raise ConstraintError(
            f"level budget exceeded: depth {circuit.levels} > --max-levels {max_levels} "
            "(try --simplify minimal for a two-level form)"
        )
