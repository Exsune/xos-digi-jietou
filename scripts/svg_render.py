"""Layered SVG renderer for gate netlists.

Layout: inputs on the left, one column per gate level, output on the right.
Column order uses barycentre sweeps to reduce crossings; vertical positions are
stacked around the average of the connected nodes.

Routing: orthogonal wires in dedicated channels, a semicircular hop wherever a
horizontal wire crosses another net, dots only at real T-junctions, and a
perimeter corridor for nets that have to skip a column, so a wire is never
hidden behind a gate body.

Symbols: ``gb`` draws GB/T 4728 (IEC) rectangular gates with the standard
qualifiers (&, >=1, =1, 1); ``ansi`` draws the distinctive shapes.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from logic_core import Circuit, Gate

# ---- geometry -------------------------------------------------------------
GATE_W = 82.0
GATE_H = 62.0
NOT_W = 46.0
BUBBLE = 6.0
V_SPACING = 108.0
H_GAP = 150.0  # narrowest channel between two columns
LANE_GAP = 26.0  # a channel grows so two lanes are never closer than this
LANE_PAD_L = 36.0
LANE_PAD_R = 30.0
MIN_JOG = 18.0  # a shorter step reads as a drafting glitch, not a wire
MARGIN = 46.0
HEADER_H = 96.0
WIRE_W = 2.0
OUTLINE_W = 2.2
HOP_R = 9.0
# horizontal pull of the curved IEEE back edges, as a fraction of the body
# width (the cubic control points in _gate_svg); the pins sit on those curves
OR_BACK = 0.30
XOR_BACK = 0.18

FONT = "'Times New Roman', 'Nimbus Roman', 'Songti SC', SimSun, serif"
MONO = "ui-monospace, 'SFMono-Regular', Consolas, 'Courier New', monospace"

THEMES = {
    "light": {
        "bg": "#ffffff",
        "ink": "#111111",
        "muted": "#6b6b6b",
        "wire": "#111111",
        "gate_fill": "#ffffff",
        "gate_stroke": "#111111",
        "accent": "#111111",
        "frame": "#dcdcdc",
        "grid": "#d0d0d0",
        "term": "#111111",
    },
    "dark": {
        "bg": "#0d1117",
        "ink": "#e6edf3",
        "muted": "#8b949e",
        "wire": "#c9d1d9",
        "gate_fill": "#0d1117",
        "gate_stroke": "#e6edf3",
        "accent": "#79c0ff",
        "frame": "#21262d",
        "grid": "#30363d",
        "term": "#c9d1d9",
    },
}

# Wire colours. Six hues generated in OKLCH at an even lightness, then ordered
# so that neighbours in the list are far apart: nets are coloured in reading
# order, and neighbouring indices are the wires that sit closest together.
# Light: min pairwise dE 14.6, every colour >= 3.6:1 on white.
# Dark:  min pairwise dE 15.5, every colour >= 5.4:1 on #0d1117.
WIRE_COLORS = {
    "light": ["#0067C8", "#CC323E", "#3A9742", "#7A41AF", "#B07B07", "#036569"],
    "dark": ["#55A0FD", "#F75D59", "#75D87A", "#AE6DEE", "#F7B83D", "#209993"],
}
MAX_COLORED_NETS = len(WIRE_COLORS["light"])


def net_colours(circuit: Circuit, theme: str) -> dict[str, str] | None:
    """Source node id -> hex, in reading order; None when the circuit is too big.

    Segments carry the id of the node they leave, so one entry colours a whole
    fan-out. Above six nets the hues stop being reliably distinguishable, so we
    refuse instead of cycling the palette and implying a connection.
    """
    order = [f"in:{name}" for name in circuit.inputs]
    order += [f"const:{net}" for net in circuit.constants]
    order += [f"gate:{gate.gid}" for gate in circuit.gates]
    if len(order) > MAX_COLORED_NETS:
        return None
    palette = WIRE_COLORS.get(theme, WIRE_COLORS["light"])
    return {nid: palette[i] for i, nid in enumerate(order)}


QUALIFIER = {
    "AND": "&",
    "NAND": "&",
    "OR": "\u22651",
    "NOR": "\u22651",
    "XOR": "=1",
    "XNOR": "=1",
    "NOT": "1",
}

BUBBLED = ("NAND", "NOR", "XNOR", "NOT")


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
    lead: float = 0.0  # XOR/XNOR keep their inputs left of the extra back arc
    pin_ys: list[float] = field(default_factory=list)  # top to bottom, once placed
    pin_leads: list[float] = field(default_factory=list)  # how far each pin sits from x
    pin_srcs: list[str] = field(default_factory=list)  # source node per pin, top to bottom
    x: float = 0.0
    y: float = 0.0

    @property
    def bubbled(self) -> bool:
        return self.kind == "gate" and self.gate is not None and self.gate.type in BUBBLED

    @property
    def body_w(self) -> float:
        return self.w - 2 * BUBBLE if self.bubbled else self.w

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def cy(self) -> float:
        return self.y + self.h / 2.0

    def in_port(self, index: int) -> tuple[float, float]:
        if self.gate is None:
            return (self.x, self.cy)
        n = len(self.gate.inputs)
        if len(self.pin_ys) == n:
            y = self.pin_ys[index]
        else:
            y = self.y + self.h * (index + 1) / (n + 1)
        lead = self.pin_leads[index] if len(self.pin_leads) == n else self.lead
        return (self.x - lead, y)

    def out_port(self) -> tuple[float, float]:
        return (self.right, self.cy)


@dataclass
class Edge:
    src: str
    dst: str
    index: int
    inv: bool


def text_width(text: str, size: float) -> float:
    wide = sum(1 for ch in text if ch in "MWQmw@\u2265")
    return (len(text) + wide * 0.28) * size * 0.54


def esc_text(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _fit(text: str, size: float, max_w: float) -> str:
    if text_width(text, size) <= max_w:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if text_width(text[:mid] + "\u2026", size) <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + "\u2026"


# ---------------------------------------------------------------------------
# layout
# ---------------------------------------------------------------------------


class Layout:
    def __init__(self, circuit: Circuit, symbols: str = "gb") -> None:
        self.c = circuit
        self.symbols = "ansi" if str(symbols).lower() in ("ansi", "ieee", "us") else "gb"
        self.nodes: dict[str, LNode] = {}
        self.edges: list[Edge] = []
        self.levels: list[list[str]] = []
        self.neighbours: dict[str, list[str]] = {}
        self.signal_node: dict[str, str] = {}
        self.x_of_level: dict[int, float] = {}
        self.col_right: dict[int, float] = {}
        self.lane_demand: dict[int, int] = {}
        self._channel_nets: dict[int, set[str]] = {}
        self.top = 0.0
        self.bottom = 0.0

    # -- nodes / edges ------------------------------------------------------
    def build(self) -> None:
        c = self.c
        in_w = max([30.0] + [text_width(n, 17) + 26 for n in c.inputs])
        for name in c.inputs:
            nid = f"in:{name}"
            self.nodes[nid] = LNode(nid, "input", 0, in_w, 24.0, label=name)
            self.signal_node[name] = nid
        for net, value in c.constants.items():
            nid = f"const:{net}"
            self.nodes[nid] = LNode(nid, "const", 0, 34.0, 34.0, label=str(value), value=value)
            self.signal_node[net] = nid

        depth: dict[str, int] = {name: 0 for name in c.inputs}
        for net in c.constants:
            depth[net] = 0
        max_level = 0
        for g in c.gates:
            lvl = 1 + max((depth.get(p.sig, 0) for p in g.inputs), default=0)
            depth[g.output] = lvl
            max_level = max(max_level, lvl)
            fanin = len(g.inputs)
            h = GATE_H if fanin <= 3 else GATE_H + 16.0 * (fanin - 3)
            w = NOT_W if g.type == "NOT" else GATE_W + max(0, fanin - 4) * 14.0
            self.nodes[f"gate:{g.gid}"] = LNode(f"gate:{g.gid}", "gate", lvl, w, h, gate=g)
            if self.symbols == "ansi" and g.type in ("XOR", "XNOR"):
                self.nodes[f"gate:{g.gid}"].lead = 10.0
            self.signal_node[g.output] = f"gate:{g.gid}"

        single = len(c.outputs) == 1
        out_ids = []
        for i, out in enumerate(c.outputs):
            name = c.output_label(i)
            # the unnamed single output is just F: "y" is an internal net name,
            # and a bubble already marks an inverted output
            unnamed = single and name == "y"
            if out.sig in c.constants:
                label = f"F = {c.constants[out.sig]}" if unnamed else str(c.constants[out.sig])
            elif unnamed:
                label = "F"
            else:
                label = name
            nid = f"out:{i}"
            out_ids.append(nid)
            self.nodes[nid] = LNode(
                nid, "output", max_level + 1, text_width(label, 17) + 26, 26.0, label=label
            )
        n_levels = max_level + 2
        self.levels = [[] for _ in range(n_levels)]
        for nid, node in self.nodes.items():
            node.level = min(node.level, n_levels - 1)
            self.levels[node.level].append(nid)

        for g in c.gates:
            dst = f"gate:{g.gid}"
            for i, pin in enumerate(g.inputs):
                src = self.signal_node.get(pin.sig)
                if src is not None:
                    self.edges.append(Edge(src, dst, i, pin.inv))
        for i, out in enumerate(c.outputs):
            src = self.signal_node.get(out.sig)
            if src is not None:
                self.edges.append(Edge(src, out_ids[i], 0, out.inv))

        for e in self.edges:
            self.neighbours.setdefault(e.src, []).append(e.dst)
            self.neighbours.setdefault(e.dst, []).append(e.src)

        # how many lanes each channel has to carry: a crowded channel is made
        # wider instead of squeezing the wires together
        for e in self.edges:
            src, dst = self.nodes[e.src], self.nodes[e.dst]
            channels = (dst.level,) if dst.level == src.level + 1 else (src.level + 1, dst.level)
            for ch in channels:
                self._channel_nets.setdefault(ch, set()).add(e.src)
        self.lane_demand = {ch: len(nets) for ch, nets in self._channel_nets.items()}

    # -- ordering -----------------------------------------------------------
    def order(self) -> None:
        for _ in range(6):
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
            return sum(vals) / len(vals) if vals else float(current.index(nid))

        self.levels[lvl] = sorted(current, key=lambda n: (key(n), current.index(n)))

    # -- coordinates --------------------------------------------------------
    def _channel_gap(self, lvl: int) -> float:
        """Width of the channel left of column *lvl*.

        A channel carries one vertical lane per net. Squeezing eight lanes into
        150px makes the bundle read as a hatch, so the channel grows with the
        number of lanes it has to hold. It never shrinks below the default.
        """
        lanes = self.lane_demand.get(lvl, 0)
        need = LANE_PAD_L + LANE_PAD_R + max(0, lanes - 1) * LANE_GAP
        return max(H_GAP, need)

    def _gate_room(self, node: LNode, y: float, pad: float = 8.0) -> bool:
        """True when *node* can sit at *y* without touching a column mate."""
        for nid in self.levels[node.level]:
            mate = self.nodes[nid]
            if mate is node:
                continue
            if y + node.h + pad > mate.y and y < mate.y + mate.h + pad:
                return False
        return True

    def _separate_pin_rows(self) -> None:
        """Keep a gate pin off a foreign signal row.

        Two wires that share a row merge into one line with a branch, so a pin
        that lands on another net's row is nudged away. The nudge is at least
        MIN_JOG: a shorter step looks like a drafting slip rather than a wire
        that changes row once, on purpose.
        """
        rows = [n.cy for n in self.nodes.values()]
        for _ in range(4):
            moved = False
            for node in self.nodes.values():
                if node.gate is None:
                    continue
                own = [node.cy]
                for i in range(len(node.gate.inputs)):
                    src = self.pin_source(node, i)
                    if src is not None:
                        own.append(src.cy)
                for i in range(len(node.gate.inputs)):
                    _, py = node.in_port(i)
                    src = self.pin_source(node, i)
                    if src is None or abs(src.cy - py) <= MIN_JOG:
                        continue
                    if not any(
                        abs(row - py) < 6.0 and not any(abs(row - mine) < 0.5 for mine in own)
                        for row in rows
                    ):
                        continue
                    for shift in (MIN_JOG, -MIN_JOG, 2 * MIN_JOG, -2 * MIN_JOG):
                        if self._gate_room(node, node.y + shift, 12.0):
                            node.y += shift
                            moved = True
                            break
                    break
                if moved:
                    break
            if not moved:
                break

    def order_pins(self) -> None:
        """Number a gate's pins top to bottom in the order of their drivers.

        AND, OR and XOR are commutative, so which pin a signal lands on is
        free. Sorting the pins by driver row turns the fan-in of one gate into
        a nested bundle: no wire has to cross another one to reach its pin.
        """
        by_dst: dict[str, list[Edge]] = {}
        for e in self.edges:
            by_dst.setdefault(e.dst, []).append(e)
        for nid, edges in by_dst.items():
            node = self.nodes[nid]
            if node.gate is None:
                continue
            edges.sort(key=lambda e: (self.nodes[e.src].cy, e.index))
            for i, e in enumerate(edges):
                e.index = i
            node.pin_srcs = [e.src for e in edges]

    def _snap_gates(self) -> None:
        """Move a gate a few pixels so that an input wire runs dead straight.

        When a pin misses its driver's row by less than a visible step, the
        cheapest repair is the gate, not the wire: the run becomes one straight
        line and the other pins travel with it by the same few pixels.
        """
        for _ in range(4):
            moved = False
            for node in sorted(
                (n for n in self.nodes.values() if n.gate is not None), key=lambda n: n.y
            ):
                offs = []
                for i in range(len(node.gate.inputs)):
                    src = self.pin_source(node, i)
                    if src is None:
                        offs = []
                        break
                    offs.append(src.cy - node.in_port(i)[1])
                if not offs:
                    continue
                shift = min(offs, key=abs)
                if not 0.5 <= abs(shift) <= MIN_JOG - 4:
                    continue
                if not self._gate_room(node, node.y + shift, 10.0):
                    continue
                node.y += shift
                moved = True
            if not moved:
                break

    def pin_source(self, node: LNode, index: int) -> LNode | None:
        """The node that feeds visual pin *index* of *node*."""
        if len(node.pin_srcs) == len(node.gate.inputs):
            return self.nodes.get(node.pin_srcs[index])
        return self.nodes.get(self.signal_node.get(node.gate.inputs[index].sig, ""))

    def free_pins(self) -> None:
        """Let a pin sit on its driver's row when the body has room.

        Evenly spaced pins can land a few pixels off the row of the signal that
        feeds them, and a wire that steps by four pixels reads as a mistake.
        Inside the body a pin may move: a driver row that is within reach and
        far enough from its neighbours is used as it is, and the wire stays
        straight from the driver's output to the pin.
        """
        for node in self.nodes.values():
            if node.gate is None:
                continue
            n = len(node.gate.inputs)
            base = [node.y + node.h * (i + 1) / (n + 1) for i in range(n)]
            rows = []
            for i in range(n):
                src = self.pin_source(node, i)
                rows.append(src.cy if src is not None else base[i])
            lo, hi = node.y + 5.0, node.y + node.h - 5.0
            cand = [rows[i] if abs(rows[i] - base[i]) <= MIN_JOG - 2 else base[i] for i in range(n)]
            ok = all(lo <= y <= hi for y in cand)
            ok = ok and all(b - a >= 9.0 for a, b in zip(cand, cand[1:]))
            node.pin_ys = cand if ok else list(base)
            node.pin_leads = self._pin_leads(node, node.pin_ys)

    def _pin_leads(self, node: LNode, ys: list[float]) -> list[float]:
        """How far each pin sits from the left edge of the body.

        A rectangular symbol has its pins on the edge. The curved IEEE bodies
        do not: their back edge is concave, so a lead that stops at ``x`` would
        end in mid air inside the notch. The cubic control points give the
        curve's offset at any height, and the lead follows it.
        """
        kind = node.gate.type if node.gate else ""
        if self.symbols != "ansi":
            return [node.lead] * len(ys)
        w = node.body_w
        leads = []
        for y in ys:
            u = min(1.0, max(0.0, (y - node.y) / node.h))
            if kind in ("OR", "NOR"):
                leads.append(-3.0 * OR_BACK * u * (1.0 - u) * w)
            elif kind in ("XOR", "XNOR"):
                leads.append(10.0 - 3.0 * XOR_BACK * u * (1.0 - u) * w)
            else:
                leads.append(node.lead)
        return leads

    def place(self) -> None:
        widths = {
            lvl: max((self.nodes[n].w for n in col), default=0.0)
            for lvl, col in enumerate(self.levels)
        }
        self.x_of_level = {0: MARGIN}
        x = MARGIN + widths[0]
        for lvl in range(1, len(self.levels)):
            x += self._channel_gap(lvl)
            self.x_of_level[lvl] = x
            x += widths[lvl]
        self.x_of_level[len(self.levels)] = x

        pos: dict[str, float] = {}
        slot: dict[str, float] = {}
        for i, nid in enumerate(self.levels[0]):
            pos[nid] = slot[nid] = i * V_SPACING

        for _ in range(8):
            for lvl in range(len(self.levels)):
                col = self.levels[lvl]
                desired = {}
                for nid in col:
                    nb = [pos[n] for n in self.neighbours.get(nid, []) if n in pos]
                    mean_nb = sum(nb) / len(nb) if nb else pos[nid]
                    desired[nid] = slot[nid] * 0.55 + mean_nb * 0.45 if lvl == 0 else mean_nb
                ranked = list(col) if lvl == 0 else sorted(
                    col, key=lambda n: (desired[n], col.index(n))
                )
                self.levels[lvl] = ranked
                gap = 78.0 if lvl == 0 else 54.0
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
        top = HEADER_H + 104.0
        lowest = top
        for lvl, col in enumerate(self.levels):
            for nid in col:
                node = self.nodes[nid]
                node.x = self.x_of_level[lvl]
                node.y = top + pos[nid] - low
                lowest = max(lowest, node.y + node.h)

        # pins are numbered before and after the row separation: the nudge
        # moves whole gates, so the order has to be taken again before the
        # passes that align individual pins
        self.order_pins()
        self._separate_pin_rows()
        self.order_pins()
        self._snap_gates()
        self.free_pins()
        lowest = max((n.y + n.h for n in self.nodes.values()), default=top)

        # outputs sit at the exact height of the net that drives them
        for e in self.edges:
            dst = self.nodes[e.dst]
            if dst.kind != "output":
                continue
            src = self.nodes[e.src]
            dst.y = src.out_port()[1] - dst.h / 2.0

        # two outputs driven by the same net would land on top of each other
        outs = sorted(
            (n for n in self.nodes.values() if n.kind == "output"), key=lambda n: n.y
        )
        for prev, cur in zip(outs, outs[1:]):
            if cur.y < prev.y + prev.h + 8.0:
                cur.y = prev.y + prev.h + 8.0

        self.col_right = {
            lvl: max((self.nodes[n].right for n in col), default=self.x_of_level[lvl])
            for lvl, col in enumerate(self.levels)
        }
        self.top = min((n.y for n in self.nodes.values()), default=top)
        self.bottom = max((n.y + n.h for n in self.nodes.values()), default=lowest)


# ---------------------------------------------------------------------------
# routing
# ---------------------------------------------------------------------------


@dataclass
class Seg:
    net: str
    kind: str  # "h" | "v"
    a: float  # start coordinate along the axis
    b: float  # end coordinate along the axis
    c: float  # fixed coordinate (y for horizontal, x for vertical)


class Router:
    """Orthogonal router: channels, perimeter corridors, hops and junctions."""

    def __init__(self, lay: Layout) -> None:
        self.lay = lay
        self.segs: list[Seg] = []
        self.hops: dict[int, list[float]] = {}
        self.dots: list[tuple[float, float]] = []
        self._lane_of: dict[tuple[int, str], float] = {}
        self._lane_idx: dict[int, int] = {}
        self._perim = {"up": 0, "down": 0}
        self._gap_used: dict[int, int] = {}

    # -- helpers ------------------------------------------------------------
    def _clear_between(self, x0: float, x1: float, y: float) -> bool:
        """True when no gate body sits between x0 and x1 on row *y*."""
        lo, hi = min(x0, x1), max(x0, x1)
        for node in self.lay.nodes.values():
            if node.gate is None:
                continue
            if node.right > lo and node.x < hi and node.y - 5 < y < node.y + node.h + 5:
                return False
        return True

    def _lane(self, channel: int, key: str) -> float:
        k = (channel, key)
        if k in self._lane_of:
            return self._lane_of[k]
        left = self.lay.col_right.get(max(channel - 1, 0), self.lay.x_of_level[channel])
        right = self.lay.x_of_level.get(channel, left + H_GAP)
        idx = self._lane_idx.get(channel, 0)
        self._lane_idx[channel] = idx + 1
        x = min(left + LANE_PAD_L + idx * LANE_GAP, right - LANE_PAD_R)
        self._lane_of[k] = x
        return x

    def _corridor(self, sy: float, dy: float, x0: float, x1: float) -> float:
        """Pick a horizontal strip between gates, inside the columns crossed.

        Scoring is the extra wire length, so a strip between the two pins wins
        over one that forces the wire to double back.
        """
        lo_b, hi_b = min(x0, x1), max(x0, x1)
        bands = sorted(
            (n.y - 12.0, n.y + n.h + 12.0)
            for n in self.lay.nodes.values()
            if n.right > lo_b and n.x < hi_b
        )
        merged: list[list[float]] = []
        for a, b in bands:
            if merged and a <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        spans: list[tuple[float, float]] = []
        prev = self.lay.top - 80.0
        for a, b in merged:
            spans.append((prev, a))
            prev = max(prev, b)
        spans.append((prev, self.lay.bottom + 80.0))

        near, far = min(sy, dy), max(sy, dy)
        best = None
        for lo, hi in spans:
            if hi - lo < 2 * MIN_JOG:
                continue
            key = (round(lo), round(hi))
            used = self._gap_used.get(key, 0)
            if used >= 3:
                continue
            if hi >= near and lo <= far:  # strip overlaps the span we must cross
                y = min(max((near + far) / 2.0, lo + MIN_JOG), hi - MIN_JOG)
            elif hi < near:  # strip is above the two pins: hug its lower edge
                y = hi - MIN_JOG
            else:  # strip is below: hug its upper edge
                y = lo + MIN_JOG
            y = min(y + used * (MIN_JOG + 2.0), hi - MIN_JOG)
            # a step shorter than MIN_JOG reads as a glitch, not as a route
            runt = min(abs(y - sy), abs(y - dy)) < MIN_JOG
            score = abs(sy - y) + abs(y - dy) + (400.0 if runt else 0.0)
            if best is None or score < best[0]:
                best = (score, key, y)
        if best is None:
            side = "up" if (sy + dy) / 2.0 < (self.lay.top + self.lay.bottom) / 2 else "down"
            n = self._perim[side]
            self._perim[side] = n + 1
            base = self.lay.top - 60.0 if side == "up" else self.lay.bottom + 60.0
            return base - n * 14.0 if side == "up" else base + n * 14.0
        _, key, y = best
        self._gap_used[key] = self._gap_used.get(key, 0) + 1
        return y

    def _add_polyline(self, net: str, pts: list[tuple[float, float]]) -> None:
        cleaned: list[tuple[float, float]] = []
        for p in pts:
            if cleaned and abs(p[0] - cleaned[-1][0]) < 0.01 and abs(p[1] - cleaned[-1][1]) < 0.01:
                continue
            cleaned.append(p)
        out = [cleaned[0]]
        for i in range(1, len(cleaned) - 1):
            p0, p1, p2 = out[-1], cleaned[i], cleaned[i + 1]
            if (abs(p0[0] - p1[0]) < 0.01 and abs(p1[0] - p2[0]) < 0.01) or (
                abs(p0[1] - p1[1]) < 0.01 and abs(p1[1] - p2[1]) < 0.01
            ):
                continue
            out.append(p1)
        out.append(cleaned[-1])
        for p, q in zip(out, out[1:]):
            if abs(p[1] - q[1]) < 0.01:
                self.segs.append(Seg(net, "h", min(p[0], q[0]), max(p[0], q[0]), p[1]))
            else:
                self.segs.append(Seg(net, "v", min(p[1], q[1]), max(p[1], q[1]), p[0]))

    # -- main ---------------------------------------------------------------
    def route(self) -> None:
        lay = self.lay
        plans = []
        for e in lay.edges:
            src = lay.nodes[e.src]
            dst = lay.nodes[e.dst]
            sx, sy = src.out_port()
            dx, dy = dst.in_port(e.index)
            if e.inv:
                dx -= 2 * BUBBLE
            plans.append(
                {
                    "net": e.src,
                    "sx": sx,
                    "sy": sy,
                    "slevel": src.level,
                    "dlevel": dst.level,
                    "dx": dx,
                    "dy": dy,
                }
            )
        self._plan_lanes(plans)
        for p in plans:
            sx, sy, dx, dy = p["sx"], p["sy"], p["dx"], p["dy"]
            drop = abs(sy - dy)
            # a net that stays on its row and has a clear run needs nothing
            # but one straight line
            if drop < 0.5 and self._clear_between(sx, dx, sy):
                self._add_polyline(p["net"], [(sx, sy), (dx, dy)])
                continue
            ld = self._lane(p["dlevel"], p["net"])
            if p["dlevel"] == p["slevel"] + 1:
                self._add_polyline(p["net"], [(sx, sy), (ld, sy), (ld, dy), (dx, dy)])
                continue
            ls = self._lane(p["slevel"] + 1, p["net"])
            # One step beats a staircase: a wire that skips a column still only
            # has to change row once, as long as the run at its own row and the
            # run at the pin row are both clear of gate bodies.
            if self._clear_between(sx, ld, sy):
                self._add_polyline(p["net"], [(sx, sy), (ld, sy), (ld, dy), (dx, dy)])
                continue
            if self._clear_between(ls, dx, dy):
                self._add_polyline(p["net"], [(sx, sy), (ls, sy), (ls, dy), (dx, dy)])
                continue
            py = self._corridor(sy, dy, ls, ld)
            self._add_polyline(
                p["net"],
                [(sx, sy), (ls, sy), (ls, py), (ld, py), (ld, dy), (dx, dy)],
            )

        self._split_and_dedupe()
        self._find_hops()
        self._find_dots()

    def _plan_lanes(self, plans: list[dict]) -> None:
        """One lane per net per channel, ordered by the row the net enters on.

        A bundle that leaves a column in row order and is sorted by the row it
        arrives on stays nested, so the fan-in of a gate never crosses itself.
        That is what keeps the area right in front of a gate readable.
        """
        usage: dict[int, dict[str, float]] = {}
        for p in plans:
            if p["dlevel"] == p["slevel"] + 1:
                self._note(usage, p["dlevel"], p["net"], p["dy"])
            else:
                self._note(usage, p["slevel"] + 1, p["net"], p["sy"])
                self._note(usage, p["dlevel"], p["net"], p["dy"])
        for ch, nets in usage.items():
            ordered = sorted(nets, key=lambda net: (nets[net], net))
            left = self.lay.col_right.get(max(ch - 1, 0), self.lay.x_of_level[ch])
            right = self.lay.x_of_level.get(ch, left + H_GAP)
            hi = right - LANE_PAD_R
            lo = max(left + LANE_PAD_L, hi - max(0, len(ordered) - 1) * LANE_GAP)
            n = len(ordered)
            for i, net in enumerate(ordered):
                # The topmost pin takes the lane nearest the gate. The run along
                # a pin row is then short, and two nets that enter the channel
                # in row order leave it in row order: a fan-in never crosses.
                span = hi - lo
                self._lane_of[(ch, net)] = hi - (i * span / (n - 1) if n > 1 else 0.0)
            self._lane_idx[ch] = n

    @staticmethod
    def _note(usage: dict[int, dict[str, float]], ch: int, net: str, y: float) -> None:
        """Remember where *net* enters channel *ch*; keep the topmost row."""
        known = usage.setdefault(ch, {}).get(net)
        usage[ch][net] = y if known is None else min(known, y)

    def _split_and_dedupe(self) -> None:
        by_net: dict[str, list[Seg]] = {}
        for s in self.segs:
            by_net.setdefault(s.net, []).append(s)
        out: list[Seg] = []
        for net, segs in by_net.items():
            xs = {s.c for s in segs if s.kind == "v"}
            ys = {s.c for s in segs if s.kind == "h"}
            for s in segs:
                # cut at right angles only: cutting a segment at its own
                # coordinate splits it into two collinear stubs for nothing
                cuts = xs if s.kind == "h" else ys
                points = sorted({p for p in cuts if s.a + 0.05 < p < s.b - 0.05})
                prev = s.a
                for p in points + [s.b]:
                    out.append(Seg(net, s.kind, prev, p, s.c))
                    prev = p
        seen: set[tuple] = set()
        unique: list[Seg] = []
        for s in out:
            key = (s.net, s.kind, round(s.a, 2), round(s.b, 2), round(s.c, 2))
            if key in seen or s.b - s.a < 0.05:
                continue
            seen.add(key)
            unique.append(s)
        self.segs = unique

    def _vertical_runs(self) -> list[tuple[str, float, float, float]]:
        """Merge the vertical pieces of one net into continuous runs.

        Segments are cut wherever another wire joins, so a run that is straight
        from end to end may still arrive here as three pieces. Hops have to be
        measured against the run, not against the piece: otherwise a crossing
        ten pixels from an artificial cut looks as if it were next to a corner.
        """
        spans: dict[tuple[str, float], list[tuple[float, float]]] = {}
        for s in self.segs:
            if s.kind == "v":
                spans.setdefault((s.net, round(s.c, 2)), []).append((s.a, s.b))
        runs: list[tuple[str, float, float, float]] = []
        for (net, x), parts in spans.items():
            parts.sort()
            lo, hi = parts[0]
            for a, b in parts[1:]:
                if a <= hi + 0.01:
                    hi = max(hi, b)
                else:
                    runs.append((net, x, lo, hi))
                    lo, hi = a, b
            runs.append((net, x, lo, hi))
        return runs

    def _find_hops(self) -> None:
        runs = self._vertical_runs()
        self.hops = {}
        gap = HOP_R + 3  # a hop may sit close to a corner, but not on one
        for idx, s in enumerate(self.segs):
            if s.kind != "h":
                continue
            xs = []
            for net, x, lo, hi in runs:
                if net == s.net:
                    continue
                if s.a + gap < x < s.b - gap and lo + 5 < s.c < hi - 5:
                    xs.append(x)
            xs.sort()
            keep: list[float] = []
            for x in xs:
                if not keep or x - keep[-1] > 2 * HOP_R + 6:
                    keep.append(x)
            if keep:
                self.hops[idx] = keep

    def _find_dots(self) -> None:
        deg: Counter = Counter()
        nets: dict[tuple[float, float], Counter] = {}
        for s in self.segs:
            if s.kind == "h":
                pts = [(round(s.a, 2), round(s.c, 2)), (round(s.b, 2), round(s.c, 2))]
            else:
                pts = [(round(s.c, 2), round(s.a, 2)), (round(s.c, 2), round(s.b, 2))]
            for p in pts:
                deg[p] += 1
                nets.setdefault(p, Counter())[s.net] += 1
        self.dots = [p for p, d in deg.items() if d >= 3]
        # a junction belongs to the net that owns the most segments through it
        self.dot_net = {p: nets[p].most_common(1)[0][0] for p in self.dots}

    # -- svg ----------------------------------------------------------------
    @staticmethod
    def _wire_group(colour: str) -> str:
        return (
            f'<g fill="none" stroke="{colour}" stroke-width="{WIRE_W}" '
            f'stroke-linecap="square" stroke-linejoin="miter">'
        )

    def _segment(self, idx: int, s) -> str:
        if s.kind != "h":
            return self._line(s.c, s.a, s.c, s.b)
        xs = [x for x in self.hops.get(idx, []) if s.a + HOP_R < x < s.b - HOP_R]
        if not xs:
            return self._line(s.a, s.c, s.b, s.c)
        d = [f"M{s.a:.1f},{s.c:.1f}"]
        for x in xs:
            d.append(f"H{x - HOP_R:.1f}")
            d.append(f"A{HOP_R},{HOP_R} 0 0 1 {x + HOP_R:.1f},{s.c:.1f}")
        d.append(f"H{s.b:.1f}")
        return f'<path d="{" ".join(d)}"/>'

    def wire_svg(self, pal: dict, colours: dict[str, str] | None = None) -> list[str]:
        """All wires in one group, or one group per net when *colours* is given.

        The single-group path is unchanged byte for byte, so monochrome output
        stays exactly what earlier versions produced.
        """
        if not colours:
            els = [self._segment(i, s) for i, s in enumerate(self.segs)]
            return [self._wire_group(pal["wire"])] + els + ["</g>"]

        groups: dict[str, list[str]] = {}
        for idx, s in enumerate(self.segs):
            colour = colours.get(s.net, pal["wire"])
            groups.setdefault(colour, []).append(self._segment(idx, s))
        out: list[str] = []
        for colour, els in groups.items():  # insertion order = reading order
            out.append(self._wire_group(colour))
            out.extend(els)
            out.append("</g>")
        return out

    @staticmethod
    def _line(x1: float, y1: float, x2: float, y2: float) -> str:
        return f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}"/>'


# ---------------------------------------------------------------------------
# gate symbols
# ---------------------------------------------------------------------------


def _gate_svg(node: LNode, pal: dict, symbols: str) -> list[str]:
    g = node.gate
    assert g is not None
    x, y, h = node.x, node.y, node.h
    body_w = node.body_w
    stroke = (
        f'fill="{pal["gate_fill"]}" stroke="{pal["gate_stroke"]}" '
        f'stroke-width="{OUTLINE_W}"'
    )
    els: list[str] = []

    if symbols == "gb":
        els.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{body_w:.1f}" height="{h:.1f}" {stroke}/>'
        )
        label = QUALIFIER.get(g.type, "&")
        size = 26.0 if label in ("&", "=1") else 23.0
        els.append(
            f'<text x="{x + body_w / 2:.1f}" y="{node.cy + size * 0.36:.1f}" '
            f'font-size="{size}" text-anchor="middle" fill="{pal["ink"]}">{esc_text(label)}</text>'
        )
        if node.bubbled:
            els.append(
                f'<circle cx="{x + body_w + BUBBLE:.1f}" cy="{node.cy:.1f}" r="{BUBBLE}" '
                f'fill="{pal["gate_fill"]}" stroke="{pal["gate_stroke"]}" '
                f'stroke-width="{OUTLINE_W}"/>'
            )
        return els

    # ANSI / IEEE distinctive shapes
    r = h / 2.0
    if g.type == "NOT":
        tri = body_w
        els.append(
            f'<path d="M{x:.1f},{y:.1f} L{x:.1f},{y + h:.1f} L{x + tri:.1f},{node.cy:.1f} Z" '
            f'{stroke} stroke-linejoin="miter"/>'
        )
        els.append(
            f'<circle cx="{x + tri + BUBBLE:.1f}" cy="{node.cy:.1f}" r="{BUBBLE}" '
            f'fill="{pal["gate_fill"]}" stroke="{pal["gate_stroke"]}" '
            f'stroke-width="{OUTLINE_W}"/>'
        )
        els.append(
            f'<text x="{x + body_w / 2:.1f}" y="{y - 9:.1f}" font-size="11" '
            f'text-anchor="middle" fill="{pal["muted"]}">NOT</text>'
        )
        return els

    if g.type in ("AND", "NAND"):
        d = (
            f"M{x:.1f},{y:.1f} L{x + body_w - r:.1f},{y:.1f} "
            f"A{r},{r} 0 0 1 {x + body_w - r:.1f},{y + h:.1f} L{x:.1f},{y + h:.1f} Z"
        )
    else:
        # classic OR: bulged top/bottom, pointed nose, concave back
        d = (
            f"M{x:.1f},{y:.1f} "
            f"C{x + body_w * 0.42:.1f},{y + h * 0.05:.1f} "
            f"{x + body_w * 0.70:.1f},{y + h * 0.18:.1f} {x + body_w:.1f},{y + h * 0.5:.1f} "
            f"C{x + body_w * 0.70:.1f},{y + h * 0.82:.1f} "
            f"{x + body_w * 0.42:.1f},{y + h * 0.95:.1f} {x:.1f},{y + h:.1f} "
            f"C{x + body_w * OR_BACK:.1f},{y + h * 0.66:.1f} "
            f"{x + body_w * OR_BACK:.1f},{y + h * 0.34:.1f} {x:.1f},{y:.1f} Z"
        )
        if g.type in ("XOR", "XNOR"):
            d += (
                f" M{x - 10:.1f},{y:.1f} "
                f"C{x + body_w * XOR_BACK - 10:.1f},{y + h * 0.32:.1f} "
                f"{x + body_w * XOR_BACK - 10:.1f},{y + h * 0.68:.1f} {x - 10:.1f},{y + h:.1f}"
            )
    els.append(f'<path d="{d}" {stroke} stroke-linejoin="round"/>')
    if g.type in ("NAND", "NOR", "XNOR"):
        els.append(
            f'<circle cx="{x + body_w + BUBBLE:.1f}" cy="{node.cy:.1f}" r="{BUBBLE}" '
            f'fill="{pal["gate_fill"]}" stroke="{pal["gate_stroke"]}" '
            f'stroke-width="{OUTLINE_W}"/>'
        )
    els.append(
        f'<text x="{x + body_w / 2 - 2:.1f}" y="{node.cy + 4.5:.1f}" font-size="12" '
        f'font-weight="600" text-anchor="middle" fill="{pal["ink"]}" '
        f'letter-spacing="0.3">{esc_text(g.type)}</text>'
    )
    return els


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------


def _kmap_wanted(circuit: Circuit, mode: str) -> bool:
    """Whether to append a Karnaugh map.

    ``auto`` keeps it on while the grid is still small enough to read at a
    glance (up to four variables); beyond that the map has to be asked for.
    """
    mode = str(mode).lower()
    if mode in ("off", "no", "false", "0"):
        return False
    n = len(circuit.inputs)
    if n < 1:
        return False
    return n <= 4 if mode in ("auto", "", "none") else True


def render_svg(
    circuit: Circuit,
    *,
    theme: str = "light",
    symbols: str = "gb",
    title: str | None = None,
    show_nets: bool = False,
    wire_colors: str = "off",
    kmap: str = "auto",
) -> str:
    pal = THEMES.get(theme, THEMES["light"])
    colours = net_colours(circuit, theme) if str(wire_colors).lower() == "net" else None
    symbols = "ansi" if str(symbols).lower() in ("ansi", "ieee", "us") else "gb"

    lay = Layout(circuit, symbols)
    lay.build()
    lay.order()
    lay.place()
    router = Router(lay)
    router.route()

    xs = [n.x for n in lay.nodes.values()] + [n.right for n in lay.nodes.values()]
    ys = [n.y for n in lay.nodes.values()] + [n.y + n.h for n in lay.nodes.values()]
    for s in router.segs:
        if s.kind == "h":
            xs += [s.a, s.b]
            ys.append(s.c)
        else:
            xs.append(s.c)
            ys += [s.a, s.b]
    left = min(xs) - MARGIN
    right = max(xs) + MARGIN

    multi = len(circuit.outputs) > 1
    # with several outputs the equations are the subtitle, so the title stays generic
    head_main = title or ("Logic circuit" if multi else f"Logic circuit: {circuit.expression}")
    head_sub = circuit.simplified if multi else f"F = {circuit.simplified}"
    stats = circuit.stats()
    hist = " ".join(f"{k}x{v}" for k, v in stats["gate_types"].items()) or "no gates"
    gate_word = "gate" if stats["gates"] == 1 else "gates"
    head_meta = (
        f"{stats['gates']} {gate_word} ({hist})  |  depth {stats['levels']}  |  "
        f"{stats['inputs']} inputs  |  simplify: {circuit.simplify_level}"
        f"  |  gates allowed: {', '.join(circuit.gates_allowed)}"
    )

    # the header always sits above the drawing, so a routed wire can never
    # run through the title block
    head_h = 88.0
    head_top = min(ys) - 34.0 - head_h
    top = head_top - 18.0
    body_bottom = max(ys) + MARGIN
    title_x = max(MARGIN, left)

    # the map is drawn below the schematic, inside the same picture, so one file
    # still shows everything: gates on top, cells under them
    panel: list[str] = []
    panel_w = panel_h = 0.0
    if _kmap_wanted(circuit, kmap):
        from kmap_render import render_panel  # local: it imports this module back

        panel_w, panel_h, panel = render_panel(
            circuit,
            theme=theme,
            x=title_x,
            y=body_bottom + 46.0,
            max_width=max(right - left, 620.0),
        )
    bottom = body_bottom + (46.0 + panel_h + 34.0 if panel else 30.0)

    width = max(right - left, text_width(head_main, 20) + 2 * MARGIN,
                text_width(head_meta, 12) + 2 * MARGIN)
    head_sub = _fit(head_sub, 16, width - 2 * MARGIN)
    width = max(width, text_width(head_sub, 16) + 2 * MARGIN)
    if panel:
        width = max(width, panel_w + (title_x - left) + MARGIN)
    height = bottom - top

    out: list[str] = []
    add = out.append
    add(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" height="{height:.0f}" '
        f'viewBox="{left:.1f} {top:.1f} {width:.0f} {height:.0f}" font-family="{FONT}">'
    )
    add(
        f'<rect x="{left:.1f}" y="{top:.1f}" width="{width:.0f}" height="{height:.0f}" '
        f'fill="{pal["bg"]}"/>'
    )
    add(
        f'<text x="{title_x:.1f}" y="{head_top + 30:.1f}" font-size="20" font-weight="600" '
        f'fill="{pal["ink"]}">{esc_text(head_main)}</text>'
    )
    add(
        f'<text x="{title_x:.1f}" y="{head_top + 58:.1f}" font-size="16" '
        f'font-style="italic" fill="{pal["ink"]}">{esc_text(head_sub)}</text>'
    )
    add(
        f'<text x="{title_x:.1f}" y="{head_top + 78:.1f}" font-size="11.5" '
        f'fill="{pal["muted"]}">{esc_text(head_meta)}</text>'
    )
    add(
        f'<line x1="{title_x:.1f}" y1="{head_top + head_h - 4:.1f}" '
        f'x2="{left + width - MARGIN:.1f}" y2="{head_top + head_h - 4:.1f}" '
        f'stroke="{pal["frame"]}" stroke-width="1"/>'
    )

    out.extend(router.wire_svg(pal, colours))
    for x, y in router.dots:
        fill = pal["wire"]
        if colours:
            fill = colours.get(router.dot_net.get((x, y), ""), pal["wire"])
        add(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4" fill="{fill}"/>')

    for node in lay.nodes.values():
        if node.kind == "input":
            tip = node.x + node.w
            add(
                f'<rect x="{tip - 5:.1f}" y="{node.cy - 5:.1f}" width="10" height="10" '
                f'fill="{pal["term"]}"/>'
            )
            add(
                f'<text x="{tip - 14:.1f}" y="{node.cy + 6:.1f}" font-size="17" '
                f'text-anchor="end" fill="{pal["ink"]}">{esc_text(node.label)}</text>'
            )
        elif node.kind == "const":
            add(
                f'<rect x="{node.x:.1f}" y="{node.y:.1f}" width="{node.w:.1f}" '
                f'height="{node.h:.1f}" fill="{pal["gate_fill"]}" '
                f'stroke="{pal["gate_stroke"]}" stroke-width="{OUTLINE_W}"/>'
            )
            add(
                f'<text x="{node.x + node.w / 2:.1f}" y="{node.cy + 6:.1f}" font-size="17" '
                f'text-anchor="middle" fill="{pal["ink"]}">{node.label}</text>'
            )
        elif node.kind == "output":
            add(
                f'<rect x="{node.x - 5:.1f}" y="{node.cy - 5:.1f}" width="10" height="10" '
                f'fill="{pal["term"]}"/>'
            )
            add(
                f'<text x="{node.x + 14:.1f}" y="{node.cy + 6:.1f}" font-size="17" '
                f'fill="{pal["ink"]}">{esc_text(node.label)}</text>'
            )
        else:
            out.extend(_gate_svg(node, pal, symbols))

    for e in lay.edges:
        if not e.inv:
            continue
        dst = lay.nodes[e.dst]
        px, py = dst.in_port(e.index)
        add(
            f'<circle cx="{px - BUBBLE:.1f}" cy="{py:.1f}" r="{BUBBLE}" '
            f'fill="{pal["bg"]}" stroke="{pal["gate_stroke"]}" stroke-width="{OUTLINE_W}"/>'
        )

    if panel:
        add(
            f'<line x1="{title_x:.1f}" y1="{body_bottom + 14:.1f}" '
            f'x2="{left + width - MARGIN:.1f}" y2="{body_bottom + 14:.1f}" '
            f'stroke="{pal["frame"]}" stroke-width="1"/>'
        )
        out.extend(panel)

    if show_nets and circuit.gates:
        for g in circuit.gates:
            node = lay.nodes.get(f"gate:{g.gid}")
            if node is None:
                continue
            add(
                f'<text x="{node.right + 8:.1f}" y="{node.cy - 9:.1f}" font-size="11" '
                f'fill="{pal["muted"]}">{esc_text(g.output)}</text>'
            )

    if circuit.warnings:
        foot = circuit.warnings[0]
    elif not circuit.gates:
        foot = "no gates: the output is driven directly"
    elif any(len(g.inputs) > 3 for g in circuit.gates):
        foot = f"{symbols.upper()} symbols; gate fan-in follows the term width"
    else:
        foot = f"{symbols.upper()} symbols; all gates are 2-input except NOT"
    add(
        f'<text x="{title_x:.1f}" y="{bottom - 12:.1f}" font-size="10.5" '
        f'fill="{pal["muted"]}">{esc_text(foot)}</text>'
    )
    add(
        f'<text x="{left + width - MARGIN:.1f}" y="{bottom - 12:.1f}" font-size="10.5" '
        f'text-anchor="end" fill="{pal["muted"]}">xos-digi-jietou</text>'
    )
    add("</svg>")
    return "\n".join(out)
