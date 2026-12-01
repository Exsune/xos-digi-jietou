"""Stdlib-only test suite: run with `python -m unittest discover -s tests`."""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

import logic_core as core  # noqa: E402
import svg_render  # noqa: E402
import generate_circuit as cli  # noqa: E402
import text_render  # noqa: E402
import generate_circuit as cli  # noqa: E402
import text_render  # noqa: E402

EXPRESSIONS = [
    "a",
    "~a",
    "a & b",
    "a & b | c",
    "~(a & b) & (c | d)",
    "a ^ b ^ cin",
    "a & b | a & cin | b & cin",
    "(a | b) & (~a | c)",
    "a & 1 | b & 0",
    "~(~a & ~b) & c",
    # absorption across a negated literal: a | (~a & b & c) must stay a | (b & c)
    "a | (~a & b & c)",
    "(a & b & c) | (a & ~b & ~c)",
]


class ParsingTests(unittest.TestCase):
    def test_priority(self):
        node = core.parse("a & b | c ^ d")
        self.assertEqual(node.op, "OR")
        self.assertEqual(core.node_to_text(node), "a & b | c ^ d")

    def test_postfix_and_prefix_not(self):
        self.assertEqual(core.parse("a' & b").op, "AND")
        self.assertEqual(core.parse("~~a"), core.var("a"))

    def test_variables_in_order(self):
        self.assertEqual(core.variables_of(core.parse("c | a & b")), ["c", "a", "b"])

    def test_errors(self):
        for bad in ["", "a &", "(a|b", "a b", "2 & a", "a $ b", "a NAND b", "a)"]:
            with self.assertRaises(core.LogicError, msg=bad):
                core.parse(bad)

    def test_precedence_is_semantic(self):
        node = core.parse("a | b & c")
        self.assertEqual(core.evaluate(node, {"a": 1, "b": 0, "c": 0}), 1)
        node = core.parse("(a | b) & c")
        self.assertEqual(core.evaluate(node, {"a": 1, "b": 0, "c": 0}), 0)


class SimplificationTests(unittest.TestCase):
    def test_levels_preserve_function(self):
        for text in EXPRESSIONS:
            original = core.parse(text)
            variables = core.variables_of(original)
            rows = core.truth_table(original, variables)
            for level in core.SIMPLIFY_LEVELS:
                for form in ("auto", "sop", "pos"):
                    if level == "none" and form != "auto":
                        continue
                    simplified = core.simplify(original, level, form)
                    self.assertEqual(
                        core.truth_table(simplified, variables),
                        rows,
                        f"{text!r} changed meaning at {level}/{form}",
                    )

    def test_minimal_shrinks(self):
        node = core.parse("a & b | a & b & c | a & b & ~c")
        self.assertEqual(core.node_to_text(core.simplify(node, "minimal")), "a & b")

    def test_constant_folding(self):
        self.assertEqual(core.simplify(core.parse("a & 1 | b & 0"), "basic"), core.var("a"))


class NetlistTests(unittest.TestCase):
    GATE_SETS = [
        ["AND", "OR", "NOT"],
        ["NAND"],
        ["NOR"],
        ["AND", "NOT"],
        ["OR", "NOT"],
        ["XOR", "AND", "OR"],
        list(core.GATE_TYPES),
    ]

    def test_netlist_matches_expression(self):
        for text in EXPRESSIONS:
            original = core.parse(text)
            for gates in self.GATE_SETS:
                form = "pos" if gates == ["NOR"] else "auto"
                level = "minimal" if ("XOR" in text and "XOR" not in gates) else "basic"
                tree = core.simplify(original, level, form)
                if core.has_xor(tree) and "XOR" not in gates:
                    tree = core.simplify_basic(core.expand_xor(tree))
                try:
                    circuit = core.build_circuit(
                        tree, expression=text, gates_allowed=gates, form=form
                    )
                except core.ConstraintError:
                    self.assertIn(gates, (["AND", "NOT"], ["OR", "NOT"]),
                                  f"unexpected failure for {text!r} with {gates}")
                    continue
                ok, detail = core.verify_circuit(circuit, original)
                self.assertTrue(ok, f"{text!r} / {gates}: {detail}")

    def test_budgets(self):
        tree = core.simplify(core.parse("a & b | c & d"), "minimal")
        with self.assertRaises(core.ConstraintError):
            core.build_circuit(tree, expression="x", gates_allowed=["AND", "OR"], max_gates=2)
        with self.assertRaises(core.ConstraintError):
            core.build_circuit(tree, expression="x", gates_allowed=["AND", "OR"], max_levels=1)

    def test_no_input_inversion_costs_gates(self):
        tree = core.simplify(core.parse("~a & b"), "basic")
        free = core.build_circuit(tree, expression="x", gates_allowed=["AND", "OR", "NOT"])
        paid = core.build_circuit(
            tree, expression="x", gates_allowed=["AND", "OR", "NOT"],
            allow_input_inversion=False,
        )
        self.assertEqual(free.gate_count + 1, paid.gate_count)


class RenderTests(unittest.TestCase):
    def test_svg_is_wellformed_ish(self):
        tree = core.simplify(core.parse("(a | b) & (~a | c)"), "minimal")
        circuit = core.build_circuit(tree, expression="x", gates_allowed=list(core.GATE_TYPES))
        for symbols in ("gb", "ansi"):
            svg = svg_render.render_svg(circuit, theme="dark", symbols=symbols)
            self.assertTrue(svg.startswith("<svg"), symbols)
            self.assertTrue(svg.rstrip().endswith("</svg>"), symbols)
            self.assertIn('height="', svg)
            counted = svg.count("<rect") if symbols == "gb" else svg.count("<path")
            self.assertGreaterEqual(counted, circuit.gate_count, symbols)
            for gate in circuit.gates:
                self.assertIn(gate.type if symbols == "ansi" else "&", svg)

    def test_wires_reach_every_pin(self):
        tree = core.simplify(core.parse("a & b | a & ~b & cin"), "basic")
        circuit = core.build_circuit(tree, expression="x", gates_allowed=list(core.GATE_TYPES))
        lay = svg_render.Layout(circuit)
        lay.build()
        lay.order()
        lay.place()
        router = svg_render.Router(lay)
        router.route()
        ends = set()
        for s in router.segs:
            if s.kind == "h":
                ends.update({(round(s.a, 1), round(s.c, 1)), (round(s.b, 1), round(s.c, 1))})
            else:
                ends.update({(round(s.c, 1), round(s.a, 1)), (round(s.c, 1), round(s.b, 1))})
        for e in lay.edges:
            src, dst = lay.nodes[e.src], lay.nodes[e.dst]
            sx, sy = src.out_port()
            dx, dy = dst.in_port(e.index)
            if e.inv:
                dx -= 2 * svg_render.BUBBLE
            self.assertIn((round(sx, 1), round(sy, 1)), ends, f"source of {e.src}")
            self.assertIn((round(dx, 1), round(dy, 1)), ends, f"pin {e.index} of {e.dst}")

    def test_no_dangling_wire(self):
        """Every segment end must land on a port or on another segment."""
        cases = [
            ("a&b|c&d", ["NOR"]),
            ("a & b | a & ~b & cin", None),
            ("(a|b) & (c|d) | (a & ~c)", None),
        ]
        for text, gates in cases:
            tree = core.simplify(core.parse(text), "basic", "pos" if gates == ["NOR"] else "auto")
            circuit = core.build_circuit(
                tree, expression=text, gates_allowed=gates or list(core.GATE_TYPES)
            )
            lay = svg_render.Layout(circuit)
            lay.build()
            lay.order()
            lay.place()
            router = svg_render.Router(lay)
            router.route()

            ports = set()
            for node in lay.nodes.values():
                if node.kind == "output":
                    ports.add(tuple(round(v, 1) for v in node.in_port(0)))
                    continue
                for i in range(len(node.gate.inputs) if node.gate else 0):
                    px, py = node.in_port(i)
                    ports.add((round(px, 1), round(py, 1)))
                    ports.add((round(px - 2 * svg_render.BUBBLE, 1), round(py, 1)))
                ports.add(tuple(round(v, 1) for v in node.out_port()))

            seen: dict[tuple, int] = {}
            for s in router.segs:
                pts = (
                    [(round(s.a, 1), round(s.c, 1)), (round(s.b, 1), round(s.c, 1))]
                    if s.kind == "h"
                    else [(round(s.c, 1), round(s.a, 1)), (round(s.c, 1), round(s.b, 1))]
                )
                for p in pts:
                    seen[p] = seen.get(p, 0) + 1
            loose = [p for p, n in seen.items() if n == 1 and p not in ports]
            self.assertEqual(loose, [], f"{text!r} / {gates}: dangling {loose}")

    def test_text_and_mermaid(self):
        circuit = core.build_circuit(
            core.parse("a & b | c"), expression="a&b|c", gates_allowed=["AND", "OR"]
        )
        self.assertIn("G1", text_render.render_text(circuit))
        self.assertTrue(text_render.render_mermaid(circuit).startswith("flowchart LR"))
        self.assertIn('"gates"', text_render.render_json(circuit))

    def test_mermaid_ids_avoid_reserved_names(self):
        """A variable may be called G1, n1 or end: none may clash with an id."""
        circuit = core.build_circuit(
            core.simplify(core.parse("G1 & n1 | end"), "basic"),
            expression="x",
            gates_allowed=list(core.GATE_TYPES),
        )
        text = text_render.render_mermaid(circuit)
        ids = [ln.strip().split("[")[0].rstrip("(") for ln in text.splitlines()[1:]]
        self.assertEqual(len(ids), len(set(ids)), f"duplicate node id in\n{text}")
        self.assertEqual(text.count("-->"), len(circuit.gates) * 2 + len(circuit.inputs) - 1)

    def test_mermaid_graph_is_connected(self):
        """Every node must have an edge: a gate with no outgoing edge means the
        graph silently drops the netlist, which is what -f mermaid once did."""
        edge = re.compile(r"^(\w+)\s*-->\s*(?:\|\"[^\"]*\"\|\s*)?(\w+)")
        for text in ("a & b | c & d", "a ^ b ^ cin", "~a & b", "a", "1"):
            circuit = core.build_circuit(
                core.simplify(core.parse(text), "basic"),
                expression=text,
                gates_allowed=list(core.GATE_TYPES),
            )
            declared, linked = set(), set()
            for line in text_render.render_mermaid(circuit).splitlines()[1:]:
                line = line.strip()
                m = edge.match(line)
                if m:
                    linked.update(m.groups())
                elif line:
                    declared.add(line.split("[")[0].rstrip("("))
            self.assertEqual(declared - linked, set(), f"{text!r}: orphan nodes")
            self.assertEqual(
                len(circuit.gates), len([n for n in declared if n.startswith("g_")]), text
            )


class CliTests(unittest.TestCase):
    """The command line is the whole user interface, so its contracts are tested."""

    def run_cli(self, argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cli.main(list(argv) + ["--quiet"])
        return code, buf.getvalue()

    def test_var_case_keeps_inputs(self):
        code, out = self.run_cli(["a & b | ~c", "--var-case", "upper", "-f", "json"])
        self.assertEqual(code, 0)
        report = json.loads(out)
        self.assertEqual(report["inputs"], ["A", "B", "C"])
        self.assertEqual(report["stats"]["inputs"], 3)

    def test_var_case_renders_svg(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "upper.svg")
            code, _ = self.run_cli(["a & b", "--var-case", "upper", "-o", path])
            self.assertEqual(code, 0)
            self.assertGreater(os.path.getsize(path), 500)

    def test_unwritable_target_exits_3(self):
        with tempfile.TemporaryDirectory() as tmp:
            blocker = os.path.join(tmp, "blocker")
            with open(blocker, "w", encoding="utf-8") as fh:
                fh.write("not a directory")
            target = os.path.join(blocker, "deep", "x.svg")
            code, _ = self.run_cli(["a & b", "-o", target])
            self.assertEqual(code, 3)

    def test_constraint_and_syntax_exit_codes(self):
        self.assertEqual(self.run_cli(["a & b | c", "--gates", "NOR", "--max-gates", "1"])[0], 1)
        self.assertEqual(self.run_cli(["a & | b", "-f", "text"])[0], 2)


    def test_symbol_aliases(self):
        for alias in ("ansi", "ieee", "us"):
            code, _ = self.run_cli(["a & b", "--symbols", alias, "-f", "text"])
            self.assertEqual(code, 0, alias)

    def test_xor_without_xor_gate_is_a_constraint_error(self):
        code, _ = self.run_cli(["a ^ b", "--gates", "AND,OR", "--simplify", "none", "-f", "text"])
        self.assertEqual(code, 1)

    def test_slug_separates_operators(self):
        with tempfile.TemporaryDirectory() as tmp:
            for text in ("a&b|c", "a|b&c"):
                self.assertEqual(self.run_cli([text, "-f", "json", "-o", tmp])[0], 0)
            names = sorted(os.listdir(tmp))
            self.assertEqual(len(names), 2, names)

class WireColourTests(unittest.TestCase):
    def circuit(self, text):
        return core.build_circuit(
            core.simplify(core.parse(text), "basic"),
            expression=text,
            gates_allowed=list(core.GATE_TYPES),
        )

    def test_off_by_default(self):
        svg = svg_render.render_svg(self.circuit("(a|b) & (a|c)"))
        groups = re.findall(r'<g fill="none" stroke="(#[0-9A-Fa-f]{6})"', svg)
        self.assertEqual(len(set(groups)), 1)

    def test_one_colour_per_net(self):
        circuit = self.circuit("(a|b) & (a|c)")
        colours = svg_render.net_colours(circuit, "light")
        nets = len(circuit.inputs) + len(circuit.gates)
        self.assertEqual(len(colours), nets)
        self.assertEqual(len(set(colours.values())), nets)  # no colour reused
        for value in colours.values():
            self.assertIn(value, svg_render.WIRE_COLORS["light"])

    def test_svg_groups_and_dots_use_net_colours(self):
        circuit = self.circuit("(a|b) & (a|c)")
        svg = svg_render.render_svg(circuit, wire_colors="net")
        groups = re.findall(r'<g fill="none" stroke="(#[0-9A-Fa-f]{6})"', svg)
        self.assertEqual(len(groups), len(set(groups)))
        self.assertGreaterEqual(len(groups), 2)
        palette = set(svg_render.WIRE_COLORS["light"])
        dots = re.findall(r'<circle[^>]*fill="(#[0-9A-Fa-f]{6})"', svg)
        self.assertTrue(dots, "expected at least one junction dot")
        for dot in dots:
            self.assertIn(dot, palette)

    def test_too_many_nets_falls_back(self):
        circuit = self.circuit("a&b|c&d|e&f")
        self.assertIsNone(svg_render.net_colours(circuit, "light"))
        code, _ = CliTests.run_cli(self, ["a&b|c&d|e&f", "--wire-colors", "net", "-f", "text"])
        self.assertEqual(code, 0)

    def test_palette_is_distinct_enough(self):
        for theme, values in svg_render.WIRE_COLORS.items():
            self.assertEqual(len(values), len(set(values)), theme)
            self.assertEqual(len(values), svg_render.MAX_COLORED_NETS, theme)

class InputModeTests(unittest.TestCase):
    """Minterm input and multi-output: the two ways in besides a single expression."""

    def run_cli(self, argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cli.main(list(argv) + ["--quiet"])
        return code, buf.getvalue()

    def test_minterms_build_the_same_function(self):
        code, out = self.run_cli(
            ["--minterms", "1,3,5,7", "--vars", "a,b,c", "-f", "json"]
        )
        self.assertEqual(code, 0)
        report = json.loads(out)
        self.assertEqual(report["simplified"], "c")
        self.assertEqual(report["expression"], "Σm(1,3,5,7) over a,b,c")

    def test_minterms_accept_a_wrapped_list(self):
        code, out = self.run_cli(["--minterms", "Σm(0,2,4,6)", "--vars", "x,y,z", "-f", "json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["simplified"], "~z")

    def test_minterm_out_of_range(self):
        self.assertEqual(self.run_cli(["--minterms", "8", "--vars", "a,b,c"])[0], 2)
        self.assertEqual(self.run_cli(["--minterms", "x", "--vars", "a"])[0], 2)

    def test_vars_needs_minterms_and_vice_versa(self):
        self.assertEqual(self.run_cli(["--minterms", "1", "-f", "text"])[0], 2)
        self.assertEqual(self.run_cli(["a & b", "--vars", "a,b"])[0], 2)

    def test_full_adder_two_outputs(self):
        circuit = core.build_multi(
            [("sum", core.parse("a ^ b ^ cin")),
             ("carry", core.parse("a & b | a & cin | b & cin"))],
            expression="x",
            gates_allowed=list(core.GATE_TYPES),
        )
        self.assertEqual(circuit.output_names, ["sum", "carry"])
        self.assertEqual([p.sig for p in circuit.outputs], ["sum", "carry"])
        ok, detail = core.verify_multi(
            circuit, [core.parse("a ^ b ^ cin"),
                      core.parse("a & b | a & cin | b & cin")]
        )
        self.assertTrue(ok, detail)

    def test_shared_gate_is_emitted_once(self):
        circuit = core.build_multi(
            [("y1", core.parse("a & b | c")), ("y2", core.parse("a & b | d"))],
            expression="x",
            gates_allowed=["AND", "OR"],
        )
        self.assertEqual(sum(1 for g in circuit.gates if g.type == "AND"), 1)

    def test_unnamed_parts_are_numbered(self):
        pairs = cli.split_functions("a & b; c & d")
        self.assertEqual([name for name, _ in pairs], ["y1", "y2"])
        self.assertEqual(cli.split_functions("a & b"), [("y", "a & b")])

    def test_output_may_not_reuse_an_input_name(self):
        self.assertEqual(self.run_cli(["a = a & b"])[0], 2)

    def test_duplicate_output_name_is_rejected(self):
        self.assertEqual(self.run_cli(["y = a & b; y = c & d"])[0], 2)

    def test_svg_draws_one_terminal_per_output(self):
        circuit = core.build_multi(
            [("y1", core.parse("a & b | c")), ("y2", core.parse("a & b | d"))],
            expression="x",
            gates_allowed=["AND", "OR"],
        )
        svg = svg_render.render_svg(circuit)
        self.assertIn(">y1<", svg)
        self.assertIn(">y2<", svg)

if __name__ == "__main__":
    unittest.main()
