"""Plain-text, Mermaid and JSON views of a gate netlist."""

from __future__ import annotations

import json

from logic_core import Circuit


def _pin(pin, mono: bool = True) -> str:
    return f"~{pin.sig}" if pin.inv else pin.sig


def render_text(circuit: Circuit) -> str:
    """Human-readable netlist, stable enough to review in a diff."""
    lines: list[str] = []
    lines.append(f"expression : {circuit.expression}")
    lines.append(f"simplified : {circuit.simplified}")
    stats = circuit.stats()
    hist = " ".join(f"{k}x{v}" for k, v in stats["gate_types"].items()) or "-"
    gate_word = "gate" if stats["gates"] == 1 else "gates"
    lines.append(
        f"stats      : {stats['gates']} {gate_word} ({hist}), depth {stats['levels']}, "
        f"{stats['inputs']} inputs"
    )
    lines.append(f"gate set   : {', '.join(circuit.gates_allowed)}")
    lines.append(f"simplify   : {circuit.simplify_level} / form {circuit.form}")
    lines.append("")
    lines.append(f"inputs     : {', '.join(circuit.inputs) or '-'}")
    if circuit.constants:
        consts = ", ".join(f"{k}={v}" for k, v in circuit.constants.items())
        lines.append(f"constants  : {consts}")
    lines.append("")

    if circuit.gates:
        width_id = max(4, max(len(g.gid) for g in circuit.gates))
        width_ty = max(4, max(len(g.type) for g in circuit.gates))
        header = (
            f"{'GATE'.ljust(width_id)}  {'TYPE'.ljust(width_ty)}  "
            f"{'INPUTS':<28}  OUTPUT"
        )
        lines.append(header)
        lines.append("-" * len(header))
        for g in circuit.gates:
            ins = ", ".join(_pin(p) for p in g.inputs)
            lines.append(
                f"{g.gid.ljust(width_id)}  {g.type.ljust(width_ty)}  {ins:<28}  {g.output}"
            )
    else:
        lines.append("(no gates: the output is a primary input)")

    lines.append("")
    for i, out in enumerate(circuit.outputs):
        name = circuit.output_label(i)
        if name != out.sig:
            lines.append(f"output     : {_pin(out)}  ({name})")
        else:
            lines.append(f"output     : {_pin(out)}")
    if circuit.warnings:
        lines.append("")
        for w in circuit.warnings:
            lines.append(f"warning    : {w}")
    return "\n".join(lines) + "\n"


def render_mermaid(circuit: Circuit) -> str:
    """Mermaid flowchart, renders directly on GitHub.

    Every net gets its own node so the graph stays connected: a gate feeds the
    net it drives, and that net feeds its consumers. Drawing pin -> gate only
    (the earlier behaviour) left every gate output dangling.
    """
    producer = {g.output: g.gid for g in circuit.gates}
    out_nets = {p.sig for p in circuit.outputs}
    consumed = {pin.sig for g in circuit.gates for pin in g.inputs}

    lines = ["flowchart LR"]
    for name in circuit.inputs:
        lines.append(f'    {_nid("in", name)}(["{name}"])')
    for net, value in circuit.constants.items():
        lines.append(f'    {_nid("in", net)}[["{value}"]]')
    for g in circuit.gates:
        lines.append(f'    {_nid("g", g.gid)}["{g.type}"]')
    declared = set(circuit.inputs) | set(circuit.constants)
    for g in circuit.gates:
        # a driven net that feeds another gate gets its own node, so the graph
        # reads gate -> net -> gate instead of skipping the signal name
        if g.output not in declared and g.output not in out_nets:
            lines.append(f'    {_nid("net", g.output)}(["{g.output}"])')
            declared.add(g.output)

    def sig_node(net: str) -> str:
        # inputs and constants live in the "in" namespace, driven nets in "net"
        return _nid("net", net) if net in producer else _nid("in", net)

    for g in circuit.gates:
        for pin in g.inputs:
            label = f'|"~{pin.sig}"|' if pin.inv else ""
            lines.append(f"    {sig_node(pin.sig)} -->{label} {_nid('g', g.gid)}")
        if g.output not in out_nets:
            lines.append(f"    {_nid('g', g.gid)} --> {_nid('net', g.output)}")
    for i, out in enumerate(circuit.outputs):
        label = '|"~"|' if out.inv else ""
        # the final net is driven by the last gate, which carries its name; the
        # arrow must start at the gate or the output node floats on its own
        start = _nid("g", producer[out.sig]) if out.sig in producer else _nid("in", out.sig)
        if out.sig in circuit.constants:
            shown = str(circuit.constants[out.sig])
        else:
            shown = circuit.output_label(i)
        # index the id when several outputs exist, so shared nets stay unique
        key = f"o{i}" if len(circuit.outputs) > 1 else out.sig
        node = _nid("out", key)
        lines.append(f"    {start} -->{label} {node}([\"{shown}\"])")
    return "\n".join(lines) + "\n"


def render_json(circuit: Circuit) -> str:
    payload = {
        "expression": circuit.expression,
        "simplified": circuit.simplified,
        "inputs": circuit.inputs,
        "outputs": [
            {
                "name": circuit.output_label(i),
                "net": p.sig,
                "inverted": p.inv,
            }
            for i, p in enumerate(circuit.outputs)
        ],
        "constants": circuit.constants,
        "gates": [
            {
                "id": g.gid,
                "type": g.type,
                "inputs": [{"net": p.sig, "inverted": p.inv} for p in g.inputs],
                "output": g.output,
            }
            for g in circuit.gates
        ],
        "stats": circuit.stats(),
        "config": {
            "simplify": circuit.simplify_level,
            "form": circuit.form,
            "gates_allowed": list(circuit.gates_allowed),
            "input_inversion": circuit.input_inversion,
        },
        "warnings": circuit.warnings,
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def _nid(prefix: str, name: str) -> str:
    """Namespaced node id: a variable called G1 or n1 must not collide with a
    gate or an internal net, and mermaid keywords must not swallow the id."""
    return f"{prefix}_{_id(name)}"


MERMAID_RESERVED = {
    "end", "graph", "flowchart", "subgraph", "style", "class", "classdef",
    "click", "linkstyle", "direction", "subroutine", "call", "href",
}


def _id(name: str) -> str:
    safe = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in name)
    # mermaid keywords such as `end` or `graph` break the parser when used as a
    # node id, and variable names are free to be any identifier
    if not safe or safe[0].isdigit() or safe.lower() in MERMAID_RESERVED:
        safe = "n_" + safe
    return safe
