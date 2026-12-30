import os
import shutil
import subprocess
import sys
from pathlib import Path

KICAD_PYTHON_CANDIDATES = (
    r"C:\Program Files\KiCad\9.0\bin\python.exe",
    r"C:\Program Files\KiCad\8.0\bin\python.exe",
    "/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3",
)

try:
    import pcbnew
except ModuleNotFoundError:
    kicad_py = next((p for p in KICAD_PYTHON_CANDIDATES if os.path.exists(p)), None)
    if kicad_py and os.path.abspath(sys.executable) != os.path.abspath(kicad_py):
        sys.exit(subprocess.call([kicad_py, *sys.argv]))
    raise

import json
import math
import xml.etree.ElementTree as ET
import zipfile

import segno
import yaml
from svgpathtools import Line, svg2paths

KICAD_CLI_CANDIDATES = (
    r"C:\Program Files\KiCad\9.0\bin\kicad-cli.exe",
    r"C:\Program Files\KiCad\8.0\bin\kicad-cli.exe",
    "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli",
)

SVG_NS = "http://www." + "w3.org/2000/svg"
MASK_COLORS = {"black": "#141414", "green": "#008400", "blue": "#003399", "red": "#990000", "white": "#F0F0F0"}
COPPER_HEX = {"#840000", "#C83434", "#D00000"}
GOLD_HEX = "#E5C138"
CARD_BG_HEX = "#1A1A1A"

CIRCLE_SEGMENTS = 24
CURVE_SEGMENTS = 24
EDGE_WIDTH_MM = 0.15
TEXT_THICKNESS_RATIO = 0.16


def mm(val: float) -> int:
    return pcbnew.FromMM(float(val))


def find_kicad_cli() -> str:
    cli = shutil.which("kicad-cli") or next((p for p in KICAD_CLI_CANDIDATES if os.path.exists(p)), None)
    if not cli:
        raise FileNotFoundError("kicad-cli not found on PATH or standard install directories.")
    return cli


def add_segment(board: pcbnew.BOARD, layer: int, p1: tuple[float, float], p2: tuple[float, float], width_mm: float) -> None:
    seg = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_SEGMENT)
    seg.SetLayer(layer)
    seg.SetWidth(mm(width_mm))
    seg.SetStart(pcbnew.VECTOR2I(mm(p1[0]), mm(p1[1])))
    seg.SetEnd(pcbnew.VECTOR2I(mm(p2[0]), mm(p2[1])))
    board.Add(seg)


def add_arc(
    board: pcbnew.BOARD,
    layer: int,
    center: tuple[float, float],
    start: tuple[float, float],
    end: tuple[float, float],
    width_mm: float,
) -> None:
    arc = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_ARC)
    arc.SetLayer(layer)
    arc.SetWidth(mm(width_mm))
    arc.SetCenter(pcbnew.VECTOR2I(mm(center[0]), mm(center[1])))
    arc.SetStart(pcbnew.VECTOR2I(mm(start[0]), mm(start[1])))
    arc.SetEnd(pcbnew.VECTOR2I(mm(end[0]), mm(end[1])))
    board.Add(arc)


def add_board_outline(board: pcbnew.BOARD, width_mm: float, height_mm: float, radius_mm: float) -> None:
    r = min(radius_mm, width_mm / 2.0, height_mm / 2.0)
    layer = pcbnew.Edge_Cuts

    edges = [
        ((r, 0), (width_mm - r, 0)),
        ((width_mm, r), (width_mm, height_mm - r)),
        ((width_mm - r, height_mm), (r, height_mm)),
        ((0, height_mm - r), (0, r)),
    ]
    for p1, p2 in edges:
        add_segment(board, layer, p1, p2, EDGE_WIDTH_MM)

    if r > 0:
        corners = [
            ((width_mm - r, r), (width_mm - r, 0), (width_mm, r)),
            ((width_mm - r, height_mm - r), (width_mm, height_mm - r), (width_mm - r, height_mm)),
            ((r, height_mm - r), (r, height_mm), (0, height_mm - r)),
            ((r, r), (0, r), (r, 0)),
        ]
        for center, start, end in corners:
            add_arc(board, layer, center, start, end, EDGE_WIDTH_MM)


def add_polygon(
    board: pcbnew.BOARD,
    layer: int,
    outline: list[tuple[float, float]],
    holes: list[list[tuple[float, float]]] | None = None,
) -> None:
    poly_set = pcbnew.SHAPE_POLY_SET()
    poly_set.NewOutline()
    for x, y in outline:
        poly_set.Append(mm(x), mm(y))

    for hole in holes or []:
        hole_idx = poly_set.NewHole()
        for x, y in hole:
            poly_set.Append(mm(x), mm(y), -1, hole_idx)

    shape = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_POLY)
    shape.SetLayer(layer)
    shape.SetFilled(True)
    shape.SetWidth(0)
    shape.SetPolyShape(poly_set)
    board.Add(shape)


def add_text_label(
    board: pcbnew.BOARD,
    text: str,
    position_mm: tuple[float, float],
    size_mm: float,
    layer_name: str = "F.Cu",
    align: str = "center",
) -> None:
    justify_map = {
        "left": pcbnew.GR_TEXT_H_ALIGN_LEFT,
        "center": pcbnew.GR_TEXT_H_ALIGN_CENTER,
        "right": pcbnew.GR_TEXT_H_ALIGN_RIGHT,
    }
    justify = justify_map.get(align.lower(), pcbnew.GR_TEXT_H_ALIGN_CENTER)
    layers = (pcbnew.F_Cu, pcbnew.F_Mask) if layer_name == "F.Cu" else (pcbnew.F_SilkS,)

    for layer in layers:
        label = pcbnew.PCB_TEXT(board)
        label.SetText(text)
        label.SetLayer(layer)
        label.SetPosition(pcbnew.VECTOR2I(mm(position_mm[0]), mm(position_mm[1])))
        label.SetTextSize(pcbnew.VECTOR2I(mm(size_mm), mm(size_mm)))
        label.SetTextThickness(mm(size_mm * TEXT_THICKNESS_RATIO))
        label.SetHorizJustify(justify)
        label.SetVertJustify(pcbnew.GR_TEXT_V_ALIGN_CENTER)
        board.Add(label)


def circle_vertices(cx: float, cy: float, radius: float, segments: int = CIRCLE_SEGMENTS) -> list[tuple[float, float]]:
    return [
        (cx + radius * math.cos(2.0 * math.pi * i / segments), cy + radius * math.sin(2.0 * math.pi * i / segments))
        for i in range(segments)
    ]


def add_qr_code(board: pcbnew.BOARD, cfg: dict) -> None:
    cx, cy = map(float, cfg["position_mm"])
    size = float(cfg["size_mm"])
    ratio = float(cfg.get("circle_diameter_ratio", 0.84))
    matrix = segno.make(cfg["url"], error="M").matrix

    quiet_zone = 2
    pitch = size / (len(matrix) + 2 * quiet_zone)
    dot_radius = (pitch * ratio) / 2.0
    x0, y0 = cx - size / 2.0, cy - size / 2.0

    square = [(x0, y0), (x0 + size, y0), (x0 + size, y0 + size), (x0, y0 + size)]
    dots = [
        circle_vertices(x0 + (quiet_zone + c + 0.5) * pitch, y0 + (quiet_zone + r + 0.5) * pitch, dot_radius)
        for r, row in enumerate(matrix)
        for c, val in enumerate(row)
        if val
    ]

    if cfg.get("invert_gold", True):
        add_polygon(board, pcbnew.F_Cu, square, holes=dots)
        add_polygon(board, pcbnew.F_Mask, square)
    else:
        for dot in dots:
            add_polygon(board, pcbnew.F_Cu, dot)
            add_polygon(board, pcbnew.F_Mask, dot)

    if cfg.get("header"):
        header_size = max(1.8, size * 0.085)
        add_text_label(board, cfg["header"], (cx, y0 - header_size * 1.15), header_size, "F.Cu", "center")


def add_svg_logo(board: pcbnew.BOARD, cfg: dict) -> None:
    paths, _ = svg2paths(cfg["file"])
    rings: list[list[tuple[float, float]]] = []

    for path in paths:
        for subpath in path.continuous_subpaths():
            pts = []
            for seg in subpath:
                steps = 1 if isinstance(seg, Line) else CURVE_SEGMENTS
                pts.extend((seg.point(i / steps).real, seg.point(i / steps).imag) for i in range(steps))
            if len(pts) >= 3:
                rings.append(pts)

    if not rings:
        raise ValueError(f"No closed vector paths found in {cfg['file']}")

    xs = [x for ring in rings for x, _ in ring]
    ys = [y for ring in rings for _, y in ring]
    scale = float(cfg["width_mm"]) / (max(xs) - min(xs))
    src_cx, src_cy = (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0
    dst_cx, dst_cy = map(float, cfg["position_mm"])

    layers = (pcbnew.F_Cu, pcbnew.F_Mask) if cfg.get("layer", "F.Cu") == "F.Cu" else (pcbnew.F_SilkS,)
    for ring in rings:
        scaled = [(dst_cx + (x - src_cx) * scale, dst_cy + (y - src_cy) * scale) for x, y in ring]
        for layer in layers:
            add_polygon(board, layer, scaled)


def write_board_with_stackup(board: pcbnew.BOARD, pcb_path: Path, card_cfg: dict) -> None:
    thickness = float(card_cfg.get("thickness_mm", 0.8))
    board.GetDesignSettings().SetBoardThickness(mm(thickness))
    pcbnew.SaveBoard(str(pcb_path), board)

    dielectric = round(thickness - 0.07, 4)
    raw_mask = str(card_cfg.get("solder_mask", "black")).strip().lower()
    mask_color = MASK_COLORS.get(raw_mask, raw_mask)
    finish = card_cfg.get("surface_finish", "ENEPIG")

    stackup_block = (
        "\t\t(stackup\n"
        f'\t\t\t(layer "F.Mask" (type "Top Solder Mask") (color "{mask_color}") (thickness 0.01))\n'
        '\t\t\t(layer "F.Cu" (type "copper") (thickness 0.035))\n'
        f'\t\t\t(layer "dielectric 1" (type "core") (thickness {dielectric}) (material "FR4"))\n'
        '\t\t\t(layer "B.Cu" (type "copper") (thickness 0.035))\n'
        f'\t\t\t(layer "B.Mask" (type "Bottom Solder Mask") (color "{mask_color}") (thickness 0.01))\n'
        f'\t\t\t(copper_finish "{finish}")\n'
        "\t\t)"
    )
    pcb_text = pcb_path.read_text(encoding="utf-8")
    pcb_path.write_text(pcb_text.replace("\t(setup\n", f"\t(setup\n{stackup_block}\n", 1), encoding="utf-8")


def style_svg_dom(svg_path: Path, width_mm: float, height_mm: float, radius_mm: float) -> None:
    ET.register_namespace("", SVG_NS)
    tree = ET.parse(svg_path)
    root = tree.getroot()

    root.attrib.clear()
    root.set("width", f"{width_mm}mm")
    root.set("height", f"{height_mm}mm")
    root.set("viewBox", f"0 0 {width_mm} {height_mm}")

    for elem in root.iter():
        for attr in ("fill", "stroke"):
            val = elem.get(attr, "").upper()
            if val in COPPER_HEX:
                elem.set(attr, GOLD_HEX)
        style = elem.get("style", "")
        if style:
            for hex_code in COPPER_HEX:
                style = style.replace(hex_code, GOLD_HEX).replace(hex_code.lower(), GOLD_HEX)
            elem.set("style", style)

    bg = ET.Element(
        f"{{{SVG_NS}}}rect",
        {
            "width": str(width_mm),
            "height": str(height_mm),
            "rx": str(radius_mm),
            "ry": str(radius_mm),
            "fill": CARD_BG_HEX,
        },
    )
    root.insert(0, bg)
    tree.write(svg_path, encoding="utf-8", xml_declaration=True)


def verify_gerber_dimensions(gerber_dir: Path, name: str, expected_w: float, expected_h: float) -> None:
    job_file = gerber_dir / f"{name}-job.gbrjob"
    job = json.loads(job_file.read_text(encoding="utf-8"))
    size = job["GeneralSpecs"]["Size"]
    actual_w, actual_h = float(size["X"]), float(size["Y"])
    tol = EDGE_WIDTH_MM + 0.01
    if not (math.isclose(actual_w, expected_w, abs_tol=tol) and math.isclose(actual_h, expected_h, abs_tol=tol)):
        raise ValueError(f"Gerber size mismatch: expected {expected_w}x{expected_h} mm, got {actual_w}x{actual_h} mm")


def export_all(pcb_path: Path, name: str, width_mm: float, height_mm: float, radius_mm: float) -> None:
    cli = find_kicad_cli()
    gerber_dir = Path("gerbers")
    gerber_dir.mkdir(exist_ok=True)

    subprocess.run(
        [
            cli, "pcb", "export", "gerbers",
            "-o", f"{gerber_dir}/",
            "--layers", "F.Cu,B.Cu,F.Mask,B.Mask,F.SilkS,B.SilkS,Edge.Cuts",
            str(pcb_path),
        ],
        check=True,
    )
    subprocess.run([cli, "pcb", "export", "drill", "-o", f"{gerber_dir}/", str(pcb_path)], check=True)

    verify_gerber_dimensions(gerber_dir, name, width_mm, height_mm)

    with zipfile.ZipFile(f"{name}.zip", "w", zipfile.ZIP_DEFLATED) as zf:
        for file in sorted(gerber_dir.iterdir()):
            zf.write(file, arcname=file.name)

    svg_path = Path(f"{name}.svg")
    subprocess.run(
        [
            cli, "pcb", "export", "svg",
            "-o", str(svg_path),
            "--layers", "F.Cu,F.SilkS",
            "--exclude-drawing-sheet",
            "--page-size-mode", "0",
            str(pcb_path),
        ],
        check=True,
    )
    style_svg_dom(svg_path, width_mm, height_mm, radius_mm)

    subprocess.run(
        [
            cli, "pcb", "render",
            "-o", f"{name}.png",
            "-w", "1920", "-h", "1440",
            "--side", "top",
            "--background", "opaque",
            "--quality", "high",
            "--floor", "--perspective",
            "--rotate", "320,0,25",
            str(pcb_path),
        ],
        check=True,
    )


def build(yaml_path: Path) -> None:
    cfg = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    card = cfg["card"]
    name = card.get("name", "hypercard")
    width_mm = float(card["width_mm"])
    height_mm = float(card["height_mm"])
    radius_mm = float(card.get("corner_radius_mm", 3.0))
    pcb_path = Path(card.get("output_pcb", f"{name}.kicad_pcb"))

    board = pcbnew.BOARD()
    add_board_outline(board, width_mm, height_mm, radius_mm)

    for qr in cfg.get("qr_codes", []):
        add_qr_code(board, qr)

    for logo in cfg.get("svg_logos", []):
        add_svg_logo(board, logo)

    for lbl in cfg.get("text_labels", []):
        add_text_label(
            board=board,
            text=lbl["text"],
            position_mm=tuple(lbl["position_mm"]),
            size_mm=float(lbl.get("size_mm", 1.8)),
            layer_name=lbl.get("layer", "F.Cu"),
            align=lbl.get("align", "center"),
        )

    write_board_with_stackup(board, pcb_path, card)
    export_all(pcb_path, name, width_mm, height_mm, radius_mm)


if __name__ == "__main__":
    build(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("hypercard.yaml"))
