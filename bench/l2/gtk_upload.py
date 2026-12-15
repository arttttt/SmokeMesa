#!/usr/bin/env python3
"""Measure fresh and cached GTK memory textures on an existing Wayland display."""

import ctypes as c
import os
import statistics
import time

if not __debug__ or os.geteuid() == 0:
    raise SystemExit("Run in the unprivileged Wayland session with assertions enabled")
os.environ["GSK_RENDERER"] = "ngl"
lib = c.CDLL("libgtk-4.so.1")
ptr = c.c_void_p
size = c.c_size_t
integer = c.c_int


def bind(name, result, *args):
    func = getattr(lib, name)
    func.argtypes = args
    func.restype = result
    return func


class Rect(c.Structure):
    _fields_ = [(k, c.c_float) for k in ("x", "y", "width", "height")]


init = bind("gtk_init_check", integer)
display = bind("gdk_display_get_default", ptr)
toplevel = bind("gdk_surface_new_toplevel", ptr, ptr)
new_renderer = bind("gsk_renderer_new_for_surface", ptr, ptr)
type_name = bind("g_type_name_from_instance", c.c_char_p, ptr)
new_bytes = bind("g_bytes_new", ptr, ptr, size)
unref_bytes = bind("g_bytes_unref", None, ptr)
texture = bind("gdk_memory_texture_new", ptr, integer, integer, integer, ptr, size)
leaf = bind("gsk_texture_node_new", ptr, ptr, ptr)
container = bind("gsk_container_node_new", ptr, ptr, integer)
render = bind("gsk_renderer_render_texture", ptr, ptr, ptr, ptr)
download = bind("gdk_texture_download", None, ptr, ptr, size)
unref = bind("g_object_unref", None, ptr)
unref_node = bind("gsk_render_node_unref", None, ptr)
destroy = bind("gdk_surface_destroy", None, ptr)
unrealize = bind("gsk_renderer_unrealize", None, ptr)
clock = time.perf_counter_ns


def image(side, fmt, pad, color, offset):
    # GDK_MEMORY_B8G8R8A8_PREMULTIPLIED, R8G8B8A8_PREMULTIPLIED, R8G8B8.
    r, g, b = color
    pixel = {0: bytes((b, g, r, 255)), 2: bytes((r, g, b, 255)), 7: bytes(color)}[fmt]
    row = pixel * side + b"\x7e" * pad
    data = new_bytes(row * side, len(row) * side)
    source = texture(side, side, fmt, data, len(row))
    unref_bytes(data)
    node = leaf(source, c.byref(Rect(*offset, side, side)))
    unref(source)
    return node


def run(renderer, fmt, side, pad, cached):
    width = 512
    buf = c.create_string_buffer(width * width * 4)
    rect = Rect(0, 0, width, width)
    black = bytes((0, 0, 0, 255)) * width * width
    bg = image(width, 2, 0, (0, 0, 0), (0, 0))
    offset = (64, 128) if side < width else (0, 0)
    times = []
    node = None
    for frame in range(15):
        if not cached or node is None:
            color = (frame * 13 + 19, 183 - frame * 9, 41 + frame * 11)
            layer = image(side, fmt, pad, color, offset)
            node = container((ptr * 2)(bg, layer), 2) if side < width else layer
            if layer != node:
                unref_node(layer)
        start = clock()
        out = render(renderer, node, c.byref(rect))
        submitted = clock()
        assert out
        download(out, buf, width * 4)
        end = clock()
        unref(out)
        if not cached:
            unref_node(node)
            node = None
        row = bytes((*color[::-1], 255)) * side
        expected = bytearray(black)
        for y in range(offset[1], offset[1] + side):
            idx = (y * width + offset[0]) * 4
            expected[idx:idx + len(row)] = row
        assert buf.raw == expected, (fmt, side, frame, buf.raw[:4], expected[:4])
        if frame >= 3:
            times.append((submitted - start, end - submitted, end - start))
    if node:
        unref_node(node)
    unref_node(bg)
    print(fmt, side, pad, "cached" if cached else "fresh",
          *(round(statistics.median(col) / 1e6, 3) for col in zip(*times)))


assert init()
surface = toplevel(display())
renderer = new_renderer(surface)
assert renderer
try:
    name = type_name(renderer)
    print("renderer", name)
    assert b"GLRenderer" in name, name
    for fmt in (2, 0, 7):
        for side, pad in ((512, 0), (512, 64), (128, 64)):
            for cached in (True, False):
                run(renderer, fmt, side, pad, cached)
finally:
    unrealize(renderer)
    unref(renderer)
    destroy(surface)
