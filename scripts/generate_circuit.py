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

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import logic_core as core  # noqa: E402
import svg_render  # noqa: E402
import text_render  # noqa: E402

FORMATS = ("svg", "text", "mermaid", "json")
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
        "--symbols", default="gb", choices=("gb", "ansi", "ieee", "us"),
        help="gate symbol family: gb = GB/T 4728 (IEC) rectangles with &, >=1, =1, 1; "
             "ansi = IEEE distinctive shapes, also accepted as ieee / us (default: gb)",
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


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.symbols in ("ieee", "us"):
        args.symbols = "ansi"

    try:
        text = read_expression(args)
        validate_expression(text)
        gates = parse_gate_set(args.gates)
        if args.max_gates is not None and args.max_gates < 0:
            raise Fail("--max-gates must be >= 0")
        if args.max_levels is not None and args.max_levels < 0:
            raise Fail("--max-levels must be >= 0")

        tree = core.parse(text)
        names = core.variables_of(tree)
        validate_variables(names)

        form = resolve_form(args.form, gates)
        warnings: list[str] = []
        if args.form != "auto" and args.simplify == "none":
            warnings.append("--form is ignored with --simplify none")
        if args.var_case != "keep":
            fn = str.upper if args.var_case == "upper" else str.lower
            renamed = core.rename_vars(tree, fn)
            kept = core.variables_of(renamed)
            if len(kept) != len(names):
                # a and A both become A: the circuit would implement a different
                # function, and the self-check compares against the renamed tree
                raise Fail(
                    f"--var-case {args.var_case} would merge distinct variables "
                    f"(got {len(names)} inputs, {len(kept)} after renaming); "
                    "use --var-case keep or rename the variables in the expression"
                )
            tree = renamed
            # the renamed tree is what gets built, so the input order must come
            # from it: keeping the old names leaves circuit.inputs empty
            names = kept

        simplified = core.simplify(tree, args.simplify, form)
        if core.has_xor(simplified) and "XOR" not in gates:
            if args.simplify == "none":
                # a gate-set conflict, not a syntax error: exit code 1
                raise core.ConstraintError(
                    "the expression uses XOR but the gate set has no XOR; "
                    "use --simplify basic or minimal to expand it"
                )
            simplified = core.simplify_basic(core.expand_xor(simplified))
            warnings.append("XOR expanded into AND/OR/NOT because the gate set has no XOR")

        circuit = core.build_circuit(
            simplified,
            expression=text,
            gates_allowed=gates,
            allow_input_inversion=not args.no_input_inversion,
            simplify_level=args.simplify,
            form=form,
            max_gates=args.max_gates,
            max_levels=args.max_levels,
            variables=[v for v in names if v in set(core.variables_of(simplified))],
        )
        circuit.warnings = warnings
        if any(len(g.inputs) > 2 for g in circuit.gates):
            circuit.warnings.append(
                "some gates have more than two inputs (multi-input gate symbol)"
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

        ok, detail = core.verify_circuit(circuit, tree)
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

        rendered = {
            "svg": lambda: svg_render.render_svg(
                circuit, theme=args.theme, symbols=args.symbols,
                title=args.title, show_nets=args.show_nets,
                wire_colors=wire_colors,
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
