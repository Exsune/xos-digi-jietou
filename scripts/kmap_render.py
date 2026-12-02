"""Karnaugh map: the same function as the diagram, laid out as a grid.

Cells come from the netlist, never from the expression text: every input
assignment is simulated against the circuit that was built, so a cell can never
disagree with the gates above it. Groups come from the realised two-level form,
which is what the diagram actually spends gates on, so every loop in the map
corresponds to one term the reader can find in the schematic.

Axes use Gray order (00 01 11 10) and so do the panes of a five- or six-variable
map, so "next to each other" means "differs in one bit" everywhere, including
across the borders of the grid.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import logic_core as core
from svg_render import THEMES, WIRE_COLORS, esc_text, text_width

CELL = 52.0
GUTTER_W = 46.0  # room for the row codes
GUTTER_H = 42.0  # room for the column codes and the axis name
PANE_GAP = 30.0
PANE_CAPTION = 18.0
PANE_ROW_GAP = 44.0
BLOCK_GAP = 40.0
MAX_VARS = 6  # beyond this the panes multiply and the map stops explaining
INSET = 5.0  # how far a group outline sits inside the cells it covers
TERM_W = 12.0  # legend font size

# variables split between the vertical axis, the horizontal axis and the panes
ROW_VARS = {1: 0, 2: 1, 3: 1, 4: 2, 5: 2, 6: 2}
COL_VARS = {1: 1, 2: 1, 3: 2, 4: 2, 5: 2, 6: 2}


@dataclass
class KGroup:
    """One term of the two-level form: the cells it covers, and its text."""

    text: str
    cells: list[int]
    value: int  # 1 = a product covers ones, 0 = a sum covers zeros


@dataclass
class KMap:
    label: str
    variables: list[str]
    values: list[int]
    groups: list[KGroup]
    form: str  # "sop" | "pos" | "none"
    rows: int = 0
    cols: int = 0
    panes: int = 0
    cell_of: dict[tuple[int, int, int], int] = field(default_factory=dict)
    coord_of: dict[int, tuple[int, int, int]] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# data
# ---------------------------------------------------------------------------


def grid_shape(nvars: int) -> tuple[int, int, int]:
    """Rows, columns and panes for a map of *nvars* variables."""
    if nvars not in ROW_VARS:
        raise core.LogicError(f"a Karnaugh map covers 1 to {MAX_VARS} variables")
    rows = 1 << ROW_VARS[nvars]
    cols = 1 << COL_VARS[nvars]
    panes = 1 << (nvars - ROW_VARS[nvars] - COL_VARS[nvars])
    return rows, cols, panes


def gray(i: int, width: int) -> list[int]:
    """Bits of *i* in Gray order, most significant first."""
    g = i ^ (i >> 1)
    return [(g >> (width - 1 - k)) & 1 for k in range(width)]


def _minterm(bits: list[int]) -> int:
    value = 0
    for b in bits:
        value = (value << 1) | b
    return value


def _term_text(literals: list[tuple[str, bool]], join: str) -> str:
    return join.join(f"~{name}" if neg else name for name, neg in literals)


def _covered(literals: list[tuple[str, bool]], variables: list[str], want: int) -> list[int]:
    """Minterms where every literal is *want* (1 = a product, 0 = a sum)."""
    index = {name: i for i, name in enumerate(variables)}
    n = len(variables)
    cells = []
    for m in range(1 << n):
        ok = True
        for name, neg in literals:
            bit = (m >> (n - 1 - index[name])) & 1
            literal = 1 - bit if neg else bit
            if literal != want:
                ok = False
                break
        if ok:
            cells.append(m)
    return cells


def groups_of(tree: core.Node | None, variables: list[str], form: str) -> tuple[list[KGroup], str]:
    """Terms of the realised two-level form, ready to be drawn as loops.

    ``form`` follows the circuit: a product of sums groups the zeros (that is
    how a POS cover is read off a map), a sum of products groups the ones.
    """
    if tree is None:
        return [], "none"
    sop = core.as_sop_terms(tree)
    pos = core.as_pos_sums(tree)
    # an AND of bare literals reads both ways; grouping its ones is the reading
    # that matches how people write it, so POS needs a real sum inside
    has_sum = pos is not None and any(len(s) > 1 for s in pos)
    if pos is not None and not has_sum and form != "pos":
        pos = None
    if form == "pos" and pos is not None:
        return [
            KGroup(f"({_term_text(s, ' | ')})", _covered(s, variables, 0), 0) for s in pos
        ], "pos"
    if sop is not None:
        return [KGroup(_term_text(t, " & "), _covered(t, variables, 1), 1) for t in sop], "sop"
    if pos is not None:
        return [
            KGroup(f"({_term_text(s, ' | ')})", _covered(s, variables, 0), 0) for s in pos
        ], "pos"
    return [], "none"


def build_maps(circuit: core.Circuit) -> list[KMap]:
    """One map per output, or none when the function does not fit a map."""
    variables = list(circuit.inputs)
    n = len(variables)
    if not 1 <= n <= MAX_VARS:
        return []
    rows, cols, panes = grid_shape(n)
    row_vars = variables[: ROW_VARS[n]]
    col_vars = variables[ROW_VARS[n] : ROW_VARS[n] + COL_VARS[n]]
    pane_vars = variables[ROW_VARS[n] + COL_VARS[n] :]

    simulated: list[list[int]] = []
    for m in range(1 << n):
        bits = [(m >> (n - 1 - k)) & 1 for k in range(n)]
        simulated.append(core.simulate_outputs(circuit, dict(zip(variables, bits))))

    maps: list[KMap] = []
    for out_index in range(len(circuit.outputs)):
        km = KMap(
            # the same reading as the terminal: one unnamed output is F
            label=("F" if len(circuit.outputs) == 1
                   and circuit.output_label(out_index) == "y"
                   else circuit.output_label(out_index)),
            variables=variables,
            values=[row[out_index] for row in simulated],
            groups=[],
            form="none",
            rows=rows,
            cols=cols,
            panes=panes,
        )
        for p in range(panes):
            for r in range(rows):
                for c in range(cols):
                    bits = (
                        gray(r, ROW_VARS[n])
                        + gray(c, COL_VARS[n])
                        + gray(p, n - ROW_VARS[n] - COL_VARS[n])
                    )
                    m = _minterm(bits)
                    km.cell_of[(p, r, c)] = m
                    km.coord_of[m] = (p, r, c)
        tree = circuit.trees[out_index] if out_index < len(circuit.trees) else None
        form = circuit.form if circuit.form in ("sop", "pos") else ""
        km.groups, km.form = groups_of(tree, variables, form)
        maps.append(km)
    return maps


# ---------------------------------------------------------------------------
# drawing
# ---------------------------------------------------------------------------


def _runs(indices: list[int], total: int) -> list[list[int]]:
    """Cyclic runs of *indices*: 0 and 3 are neighbours in a four-cell axis."""
    if not indices:
        return []
    present = set(indices)
    if len(present) == total:
        return [list(range(total))]
    start = next(i for i in range(total) if i not in present)
    runs: list[list[int]] = []
    current: list[int] = []
    for step in range(1, total + 1):
        i = (start + step) % total
        if i in present:
            current.append(i)
        elif current:
            runs.append(current)
            current = []
    if current:
        runs.append(current)
    # a run that crosses the border is drawn as one loop on each side, so split
    # it into plain intervals: [3, 0] becomes [3] and [0]
    out: list[list[int]] = []
    for run in runs:
        if run == list(range(run[0], run[0] + len(run))):
            out.append(run)
            continue
        cut = next(i for i, value in enumerate(run) if i and value != run[i - 1] + 1)
        out.extend([run[:cut], run[cut:]])
    return out


def _round_rect(x: float, y: float, w: float, h: float, colour: str) -> str:
    return (
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="9" '
        f'fill="none" stroke="{colour}" stroke-width="2.2"/>'
    )


def _legend(
    km: KMap,
    x: float,
    y: float,
    width: float,
    colours: list[str],
    pal: dict,
    els: list[str],
) -> float:
    """Term list under the grid; returns the height it used."""
    if not km.groups:
        if len(set(km.values)) == 1:
            reason = f"every cell is {'1' if km.values[0] else '0'}"
        else:
            reason = "no two-level form to group"
        els.append(
            f'<text x="{x:.1f}" y="{y + 12:.1f}" font-size="11" font-style="italic" '
            f'fill="{pal["muted"]}">{esc_text(reason)}</text>'
        )
        return 18.0

    if len(km.groups) > len(colours):
        els.append(
            f'<text x="{x:.1f}" y="{y + 12:.1f}" font-size="11" font-style="italic" '
            f'fill="{pal["muted"]}">{len(km.groups)} terms: too many to outline, '
            f'the equation above lists them</text>'
        )
        return 18.0

    cx, cy, line_h = x, y, 20.0
    for i, group in enumerate(km.groups):
        text = f"{group.text}"
        count = f"{len(group.cells)}"
        item_w = 14 + text_width(text, TERM_W) + 8 + text_width(count, 10) + 26
        if cx > x and cx + item_w > x + width:
            cx = x
            cy += line_h
        colour = colours[i % len(colours)]
        els.append(
            f'<rect x="{cx:.1f}" y="{cy + 4:.1f}" width="11" height="11" rx="2.5" '
            f'fill="none" stroke="{colour}" stroke-width="2.2"/>'
        )
        els.append(
            f'<text x="{cx + 17:.1f}" y="{cy + 14:.1f}" font-size="{TERM_W:.0f}" '
            f'fill="{pal["ink"]}">{esc_text(text)}</text>'
        )
        els.append(
            f'<text x="{cx + 17 + text_width(text, TERM_W) + 6:.1f}" y="{cy + 14:.1f}" '
            f'font-size="10" fill="{pal["muted"]}">{count}</text>'
        )
        cx += item_w
    return cy - y + line_h


def _pane(
    km: KMap,
    pane: int,
    x: float,
    y: float,
    colours: list[str],
    pal: dict,
    els: list[str],
    show_groups: bool,
) -> None:
    gx, gy = x + GUTTER_W, y + GUTTER_H
    n = len(km.variables)
    # cell numbers go under the loops: a loop that disappears behind a digit
    # would read as two separate groups, while a covered digit only loses a hint
    indices: list[str] = []
    # the 0/1 values are the point of the map, so they are drawn last of all,
    # over whatever loop happens to pass there. No halo: a white outline would
    # erase the digit in any renderer that paints strokes over fills.
    values: list[str] = []

    for r in range(km.rows):
        for c in range(km.cols):
            m = km.cell_of[(pane, r, c)]
            value = km.values[m]
            cx, cy = gx + c * CELL, gy + r * CELL
            els.append(
                f'<rect x="{cx:.1f}" y="{cy:.1f}" width="{CELL:.1f}" height="{CELL:.1f}" '
                f'fill="{pal["bg"]}" stroke="{pal.get("grid", pal["frame"])}" stroke-width="1"/>'
            )
            indices.append(
                f'<text x="{cx + 5:.1f}" y="{cy + 11:.1f}" font-size="8.5" '
                f'fill="{pal["muted"]}">{m}</text>'
            )
            values.append(
                f'<text x="{cx + CELL / 2:.1f}" y="{cy + CELL / 2 + 6.5:.1f}" font-size="17" '
                f'text-anchor="middle" fill="{pal["ink"]}">{value}</text>'
            )

    # axis codes and names
    for c in range(km.cols):
        bits = gray(c, COL_VARS[n])
        label = "".join(str(b) for b in bits)
        els.append(
            f'<text x="{gx + c * CELL + CELL / 2:.1f}" y="{gy - 9:.1f}" font-size="11.5" '
            f'text-anchor="middle" fill="{pal["muted"]}">{label}</text>'
        )
    for r in range(km.rows):
        bits = gray(r, ROW_VARS[n])
        label = "".join(str(b) for b in bits) or "\u2014"
        els.append(
            f'<text x="{gx - 9:.1f}" y="{gy + r * CELL + CELL / 2 + 4:.1f}" font-size="11.5" '
            f'text-anchor="end" fill="{pal["muted"]}">{label}</text>'
        )
    if km.variables:
        col_name = "".join(km.variables[ROW_VARS[n] : ROW_VARS[n] + COL_VARS[n]])
        row_name = "".join(km.variables[: ROW_VARS[n]])
        if row_name:
            els.append(
                f'<text x="{gx - 9:.1f}" y="{gy - 26:.1f}" font-size="11" font-weight="600" '
                f'text-anchor="end" fill="{pal["ink"]}" '
                f'letter-spacing="0.6">{esc_text(row_name)}</text>'
            )
        els.append(
            f'<text x="{gx + km.cols * CELL / 2:.1f}" y="{gy - 26:.1f}" font-size="11" '
            f'font-weight="600" text-anchor="middle" fill="{pal["ink"]}" '
            f'letter-spacing="0.6">{esc_text(col_name)}</text>'
        )
    if km.panes > 1:
        pane_bits = gray(pane, n - ROW_VARS[n] - COL_VARS[n])
        pane_vars = km.variables[ROW_VARS[n] + COL_VARS[n] :]
        text = " ".join(f"{v}={b}" for v, b in zip(pane_vars, pane_bits))
        els.append(
            f'<text x="{gx + km.cols * CELL / 2:.1f}" '
            f'y="{gy + km.rows * CELL + PANE_CAPTION - 2:.1f}" font-size="10.5" '
            f'text-anchor="middle" fill="{pal["muted"]}">{esc_text(text)}</text>'
        )

    els.extend(indices)
    if not show_groups:
        els.extend(values)
        return
    for i, group in enumerate(km.groups):
        cells = [km.coord_of[m] for m in group.cells if km.coord_of[m][0] == pane]
        if not cells:
            continue
        rows = sorted({r for _, r, _ in cells})
        cols = sorted({c for _, _, c in cells})
        colour = colours[i % len(colours)]
        for row_run in _runs(rows, km.rows):
            for col_run in _runs(cols, km.cols):
                x0 = gx + min(col_run) * CELL + INSET
                y0 = gy + min(row_run) * CELL + INSET
                w = len(col_run) * CELL - 2 * INSET
                h = len(row_run) * CELL - 2 * INSET
                els.append(_round_rect(x0, y0, w, h, colour))
    els.extend(values)


def _map_block(
    km: KMap, x: float, y: float, pal: dict, colours: list[str], limit: float
) -> tuple[float, float, list[str]]:
    els: list[str] = []
    n = len(km.variables)
    pane_cols = 1 if km.panes == 1 else 2
    pane_rows = (km.panes + pane_cols - 1) // pane_cols
    pane_w = GUTTER_W + km.cols * CELL
    pane_h = GUTTER_H + km.rows * CELL + (PANE_CAPTION if km.panes > 1 else 0)
    grid_w = pane_cols * pane_w + (pane_cols - 1) * PANE_GAP
    grid_h = pane_rows * pane_h + (pane_rows - 1) * PANE_ROW_GAP

    heading = f"Karnaugh map \u2014 {km.label}"
    els.append(
        f'<text x="{x:.1f}" y="{y + 13:.1f}" font-size="13" font-weight="600" '
        f'fill="{pal["ink"]}">{esc_text(heading)}</text>'
    )
    total = 1 << n
    cells = f"{total} cell" + ("" if total == 1 else "s")
    count = len(km.groups)
    terms = f"{count} group" + ("" if count == 1 else "s") if count else "no groups"
    shade = {"sop": "sum of products, ones grouped",
             "pos": "product of sums, zeros grouped",
             "none": "not a two-level form"}[km.form]
    detail = f"{n} variable{'' if n == 1 else 's'}  |  {cells}  |  {terms}  |  {shade}"
    els.append(
        f'<text x="{x:.1f}" y="{y + 30:.1f}" font-size="11" fill="{pal["muted"]}">'
        f"{esc_text(detail)}</text>"
    )

    top = y + 46.0
    for p in range(km.panes):
        px = x + (p % pane_cols) * (pane_w + PANE_GAP)
        py = top + (p // pane_cols) * (pane_h + PANE_ROW_GAP)
        _pane(km, p, px, py, colours, pal, els, show_groups=len(km.groups) <= len(colours))

    width = max(grid_w, text_width(heading, 13), text_width(detail, 11))
    width = min(width, max(limit, grid_w))
    legend_y = top + grid_h + 22.0
    legend_h = _legend(km, x, legend_y, width, colours, pal, els)
    return width, legend_y + legend_h - y, els


def render_panel(
    circuit: core.Circuit,
    *,
    theme: str = "light",
    x: float = 0.0,
    y: float = 0.0,
    max_width: float = 1100.0,
) -> tuple[float, float, list[str]]:
    """Draw one map per output below the diagram; returns width, height, nodes."""
    pal = THEMES.get(theme, THEMES["light"])
    colours = WIRE_COLORS.get(theme, WIRE_COLORS["light"])
    maps = build_maps(circuit)
    if not maps:
        return 0.0, 0.0, []

    els: list[str] = []
    cx, cy = x, y
    row_h, widest = 0.0, 0.0
    for km in maps:
        w, h, block = _map_block(km, cx, cy, pal, colours, max_width)
        if cx > x and cx + w > x + max_width:
            cx, cy, row_h = x, cy + row_h + BLOCK_GAP, 0.0
            w, h, block = _map_block(km, cx, cy, pal, colours, max_width)
        els.extend(block)
        widest = max(widest, cx + w - x)
        cx += w + BLOCK_GAP
        row_h = max(row_h, h)
    return widest, cy + row_h - y, els
