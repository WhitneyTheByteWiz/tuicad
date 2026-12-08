"""Quick PNG render of a .kicad_pcb for review (no GUI needed)."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

SCALE = 7


def render(board_path: Path, out: Path, scale: int = SCALE) -> Path:
    import pcbnew

    board = pcbnew.LoadBoard(str(board_path))
    bbox = board.GetBoardEdgesBoundingBox()
    width = pcbnew.ToMM(bbox.GetWidth()) + 8
    height = pcbnew.ToMM(bbox.GetHeight()) + 8
    ox = pcbnew.ToMM(bbox.GetLeft()) - 4
    oy = pcbnew.ToMM(bbox.GetTop()) - 4

    def pt(x: int, y: int) -> tuple[float, float]:
        return ((pcbnew.ToMM(x) - ox) * scale, (pcbnew.ToMM(y) - oy) * scale)

    image = Image.new("RGB", (int(width * scale), int(height * scale)), "#101418")
    draw = ImageDraw.Draw(image)

    for drawing in board.GetDrawings():
        if drawing.GetLayer() != pcbnew.Edge_Cuts:
            continue
        if drawing.GetShape() == pcbnew.SHAPE_T_SEGMENT:
            draw.line([pt(drawing.GetStart().x, drawing.GetStart().y),
                       pt(drawing.GetEnd().x, drawing.GetEnd().y)],
                      fill="#e8e8e8", width=2)

    for track in board.GetTracks():
        kind = track.GetClass()
        if kind == "PCB_VIA":
            x, y = pt(track.GetPosition().x, track.GetPosition().y)
            r = pcbnew.ToMM(track.GetWidth()) / 2 * scale
            draw.ellipse([x - r, y - r, x + r, y + r], fill="#d8d8d8")
            continue
        colour = "#e2483d" if track.GetLayer() == pcbnew.F_Cu else "#3d7fe2"
        draw.line([pt(track.GetStart().x, track.GetStart().y),
                   pt(track.GetEnd().x, track.GetEnd().y)],
                  fill=colour,
                  width=max(1, int(pcbnew.ToMM(track.GetWidth()) * scale)))

    for fp in board.GetFootprints():
        for pad in fp.Pads():
            pos = pad.GetPosition()
            size = pad.GetSize()
            x, y = pt(pos.x, pos.y)
            w = pcbnew.ToMM(size.x) / 2 * scale
            h = pcbnew.ToMM(size.y) / 2 * scale
            tht = pad.GetAttribute() == pcbnew.PAD_ATTRIB_PTH
            colour = "#f2c14e" if tht else "#7ee787"
            if tht:
                draw.ellipse([x - w, y - h, x + w, y + h], fill=colour)
                draw.ellipse([x - w / 2.5, y - h / 2.5, x + w / 2.5, y + h / 2.5],
                             fill="#101418")
            else:
                draw.rectangle([x - w, y - h, x + w, y + h], fill=colour)
        ref = fp.GetReference()
        pos = fp.GetPosition()
        x, y = pt(pos.x, pos.y)
        draw.text((x + 2, y - 6), ref, fill="#f0f0f0")

    out.parent.mkdir(parents=True, exist_ok=True)
    image.save(out)
    return out


if __name__ == "__main__":
    import sys

    render(Path(sys.argv[1]), Path(sys.argv[2]))
