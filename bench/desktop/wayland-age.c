// SPDX-License-Identifier: MIT
// Check EGL_EXT_buffer_age against actual pixels on a Wayland window.
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <wayland-client.h>
#include <wayland-egl.h>
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES2/gl2.h>
#include "xdg-shell-client-protocol.h"

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "%d: %s\n", __LINE__, #x); exit(1); } } while (0)

static struct wl_compositor *compositor;
static struct xdg_wm_base *wm;
static int configured;

static void global(void *data, struct wl_registry *registry, uint32_t id,
                   const char *name, uint32_t version)
{
    if (!strcmp(name, "wl_compositor"))
        compositor = wl_registry_bind(registry, id, &wl_compositor_interface, 1);
    if (!strcmp(name, "xdg_wm_base"))
        wm = wl_registry_bind(registry, id, &xdg_wm_base_interface, 1);
}

static void removed(void *data, struct wl_registry *registry, uint32_t id) {}
static void ping(void *data, struct xdg_wm_base *base, uint32_t serial)
{
    xdg_wm_base_pong(base, serial);
}
static void configure(void *data, struct xdg_surface *surface, uint32_t serial)
{
    xdg_surface_ack_configure(surface, serial);
    configured = 1;
}
static void size(void *data, struct xdg_toplevel *top, int32_t w, int32_t h,
                 struct wl_array *states) {}
static void quit(void *data, struct xdg_toplevel *top) { exit(1); }

static const struct wl_registry_listener registry_events = {global, removed};
static const struct xdg_wm_base_listener wm_events = {ping};
static const struct xdg_surface_listener surface_events = {configure};
static const struct xdg_toplevel_listener top_events = {.configure = size, .close = quit};

enum { WIDTH = 448, HEIGHT = 320, BANDS = 8, FRAMES = 10 };
static uint8_t pixels[WIDTH * HEIGHT * 4];

/* One band changes per frame. Color is a function of its last update. */
static void color(int frame, int band, uint8_t out[4])
{
    int last = frame < band ? 0 : frame - (frame - band) % BANDS;
    out[0] = 13 + band * 23;
    out[1] = 33 + last * 17;
    out[2] = 207 - last * 11;
    out[3] = 255;
}

static void verify(int w, int frame)
{
    glReadPixels(0, 0, w, HEIGHT, GL_RGBA, GL_UNSIGNED_BYTE, pixels);
    CHECK(glGetError() == GL_NO_ERROR);
    for (int x = 0; x < w; x++) {
        uint8_t expected[4];
        color(frame, x / (w / BANDS), expected);
        for (int y = 0; y < HEIGHT; y++) {
            if (memcmp(&pixels[(y * w + x) * 4], expected, 4)) {
                fprintf(stderr, "mismatch frame=%d x=%d y=%d\n", frame, x, y);
                exit(1);
            }
        }
    }
}

static void run(struct wl_display *display, struct wl_egl_window *window,
                EGLDisplay egl, EGLSurface surface, int width)
{
    int reused = 0;
    wl_egl_window_resize(window, width, HEIGHT, 0, 0);
    for (int i = 0; i < FRAMES; i++) {
        EGLint age;
        CHECK(eglQuerySurface(egl, surface, EGL_BUFFER_AGE_EXT, &age));
        CHECK(age >= 0 && age <= i);
        printf("%d%c", age, i + 1 == FRAMES ? '\n' : ' ');
        if (age) {
            verify(width, i - age);
            reused++;
        }
        // Repaint the union of changes since the last use of this buffer.
        for (int j = 0; j < BANDS; j++) {
            if (age && (i - j + BANDS) % BANDS >= age)
                continue;
            uint8_t c[4];
            color(i, j, c);
            glScissor(j * (width / BANDS), 0, width / BANDS, HEIGHT);
            glClearColor(c[0] / 255.f, c[1] / 255.f, c[2] / 255.f, 1);
            glClear(GL_COLOR_BUFFER_BIT);
        }
        verify(width, i);
        CHECK(eglSwapBuffers(egl, surface));
        usleep(65000);
        CHECK(wl_display_roundtrip(display) >= 0);
    }
    CHECK(reused > 0);
}

int main(void)
{
    struct wl_display *dpy = wl_display_connect(NULL);
    CHECK(dpy);
    struct wl_registry *registry = wl_display_get_registry(dpy);
    wl_registry_add_listener(registry, &registry_events, NULL);
    CHECK(wl_display_roundtrip(dpy) >= 0 && compositor && wm);
    xdg_wm_base_add_listener(wm, &wm_events, NULL);
    struct wl_surface *wl = wl_compositor_create_surface(compositor);
    struct xdg_surface *xdg = xdg_wm_base_get_xdg_surface(wm, wl);
    xdg_surface_add_listener(xdg, &surface_events, NULL);
    struct xdg_toplevel *top = xdg_surface_get_toplevel(xdg);
    xdg_toplevel_add_listener(top, &top_events, NULL);
    xdg_toplevel_set_title(top, "SmokeMesa buffer age");
    wl_surface_commit(wl);
    while (!configured)
        CHECK(wl_display_dispatch(dpy) >= 0);

    EGLDisplay egl = eglGetPlatformDisplay(EGL_PLATFORM_WAYLAND_KHR, dpy, NULL);
    CHECK(eglInitialize(egl, NULL, NULL));
    CHECK(strstr(eglQueryString(egl, EGL_EXTENSIONS), "EGL_EXT_buffer_age"));
    const EGLint attrs[] = {EGL_SURFACE_TYPE, EGL_WINDOW_BIT, EGL_RENDERABLE_TYPE,
        EGL_OPENGL_ES2_BIT, EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8,
        EGL_ALPHA_SIZE, 8, EGL_NONE};
    EGLint n;
    EGLConfig cfg;
    CHECK(eglChooseConfig(egl, attrs, &cfg, 1, &n) && n == 1);
    const EGLint es[] = {EGL_CONTEXT_CLIENT_VERSION, 2, EGL_NONE};
    EGLContext ctx = eglCreateContext(egl, cfg, EGL_NO_CONTEXT, es);
    struct wl_egl_window *window = wl_egl_window_create(wl, WIDTH, HEIGHT);
    CHECK(window && ctx);
    EGLSurface surface = eglCreateWindowSurface(egl, cfg, (EGLNativeWindowType)window, NULL);
    CHECK(surface && eglMakeCurrent(egl, surface, surface, ctx));
    puts((const char *)glGetString(GL_RENDERER));
    glDisable(GL_DITHER);
    glEnable(GL_SCISSOR_TEST);
    run(dpy, window, egl, surface, WIDTH);
    run(dpy, window, egl, surface, WIDTH - 64);
    run(dpy, window, egl, surface, WIDTH);
    eglMakeCurrent(egl, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
    eglDestroySurface(egl, surface);
    eglDestroyContext(egl, ctx);
    eglTerminate(egl);
    wl_egl_window_destroy(window);
    xdg_toplevel_destroy(top);
    xdg_surface_destroy(xdg);
    wl_surface_destroy(wl);
    xdg_wm_base_destroy(wm);
    wl_compositor_destroy(compositor);
    wl_registry_destroy(registry);
    wl_display_disconnect(dpy);
    puts("30 frames verified");
    return 0;
}
