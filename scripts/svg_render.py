"""Layered SVG renderer for gate netlists.

Layout: inputs on the left, one column per gate level, output label on the
right. Column order uses barycentre sweeps to reduce crossings; vertical
positions are relaxed towards the average of the connected nodes.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from logic_core import GATE_TYPES, Circuit, Gate

BODY_W = 62.0
BODY_H = 44.0
NOT_W = 36.0
BUBBLE = 5.0
V_SPACING = 74.0
H_GAP = 96.0
MARGIN = 32.0
HEADER_H = 78.0
FOOTER_H = 34.0

FONT = "ui-sans-serif, -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', monospace"

THEMES = {
    "light": {
        "bg": "#ffffff",
        "ink": "#111827",
        "muted": "#6b7280",
        "wire": "#475569",
        "gate_fill": "#f8fafc",
        "gate_stroke": "#1f2937",
        "accent": "#1d4ed8",
        "accent_soft": "#eef2ff",
        "dot": "#475569",
        "frame": "#e5e7eb",
    },
    "dark": {
        "bg": "#0d1117",
        "ink": "#e6edf3",
        "muted": "#8b949e",
        "wire": "#8b949e",
        "gate_fill": "#161b22",
        "gate_stroke": "#c9d1d9",
        "accent": "#79c0ff",
        "accent_soft": "#161b22",
        "dot": "#8b949e",
        "frame": "#21262d",
    },
}


@dataclass
class LNode:
    nid: str
    kind: str  # input | const | gate | output
    level: int
    w: float
    h: float
    label: str = ""
    gate: Gate | None = None
    value: int = 0
    x: float = 0.0
    y: float = 0.0

    @property
    def bubbled(self) -> bool:
        return self.kind == "gate" and self.gate is not None and self.gate.type in (
            "NAND", "NOR", "XNOR", "NOT",
        )

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def cy(self) -> float:
        return self.y + self.h / 2.0

    def in_port(self, index: int) -> tuple[float, float]:
        if self.kind == "output":
            return (self.x, self.cy)
        if self.gate is None:
            return (self.x, self.cy)
        n = len(self.gate.inputs)
        y = self.y + self.h * (index + 1) / (n + 1)
        x = self.x + (4.0 if self.gate.type in ("XOR", "XNOR") else 0.0)
        return (x, y)

    def out_port(self) -> tuple[float, float]:
        return (self.right, self.cy)


@dataclass
class Edge:
    src: str
    dst: str
    index: int
    inv: bool


def _text_w(text: str, size: float, mono: bool = False) -> float:
    factor = 0.60 if mono else 0.56
    wide = sum(1 for ch in text if ch in "MWQmw@")
    return (len(text) + wide * 0.25) * size * factor


def _esc(text: str) -> str:
    return (
        text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    )


def _fit(text: str, size: float, max_w: float, mono: bool = True) -> str:
    """Truncate *text* with an ellipsis so it fits *max_w* pixels."""
    if _text_w(text, size, mono) <= max_w:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _text_w(text[:mid] + "\u2026", size, mono) <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + "\u2026"


class _Layout:
    def __init__(self, circuit: Circuit) -> None:
        self.c = circuit
        self.nodes: dict[str, LNode] = {}
        self.edges: list[Edge] = []
        self.levels: list[list[str]] = []
        self.neighbours: dict[str, list[str]] = {}
        self.signal_node: dict[str, str] = {}
        self.x_of_level: dict[int, float] = {}
        self.col_right: dict[int, float] = {}
        self.height = 0.0

    # -- construction -------------------------------------------------------
    def build(self) -> None:
        c = self.c
        in_w = max(
            [24.0] + [_text_w(name, 13, mono=True) + 16 for name in c.inputs]
        )
        for name in c.inputs:
            nid = f"in:{name}"
            self.nodes[nid] = LNode(nid, "input", 0, in_w, 20.0, label=name)
            self.signal_node[name] = nid
        for net, value in c.constants.items():
            nid = f"const:{net}"
            self.nodes[nid] = LNode(nid, "const", 0, 26.0, 26.0, label=str(value), value=value)
            self.signal_node[net] = nid

        depth: dict[str, int] = {name: 0 for name in c.inputs}
        for net in c.constants:
            depth[net] = 0
        gate_level: dict[str, int] = {}
        for g in c.gates:
            lvl = 1 + max((depth.get(p.sig, 0) for p in g.inputs), default=0)
            depth[g.output] = lvl
            gate_level[g.gid] = lvl
            fanin = len(g.inputs)
            height = max(BODY_H, 26.0 + (fanin - 1) * 13.0) if fanin > 2 else BODY_H
            width = NOT_W if g.type == "NOT" else BODY_W + max(0, (fanin - 3)) * 9.0
            self.nodes[f"gate:{g.gid}"] = LNode(
                f"gate:{g.gid}", "gate", lvl, width, height, gate=g
            )
            self.signal_node[g.output] = f"gate:{g.gid}"

        max_level = max(gate_level.values(), default=0)
        for out in c.outputs:
            if out.sig in c.constants:
                label = f"F = {c.constants[out.sig]}"
            else:
                label = f"F = {'~' if out.inv else ''}{out.sig}"
            nid = f"out:{out.sig}"
            w = _text_w(label, 13, mono=True) + 18
            self.nodes[nid] = LNode(nid, "output", max_level + 1, w, 22.0, label=label)

        out_ids = [f"out:{o.sig}" for o in c.outputs]
        n_levels = max_level + 2
        self.levels = [[] for _ in range(n_levels)]
        for nid, node in self.nodes.items():
            node.level = min(node.level, n_levels - 1)
            self.levels[node.level].append(nid)

        for g in c.gates:
            dst = f"gate:{g.gid}"
            for i, pin in enumerate(g.inputs):
                src = self.signal_node.get(pin.sig)
                if src is None:
                    continue
                self.edges.append(Edge(src, dst, i, pin.inv))
        for i, out in enumerate(c.outputs):
            src = self.signal_node.get(out.sig)
            if src is None:
                continue
            self.edges.append(Edge(src, out_ids[i], 0, out.inv))

        for e in self.edges:
            self.neighbours.setdefault(e.src, []).append(e.dst)
            self.neighbours.setdefault(e.dst, []).append(e.src)
        self.out_ids = out_ids

    # -- ordering -----------------------------------------------------------
    def order(self) -> None:
        for _ in range(6):
            # primary inputs keep their declaration order: they are the reading
            # anchor of the diagram, so only gate columns are reordered
            for lvl in range(1, len(self.levels)):
                self._sweep(lvl, lvl - 1)
            for lvl in range(len(self.levels) - 2, 0, -1):
                self._sweep(lvl, lvl + 1)

    def _sweep(self, lvl: int, ref_lvl: int) -> None:
        ref = self.levels[ref_lvl]
        pos = {nid: i for i, nid in enumerate(ref)}
        current = self.levels[lvl]

        def key(nid: str) -> float:
            vals = [pos[n] for n in self.neighbours.get(nid, []) if n in pos]
            if not vals:
                return float(current.index(nid))
            return sum(vals) / len(vals)

        ranked = sorted(current, key=lambda n: (key(n), current.index(n)))
        self.levels[lvl] = ranked

    # -- coordinates --------------------------------------------------------
    def place(self) -> None:
        in_col = self.levels[0]
        in_w = max((self.nodes[n].w for n in in_col), default=0.0)
        x_of_level = {0: MARGIN}
        x = MARGIN + in_w + H_GAP
        for lvl in range(1, len(self.levels)):
            x_of_level[lvl] = x
            x += BODY_W + 2 * BUBBLE + H_GAP
        self.x_of_level = x_of_level

        spacing = V_SPACING
        pos: dict[str, float] = {}
        slot: dict[str, float] = {}
        for i, nid in enumerate(self.levels[0]):
            pos[nid] = slot[nid] = i * spacing

        # Inputs keep their declaration order and are only nudged towards the
        # gates they feed; gate columns are re-stacked around the average
        # position of their neighbours.
        for _ in range(8):
            for lvl in range(0, len(self.levels)):
                col = self.levels[lvl]
                desired = {}
                for nid in col:
                    nb = [pos[n] for n in self.neighbours.get(nid, []) if n in pos]
                    mean_nb = sum(nb) / len(nb) if nb else pos[nid]
                    if lvl == 0:
                        desired[nid] = slot[nid] * 0.55 + mean_nb * 0.45
                    else:
                        desired[nid] = mean_nb
                if lvl == 0:
                    ranked = list(col)
                else:
                    ranked = sorted(col, key=lambda n: (desired[n], col.index(n)))
                self.levels[lvl] = ranked
                gap = 52.0 if lvl == 0 else 26.0
                y = None
                prev_h = 0.0
                for nid in ranked:
                    h = self.nodes[nid].h
                    if y is None:
                        y = desired[nid]
                    else:
                        y = max(desired[nid], y + prev_h / 2 + h / 2 + gap)
                    pos[nid] = y
                    prev_h = h
                target = sum(desired[n] for n in col) / len(col)
                current = sum(pos[n] for n in col) / len(col)
                for n in col:
                    pos[n] += target - current

        low = min(pos.values())
        for nid in pos:
            pos[nid] -= low

        top = HEADER_H + 18.0
        lowest = top
        for lvl, col in enumerate(self.levels):
            for nid in col:
                node = self.nodes[nid]
                node.x = x_of_level[lvl]
                node.y = top + pos[nid]
                lowest = max(lowest, node.y + node.h)
        self.col_right = {
            lvl: max((self.nodes[n].right for n in col), default=x_of_level[lvl])
            for lvl, col in enumerate(self.levels)
        }
        self.top = min((n.y for n in self.nodes.values()), default=top)
        self.bottom = lowest
        self.height = lowest + FOOTER_H + 12.0

    # -- metrics ------------------------------------------------------------
    def bounds(self) -> tuple[float, float]:
        width = 0.0
        for node in self.nodes.values():
            width = max(width, node.right)
        return width, self.height


def _gate_path(node: LNode) -> tuple[str, list[tuple[float, float, float]]]:
    """Return (path d, output bubbles) for a gate body."""
    x, y, w, h = node.x, node.y, node.w, node.h
    gtype = node.gate.type if node.gate else "AND"
    bubbles: list[tuple[float, float, float]] = []
    r = h / 2.0

    if gtype == "NOT":
        tri_w = w - 2 * BUBBLE
        d = f"M{x},{y} L{x},{y + h} L{x + tri_w},{y + h / 2} Z"
        bubbles.append((x + tri_w + BUBBLE, y + h / 2, BUBBLE))
        return d, bubbles

    body_w = w - 2 * BUBBLE if gtype in ("NAND", "NOR", "XNOR") else w
    if gtype in ("AND", "NAND"):
        d = (
            f"M{x},{y} L{x + body_w - r},{y} "
            f"A{r},{r} 0 0 1 {x + body_w - r},{y + h} L{x},{y + h} Z"
        )
    else:  # OR family
        d = (
            f"M{x},{y} Q{x + body_w * 0.62},{y + h * 0.08} {x + body_w},{y + h * 0.5} "
            f"Q{x + body_w * 0.62},{y + h * 0.92} {x},{y + h} "
            f"Q{x + body_w * 0.34},{y + h * 0.5} {x},{y} Z"
        )
    if gtype in ("XOR", "XNOR"):
        d += (
            f" M{x - 8},{y} Q{x + body_w * 0.22 - 8},{y + h / 2} {x - 8},{y + h}"
        )
    if gtype in ("NAND", "NOR", "XNOR"):
        bubbles.append((x + body_w, y + h / 2, BUBBLE))
    return d, bubbles


def render_svg(
    circuit: Circuit,
    *,
    theme: str = "light",
    title: str | None = None,
    show_nets: bool = False,
) -> str:
    pal = THEMES.get(theme, THEMES["light"])
    lay = _Layout(circuit)
    lay.build()
    lay.order()
    lay.place()
    diagram_w, height = lay.bounds()

    head_main = title or f"Logic circuit: {circuit.expression}"
    head_sub = f"F = {circuit.simplified}"
    stats = circuit.stats()
    hist = " ".join(f"{k}x{v}" for k, v in stats["gate_types"].items()) or "no gates"
    gate_word = "gate" if stats["gates"] == 1 else "gates"
    head_meta = (
        f"{stats['gates']} {gate_word} ({hist})  |  depth {stats['levels']}  |  "
        f"{stats['inputs']} inputs  |  simplify: {circuit.simplify_level}"
        f"  |  gates allowed: {', '.join(circuit.gates_allowed)}"
    )

    width = max(diagram_w + MARGIN, _text_w(head_main, 15) + 2 * MARGIN, 560.0)
    width = max(width, _text_w(head_meta, 11) + 2 * MARGIN)
    sub_cap = max(width - 2 * MARGIN, 480.0)
    head_sub = _fit(head_sub, 13, min(sub_cap, 1100.0))
    width = max(width, _text_w(head_sub, 13, mono=True) + 2 * MARGIN)

    out: list[str] = []
    add = out.append
    add(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" '
        f'height="{height:.0f}" viewBox="0 0 {width:.0f} {height:.0f}" '
        f'font-family="{FONT}">'
    )
    add(f'<rect width="100%" height="100%" fill="{pal["bg"]}"/>')
    add(
        f'<text x="{MARGIN}" y="34" font-size="15" font-weight="600" '
        f'fill="{pal["ink"]}">{_esc(head_main)}</text>'
    )
    add(
        f'<text x="{MARGIN}" y="56" font-size="13" fill="{pal["accent"]}" '
        f'font-family="{MONO}">{_esc(head_sub)}</text>'
    )
    add(
        f'<text x="{MARGIN}" y="72" font-size="10.5" fill="{pal["muted"]}">'
        f"{_esc(head_meta)}</text>"
    )
    add(
        f'<line x1="{MARGIN}" y1="{HEADER_H}" x2="{width - MARGIN}" y2="{HEADER_H}" '
        f'stroke="{pal["frame"]}" stroke-width="1"/>'
    )

    # ---- wires -----------------------------------------------------------
    fanout: dict[str, list[Edge]] = {}
    for e in lay.edges:
        fanout.setdefault(e.src, []).append(e)

    # One routing lane per net, allocated per channel (the gap just left of the
    # column the net feeds) so parallel verticals never overlap.
    routes = []
    for src, edges in fanout.items():
        node = lay.nodes[src]
        sx, sy = node.out_port()
        targets = []
        for e in edges:
            dst = lay.nodes[e.dst]
            dx, dy = dst.in_port(e.index)
            if e.inv:
                dx -= 2 * 4.0
            targets.append((dx, dy))
        targets.sort(key=lambda t: t[1])
        channel = min(lay.nodes[e.dst].level for e in edges)
        routes.append({"src": src, "sx": sx, "sy": sy, "targets": targets, "channel": channel})

    lanes: dict[int, list[dict]] = {}
    for r in routes:
        lanes.setdefault(r["channel"], []).append(r)
    for channel, group in lanes.items():
        group.sort(key=lambda r: (sum(t[1] for t in r["targets"]) / len(r["targets"])))
        left = lay.x_of_level[max(channel - 1, 0)]
        left_edge = lay.col_right.get(max(channel - 1, 0), left)
        right = lay.x_of_level[channel]
        span = max(right - left_edge - 26.0, 12.0)
        step = 8.0 if len(group) > 1 else 0.0
        step = min(step, span / max(len(group) - 1, 1))
        for i, r in enumerate(group):
            lane = left_edge + 18.0 + i * step
            r["lane"] = min(lane, right - 12.0)

    wire_paths: list[str] = []
    dots: list[tuple[float, float]] = []
    for r in routes:
        sx, sy, lane = r["sx"], r["sy"], r["lane"]
        targets = r["targets"]
        if len(targets) == 1:
            dx, dy = targets[0]
            if abs(dy - sy) < 0.5:
                wire_paths.append(f"M{sx:.1f},{sy:.1f} H{dx:.1f}")
            else:
                wire_paths.append(f"M{sx:.1f},{sy:.1f} H{lane:.1f} V{dy:.1f} H{dx:.1f}")
            continue
        ys = [t[1] for t in targets]
        top, bot = min(ys), max(ys)
        wire_paths.append(f"M{sx:.1f},{sy:.1f} H{lane:.1f}")
        wire_paths.append(f"M{lane:.1f},{top:.1f} V{bot:.1f}")
        for dx, dy in targets:
            wire_paths.append(f"M{lane:.1f},{dy:.1f} H{dx:.1f}")
            if top + 0.5 < dy < bot - 0.5:
                dots.append((lane, dy))
        if top + 0.5 < sy < bot - 0.5:
            dots.append((lane, sy))

    add(
        f'<g fill="none" stroke="{pal["wire"]}" stroke-width="1.4" '
        f'stroke-linecap="square">'
    )
    for d in wire_paths:
        add(f'<path d="{d}"/>')
    add("</g>")
    for cx, cy in dots:
        add(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="3" fill="{pal["dot"]}"/>')

    # ---- nodes -----------------------------------------------------------
    for node in lay.nodes.values():
        if node.kind == "input":
            tip_x = node.x + node.w
            add(
                f'<circle cx="{tip_x:.1f}" cy="{node.cy:.1f}" r="2.6" '
                f'fill="{pal["accent"]}"/>'
            )
            add(
                f'<text x="{tip_x - 10:.1f}" y="{node.cy + 4.5:.1f}" font-size="13" '
                f'font-family="{MONO}" text-anchor="end" fill="{pal["ink"]}">'
                f"{_esc(node.label)}</text>"
            )
        elif node.kind == "const":
            add(
                f'<rect x="{node.x:.1f}" y="{node.y:.1f}" width="{node.w:.1f}" '
                f'height="{node.h:.1f}" rx="4" fill="{pal["accent_soft"]}" '
                f'stroke="{pal["gate_stroke"]}" stroke-width="1.2"/>'
            )
            add(
                f'<text x="{node.x + node.w / 2:.1f}" y="{node.cy + 4.5:.1f}" '
                f'font-size="12" font-family="{MONO}" text-anchor="middle" '
                f'fill="{pal["ink"]}">{node.label}</text>'
            )
        elif node.kind == "output":
            add(
                f'<circle cx="{node.x:.1f}" cy="{node.cy:.1f}" r="2.6" '
                f'fill="{pal["accent"]}"/>'
            )
            add(
                f'<text x="{node.x + 10:.1f}" y="{node.cy + 4.5:.1f}" font-size="13" '
                f'font-family="{MONO}" fill="{pal["accent"]}" font-weight="600">'
                f"{_esc(node.label)}</text>"
            )
        else:
            d, bubbles = _gate_path(node)
            add(
                f'<path d="{d}" fill="{pal["gate_fill"]}" stroke="{pal["gate_stroke"]}" '
                f'stroke-width="1.6" stroke-linejoin="round"/>'
            )
            for cx, cy, r in bubbles:
                add(
                    f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r}" '
                    f'fill="{pal["gate_fill"]}" stroke="{pal["gate_stroke"]}" '
                    f'stroke-width="1.6"/>'
                )
            if node.gate is not None:
                label = node.gate.type
                if label == "NOT":
                    add(
                        f'<text x="{node.x + node.w / 2:.1f}" y="{node.y - 7:.1f}" '
                        f'font-size="9.5" text-anchor="middle" '
                        f'fill="{pal["muted"]}">NOT</text>'
                    )
                else:
                    add(
                        f'<text x="{node.x + node.w / 2 - 4:.1f}" y="{node.cy + 3.8:.1f}" '
                        f'font-size="10.5" font-weight="600" text-anchor="middle" '
                        f'fill="{pal["ink"]}" letter-spacing="0.4">'
                        f"{_esc(label)}</text>"
                    )

    # ---- pin bubbles -----------------------------------------------------
    for e in lay.edges:
        if not e.inv:
            continue
        dst = lay.nodes[e.dst]
        px, py = dst.in_port(e.index)
        add(
            f'<circle cx="{px - 4:.1f}" cy="{py:.1f}" r="4" fill="{pal["bg"]}" '
            f'stroke="{pal["gate_stroke"]}" stroke-width="1.3"/>'
        )

    # ---- optional net labels --------------------------------------------
    if show_nets and circuit.gates:
        for g in circuit.gates:
            node = lay.nodes.get(f"gate:{g.gid}")
            if node is None:
                continue
            add(
                f'<text x="{node.right + 6:.1f}" y="{node.cy - 7:.1f}" font-size="9" '
                f'font-family="{MONO}" fill="{pal["muted"]}">{_esc(g.output)}</text>'
            )

    # ---- footer ----------------------------------------------------------
    if not circuit.gates:
        foot = "no gates: the output is driven directly"
    elif any(len(g.inputs) > 2 for g in circuit.gates):
        foot = "2-input gates except NOT; gate fan-in follows the term width"
    else:
        foot = "all gates are 2-input except NOT"
    if circuit.warnings:
        foot = circuit.warnings[0]
    add(
        f'<text x="{MARGIN}" y="{height - 14:.0f}" font-size="9.5" '
        f'fill="{pal["muted"]}">{_esc(foot)}</text>'
    )
    add(
        f'<text x="{width - MARGIN:.0f}" y="{height - 14:.0f}" font-size="9.5" '
        f'text-anchor="end" fill="{pal["muted"]}">xos-digi-jietou</text>'
    )
    add("</svg>")
    return "\n".join(out)
