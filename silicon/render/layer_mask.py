import pya
gds = globals()["gds"]; out = globals()["out"]; size = int(globals().get("size", "2000")); src = globals()["src"]; w = int(globals().get("w", size)); h = int(globals().get("h", size)); bx = [float(v) for v in globals().get("box", "0,0,530.98,530.98").split(",")]
view = pya.LayoutView()
view.set_config("background-color", "#000000")
view.set_config("grid-visible", "false"); view.set_config("text-visible", "false")
view.load_layout(gds, False)
view.clear_layers()
lp = pya.LayerPropertiesNode(); lp.source = src; lp.fill_color = 0xFFFFFF; lp.frame_color = 0xFFFFFF; lp.dither_pattern = 0; lp.transparent = False; lp.width = 1
view.insert_layer(view.end_layers(), lp)
view.max_hier()
view.zoom_box(pya.DBox(*bx))
view.save_image_with_options(out, w, h, 0, 0, 0, pya.DBox(), False)
