import os
import subprocess
import sys
from pathlib import Path

# Auto-relaunch using KiCad's bundled Python if pcbnew is not in the current environment
try:
    import pcbnew
except ModuleNotFoundError:
    kicad_pythons = [
        r"C:\Program Files\KiCad\9.0\bin\python.exe",
        r"C:\Program Files\KiCad\8.0\bin\python.exe",
        "/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3",
    ]
    kicad_py = next((p for p in kicad_pythons if os.path.exists(p)), None)
    if kicad_py and os.path.abspath(sys.executable) != os.path.abspath(kicad_py):
        sys.exit(subprocess.call([kicad_py, *sys.argv]))
    raise

import math
import re
import shutil
import zipfile

import segno
import yaml


def mm(val: float) -> int:
    """Convert millimeters to KiCad internal nanometers."""
    return pcbnew.FromMM(float(val))


def add_rounded_rect_edge_cuts(
    board: pcbnew.BOARD,
    width_mm: float,
    height_mm: float,
    radius_mm: float,
    line_width_mm: float = 0.15,
) -> None:
    """Draw a clean rounded-rectangle board outline on Edge.Cuts."""
    layer = pcbnew.Edge_Cuts
    stroke_w = mm(line_width_mm)
    r = min(radius_mm, width_mm / 2.0, height_mm / 2.0)

    def make_line(x1, y1, x2, y2):
        seg = pcbnew.PCB_SHAPE(board)
        seg.SetShape(pcbnew.SHAPE_T_SEGMENT)
        seg.SetLayer(layer)
        seg.SetWidth(stroke_w)
        seg.SetStart(pcbnew.VECTOR2I(mm(x1), mm(y1)))
        seg.SetEnd(pcbnew.VECTOR2I(mm(x2), mm(y2)))
        board.Add(seg)

    def make_arc(cx, cy, sx, sy, ex, ey):
        """Create an arc using center, start, and end points (unambiguous in KiCad 9)."""
        arc = pcbnew.PCB_SHAPE(board)
        arc.SetShape(pcbnew.SHAPE_T_ARC)
        arc.SetLayer(layer)
        arc.SetWidth(stroke_w)
        arc.SetCenter(pcbnew.VECTOR2I(mm(cx), mm(cy)))
        arc.SetStart(pcbnew.VECTOR2I(mm(sx), mm(sy)))
        arc.SetEnd(pcbnew.VECTOR2I(mm(ex), mm(ey)))
        board.Add(arc)

    if r <= 0:
        make_line(0, 0, width_mm, 0)
        make_line(width_mm, 0, width_mm, height_mm)
        make_line(width_mm, height_mm, 0, height_mm)
        make_line(0, height_mm, 0, 0)
        return

    # 4 straight sides
    make_line(r, 0, width_mm - r, 0)
    make_line(width_mm, r, width_mm, height_mm - r)
    make_line(width_mm - r, height_mm, r, height_mm)
    make_line(0, height_mm - r, 0, r)

    # 4 outward corner arcs (center, start, end)
    make_arc(width_mm - r, r, width_mm - r, 0, width_mm, r)                       # Top-right
    make_arc(width_mm - r, height_mm - r, width_mm, height_mm - r, width_mm - r, height_mm)  # Bottom-right
    make_arc(r, height_mm - r, r, height_mm, 0, height_mm - r)                     # Bottom-left
    make_arc(r, r, 0, r, r, 0)                                                     # Top-left


def circle_points(cx: float, cy: float, radius: float, segments: int = 24) -> list[pcbnew.VECTOR2I]:
    """Return polygon vertices approximating a circle."""
    pts = []
    for i in range(segments):
        theta = 2.0 * math.pi * i / segments
        px = cx + radius * math.cos(theta)
        py = cy + radius * math.sin(theta)
        pts.append(pcbnew.VECTOR2I(mm(px), mm(py)))
    return pts


def add_filled_poly(
    board: pcbnew.BOARD,
    layer: int,
    outline_pts: list[pcbnew.VECTOR2I],
    holes: list[list[pcbnew.VECTOR2I]] | None = None,
) -> None:
    """Create a solid filled graphic polygon (with optional interior holes) on any layer."""
    poly_set = pcbnew.SHAPE_POLY_SET()
    poly_set.NewOutline()
    for pt in outline_pts:
        poly_set.Append(pt.x, pt.y)

    if holes:
        for hole in holes:
            hole_idx = poly_set.NewHole()
            for pt in hole:
                poly_set.Append(pt.x, pt.y, -1, hole_idx)

    shape = pcbnew.PCB_SHAPE(board)
    shape.SetShape(pcbnew.SHAPE_T_POLY)
    shape.SetLayer(layer)
    shape.SetFilled(True)
    shape.SetWidth(0)
    shape.SetPolyShape(poly_set)
    board.Add(shape)


def add_gold_text(
    board: pcbnew.BOARD,
    text_str: str,
    x_mm: float,
    y_mm: float,
    size_mm: float,
    horiz_justify: int = pcbnew.GR_TEXT_H_ALIGN_CENTER,
) -> None:
    """Place exposed ENEPIG gold text on F.Cu and F.Mask."""
    for layer in (pcbnew.F_Cu, pcbnew.F_Mask):
        txt = pcbnew.PCB_TEXT(board)
        txt.SetText(text_str)
        txt.SetLayer(layer)
        txt.SetPosition(pcbnew.VECTOR2I(mm(x_mm), mm(y_mm)))
        txt.SetTextSize(pcbnew.VECTOR2I(mm(size_mm), mm(size_mm)))
        txt.SetTextThickness(mm(size_mm * 0.16))
        txt.SetHorizJustify(horiz_justify)
        txt.SetVertJustify(pcbnew.GR_TEXT_V_ALIGN_CENTER)
        board.Add(txt)


def add_qr_code(board: pcbnew.BOARD, qr_cfg: dict) -> None:
    """Generate a circular-dot QR code matching the hyperchip aesthetic."""
    url = qr_cfg["url"]
    cx, cy = qr_cfg["position_mm"]
    size_mm = float(qr_cfg["size_mm"])
    ratio = float(qr_cfg.get("circle_diameter_ratio", 0.84))
    invert_gold = bool(qr_cfg.get("invert_gold", True))
    header = qr_cfg.get("header")

    qr = segno.make(url, error="M")
    matrix = qr.matrix
    n_mods = len(matrix)
    quiet_zone = 2
    total_mods = n_mods + 2 * quiet_zone
    pitch = size_mm / total_mods
    dot_radius = (pitch * ratio) / 2.0

    x0 = cx - size_mm / 2.0
    y0 = cy - size_mm / 2.0

    square_outline = [
        pcbnew.VECTOR2I(mm(x0), mm(y0)),
        pcbnew.VECTOR2I(mm(x0 + size_mm), mm(y0)),
        pcbnew.VECTOR2I(mm(x0 + size_mm), mm(y0 + size_mm)),
        pcbnew.VECTOR2I(mm(x0), mm(y0 + size_mm)),
    ]

    dot_holes = []
    for r_idx, row in enumerate(matrix):
        for c_idx, val in enumerate(row):
            if val:
                mx = x0 + (quiet_zone + c_idx + 0.5) * pitch
                my = y0 + (quiet_zone + r_idx + 0.5) * pitch
                dot_holes.append(circle_points(mx, my, dot_radius, segments=20))

    if invert_gold:
        add_filled_poly(board, pcbnew.F_Cu, square_outline, holes=dot_holes)
        add_filled_poly(board, pcbnew.F_Mask, square_outline)
    else:
        for hole in dot_holes:
            add_filled_poly(board, pcbnew.F_Cu, hole)
            add_filled_poly(board, pcbnew.F_Mask, hole)

    if header:
        header_size = max(1.8, size_mm * 0.085)
        header_y = y0 - header_size * 1.15
        add_gold_text(board, header, cx, header_y, header_size)


def configure_board_stackup(board: pcbnew.BOARD, card_cfg: dict) -> None:
    """Set board thickness in KiCad design settings."""
    design_settings = board.GetDesignSettings()
    design_settings.SetBoardThickness(mm(card_cfg.get("thickness_mm", 0.8)))


def inject_kicad9_stackup(pcb_path: Path, card_cfg: dict) -> None:
    """Write physical stackup (0.8mm, black mask, white silk, ENEPIG) into .kicad_pcb."""
    thickness = float(card_cfg.get("thickness_mm", 0.8))
    dielectric = round(thickness - 0.07, 4)
    raw_mask = str(card_cfg.get("solder_mask", "black")).strip().lower()
    mask_color = "#141414" if raw_mask == "black" else raw_mask.capitalize()
    silk_color = card_cfg.get("silkscreen", "white").capitalize()
    finish = card_cfg.get("surface_finish", "ENEPIG")

    stackup_sexpr = f"""\t\t(stackup
\t\t\t(layer "F.SilkS"
\t\t\t\t(type "Top Silk Screen")
\t\t\t\t(color "{silk_color}")
\t\t\t)
\t\t\t(layer "F.Paste"
\t\t\t\t(type "Top Solder Paste")
\t\t\t)
\t\t\t(layer "F.Mask"
\t\t\t\t(type "Top Solder Mask")
\t\t\t\t(color "{mask_color}")
\t\t\t\t(thickness 0.01)
\t\t\t)
\t\t\t(layer "F.Cu"
\t\t\t\t(type "copper")
\t\t\t\t(thickness 0.035)
\t\t\t)
\t\t\t(layer "dielectric 1"
\t\t\t\t(type "core")
\t\t\t\t(thickness {dielectric})
\t\t\t\t(material "FR4")
\t\t\t\t(epsilon_r 4.5)
\t\t\t\t(loss_tangent 0.02)
\t\t\t)
\t\t\t(layer "B.Cu"
\t\t\t\t(type "copper")
\t\t\t\t(thickness 0.035)
\t\t\t)
\t\t\t(layer "B.Mask"
\t\t\t\t(type "Bottom Solder Mask")
\t\t\t\t(color "{mask_color}")
\t\t\t\t(thickness 0.01)
\t\t\t)
\t\t\t(layer "B.Paste"
\t\t\t\t(type "Bottom Solder Paste")
\t\t\t)
\t\t\t(layer "B.SilkS"
\t\t\t\t(type "Bottom Silk Screen")
\t\t\t\t(color "{silk_color}")
\t\t\t)
\t\t\t(copper_finish "{finish}")
\t\t\t(dielectric_constraints no)
\t\t)"""

    content = pcb_path.read_text(encoding="utf-8")
    if "(stackup" in content:
        content = re.sub(r"\(stackup.*?\n\t\t\)", stackup_sexpr.lstrip("\t"), content, count=1, flags=re.DOTALL)
    else:
        content = content.replace("\t(setup\n", f"\t(setup\n{stackup_sexpr}\n", 1)
    pcb_path.write_text(content, encoding="utf-8")


def find_kicad_cli() -> str:
    kicad_cli = shutil.which("kicad-cli")
    if not kicad_cli:
        candidates = [
            "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli",
            r"C:\Program Files\KiCad\9.0\bin\kicad-cli.exe",
            r"C:\Program Files\KiCad\8.0\bin\kicad-cli.exe",
        ]
        kicad_cli = next((c for c in candidates if os.path.exists(c)), None)
    if not kicad_cli:
        raise FileNotFoundError("kicad-cli not found on PATH.")
    return kicad_cli


def style_hypercard_svg(svg_path: Path, card_cfg: dict) -> None:
    """Style the exported KiCad SVG with a clean rounded matte-black card and ENEPIG gold artwork."""
    w = float(card_cfg["width_mm"])
    h = float(card_cfg["height_mm"])
    r = float(card_cfg.get("corner_radius_mm", 3.0))

    svg_text = svg_path.read_text(encoding="utf-8")

    # Recolor KiCad copper red to ENEPIG gold (#E5C138)
    svg_text = re.sub(r"#(?:840000|C83434|c83434|D00000|d00000)", "#E5C138", svg_text)

    # Read the exact viewBox coordinates KiCad generated so the rounded card aligns 1:1
    vb_match = re.search(r'viewBox="([\d.\-]+)\s+([\d.\-]+)\s+([\d.\-]+)\s+([\d.\-]+)"', svg_text)
    if vb_match:
        vx, vy, vw, vh = map(float, vb_match.groups())
        vr = r * (vw / w)
    else:
        vx, vy, vw, vh, vr = 0.0, 0.0, w, h, r

    # Clip the entire SVG to the rounded rectangle and place a matte-black card fill at the back
    defs_and_bg = (
        f'\n  <defs><clipPath id="card-clip">'
        f'<rect x="{vx:.4f}" y="{vy:.4f}" width="{vw:.4f}" height="{vh:.4f}" rx="{vr:.4f}" ry="{vr:.4f}" />'
        f'</clipPath></defs>'
        f'\n  <g clip-path="url(#card-clip)">'
        f'\n  <rect x="{vx:.4f}" y="{vy:.4f}" width="{vw:.4f}" height="{vh:.4f}" rx="{vr:.4f}" ry="{vr:.4f}" fill="#1A1A1A" />'
    )
    svg_text = re.sub(r"(<svg[^>]*>)", r"\1" + defs_and_bg, svg_text, count=1)
    svg_text = svg_text.replace("</svg>", "  </g>\n</svg>")
    svg_path.write_text(svg_text, encoding="utf-8")


def export_artifacts(pcb_path: Path, out_dir: Path, name: str, card_cfg: dict) -> None:
    """Export Gerbers (hypercard.* + hypercard.zip), hypercard.svg, and hypercard.png."""
    kicad_cli = find_kicad_cli()
    gerber_dir = out_dir / "gerbers"
    gerber_dir.mkdir(parents=True, exist_ok=True)

    # 1. Export Gerbers
    subprocess.run(
        [
            kicad_cli,
            "pcb",
            "export",
            "gerbers",
            "--output",
            f"{gerber_dir}/",
            "--layers",
            "F.Cu,B.Cu,F.Mask,B.Mask,F.SilkS,B.SilkS,Edge.Cuts",
            str(pcb_path),
        ],
        check=True,
    )

    # 2. Export Excellon Drill files
    subprocess.run(
        [
            kicad_cli,
            "pcb",
            "export",
            "drill",
            "--output",
            f"{gerber_dir}/",
            str(pcb_path),
        ],
        check=True,
    )

    # 3. Zip Gerbers into hypercard.zip for PCBWay
    zip_path = out_dir / f"{name}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(gerber_dir.iterdir()):
            zf.write(f, arcname=f.name)

    # 4. Export clean vector 2D layout as hypercard.svg (no drawing sheet or magenta mask)
    svg_path = out_dir / f"{name}.svg"
    subprocess.run(
        [
            kicad_cli,
            "pcb",
            "export",
            "svg",
            "--output",
            str(svg_path),
            "--layers",
            "F.Cu,F.SilkS",
            "--exclude-drawing-sheet",
            "--page-size-mode",
            "2",
            str(pcb_path),
        ],
        check=True,
    )
    style_hypercard_svg(svg_path, card_cfg)

    # 5. Export 3D raytraced render as hypercard.png
    png_path = out_dir / f"{name}.png"
    subprocess.run(
        [
            kicad_cli,
            "pcb",
            "render",
            "--output",
            str(png_path),
            "--width",
            "1920",
            "--height",
            "1440",
            "--side",
            "top",
            "--background",
            "opaque",
            "--quality",
            "high",
            "--floor",
            "--perspective",
            "--rotate",
            "320,0,25",
            str(pcb_path),
        ],
        check=True,
    )

    print("\nDone! Generated:")
    print(f"  - {pcb_path}")
    print(f"  - {svg_path}")
    print(f"  - {png_path}")
    print(f"  - {zip_path} (plus {gerber_dir}/)")


def main() -> None:
    yaml_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("hypercard.yaml")
    with open(yaml_path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    card_cfg = cfg["card"]
    name = card_cfg.get("name", "hypercard")
    out_dir = Path(".")
    pcb_path = out_dir / card_cfg.get("output_pcb", f"{name}.kicad_pcb")

    board = pcbnew.BOARD()
    configure_board_stackup(board, card_cfg)

    add_rounded_rect_edge_cuts(
        board=board,
        width_mm=card_cfg["width_mm"],
        height_mm=card_cfg["height_mm"],
        radius_mm=card_cfg.get("corner_radius_mm", 3.0),
    )

    for qr_cfg in cfg.get("qr_codes", []):
        add_qr_code(board, qr_cfg)

    for lbl in cfg.get("text_labels", []):
        lx, ly = lbl["position_mm"]
        size = float(lbl.get("size_mm", 1.8))
        if lbl.get("layer") == "F.Cu":
            add_gold_text(board, lbl["text"], lx, ly, size)
        else:
            txt = pcbnew.PCB_TEXT(board)
            txt.SetText(lbl["text"])
            txt.SetLayer(pcbnew.F_SilkS)
            txt.SetPosition(pcbnew.VECTOR2I(mm(lx), mm(ly)))
            txt.SetTextSize(pcbnew.VECTOR2I(mm(size), mm(size)))
            txt.SetTextThickness(mm(size * 0.16))
            board.Add(txt)

    pcbnew.SaveBoard(str(pcb_path), board)
    inject_kicad9_stackup(pcb_path, card_cfg)
    export_artifacts(pcb_path, out_dir, name, card_cfg)


if __name__ == "__main__":
    main()
