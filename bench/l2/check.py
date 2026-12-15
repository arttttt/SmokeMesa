#!/usr/bin/env python3
"""Exercise the GK20A memory paths via EGLDevice, GLES and PRIME on armhf."""

import argparse
import fcntl
import hashlib
import mmap
import os
import select
import struct
import subprocess
import sys
import time
from contextlib import contextmanager
from ctypes import (
    CDLL,
    CFUNCTYPE,
    byref,
    c_char_p,
    c_float,
    c_int,
    c_ubyte,
    c_uint,
    c_uint64,
    c_void_p,
    create_string_buffer,
    memset,
    sizeof,
    string_at,
)
from pathlib import Path


def node(driver):
    for dev in Path("/sys/class/drm").glob("renderD*"):
        if (dev / "device/driver").resolve().name == driver:
            return "/dev/dri/" + dev.name
    raise RuntimeError(f"No {driver} render node")


if not __debug__ or sizeof(c_void_p) != 4 or os.geteuid() == 0:
    raise SystemExit("Run with normal Python 3 as an unprivileged armhf render user")
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument(
    "case",
    choices=[
        "mesh",
        "uploads",
        "staging",
        "compose",
        "updates",
        "prime",
        "prime-reclaim",
        "prime-resume",
        "export",
        "busy-export",
        "pressure",
        "attachments",
        "concurrent",
        "shared",
        "shared-reclaim",
    ],
)
args = parser.parse_args()
e = CDLL("libEGL.so.1")
g = CDLL("libGLESv2.so.2")
v = c_void_p
i = c_int
u = c_uint
e.eglGetProcAddress.restype = v


def ext(name, r, *args):
    ptr = e.eglGetProcAddress(name.encode())
    if not ptr:
        raise RuntimeError(name)
    return CFUNCTYPE(r, *args)(ptr)


dev = (v * 16)()
count = i()
assert ext("eglQueryDevicesEXT", u, i, v, v)(16, dev, byref(count))
query = ext("eglQueryDeviceStringEXT", c_char_p, v, i)
d = next(d for d in dev[: count.value] if query(d, 0x3377) == node("nouveau").encode())
d = v(ext("eglGetPlatformDisplayEXT", v, i, v, v)(0x313F, d, None))
assert e.eglInitialize(d, None, None) and e.eglBindAPI(0x30A0)
config = v()


def attrib(*args):
    return (i * (len(args) + 1))(*args, 0x3038)


assert (
    e.eglChooseConfig(
        d,
        attrib(0x3040, 4, 0x3033, 1, 0x3024, 8, 0x3023, 8, 0x3022, 8, 0x3021, 8),
        byref(config),
        1,
        byref(count),
    )
    and count.value == 1
)
e.eglCreateContext.restype = v
e.eglCreatePbufferSurface.restype = v
ctx = v(e.eglCreateContext(d, config, None, attrib(0x3098, 3)))
surf = v(e.eglCreatePbufferSurface(d, config, attrib(0x3057, 16, 0x3056, 16)))
assert ctx and surf and e.eglMakeCurrent(d, surf, surf, ctx)
g.glGetString.restype = c_char_p
assert g.glGetString(0x1F01) == b"NVEA"
print(g.glGetString(0x1F01), g.glGetString(0x1F02))


def pipeline(vs, fs):
    prog = g.glCreateProgram()
    for kind, src in [(0x8B31, vs), (0x8B30, fs)]:
        sh = g.glCreateShader(kind)
        g.glShaderSource(sh, 1, byref(c_char_p(src)), None)
        g.glCompileShader(sh)
        ok = i()
        g.glGetShaderiv(sh, 0x8B81, byref(ok))
        assert ok.value
        g.glAttachShader(prog, sh)
        g.glDeleteShader(sh)
    g.glBindAttribLocation(prog, 0, b"p")
    g.glLinkProgram(prog)
    g.glGetProgramiv(prog, 0x8B82, byref(ok))
    assert ok.value
    g.glUseProgram(prog)
    return prog


w, h = 1536, 2048
R = 0x1908
B = 0x1401
T = 0x0DE1
F = 0x8D40
quad = u()
g.glGenBuffers(1, byref(quad))
g.glBindBuffer(0x8892, quad)
g.glBufferData(
    0x8892, 48, struct.pack("12f", -1, -1, 1, -1, -1, 1, -1, 1, 1, -1, 1, 1), 0x88E4
)
g.glVertexAttribPointer(0, 2, 0x1406, 0, 0, None)
g.glEnableVertexAttribArray(0)


def target(bits):
    a = u()
    b = u()
    g.glGenTextures(1, byref(a))
    g.glBindTexture(T, a)
    fmt, ty = (R, B) if bits == 32 else (0x1907, 0x8363)
    g.glTexImage2D(T, 0, fmt, w, h, 0, fmt, ty, None)
    g.glGenFramebuffers(1, byref(b))
    g.glBindFramebuffer(F, b)
    g.glFramebufferTexture2D(F, 0x8CE0, T, a, 0)
    assert g.glCheckFramebufferStatus(F) == 0x8CD5
    g.glViewport(0, 0, w, h)
    val = i()
    g.glGetIntegerv(0xD52, byref(val))
    assert val.value == (8 if bits == 32 else 5), val.value
    g.glGetIntegerv(0xD55, byref(val))
    assert val.value == (8 if bits == 32 else 0), val.value
    g.glClearColor(*map(c_float, (0, 0, 0, 1)))
    g.glClear(0x4000)
    g.glDisable(0xBD0)
    return a, b


def delete(a, b):
    g.glDeleteFramebuffers(1, byref(b))
    g.glDeleteTextures(1, byref(a))


eglimg = ext("eglCreateImageKHR", v, v, v, u, v, v)
drop = ext("eglDestroyImageKHR", u, v, v)
bind = ext("glEGLImageTargetTexture2DOES", None, u, v)


def display_buffer():
    # DRM_IOCTL_TEGRA_GEM_CREATE on the display GPU followed by PRIME_HANDLE_TO_FD.
    with open(node("drm"), "r+b", buffering=0) as card:
        raw = fcntl.ioctl(card, 0xC0106440, struct.pack("QII", w * h * 4, 0, 0))
        handle = struct.unpack("QII", raw)[2]
        return struct.unpack(
            "IIi",
            fcntl.ioctl(
                card,
                0xC00C642D,
                struct.pack("IIi", handle, os.O_CLOEXEC | os.O_RDWR, -1),
            ),
        )[2]


def bind_image(image):
    t = u()
    f = u()
    g.glGenTextures(1, byref(t))
    g.glBindTexture(T, t)
    bind(T, image)
    assert not g.glGetError()
    g.glGenFramebuffers(1, byref(f))
    g.glBindFramebuffer(F, f)
    g.glFramebufferTexture2D(F, 0x8CE0, T, t, 0)
    assert g.glCheckFramebufferStatus(F) == 0x8CD5
    return t, f


def verify(color, tag):
    buf = create_string_buffer(w * h * 4)
    g.glReadPixels(0, 0, w, h, R, B, buf)
    assert not g.glGetError()
    assert buf.raw == bytes(color) * (w * h), tag


def fill(color):
    g.glClearColor(*map(c_float, (x / 255 for x in color)))
    g.glClear(0x4000)
    g.glFinish()
    assert not g.glGetError()


def pressure():
    # Sixteen live RGBA images occupy 192 MiB. The caller sets TTM's limit to 128 MiB.
    images = []
    for n in range(16):
        a, b = target(32)
        color = (n * 13 + 1, 255 - n * 9, 64 + n, 255)
        fill(color)
        images.append((a, b, color))
    for a, b, color in images:
        g.glBindFramebuffer(F, b)
        verify(color, color)
    for a, b, color in images:
        delete(a, b)
    print("pressure OK", len(images) * w * h, "pixels")


@contextmanager
def peer(fd=-1):
    cmd = [
        sys.executable,
        "-B",
        "-u",
        str(Path(__file__).with_name("peer.py")),
        str(w * h * 4),
        str(fd),
    ]
    with subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        pass_fds=(fd,) if fd >= 0 else (),
    ) as proc:

        def receive(token):
            msg = proc.stdout.readline().strip()
            assert msg.startswith(token + " "), (token, msg)
            print(msg)

        def send(msg):
            print(msg, file=proc.stdin, flush=True)

        try:
            receive("ready")
            yield send, receive
            proc.stdin.close()
            assert proc.wait(timeout=5) == 0
        finally:
            if proc.poll() is None:
                proc.kill()


def overdraw():
    g.glDisable(0xBD0)
    g.glEnable(0xBE2)
    g.glBlendFunc(1, 1)
    return pipeline(
        b"attribute vec2 p; void main(){gl_Position=vec4(p,0.,1.);}",
        b"precision highp float; void main(){gl_FragColor=vec4(1./255.,0.,0.,0.);}",
    )


def concurrent():
    # Keep the second DRM client alive until after the next GPU write.
    with peer() as (send, receive):
        a, b = target(32)
        program = overdraw()
        g.glFenceSync.restype = v
        g.glClientWaitSync.argtypes = [v, u, c_uint64]
        g.glDrawArrays(4, 0, 6)
        g.glFinish()
        g.glClear(0x4000)
        g.glDrawArraysInstanced(4, 0, 6, 96)
        fence = v(g.glFenceSync(0x9117, 0))
        assert fence and not g.glGetError()
        g.glFlush()
        start = time.monotonic_ns()
        send("go")
        receive("allocated")
        status = g.glClientWaitSync(fence, 0, 0)
        assert status in (0x911B, 0x911A, 0x911C), hex(status)
        print(
            "submit",
            start,
            "after first allocation",
            time.monotonic_ns(),
            "pending",
            status == 0x911B,
        )
        assert g.glClientWaitSync(fence, 0, 3_000_000_000) in (0x911A, 0x911C)
        print("observed completion", time.monotonic_ns())
        g.glDeleteSync(fence)
        receive("resident")
        verify((96, 0, 0, 255), "in flight")
        g.glDrawArrays(4, 0, 6)
        verify((97, 0, 0, 255), "next draw")
        send("done")
        g.glDeleteProgram(program)
        delete(a, b)
        assert status == 0x911B, "no overlap, rerun"
        print("concurrent OK", w * h * 2, "pixels")


def shared(reclaim=False):
    import cpu_prep as gem

    size = w * h * 4
    for domain in (gem.GART, gem.GART | gem.COHERENT):
        with open(gem.render_node(), "r+b", buffering=0) as owner:
            handle, mapping = gem.allocate(owner, domain, size)
            mapping.close()
            req = struct.pack("IIi", handle, os.O_CLOEXEC | os.O_RDWR, -1)
            fd = struct.unpack("IIi", fcntl.ioctl(owner, 0xC00C642D, req))[2]
            try:
                image = eglimg(
                    d,
                    None,
                    0x3270,
                    None,
                    attrib(
                        0x3057,
                        w,
                        0x3056,
                        h,
                        0x3271,
                        0x34324241,
                        0x3272,
                        fd,
                        0x3273,
                        0,
                        0x3274,
                        w * 4,
                        0x3443,
                        0,
                        0x3444,
                        0,
                    ),
                )
                assert image, hex(e.eglGetError())
                a, b = bind_image(image)
                g.glViewport(0, 0, w, h)
                fill((0, 0, 0, 255))
                program = overdraw()
                pixels = create_string_buffer(size)
                with peer(fd) as (send, receive):
                    for step in range(4):
                        g.glEnable(0x0C11)
                        g.glScissor(0, h // 2, w, h // 2)
                        g.glDrawArraysInstanced(4, 0, 6, 24)
                        g.glDisable(0x0C11)
                        g.glFlush()
                        red = (step + 1) * 24
                        send(f"{red} {step}")
                        receive("checked")
                        if reclaim and step == 1:
                            # Keep all three VMAs (owner, EGL, CPU peer)
                            # across reclaim and the following GPU submission.
                            with peer() as (start, wait):
                                start("go")
                                wait("allocated")
                                wait("resident")
                                start("done")
                        g.glReadPixels(0, 0, w, h, R, B, pixels)
                        assert not g.glGetError()
                        expected = bytes((0, 0, step + 1, 255)) * (size // 8) + bytes(
                            (red, 0, 0, 255)
                        ) * (size // 8)
                        assert pixels.raw == expected, (domain, step)
                g.glDeleteProgram(program)
                delete(a, b)
                assert drop(d, image)
                print("shared OK", hex(domain), 4 * w * h, "pixels")
            finally:
                os.close(fd)


def attachments():
    "Two independent DRM clients share a TTM budget. No scanout or export."
    from resource import RUSAGE_SELF, getrusage

    import cpu_prep as gem

    size = 1024
    rb = 0x8D41
    with open(gem.render_node(), "r+b", buffering=0) as client:
        # Check the effective kind returned by the kernel for Mesa's requested
        # 1x and 4x layouts. Keep these probes independent of the GL objects.
        with open(gem.render_node(), "r+b", buffering=0) as query_fd:
            for kind in (0xFE, 0xDF, 0x17, 0x19, 0x51, 0x53):
                req = gem.LAYOUT.pack(
                    0, gem.GART | gem.COHERENT, 1 << 20, 0, 0, 0, kind << 8, 0, 4096
                )
                info = gem.LAYOUT.unpack(fcntl.ioctl(query_fd, gem.GEM_NEW, req))
                print("kind", hex(kind), "->", hex((info[6] >> 8) & 255))
        linear = []
        for domain in (gem.GART, gem.GART | gem.COHERENT):
            pattern = bytes((index * 37 + domain) & 255 for index in range(256)) * (
                1 << 14
            )
            handle, mapping = gem.allocate(client, domain, len(pattern))
            fcntl.ioctl(client, gem.CPU_PREP, struct.pack("=II", handle, gem.WRITE))
            mapping[:] = pattern
            fcntl.ioctl(client, gem.CPU_FINI, struct.pack("=I", handle))
            linear.append((handle, mapping, pattern))

        program = pipeline(
            b"attribute vec2 p; void main(){gl_Position=vec4(p,0.,1.);}",
            b"precision mediump float; void main(){gl_FragColor=vec4(1.);}",
        )
        g.glFenceSync.restype = v
        g.glClientWaitSync.argtypes = [v, u, c_uint64]
        frames = []
        g.glDisable(0xBD0)
        g.glViewport(0, 0, size, size)
        # Allocate 16 MiB at 1x and 192 MiB at 4x before reading any of them.
        for index, samples in enumerate([0, 0] + [4] * 6):
            frame = u()
            buffers = (u * 2)()
            g.glGenFramebuffers(1, byref(frame))
            g.glBindFramebuffer(F, frame)
            g.glGenRenderbuffers(2, buffers)
            for obj, fmt, attachment in (
                (buffers[0], 0x8058, 0x8CE0),
                (buffers[1], 0x88F0, 0x821A),
            ):
                g.glBindRenderbuffer(rb, obj)
                g.glRenderbufferStorageMultisample(rb, samples, fmt, size, size)
                g.glFramebufferRenderbuffer(F, attachment, rb, obj)
            assert g.glCheckFramebufferStatus(F) == 0x8CD5, hex(g.glGetError())
            actual = i()
            g.glGetIntegerv(0x80A9, byref(actual))
            assert actual.value == samples, (actual.value, samples)
            g.glClearColor(*map(c_float, (0, 0, (index + 1) / 255, 1)))
            g.glClearDepthf(c_float(0.25))
            g.glClearStencil(0)
            g.glClear(0x4500)
            g.glEnable(0x0C11)
            g.glScissor(size // 2, 0, size // 2, size)
            g.glClearDepthf(c_float(0.75))
            g.glClear(0x0100)
            g.glScissor(0, size // 2, size, size // 2)
            g.glClearStencil(index + 1)
            g.glClear(0x0400)
            g.glDisable(0x0C11)
            fence = v(g.glFenceSync(0x9117, 0))
            assert fence and not g.glGetError()
            g.glFlush()
            frames.append((frame, buffers, fence))

        # A mapped BO can fault back into RAM without a GPU submission.
        # Inspect the bytes on the very first touch and again after CPU_PREP.
        for handle, mapping, pattern in linear:
            count = getrusage(RUSAGE_SELF).ru_minflt
            for offset in range(0, len(pattern), 4096):
                assert mapping[offset] == pattern[offset], offset
            print(
                "linear",
                hex(pattern[0]),
                "minor faults",
                getrusage(RUSAGE_SELF).ru_minflt - count,
            )
            assert mapping[:] == pattern
            fcntl.ioctl(client, gem.CPU_PREP, struct.pack("=II", handle, 0))
            assert mapping[:] == pattern
            fcntl.ioctl(client, gem.CPU_FINI, struct.pack("=I", handle))
            mapping.close()

    tex, resolve = target(32)
    g.glViewport(0, 0, size, size)
    pixels = create_string_buffer(size * size * 4)
    for index, (frame, buffers, fence) in enumerate(frames):
        wait = g.glClientWaitSync(fence, 0, 2_000_000_000)
        assert wait in (0x911A, 0x911C), hex(wait)
        g.glDeleteSync(fence)
        g.glBindFramebuffer(F, frame)
        # Red is selected by depth, green by stencil. Blue identifies the frame.
        g.glEnable(0x0B71)
        g.glDepthFunc(0x0201)
        g.glColorMask(1, 0, 0, 0)
        g.glDrawArrays(4, 0, 6)
        g.glDisable(0x0B71)
        g.glEnable(0x0B90)
        g.glStencilFunc(0x0202, index + 1, 255)
        g.glColorMask(0, 1, 0, 0)
        g.glDrawArrays(4, 0, 6)
        g.glDisable(0x0B90)
        g.glColorMask(1, 1, 1, 1)
        g.glBindFramebuffer(0x8CA9, resolve)
        g.glBlitFramebuffer(0, 0, size, size, 0, 0, size, size, 0x4000, 0x2600)
        g.glBindFramebuffer(F, resolve)
        g.glReadPixels(0, 0, size, size, R, B, pixels)
        assert not g.glGetError()
        expected = b"".join(
            (
                bytes([0, green, index + 1, 255]) * (size // 2)
                + bytes([255, green, index + 1, 255]) * (size // 2)
            )
            * (size // 2)
            for green in (0, 255)
        )
        if pixels.raw != expected:
            data = pixels.raw
            pos = next(j for j, x in enumerate(data) if x != expected[j])
            pos -= pos % 4
            raise RuntimeError(
                (
                    index,
                    pos // 4,
                    data[pos : pos + 4].hex(),
                    expected[pos : pos + 4].hex(),
                )
            )
        g.glDeleteFramebuffers(1, byref(frame))
        g.glDeleteRenderbuffers(2, buffers)
        print("depth/stencil OK", index, "samples", 1 if index < 2 else 4)
    delete(tex, resolve)
    g.glDeleteProgram(program)


def export(busy=False):
    # Export after the first GPU write. Reimport the exported storage, then check both directions.
    a, b = target(32)
    g.glTexParameteri(T, 0x2801, 0x2600)
    first = (51, 102, 204, 255)
    fill(first)
    if busy:
        program = overdraw()
        g.glFenceSync.restype = v
        g.glClientWaitSync.argtypes = [v, u, c_uint64]
        g.glDrawArraysInstanced(4, 0, 6, 48)
        fence = v(g.glFenceSync(0x9117, 0))
        assert fence and not g.glGetError()
        g.glFlush()
        assert g.glClientWaitSync(fence, 0, 0) == 0x911B, "GPU already idle"
        first = (99, 102, 204, 255)
        print("pending before EGLImage", time.monotonic_ns())
    image = eglimg(d, ctx, 0x30B1, a.value, attrib(0x30D2, 1))
    assert image, hex(e.eglGetError())
    fourcc = i()
    planes = i()
    modifier = c_uint64()
    query_image = ext("eglExportDMABUFImageQueryMESA", u, v, v, v, v, v)
    export_image = ext("eglExportDMABUFImageMESA", u, v, v, v, v, v)
    assert query_image(d, image, byref(fourcc), byref(planes), byref(modifier))
    assert planes.value == 1, planes.value
    fd = i(-1)
    stride = i()
    offset = i()
    assert export_image(d, image, byref(fd), byref(stride), byref(offset)), hex(
        e.eglGetError()
    )
    if busy:
        print("exported", time.monotonic_ns())
        status = g.glClientWaitSync(fence, 0, 0)
        print("post-export fence", hex(status))
        assert status in (0x911A, 0x911B, 0x911C)
        g.glDeleteSync(fence)
        g.glDeleteProgram(program)
        g.glDisable(0xBE2)
    print("export", hex(fourcc.value), hex(modifier.value), stride.value)
    attrs = [
        0x3057,
        w,
        0x3056,
        h,
        0x3271,
        fourcc.value,
        0x3272,
        fd.value,
        0x3273,
        offset.value,
        0x3274,
        stride.value,
    ]
    if modifier.value != 0x00FFFFFFFFFFFFFF:
        attrs.extend(
            (0x3443, modifier.value & 0xFFFFFFFF, 0x3444, modifier.value >> 32)
        )
    imported = eglimg(d, None, 0x3270, None, attrib(*attrs))
    os.close(fd.value)
    assert imported, hex(e.eglGetError())
    t, f = bind_image(imported)
    verify(first, "imported")
    second = (204, 102, 51, 255)
    fill(second)
    g.glBindFramebuffer(F, b)
    verify(second, "original")
    delete(t, f)
    delete(a, b)
    assert drop(d, imported) and drop(d, image)
    print("late PRIME export OK")


def wait_for_resume():
    # Keep the unprivileged client and its buffers alive. Only the operator
    # controls system sleep, wakeup source and timeout.
    success = Path("/sys/power/suspend_stats/success")
    initial = int(success.read_text())
    start = time.clock_gettime(time.CLOCK_BOOTTIME)
    print("ready-for-suspend", flush=True)
    while time.clock_gettime(time.CLOCK_BOOTTIME) - start < 25:
        time.sleep(0.1)
        if int(success.read_text()) > initial:
            print("resume-count", initial + 1, flush=True)
            return
    raise RuntimeError("Kernel reported no successful suspend")


def prime(reclaim=False, resume=False):
    vs = b"#version 300 es\nlayout(location=0) in vec2 p;void main(){gl_Position=vec4(p,0.,1.);}"
    src = pipeline(
        vs,
        b"""#version 300 es
 precision highp float;
 precision highp int;
 uniform int phase;
 out vec4 c;
 const int rows[28]=int[28](15,16,16,14,1,1,30,17,27,21,21,17,17,17,14,17,17,17,17,17,14,30,17,17,30,20,18,17);
 void main(){
  ivec2 p=ivec2(gl_FragCoord.xy);
  int x=p.x+phase*13;
  int y=p.y+phase*9;
  int t=(x/2)%24;
  int row=6-((y/2)%48);
  bool ink=false;
  if(t%6<5 && row>=0 && row<7)
   ink=((rows[t/6*7+row]>>(4-t%6)) & 1)==1;
  vec3 bg=vec3(float(x)/1600.,float(y)/2100.,float((x^y)&255)/255.);
  if((x%131)==0 || (y%97)==0) bg=vec3(1.,.04,.2);
  if((y%96)<16)bg=vec3(float((x+y)&1));
  c=vec4(ink?vec3(1.,.95,.36):bg,1.);
 }""",
    )
    blend = pipeline(
        vs,
        b"""#version 300 es
 precision highp float;
 uniform float z;
 out vec4 c;
 void main(){
  vec2 d=gl_FragCoord.xy-vec2(385.+z*190.,1024.);
  if(dot(d,d)>165000.)discard;
  c=vec4(.07,.88,.57,.17+z*.09);
 }""",
    )
    copy = pipeline(
        vs,
        b"""#version 300 es
 precision highp float;
 uniform highp sampler2D s;
 out vec4 c;
 void main(){c=texelFetch(s,ivec2(gl_FragCoord.xy),0);}""",
    )
    a, b = target(32)
    fd = display_buffer()
    bufmap = mmap.mmap(fd, w * h * 4, flags=mmap.MAP_SHARED, prot=mmap.PROT_READ)
    att = attrib(
        0x3057,
        w,
        0x3056,
        h,
        0x3271,
        0x34324241,
        0x3272,
        fd,
        0x3273,
        0,
        0x3274,
        w * 4,
        0x3443,
        0,
        0x3444,
        0,
    )
    im = eglimg(d, None, 0x3270, None, att)
    assert im, hex(e.eglGetError())
    t, f = bind_image(im)
    buf = create_string_buffer(w * h * 4)
    poll = select.poll()
    poll.register(fd, select.POLLIN)
    ctx2 = v(e.eglCreateContext(d, config, ctx, attrib(0x3098, 3)))
    assert ctx2
    last = None
    seen = {}
    for turn, phase in enumerate((0, 1, 2, 0, 2, 1)):
        assert e.eglMakeCurrent(d, surf, surf, ctx2 if turn % 2 else ctx)
        if turn:
            a, b = target(32)
            f = u()
            g.glGenFramebuffers(1, byref(f))
            g.glBindFramebuffer(F, f)
            g.glFramebufferTexture2D(F, 0x8CE0, T, t, 0)
            assert g.glCheckFramebufferStatus(F) == 0x8CD5
        g.glBindBuffer(0x8892, quad)
        g.glVertexAttribPointer(0, 2, 0x1406, 0, 0, None)
        g.glEnableVertexAttribArray(0)
        g.glBindTexture(T, 0)
        g.glBindFramebuffer(F, b)
        g.glDisable(0xBE2)
        g.glUseProgram(src)
        g.glUniform1i(g.glGetUniformLocation(src, b"phase"), phase)
        g.glDrawArrays(4, 0, 6)
        g.glUseProgram(blend)
        g.glEnable(0xBE2)
        g.glBlendFunc(0x0302, 0x0303)
        for q in range(4):
            g.glUniform1f(g.glGetUniformLocation(blend, b"z"), c_float(q + phase * 0.5))
            g.glDrawArrays(4, 0, 6)
        g.glDisable(0xBE2)
        g.glBindFramebuffer(F, f)
        g.glBindTexture(T, a)
        g.glTexParameteri(T, 0x2801, 0x2600)
        g.glTexParameteri(T, 0x2800, 0x2600)
        g.glUseProgram(copy)
        g.glUniform1i(g.glGetUniformLocation(copy, b"s"), 0)
        g.glDrawArrays(4, 0, 6)
        assert not g.glGetError()
        start = time.monotonic()
        g.glFlush()
        if reclaim:
            # Keep the exported Tegra image, EGL import and CPU mapping
            # alive while a separate Nouveau client reclaims native pages.
            with peer() as (start_pressure, wait):
                start_pressure("go")
                wait("allocated")
                wait("resident")
                start_pressure("done")
        events = poll.poll(1800)
        assert events and (events[0][1] & select.POLLIN), events
        fence = time.monotonic()
        if resume and turn == 3:
            # Frame zero was verified before suspend. Hold its next render
            # and the PRIME copy across suspend before either CPU read.
            wait_for_resume()
            start += time.monotonic() - fence
            fence = time.monotonic()
        fcntl.ioctl(fd, 0x40086200, struct.pack("Q", 1))
        try:
            cp = bufmap[:]
        finally:
            fcntl.ioctl(fd, 0x40086200, struct.pack("Q", 5))
        end = time.monotonic()
        print(
            "timing-ms",
            round((fence - start) * 1000, 3),
            round((end - fence) * 1000, 3),
        )
        g.glBindFramebuffer(F, b)
        g.glReadPixels(0, 0, w, h, R, B, buf)
        assert not g.glGetError()
        out = buf.raw
        digest = hashlib.sha256(out).hexdigest()
        print("scene", phase, digest, cp == out)
        print("prime-hash", hashlib.sha256(cp).hexdigest())
        assert out == cp and digest != last

        assert seen.setdefault(phase, digest) == digest
        last = digest
        g.glBindFramebuffer(F, 0)
        g.glBindTexture(T, 0)
        delete(a, b)
        g.glDeleteFramebuffers(1, byref(f))
        g.glFlush()
        time.sleep(0.16)
    assert e.eglMakeCurrent(d, surf, surf, ctx)
    assert e.eglDestroyContext(d, ctx2)
    g.glDeleteTextures(1, byref(t))
    assert drop(d, im)
    bufmap.close()
    os.close(fd)
    for prog in [src, blend, copy]:
        g.glDeleteProgram(prog)


def compose():
    """Compare replacement and premultiplied alpha on the same RGBA8 FBO."""
    vs = b"""#version 300 es
    layout(location=0) in vec2 p;
    void main() { gl_Position=vec4(p,0.,1.); }"""
    color = pipeline(vs, b"""#version 300 es
    precision highp float;
    uniform float alpha;
    out vec4 c;
    void main() { c=vec4(alpha,0.,0.,alpha); }""")
    texture = pipeline(vs, b"""#version 300 es
    precision highp float;
    uniform highp sampler2D s;
    uniform float alpha;
    out vec4 c;
    void main() { c=texelFetch(s,ivec2(gl_FragCoord.xy),0)*alpha; }""")
    source, src = target(32)
    g.glClearColor(*map(c_float, (1, 0, 0, 1)))
    g.glClear(0x4000)
    dest, dst = target(32)
    g.glBindTexture(T, source)
    g.glTexParameteri(T, 0x2801, 0x2600)
    g.glTexParameteri(T, 0x2800, 0x2600)
    g.glBlendFunc(1, 0x303)  # ONE, ONE_MINUS_SRC_ALPHA
    g.glClearColor(*map(c_float, (0, 0, 1, 1)))
    pixel = create_string_buffer(4)
    freq = Path("/sys/class/devfreq/57000000.gpu/cur_freq")

    def read_pixel(x, y):
        g.glReadPixels(x, y, 1, 1, R, B, pixel)
        return tuple(pixel.raw)

    cases = [("replace", False, 1), ("opaque", True, 1), ("alpha", True, 0.5)]
    for pass_id in range(3):
        for name, prog in (("solid", color), ("texture", texture)):
            g.glUseProgram(prog)
            location = g.glGetUniformLocation(prog, b"alpha")
            assert location >= 0
            for scale in (1, 2):
                count = 192 * scale * scale
                for mode, blend, alpha in cases[pass_id:] + cases[:pass_id]:
                    g.glDisable(0xC11)
                    g.glClear(0x4000)
                    g.glEnable(0xC11)
                    g.glScissor(0, 0, w // scale, h // scale)
                    (g.glEnable if blend else g.glDisable)(0xBE2)
                    g.glUniform1f(location, c_float(alpha))
                    g.glDrawArrays(4, 0, 6)
                    r, green, blue, a = read_pixel(7, 7)
                    assert green == 0 and a == 255 and abs(r - 255*alpha) <= 1
                    assert abs(blue - 255*(1-alpha)) <= 1
                    for _ in range(count // 4):
                        g.glDrawArrays(4, 0, 6)
                    g.glFinish()
                    start = time.monotonic_ns()
                    for _ in range(count):
                        g.glDrawArrays(4, 0, 6)
                    g.glFinish()
                    end = time.monotonic_ns()
                    mhz = int(freq.read_text()) // 1000000
                    assert not g.glGetError()
                    if scale == 2:
                        assert read_pixel(w-1, h-1) == (0, 0, 255, 255)
                    rate = (w // scale) * (h // scale) * count * 1000 / (end - start)
                    print("compose", pass_id, name, scale, mode, round(rate, 2),
                          mhz, start, end, flush=True)
    g.glDisable(0xC11)
    g.glDisable(0xBE2)
    g.glBindTexture(T, 0)
    g.glBindFramebuffer(F, 0)
    delete(dest, dst)
    delete(source, src)
    g.glDeleteProgram(color)
    g.glDeleteProgram(texture)


def staging():
    """Compare equal-size uploads with mismatched sizes and queued copies."""
    side = 512
    a, fb = target(32)
    g.glBindTexture(T, a)
    result = create_string_buffer(side * side * 4)
    for mode in ("wait", "resize", "queued", "wait"):
        data = [bytes((n + 10, 71, 20, 255)) * (side * side) for n in range(16)]
        g.glFinish()
        start = time.monotonic_ns()
        for n, pixels in enumerate(data):
            height = side - (8 if mode == "resize" and n % 2 == 0 else 0)
            g.glTexSubImage2D(T, 0, 0, 0, side, height, R, B, pixels)
            if mode != "queued":
                g.glFinish()
        g.glFinish()
        end = time.monotonic_ns()
        g.glReadPixels(0, 0, side, side, R, B, result)
        assert not g.glGetError() and result.raw == data[-1]
        print("staging", mode, start, end, round((end-start)/16e6, 3), flush=True)
    delete(a, fb)


def uploads():
    """Time staging and first consumption, checking every output pixel."""
    from ctypes import memmove
    from statistics import median

    prog = pipeline(
        b"""#version 300 es
        layout(location=0) in vec2 p;
        void main(){ gl_Position=vec4(p,0.,1.); }""",
        b"""#version 300 es
        precision highp float;
        uniform highp sampler2D s;
        out vec4 c;
        void main(){ c=texelFetch(s,ivec2(gl_FragCoord.xy),0); }""",
    )
    g.glUniform1i(g.glGetUniformLocation(prog, b"s"), 0)
    out, fb = target(32)
    size = 512
    g.glViewport(0, 0, size, size)
    result = create_string_buffer(size * size * 4)
    for fmt, channels in ((R, 4), (0x1907, 3)):
        for edge, pad in ((size, 0), (size, 16), (128, 16)):
            tex = u()
            g.glGenTextures(1, byref(tex))
            g.glBindTexture(T, tex)
            g.glTexParameteri(T, 0x2801, 0x2600)
            g.glTexParameteri(T, 0x2800, 0x2600)
            g.glTexImage2D(T, 0, fmt, size, size, 0, fmt, B, bytes(size * size * channels))
            stride = (edge + pad) * channels
            g.glPixelStorei(0x0CF2, edge + pad)  # UNPACK_ROW_LENGTH
            stage = create_string_buffer(stride * edge)
            expected = bytearray(bytes((0, 0, 0, 255 if channels == 3 else 0)) * size * size)
            times = []
            for frame in range(15):
                x = (frame % (size // edge)) * edge
                y = ((frame // 4) % (size // edge)) * edge
                color = bytes((7 + frame * 13, 146 - frame * 7, frame * 9, 255))
                source = (color[:channels] * edge + b"\xfa" * (channels * pad)) * edge
                g.glFinish()
                a = time.perf_counter_ns()
                memmove(stage, source, len(source))
                b = time.perf_counter_ns()
                g.glTexSubImage2D(T, 0, x, y, edge, edge, fmt, B, stage)
                c = time.perf_counter_ns()
                g.glFinish()
                d0 = time.perf_counter_ns()
                g.glDrawArrays(4, 0, 6)
                g.glFinish()
                end = time.perf_counter_ns()
                if frame >= 3:
                    times.append((b-a, c-b, d0-c, end-d0))
                row = color * edge
                for j in range(y, y + edge):
                    index = (j * size + x) * 4
                    expected[index:index + len(row)] = row
                g.glReadPixels(0, 0, size, size, R, B, result)
                assert not g.glGetError()
                assert result.raw == expected, (channels, edge, pad, frame)
            print("upload-us", channels, edge, stride,
                  *(round(median(t) / 1000, 1) for t in zip(*times)))
            g.glPixelStorei(0x0CF2, 0)
            g.glDeleteTextures(1, byref(tex))
    delete(out, fb)
    g.glDeleteProgram(prog)


def mesh():
    prog = pipeline(
        b"attribute vec2 p; void main(){gl_Position=vec4(p,0.,1.);}",
        b"precision mediump float;uniform vec4 c;void main(){gl_FragColor=c;}",
    )
    loc = g.glGetUniformLocation(prog, b"c")
    assert loc >= 0
    buf = create_string_buffer(w * h * 4)
    tex, fb = target(32)
    data = bytearray(6 << 20)
    vbo = u()
    for y in range(512):
        b = y / 256 - 1
        t = b + 1 / 256
        for x in range(256):
            left = x / 128 - 1
            right = left + 1 / 128
            struct.pack_into(
                "12f",
                data,
                (256 * y + x) * 48,
                left,
                b,
                right,
                b,
                left,
                t,
                left,
                t,
                right,
                b,
                right,
                t,
            )
    data = bytes(data)
    for j in range(4):
        g.glGenBuffers(1, byref(vbo))
        g.glBindBuffer(0x8892, vbo)
        g.glBufferData(0x8892, len(data), data, 0x88E4)
        g.glVertexAttribPointer(0, 2, 0x1406, 0, 0, None)
        g.glEnableVertexAttribArray(0)
        g.glClearColor(*map(c_float, (0, 0, 0, 1)))
        g.glClear(0x4000)
        color = (1, j & 1, (j >> 1) & 1, 1)
        g.glUniform4f(loc, *map(c_float, color))
        g.glDrawArrays(4, 0, 786432)
        g.glReadPixels(0, 0, w, h, R, B, buf)
        assert not g.glGetError()
        ref = bytes(v * 255 for v in color) * (w * h)
        if buf.raw != ref:
            raise RuntimeError(
                (
                    "geometry mismatch",
                    j,
                    next(idx for idx, (a, b) in enumerate(zip(buf.raw, ref)) if a != b),
                )
            )
        g.glDeleteBuffers(1, byref(vbo))
    delete(tex, fb)
    print("mesh OK", 4 * w * h, "pixels")


def check_buffer(target, dest, src, tag):
    n = len(src)
    ptr = g.glMapBufferRange(target, 0, n, 1)
    assert ptr and not g.glGetError()
    assert string_at(ptr, n) == src, (hex(target), n, tag)
    assert g.glUnmapBuffer(target)
    off = n // 2 - 53
    p = g.glMapBufferRange(target, off, 400, 1)
    assert p and string_at(p, 400) == src[off : off + 400]
    assert g.glUnmapBuffer(target)
    g.glCopyBufferSubData(target, dest, 0, 0, n)
    dmap = g.glMapBufferRange(dest, 0, n, 1)
    assert dmap and string_at(dmap, n) == src, (
        hex(target),
        n,
        tag,
        "gpu observed",
    )
    assert g.glUnmapBuffer(dest)


def updates():
    g.glMapBufferRange.restype = v
    g.glUnmapBuffer.restype = c_ubyte
    dest = 0x8F37
    arr = (u * 2)()
    g.glGenBuffers(2, arr)
    for target in [0x8892, 0x8893]:
        for n in [2097152, 2097408, 6291456]:
            src = bytes(range(256)) * (n // 256)
            g.glBindBuffer(target, arr[0])
            g.glBufferData(target, n, src, 0x88E4)
            g.glBindBuffer(dest, arr[1])
            g.glBufferData(dest, n, None, 0x88E8)

            check_buffer(target, dest, src, "initial")
            for j in [0, 1, 2]:
                if j:
                    patch = bytes([0x38 + j]) * 16411
                    off = n - 16411 if j == 2 else n // 2 - 53
                    src = src[:off] + patch + src[off + len(patch) :]
                    g.glBufferSubData(target, off, len(patch), patch)
                check_buffer(target, dest, src, "cpu-update")
                g.glCopyBufferSubData(target, dest, 0, 0, n)
                read = g.glMapBufferRange(dest, 0, n, 1)
                assert read and not g.glGetError()
                assert string_at(read, n) == src, (hex(target), n, j)
                assert g.glUnmapBuffer(dest)
            t = n // 2
            g.glCopyBufferSubData(dest, target, 0, t, 259)
            src = src[:t] + src[:259] + src[t + 259 :]
            check_buffer(target, dest, src, "gpu-write")
            p = g.glMapBufferRange(target, t + 203, 430, 2 | 4)
            assert p
            memset(p, 201, 430)
            assert g.glUnmapBuffer(target)
            src = src[: t + 203] + bytes([201]) * 430 + src[t + 633 :]
            check_buffer(target, dest, src, "discard range")
            ptr = g.glMapBufferRange(target, 101, 17, 1 | 2)
            assert ptr and string_at(ptr, 17) == src[101:118]
            memset(ptr, 77, 17)
            assert g.glUnmapBuffer(target)
            src = src[:101] + bytes([77]) * 17 + src[118:]
            check_buffer(target, dest, src, "map rw")
            ptr = g.glMapBufferRange(target, 101, 711, 2 | 16)
            assert ptr
            memset(ptr, 171, 711)
            g.glFlushMappedBufferRange(target, 0, 711)
            assert not g.glGetError() and g.glUnmapBuffer(target)
            src = src[:101] + bytes([171]) * 711 + src[812:]
            check_buffer(target, dest, src, "explicit flush")
            src = src[::-1]
            g.glBufferData(target, n, src, 0x88E4)
            check_buffer(target, dest, src, "orphan")
            print("updates OK", hex(target), n)
        g.glBindBuffer(target, 0)
        g.glBindBuffer(dest, 0)
        g.glDeleteBuffers(2, arr)
        g.glGenBuffers(2, arr)


{
    "mesh": mesh,
    "uploads": uploads,
    "staging": staging,
    "compose": compose,
    "updates": updates,
    "prime": prime,
    "prime-reclaim": lambda: prime(True),
    "prime-resume": lambda: prime(resume=True),
    "pressure": pressure,
    "attachments": attachments,
    "concurrent": concurrent,
    "shared": shared,
    "shared-reclaim": lambda: shared(True),
    "export": export,
    "busy-export": lambda: export(True),
}[args.case]()
assert not g.glGetError()
g.glDeleteBuffers(1, byref(quad))
assert e.eglMakeCurrent(d, None, None, None)
assert (
    e.eglDestroyContext(d, ctx) and e.eglDestroySurface(d, surf) and e.eglTerminate(d)
)
