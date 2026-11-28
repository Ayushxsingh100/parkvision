"""Render the routed SKY130 layout to PNG with KLayout (batch mode).

Shows only the routing layers, each in its own colour, so the structure is
readable: metal 1 (inside cells and short hops) in blue, metal 2 (vertical
routing) in red, metal 3 (horizontal routing) in green. Add -rd power=1 to
overlay the metal 4/5 power grid.

    klayout -zz -r silicon/layout/render_gds.py -rd gds=<file.gds> -rd out=<png> [-rd size=1600]
            [-rd box=x1,y1,x2,y2 (microns, close-up)] [-rd detail=1 (diffusion, poly, li1)]
"""
import pya  # provided by KLayout

gds = globals().get("gds")
out = globals().get("out")
size = int(globals().get("size", "1600"))

# (layer/datatype, colour, dither pattern index: 0 solid, 1 hollow, 2+ stipples)
LAYERS = [
    ("68/20", 0x2F5FA8, 0),   # met1 (inside cells and short hops)
    ("69/20", 0xD2423A, 0),   # met2 (vertical signal routing)
    ("70/20", 0x2E9E6A, 0),   # met3 (horizontal signal routing)
]
if globals().get("power", "0") == "1":
    LAYERS += [("71/20", 0xF2C230, 1), ("72/20", 0xF2C230, 1)]   # met4/met5 power grid

view = pya.LayoutView()
view.set_config("background-color", "#14171A")
view.set_config("grid-visible", "false")
view.set_config("text-visible", "false")
view.load_layout(gds, False)
view.clear_layers()
for src, colour, dither in LAYERS:
    lp = pya.LayerPropertiesNode()
    lp.source = src
    lp.fill_color = colour
    lp.frame_color = colour
    lp.dither_pattern = dither
    lp.transparent = False
    lp.width = 1
    view.insert_layer(view.end_layers(), lp)
if globals().get("detail", "0") == "1":     # show transistor-level layers too
    LAYERS[:0] = [("65/20", 0x3A3F44, 0), ("66/20", 0x8E6CC9, 0), ("67/20", 0x6B7280, 0)]  # diff, poly, li1
    view.clear_layers()
    for src, colour, dither in LAYERS:
        lp = pya.LayerPropertiesNode()
        lp.source, lp.fill_color, lp.frame_color, lp.dither_pattern = src, colour, colour, dither
        lp.transparent = False
        view.insert_layer(view.end_layers(), lp)
view.max_hier()
box = globals().get("box")          # "x1,y1,x2,y2" in microns
if box:
    x1, y1, x2, y2 = [float(v) for v in box.split(",")]
    view.zoom_box(pya.DBox(x1, y1, x2, y2))
else:
    view.zoom_fit()
view.save_image_with_options(out, size, size, 0, 0, 0, pya.DBox(), False)
print("wrote", out)
