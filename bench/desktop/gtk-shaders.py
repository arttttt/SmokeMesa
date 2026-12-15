#!/usr/bin/env python3
"""Replay GTK GLES captures on a Wayland display, in command-line order."""

import ctypes as c
import json
import re
import resource
import sys
import time
from pathlib import Path

egl = c.CDLL("libEGL.so.1")
gl = c.CDLL("libGLESv2.so.2")
pointer = c.c_void_p
uint = c.c_uint


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def context():
    # EGL_PLATFORM_WAYLAND_KHR, ES 3, no default framebuffer.
    egl.eglGetPlatformDisplay.restype = pointer
    egl.eglCreateContext.restype = pointer
    display = pointer(egl.eglGetPlatformDisplay(0x31D8, None, None))
    require(display and egl.eglInitialize(display, None, None), "Wayland EGL")
    attrs = (c.c_int * 3)(0x3098, 3, 0x3038)
    ctx = pointer(egl.eglCreateContext(display, None, None, attrs))
    require(ctx and egl.eglMakeCurrent(display, None, None, ctx), "GLES context")
    gl.glGetString.restype = c.c_char_p
    renderer = gl.glGetString(0x1F01).decode()
    version = gl.glGetString(0x1F02).decode()
    require("OpenGL ES 3.2" in version, version)
    require(
        renderer.lower() not in ("softpipe", "swrast")
        and "llvmpipe" not in renderer.lower(),
        renderer,
    )
    print(json.dumps({"renderer": renderer, "version": version}))
    return display, ctx


def target():
    # Use a small offscreen draw to exercise first-use variant selection.
    fb, rb, ubo, tex = uint(), uint(), uint(), uint()
    gl.glGenFramebuffers(1, c.byref(fb))
    gl.glBindFramebuffer(0x8D40, fb)
    gl.glGenRenderbuffers(1, c.byref(rb))
    gl.glBindRenderbuffer(0x8D41, rb)
    gl.glRenderbufferStorage(0x8D41, 0x8058, 16, 16)
    gl.glFramebufferRenderbuffer(0x8D40, 0x8CE0, 0x8D41, rb)
    require(gl.glCheckFramebufferStatus(0x8D40) == 0x8CD5, "incomplete framebuffer")
    gl.glViewport(0, 0, 16, 16)
    gl.glGenBuffers(1, c.byref(ubo))
    gl.glBindBuffer(0x8A11, ubo)
    gl.glBufferData(0x8A11, 256, (c.c_float * 64)(*([1.0] * 64)), 0x88E4)
    gl.glBindBufferBase(0x8A11, 0, ubo)
    gl.glGenTextures(1, c.byref(tex))
    gl.glBindTexture(0x0DE1, tex)
    gl.glTexImage2D(0x0DE1, 0, 0x8058, 1, 1, 0, 0x1908, 0x1401, c.byref(uint(-1)))
    require(not gl.glGetError(), "framebuffer setup")


def capture(path):
    # Mesa adds one newline per stage in src/mesa/main/shaderapi.c.
    src = path.read_bytes()
    m = re.fullmatch(
        rb"\[require\]\n[^\[]*\[vertex shader\]\n(.*?)\n"
        rb"\[fragment shader\]\n(.*)\n",
        src,
        re.DOTALL,
    )
    require(m, f"expected one VS and one FS in {path}")
    vs, fs = m.groups()
    for stage in (vs, fs):
        require(stage.startswith(b"#version 320 es\n") and b"\0" not in stage, path)
    require(
        b"#define GSK_VERTEX_SHADER" in vs and b"#define GSK_FRAGMENT_SHADER" in fs,
        path,
    )
    bindings = re.findall(rb"^IN\((\d+)\)\s+\w+\s+(\w+);", vs, re.MULTILINE)
    require(bindings, f"missing GSK attributes in {path}")
    return path.name, vs, fs, bindings


def check(obj, what, key):
    ok = c.c_int()
    getattr(gl, "glGet" + what + "iv")(obj, key, c.byref(ok))
    if not ok.value:
        log = c.create_string_buffer(4096)
        getattr(gl, "glGet" + what + "InfoLog")(obj, len(log), None, log)
        raise RuntimeError(log.value.decode(errors="replace"))


def compile_stage(kind, src):
    shader = gl.glCreateShader(kind)
    gl.glShaderSource(shader, 1, c.byref(c.c_char_p(src)), None)
    gl.glCompileShader(shader)
    check(shader, "Shader", 0x8B81)
    return shader


def stamp():
    return time.monotonic_ns(), time.thread_time_ns()


def replay(name, vs, fs, bindings):
    times = [stamp()]
    vertex = compile_stage(0x8B31, vs)
    times.append(stamp())
    fragment = compile_stage(0x8B30, fs)
    times.append(stamp())
    program = gl.glCreateProgram()
    for shader in (vertex, fragment):
        gl.glAttachShader(program, shader)
    for index, attr in bindings:
        gl.glBindAttribLocation(program, int(index), attr)
    gl.glLinkProgram(program)
    check(program, "Program", 0x8B82)
    times.append(stamp())
    for shader in (vertex, fragment):
        gl.glDetachShader(program, shader)
        gl.glDeleteShader(shader)
    gl.glUseProgram(program)
    for index, attr in bindings:
        location = gl.glGetAttribLocation(program, attr)
        require(location in (-1, int(index)), "unexpected attribute location")
        gl.glVertexAttrib4fv(int(index), (c.c_float * 4)(0, 0, 1, 1))
    for unit, key in [(0, b"GSK_TEXTURE0"), (3, b"GSK_TEXTURE1")]:
        gl.glUniform1i(gl.glGetUniformLocation(program, key), unit)
    gl.glDrawArraysInstanced(4, 0, 6, 1)
    gl.glFinish()
    times.append(stamp())
    error = gl.glGetError()
    require(not error, f"{name} GL error {error:#x}")
    gl.glDeleteProgram(program)
    result = {"program": name, "bounds_ns": [t[0] for t in times]}
    for key, start, end in zip(("vs", "fs", "link", "draw"), times, times[1:]):
        result[key] = [round((b - a) / 1e6, 4) for a, b in zip(start, end)]
    result["compile_ms"] = [round((b - a) / 1e6, 4) for a, b in zip(times[0], times[3])]
    result["rss_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    if not sys.argv[1:]:
        sys.exit("usage: gtk-shaders.py PROGRAM.shader_test [...]")
    programs = [capture(Path(path)) for path in sys.argv[1:]]
    display, ctx = context()
    try:
        target()
        for program in programs:
            replay(*program)
    finally:
        egl.eglMakeCurrent(display, None, None, None)
        egl.eglDestroyContext(display, ctx)
        egl.eglTerminate(display)
