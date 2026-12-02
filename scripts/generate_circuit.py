#!/usr/bin/env python3
"""Generate a logic circuit diagram from a boolean expression.

Examples
--------
    python scripts/generate_circuit.py "a & b | c & d" -o full.svg
    python scripts/generate_circuit.py "a ^ b ^ cin" --gates XOR,AND,OR
    python scripts/generate_circuit.py "a&b|c&d" --gates NAND --simplify minimal
    python scripts/generate_circuit.py --expr-file expr.txt --check

Exit codes: 0 ok, 1 constraint violation, 2 invalid expression, 3 IO error.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Sequence

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import logic_core as core  # noqa: E402
import svg_render  # noqa: E402
import text_render  # noqa: E402

FORMATS = ("svg", "text", "mermaid", "json")
KMAX = 6  # the largest Karnaugh map the renderer draws
MAX_EXPRESSION_CHARS = 4000
MAX_VARIABLES = 16
MAX_VAR_NAME = 12


class Fail(Exception):
    def __init__(self, message: str, code: int = 2) -> None:
        super().__init__(message)
        self.code = code


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="generate_circuit.py",
        description="Turn a boolean expression into a readable logic circuit diagram.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "operators: ~ ! ' (NOT), & * (AND), | + (OR), ^ (XOR), parentheses.\n"
            "keywords : AND OR NOT XOR may be written in upper or lower case.\n"
            "priority : NOT > AND > XOR > OR; operators must be explicit.\n"
            "example  : %(prog)s \"~(a & b) | (c ^ d)\" -o circuit.svg"
        ),
    )
    p.add_argument("expression", nargs="?", help="boolean expression, e.g. \"a & b | c\"")
    p.add_argument("--expr-file", metavar="PATH", help="read the expression from a file")
    p.add_argument(
        "-f", "--format", default="svg",
        help="output format(s): svg, text, mermaid, json, or a comma separated list "
             "(default: svg). Without --out the result is printed to stdout.",
    )
    p.add_argument("-o", "--out", metavar="PATH", help="output file, or directory for several formats")
    p.add_argument(
        "--gates", default="all", metavar="SET",
        help="allowed gate types, comma separated: AND,OR,NOT,NAND,NOR,XOR,XNOR "
             "(default: all). Example: --gates AND,OR,NOT",
    )
    p.add_argument(
        "--no-input-inversion", action="store_true",
        help="forbid inverted pins: every negation, including ~input, costs a gate",
    )
    p.add_argument(
        "--simplify", default="basic", choices=core.SIMPLIFY_LEVELS,
        help="none = draw as written, basic = algebraic clean-up, "
             "minimal = minimum two-level form (default: basic)",
    )
    p.add_argument(
        "--form", default="auto", choices=core.FORMS,
        help="two-level target when simplifying: auto, sop, pos (default: auto)",
    )
    p.add_argument("--max-gates", type=int, metavar="N", help="reject circuits with more than N gates")
    p.add_argument("--max-levels", type=int, metavar="N", help="reject circuits deeper than N levels")
    p.add_argument(
        "--var-case", default="keep", choices=("keep", "upper", "lower"),
        help="normalise variable names on output (default: keep)",
    )
    p.add_argument("--theme", default="light", choices=("light", "dark"), help="SVG colour theme")
    p.add_argument(
        "--wire-colors", default="off", choices=("off", "net"),
        help="colour wires by net (up to 6 nets) or keep them monochrome (default: off)",
    )
    p.add_argument(
        "--kmap", default="auto", choices=("auto", "on", "off"),
        help="append a Karnaugh map below the diagram: auto = draw it while the "
             "function has at most four variables (default), on = always (up to "
             "six), off = never",
    )
    p.add_argument(
        "--symbols", default="gb", choices=("gb", "ansi", "ieee", "us"),
        help="gate symbol family: gb = GB/T 4728 (IEC) rectangles with &, >=1, =1, 1; "
             "ansi = IEEE distinctive shapes, also accepted as ieee / us (default: gb)",
    )
    p.add_argument(
        "--notation", default="auto", choices=core.NOTATION_MODES,
        help="how to read the expression: auto = textbook shorthand is accepted "
             "(AB is A&B, A'B and A(B) are ANDed; names with a lowercase letter "
             "such as Cin keep their spelling), textbook = also split lowercase "
             "runs (ab is a&b), strict = require every operator explicitly "
             "(default: auto)",
    )
    p.add_argument(
        "--minterms", metavar="LIST",
        help='build the function from minterms, e.g. "1,3,5,7" or "Σm(1,3,5,7)"; needs --vars',
    )
    p.add_argument(
        "--vars", metavar="A,B,C",
        help="variable names for --minterms, most significant bit first",
    )
    p.add_argument("--title", help="override the diagram title")
    p.add_argument("--show-nets", action="store_true", help="label internal nets in the SVG")
    p.add_argument(
        "--check", action="store_true",
        help="validate only: print a JSON report, write no diagram",
    )
    p.add_argument("-q", "--quiet", action="store_true", help="suppress the summary on stderr")
    return p


def read_expression(args: argparse.Namespace) -> str:
    if args.expression and args.expr_file:
        raise Fail("give either an expression or --expr-file, not both")
    if args.expr_file:
        try:
            with open(args.expr_file, encoding="utf-8") as fh:
                text = fh.read().strip()
        except OSError as exc:
            raise Fail(f"cannot read {args.expr_file}: {exc}", 3) from exc
        if not text:
            raise Fail(f"{args.expr_file} is empty")
        return text
    if not args.expression:
        raise Fail('no expression given (try "a & b | c" or --expr-file PATH)')
    return args.expression.strip()


def parse_gate_set(raw: str) -> list[str]:
    if raw.strip().lower() in ("all", ""):
        return list(core.GATE_TYPES)
    chosen: list[str] = []
    for part in re.split(r"[,\s]+", raw.strip()):
        if not part:
            continue
        key = part.upper()
        if key not in core.GATE_ALIASES:
            raise Fail(
                f"unknown gate {part!r}; valid gates are "
                f"{', '.join(core.GATE_TYPES)}"
            )
        gate = core.GATE_ALIASES[key]
        if gate not in chosen:
            chosen.append(gate)
    if not chosen:
        raise Fail("the gate set is empty")
    return [g for g in core.GATE_TYPES if g in chosen]


def validate_expression(text: str) -> None:
    if len(text) > MAX_EXPRESSION_CHARS:
        raise Fail(f"expression is longer than {MAX_EXPRESSION_CHARS} characters")


def validate_variables(names: list[str]) -> None:
    if len(names) > MAX_VARIABLES:
        raise Fail(f"{len(names)} variables found; at most {MAX_VARIABLES} are supported")
    for name in names:
        if len(name) > MAX_VAR_NAME:
            raise Fail(
                f"variable {name!r} is longer than {MAX_VAR_NAME} characters; "
                "use short names such as a, b, sel0"
            )
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise Fail(f"variable {name!r} must start with a letter or _ and use letters, digits, _")


def resolve_form(form: str, gates: list[str]) -> str:
    if form != "auto":
        return form
    if "AND" not in gates and "OR" not in gates and "NOR" in gates:
        return "pos"
    return "auto"


def slugify(text: str) -> str:
    """A file stem that keeps the operators apart: a&b|c and a|b&c must differ."""
    s = text.lower()
    for sym, word in (
        ("&&", "-and-"), ("||", "-or-"), ("&", "-and-"), ("|", "-or-"),
        ("^", "-xor-"), ("~", "-not-"),
    ):
        s = s.replace(sym, word)
    slug = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return (slug[:60] or "circuit")


IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def ordered_variables(functions: Sequence[tuple[str, "core.Node"]]) -> list[str]:
    """Input order = first appearance reading the outputs top to bottom."""
    order: list[str] = []
    for _, tree in functions:
        for name in core.variables_of(tree):
            if name not in order:
                order.append(name)
    return order


def split_functions(text: str) -> list[tuple[str, str]]:
    """Split 'sum = a^b; carry = a&b' into named functions.

    A plain expression stays a single output called ``y``; unnamed parts of a
    multi-output list fall back to ``y1``, ``y2``… in order.
    """
    parts = [p.strip() for p in text.split(";") if p.strip()]
    if not parts:
        raise Fail("no expression given")
    if len(parts) == 1 and "=" not in parts[0]:
        return [("y", parts[0])]

    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for i, part in enumerate(parts):
        if "=" in part:
            name, expr = (piece.strip() for piece in part.split("=", 1))
        else:
            name, expr = f"y{i + 1}", part
        if not IDENT.match(name):
            raise Fail(
                f"output name {name!r} must start with a letter or _ and use "
                "letters, digits, _"
            )
        if name in seen:
            raise Fail(f"output name {name!r} appears twice")
        if not expr:
            raise Fail(f"output {name!r} has no expression")
        seen.add(name)
        out.append((name, expr))
    return out


def parse_vars(raw: str) -> list[str]:
    names = [n for n in re.split(r"[,\s]+", raw.strip()) if n]
    if not names:
        raise Fail("--vars is empty")
    for name in names:
        if not IDENT.match(name):
            raise Fail(f"variable {name!r} must start with a letter or _ and use letters, digits, _")
    if len(set(names)) != len(names):
        raise Fail("--vars repeats a name")
    return names


def parse_minterms(raw: str, nvars: int) -> list[int]:
    text = raw.strip()
    wrapped = re.fullmatch(r"(?:Σm|Σ|m|sum)?\s*\((.*)\)", text)
    if wrapped:
        text = wrapped.group(1)
    parts = [p for p in re.split(r"[,;\s]+", text) if p]
    if not parts:
        raise Fail("--minterms is empty")
    limit = 1 << nvars
    out: list[int] = []
    for part in parts:
        if not part.isdigit():
            raise Fail(f"minterm {part!r} is not a non-negative integer")
        value = int(part)
        if value >= limit:
            raise Fail(
                f"minterm {value} is out of range for {nvars} variable(s): 0..{limit - 1}"
            )
        if value not in out:
            out.append(value)
    return out


def read_functions(args) -> tuple[str, list[tuple[str, "core.Node"]]]:
    """Turn the command line into a display text plus named expression trees."""
    if args.minterms is not None:
        if args.expression or args.expr_file:
            raise Fail("give --minterms or an expression, not both")
        if not args.vars:
            raise Fail("--minterms needs --vars, e.g. --vars a,b,c")
        variables = parse_vars(args.vars)
        validate_variables(variables)
        ones = parse_minterms(args.minterms, len(variables))
        listed = ",".join(str(m) for m in ones)
        text = f"Σm({listed}) over {','.join(variables)}"
        return text, [("y", core.sop_from_minterms(ones, variables))]

    if args.vars:
        raise Fail("--vars is only used together with --minterms")
    text = read_expression(args)
    items: list[tuple[str, "core.Node"]] = []
    for name, expr in split_functions(text):
        # the shorthand is resolved here, at the one place where user text
        # enters, so every internal re-parse of a canonical expression stays
        # strict and unchanged
        normalised = core.normalize_notation(expr, mode=args.notation)
        if normalised != expr and not args.quiet:
            print(f"note: read {expr!r} as {normalised!r}", file=sys.stderr)
        items.append((name, core.parse(normalised)))
    return text, items


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.symbols in ("ieee", "us"):
        args.symbols = "ansi"

    try:
        gates = parse_gate_set(args.gates)
        if args.max_gates is not None and args.max_gates < 0:
            raise Fail("--max-gates must be >= 0")
        if args.max_levels is not None and args.max_levels < 0:
            raise Fail("--max-levels must be >= 0")

        text, functions = read_functions(args)
        validate_expression(text)
        names = ordered_variables(functions)
        validate_variables(names)
        for out_name, _ in functions:
            if out_name in names:
                raise Fail(
                    f"output name {out_name!r} is also an input variable; pick another name"
                )

        form = resolve_form(args.form, gates)
        warnings: list[str] = []
        if args.form != "auto" and args.simplify == "none":
            warnings.append("--form is ignored with --simplify none")
        if args.var_case != "keep":
            fn = str.upper if args.var_case == "upper" else str.lower
            renamed = [(name, core.rename_vars(tree, fn)) for name, tree in functions]
            kept = ordered_variables(renamed)
            if len(kept) != len(names):
                # a and A both become A: the circuit would implement a different
                # function, and the self-check compares against the renamed tree
                raise Fail(
                    f"--var-case {args.var_case} would merge distinct variables "
                    f"(got {len(names)} inputs, {len(kept)} after renaming); "
                    "use --var-case keep or rename the variables in the expression"
                )
            functions = renamed
            # the renamed tree is what gets built, so the input order must come
            # from it: keeping the old names leaves circuit.inputs empty
            names = kept

        simplified: list[tuple[str, core.Node]] = []
        for out_name, tree in functions:
            node = core.simplify(tree, args.simplify, form)
            if core.has_xor(node) and "XOR" not in gates:
                if args.simplify == "none":
                    # a gate-set conflict, not a syntax error: exit code 1
                    raise core.ConstraintError(
                        "the expression uses XOR but the gate set has no XOR; "
                        "use --simplify basic or minimal to expand it"
                    )
                node = core.simplify_basic(core.expand_xor(node))
                if "XOR expanded into AND/OR/NOT because the gate set has no XOR" not in warnings:
                    warnings.append("XOR expanded into AND/OR/NOT because the gate set has no XOR")
            simplified.append((out_name, node))

        live = set()
        for _, node in simplified:
            live.update(core.variables_of(node))

        circuit = core.build_multi(
            simplified,
            expression=text,
            gates_allowed=gates,
            allow_input_inversion=not args.no_input_inversion,
            simplify_level=args.simplify,
            form=form,
            max_gates=args.max_gates,
            max_levels=args.max_levels,
            variables=[v for v in names if v in live],
        )
        circuit.warnings = warnings
        if any(len(g.inputs) > 2 for g in circuit.gates):
            circuit.warnings.append(
                "some gates have more than two inputs (multi-input gate symbol)"
            )

        if args.kmap == "on":
            n_inputs = len(circuit.inputs)
            if n_inputs == 0:
                raise Fail("--kmap on needs at least one input variable to map")
            if n_inputs > KMAX:
                raise Fail(
                    f"a Karnaugh map covers up to {KMAX} variables, this function has "
                    f"{n_inputs}; use --kmap off",
                    1,
                )

        wire_colors = args.wire_colors
        if wire_colors == "net":
            nets = len(circuit.inputs) + len(circuit.constants) + len(circuit.gates)
            if nets > svg_render.MAX_COLORED_NETS:
                wire_colors = "off"
                circuit.warnings.append(
                    f"--wire-colors net handles at most "
                    f"{svg_render.MAX_COLORED_NETS} nets, this circuit has {nets}; "
                    "drawn monochrome (use --show-nets to label the wires instead)"
                )

        if not args.quiet:
            for warning in circuit.warnings:
                print(f"warning: {warning}", file=sys.stderr)

        ok, detail = core.verify_multi(circuit, [tree for _, tree in functions])
        if not ok:
            raise Fail(f"internal error: netlist does not implement the expression ({detail})", 3)

        if args.check:
            report = {
                "valid": True,
                "expression": text,
                "simplified": circuit.simplified,
                "variables": names,
                "stats": circuit.stats(),
                "gate_set": list(circuit.gates_allowed),
                "simplify": args.simplify,
                "form": form,
                "symbols": args.symbols,
                "wire_colors": wire_colors,
                "kmap": args.kmap,
                "notation": args.notation,
                "warnings": circuit.warnings,
            }
            print(json.dumps(report, indent=2, ensure_ascii=False))
            return 0

        formats = [f.strip().lower() for f in args.format.split(",") if f.strip()]
        if not formats:
            raise Fail("no output format selected")
        for f in formats:
            if f not in FORMATS:
                raise Fail(f"unknown format {f!r}; valid formats are {', '.join(FORMATS)}")
        formats = list(dict.fromkeys(formats))
        if args.kmap == "on" and "svg" not in formats:
            raise Fail("--kmap on draws into the SVG; add svg to --format")

        rendered = {
            "svg": lambda: svg_render.render_svg(
                circuit, theme=args.theme, symbols=args.symbols,
                title=args.title, show_nets=args.show_nets,
                wire_colors=wire_colors, kmap=args.kmap,
            ),
            "text": lambda: text_render.render_text(circuit),
            "mermaid": lambda: text_render.render_mermaid(circuit),
            "json": lambda: text_render.render_json(circuit),
        }

        if args.out is None:
            if len(formats) > 1:
                raise Fail("several formats need --out DIR")
            sys.stdout.write(rendered[formats[0]]())
        else:
            out = args.out
            is_dir = os.path.isdir(out) or not os.path.splitext(out)[1]
            if len(formats) > 1 or is_dir:
                os.makedirs(out, exist_ok=True)
                stem = slugify(args.title or text)
                targets = {f: os.path.join(out, f"{stem}.{f}") for f in formats}
            else:
                ext = os.path.splitext(out)[1].lstrip(".").lower()
                if ext and ext != formats[0]:
                    raise Fail(
                        f"output extension .{ext} does not match --format {formats[0]}"
                    )
                directory = os.path.dirname(os.path.abspath(out))
                os.makedirs(directory, exist_ok=True)
                targets = {formats[0]: out}
            for f, path in targets.items():
                # render first: a failing renderer must not leave a 0-byte file
                payload = rendered[f]()
                try:
                    with open(path, "w", encoding="utf-8", newline="\n") as fh:
                        fh.write(payload)
                except OSError as exc:
                    raise Fail(
                        f"cannot write {path}: {exc}; pass a writable directory or .svg path",
                        3,
                    ) from exc
                if not args.quiet:
                    print(f"wrote {path}", file=sys.stderr)

        if not args.quiet:
            stats = circuit.stats()
            n = stats["gates"]
            print(
                f"{n} gate{'s' if n != 1 else ''}, depth {stats['levels']}, "
                f"F = {circuit.simplified}",
                file=sys.stderr,
            )
        return 0

    except Fail as exc:
        if not args.quiet:
            print(f"error: {exc}", file=sys.stderr)
        return exc.code
    except core.ConstraintError as exc:
        if not args.quiet:
            print(f"constraint error: {exc}", file=sys.stderr)
        return 1
    except core.LogicError as exc:
        if not args.quiet:
            print(f"invalid expression: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        if not args.quiet:
            print(
                f"error: cannot write output ({exc}); pass a writable directory or .svg path",
                file=sys.stderr,
            )
        return 3
    except Exception as exc:  # a traceback is never a useful answer here
        if not args.quiet:
            print(f"internal error: {exc!r}", file=sys.stderr)
            print("this is a bug: please report the expression and options", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
