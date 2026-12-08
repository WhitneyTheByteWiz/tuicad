"""Deterministic 2-layer maze router that emits design ops.

The planner owns the circuit; this module owns the geometry problem of getting
copper between pads without violating clearance. It is pure Python (no pcbnew)
so it can be unit-tested under any interpreter, and it returns the same
AddTrack/AddVia ops the rest of the pipeline already validates and applies.

Model: a 0.25 mm grid, two layers, A* per connection with a via cost, and a
growing tree per net (nearest-unconnected-pad first). Clearance is stamped
into two obstacle maps - one seen by low-voltage nets, one by mains nets - so a
mains net keeps 3.2 mm from *everything*, and low-voltage nets keep 3.2 mm from
mains copper and 0.25 mm from each other.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field
from typing import Iterable, Sequence

from ai_kicad.design.ops import AddTrack, AddVia, Point

GRID = 0.25
LV_WIDTH = 0.3
MAINS_WIDTH = 1.5
LV_CLEARANCE = 0.25
MAINS_CLEARANCE = 3.2
VIA_COST = 30


@dataclass(frozen=True)
class Pad:
    """One pad in board coordinates (mm)."""

    ref: str
    number: str
    net: str
    x: float
    y: float
    w: float
    h: float
    tht: bool = True
    layer: str = "F.Cu"


@dataclass(frozen=True)
class SeedTrack:
    """A hand-placed track the router must respect (e.g. the mains section)."""

    net: str
    points: tuple[Point, ...]
    layer: str = "F.Cu"
    width: float = MAINS_WIDTH


@dataclass
class RouteResult:
    tracks: list[AddTrack] = field(default_factory=list)
    vias: list[AddVia] = field(default_factory=list)
    unrouted: list[str] = field(default_factory=list)


class Router:
    def __init__(
        self,
        *,
        width: float,
        height: float,
        mains_nets: Iterable[str] = (),
        power_nets: Iterable[str] = (),
    ) -> None:
        self.nx = int(round(width / GRID)) + 1
        self.ny = int(round(height / GRID)) + 1
        self.size = self.nx * self.ny
        self.mains = set(mains_nets)
        self.power = set(power_nets)
        # [class][layer] -> bytearray of blocked cells (0 = LV, 1 = mains)
        self.blocked = [
            [bytearray(self.size), bytearray(self.size)],
            [bytearray(self.size), bytearray(self.size)],
        ]
        self.own: dict[str, list[set[int]]] = {}
        self.result = RouteResult()
        self._margin()

    # ------------------------------------------------------------------ #
    # grid helpers
    # ------------------------------------------------------------------ #
    def _idx(self, cx: int, cy: int) -> int:
        return cy * self.nx + cx

    def _cell(self, x: float, y: float) -> tuple[int, int]:
        return int(round(x / GRID)), int(round(y / GRID))

    def _layers(self, pad: Pad) -> tuple[int, ...]:
        if pad.tht:
            return (0, 1)
        return (0,) if pad.layer == "F.Cu" else (1,)

    def _is_mains(self, net: str) -> bool:
        return net in self.mains

    def _width(self, net: str) -> float:
        if net in self.mains:
            return MAINS_WIDTH
        return 0.5 if net in self.power else LV_WIDTH

    def _own(self, net: str) -> list[set[int]]:
        return self.own.setdefault(net, [set(), set()])

    # ------------------------------------------------------------------ #
    # obstacle stamping
    # ------------------------------------------------------------------ #
    def _margin(self) -> None:
        for cls in (0, 1):
            margin = 1.0 if cls == 1 else 0.4
            cells = int(round(margin / GRID))
            for layer in (0, 1):
                blocked = self.blocked[cls][layer]
                for cx in range(self.nx):
                    for cy in range(cells):
                        blocked[self._idx(cx, cy)] = 1
                        blocked[self._idx(cx, self.ny - 1 - cy)] = 1
                for cy in range(self.ny):
                    for cx in range(cells):
                        blocked[self._idx(cx, cy)] = 1
                        blocked[self._idx(self.nx - 1 - cx, cy)] = 1

    def _stamp_disc(
        self, x: float, y: float, radius: float, copper_cls: int, layers: Sequence[int]
    ) -> None:
        """Mark copper of class ``copper_cls`` into both obstacle maps."""
        # A low-voltage route keeps LV_CLEARANCE from LV copper and
        # MAINS_CLEARANCE from mains copper; a mains route keeps
        # MAINS_CLEARANCE from everything.
        lv_clear = MAINS_CLEARANCE if copper_cls == 1 else LV_CLEARANCE
        radii = {
            0: radius + lv_clear + LV_WIDTH / 2,
            1: radius + MAINS_CLEARANCE + MAINS_WIDTH / 2,
        }
        for cls in (0, 1):
            r = radii[cls]
            cells = int(r / GRID) + 1
            cx0, cy0 = self._cell(x, y)
            for layer in layers:
                blocked = self.blocked[cls][layer]
                for cy in range(max(0, cy0 - cells), min(self.ny, cy0 + cells + 1)):
                    for cx in range(max(0, cx0 - cells), min(self.nx, cx0 + cells + 1)):
                        dx = (cx * GRID) - x
                        dy = (cy * GRID) - y
                        if dx * dx + dy * dy <= r * r:
                            blocked[self._idx(cx, cy)] = 1

    def _stamp_pad(self, pad: Pad) -> None:
        radius = max(pad.w, pad.h) / 2
        cls = 1 if self._is_mains(pad.net) else 0
        self._stamp_disc(pad.x, pad.y, radius, cls, self._layers(pad))
        own = self._own(pad.net)
        half_w, half_h = pad.w / 2, pad.h / 2
        cx0, cy0 = self._cell(pad.x - half_w, pad.y - half_h)
        cx1, cy1 = self._cell(pad.x + half_w, pad.y + half_h)
        for layer in self._layers(pad):
            for cy in range(max(0, cy0), min(self.ny, cy1 + 1)):
                for cx in range(max(0, cx0), min(self.nx, cx1 + 1)):
                    own[layer].add(self._idx(cx, cy))

    def _stamp_segment(
        self, net: str, start: Point, end: Point, layer: int, width: float
    ) -> None:
        cls = 1 if self._is_mains(net) else 0
        steps = max(1, int(max(abs(end[0] - start[0]), abs(end[1] - start[1])) / GRID))
        for step in range(steps + 1):
            t = step / steps
            x = start[0] + (end[0] - start[0]) * t
            y = start[1] + (end[1] - start[1]) * t
            self._stamp_disc(x, y, width / 2, cls, (layer,))
        own = self._own(net)[layer]
        cx0, cy0 = self._cell(*start)
        cx1, cy1 = self._cell(*end)
        for cy in range(min(cy0, cy1), max(cy0, cy1) + 1):
            for cx in range(min(cx0, cx1), max(cx0, cx1) + 1):
                if 0 <= cx < self.nx and 0 <= cy < self.ny:
                    own.add(self._idx(cx, cy))

    # ------------------------------------------------------------------ #
    # A*
    # ------------------------------------------------------------------ #
    def _free(self, cls: int, own: Sequence[set[int]], layer: int, idx: int) -> bool:
        return not self.blocked[cls][layer][idx] or idx in own[layer]

    def _via_ok(self, cls: int, own: Sequence[set[int]], cx: int, cy: int) -> bool:
        reach = 3  # 0.75 mm: via annulus plus clearance beyond the track stamp
        for layer in (0, 1):
            for dy in range(-reach, reach + 1):
                for dx in range(-reach, reach + 1):
                    if dx * dx + dy * dy > reach * reach:
                        continue
                    x, y = cx + dx, cy + dy
                    if not (0 <= x < self.nx and 0 <= y < self.ny):
                        return False
                    if not self._free(cls, own, layer, self._idx(x, y)):
                        return False
        return True

    def _astar(
        self,
        net: str,
        start: Sequence[set[int]],
        targets: Sequence[set[int]],
        window: tuple[int, int, int, int],
    ) -> list[tuple[int, int]] | None:
        cls = 1 if self._is_mains(net) else 0
        own = self._own(net)
        x0, x1, y0, y1 = window
        target_all = targets[0] | targets[1]
        if not target_all:
            return None
        txs = [i % self.nx for i in target_all]
        tys = [i // self.nx for i in target_all]
        bx0, bx1, by0, by1 = min(txs), max(txs), min(tys), max(tys)

        def heuristic(idx: int) -> int:
            cx, cy = idx % self.nx, idx // self.nx
            dx = max(bx0 - cx, 0, cx - bx1)
            dy = max(by0 - cy, 0, cy - by1)
            return dx + dy

        open_heap: list[tuple[int, int, int, int]] = []
        best: dict[tuple[int, int], int] = {}
        came: dict[tuple[int, int], tuple[int, int]] = {}
        for layer in (0, 1):
            for idx in start[layer]:
                node = (layer, idx)
                if node in best:
                    continue
                best[node] = 0
                heapq.heappush(open_heap, (heuristic(idx), 0, layer, idx))
        if not open_heap:
            return None

        while open_heap:
            _f, cost, layer, idx = heapq.heappop(open_heap)
            node = (layer, idx)
            if cost > best.get(node, 1 << 30):
                continue
            if idx in targets[layer]:
                path = [node]
                while node in came:
                    node = came[node]
                    path.append(node)
                path.reverse()
                return path
            cx, cy = idx % self.nx, idx // self.nx
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = cx + dx, cy + dy
                if not (x0 <= nx <= x1 and y0 <= ny <= y1):
                    continue
                nidx = self._idx(nx, ny)
                if not self._free(cls, own, layer, nidx):
                    continue
                nnode = (layer, nidx)
                ncost = cost + 1
                if ncost < best.get(nnode, 1 << 30):
                    best[nnode] = ncost
                    came[nnode] = node
                    heapq.heappush(
                        open_heap, (ncost + heuristic(nidx), ncost, layer, nidx)
                    )
            if self._via_ok(cls, own, cx, cy):
                other = 1 - layer
                if self._free(cls, own, other, idx):
                    nnode = (other, idx)
                    ncost = cost + VIA_COST
                    if ncost < best.get(nnode, 1 << 30):
                        best[nnode] = ncost
                        came[nnode] = node
                        heapq.heappush(
                            open_heap, (ncost + heuristic(idx), ncost, other, idx)
                        )
        return None

    # ------------------------------------------------------------------ #
    # driving
    # ------------------------------------------------------------------ #
    def add_seed(self, seed: SeedTrack) -> None:
        for start, end in zip(seed.points, seed.points[1:]):
            layer = 0 if seed.layer == "F.Cu" else 1
            self._stamp_segment(seed.net, start, end, layer, seed.width)
            self.result.tracks.append(
                AddTrack(
                    net=seed.net, start=start, end=end, layer=seed.layer,
                    width=seed.width,
                )
            )

    def add_via(self, net: str, position: Point, diameter: float, drill: float) -> None:
        self._stamp_disc(position[0], position[1], diameter / 2,
                         1 if self._is_mains(net) else 0, (0, 1))
        own = self._own(net)
        cx, cy = self._cell(*position)
        for layer in (0, 1):
            own[layer].add(self._idx(cx, cy))
        self.result.vias.append(
            AddVia(net=net, position=position, diameter=diameter, drill=drill)
        )

    def _window(self, pads: Sequence[Pad], margin: float = 20.0) -> tuple[int, int, int, int]:
        xs = [p.x for p in pads]
        ys = [p.y for p in pads]
        cx0, cy0 = self._cell(min(xs) - margin, min(ys) - margin)
        cx1, cy1 = self._cell(max(xs) + margin, max(ys) + margin)
        return (max(0, cx0), min(self.nx - 1, cx1), max(0, cy0), min(self.ny - 1, cy1))

    def route_net(self, net: str, pads: Sequence[Pad]) -> None:
        if len(pads) < 2:
            return
        remaining = list(pads)
        # The tree starts empty: ``own`` holds every pad of this net (so a route
        # may cross its own pads), but only connected copper may be a target.
        tree = [set(), set()]
        first = remaining.pop(0)
        for layer in self._layers(first):
            tree[layer] |= self._pad_cells(first, layer)
        window = self._window(pads)
        while remaining:
            tree_pads = [p for p in pads if p not in remaining]
            target = min(
                remaining,
                key=lambda p: min(
                    (p.x - q.x) ** 2 + (p.y - q.y) ** 2 for q in tree_pads
                ),
            )
            remaining.remove(target)
            start = [set(), set()]
            for layer in self._layers(target):
                start[layer] = self._pad_cells(target, layer)
            path = self._astar(net, start, tree, window)
            if path is None:
                self.result.unrouted.append(f"{net}:{target.ref}.{target.number}")
                continue
            self._emit(net, path)
            for layer, idx in path:
                tree[layer].add(idx)
            for layer in self._layers(target):
                tree[layer] |= self._pad_cells(target, layer)

    def _pad_cells(self, pad: Pad, layer: int) -> set[int]:
        cls = 1 if self._is_mains(pad.net) else 0
        own = self._own(pad.net)[layer]
        half_w, half_h = pad.w / 2, pad.h / 2
        cx0, cy0 = self._cell(pad.x - half_w, pad.y - half_h)
        cx1, cy1 = self._cell(pad.x + half_w, pad.y + half_h)
        cells = set()
        for cy in range(max(0, cy0), min(self.ny, cy1 + 1)):
            for cx in range(max(0, cx0), min(self.nx, cx1 + 1)):
                idx = self._idx(cx, cy)
                if idx in own or not self.blocked[cls][layer][idx]:
                    cells.add(idx)
        return cells

    def _emit(self, net: str, path: Sequence[tuple[int, int]]) -> None:
        width = self._width(net)
        # compress collinear runs per layer
        segments: list[tuple[int, Point, Point]] = []
        current_layer = path[0][0]
        start_idx = path[0][1]
        prev_idx = path[0][1]
        for layer, idx in path[1:]:
            if layer != current_layer:
                segments.append((current_layer, start_idx, prev_idx))
                position = (prev_idx % self.nx * GRID, prev_idx // self.nx * GRID)
                self.add_via(net, position, 1.6 if net in self.mains else 1.0,
                             0.8 if net in self.mains else 0.5)
                current_layer, start_idx = layer, idx
            else:
                same_row = idx // self.nx == prev_idx // self.nx
                straight = (
                    (same_row and abs(idx - prev_idx) == 1)
                    or (not same_row and abs(idx - prev_idx) == self.nx)
                )
                if not straight:
                    segments.append((current_layer, start_idx, prev_idx))
                    start_idx = idx
            prev_idx = idx
        segments.append((current_layer, start_idx, prev_idx))
        for layer, a, b in segments:
            start = (a % self.nx * GRID, a // self.nx * GRID)
            end = (b % self.nx * GRID, b // self.nx * GRID)
            if start == end:
                continue
            layer_name = "F.Cu" if layer == 0 else "B.Cu"
            self._stamp_segment(net, start, end, layer, width)
            self.result.tracks.append(
                AddTrack(net=net, start=start, end=end, layer=layer_name, width=width)
            )


def route(
    pads: Sequence[Pad],
    *,
    width: float,
    height: float,
    nets: Iterable[str],
    mains_nets: Iterable[str] = (),
    power_nets: Iterable[str] = (),
    seeds: Sequence[SeedTrack] = (),
) -> RouteResult:
    """Route every net with 2+ pads and return the ops."""
    router = Router(width=width, height=height, mains_nets=mains_nets,
                    power_nets=power_nets)
    by_net: dict[str, list[Pad]] = {}
    for pad in pads:
        by_net.setdefault(pad.net, []).append(pad)
        router._stamp_pad(pad)
    for seed in seeds:
        router.add_seed(seed)
    ordered = sorted(
        (n for n in nets if len(by_net.get(n, [])) > 1),
        key=lambda n: (n not in mains_nets, len(by_net[n])),
    )
    for net in ordered:
        router.route_net(net, by_net[net])
    return router.result


__all__ = ["Pad", "RouteResult", "Router", "SeedTrack", "route"]
