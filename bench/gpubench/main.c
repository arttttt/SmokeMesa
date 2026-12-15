// SPDX-License-Identifier: MIT
// Linux implementation of the six offscreen GpuBench workloads.
#define _POSIX_C_SOURCE 200809L
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES2/gl2.h>

#include "shaders.h"

enum { W = 1536, H = 2048, SIDE = 1024, COLS = 256, ROWS = 512 };
enum { PIXELS = W * H, TRIANGLES = 2 * COLS * ROWS };
enum workload { BLEND, ALU, TEXTURE, GEOMETRY, UPLOAD, READBACK };

#define REQUIRE(expr) do { if (!(expr)) { \
	fprintf(stderr, "%s failed (EGL %#x, GL %#x)\n", #expr, \
		eglGetError(), glGetError()); exit(EXIT_FAILURE); \
} } while (0)

static double seconds(void)
{
	struct timespec t;
	REQUIRE(clock_gettime(CLOCK_MONOTONIC, &t) == 0);
	return t.tv_sec + t.tv_nsec * 1e-9;
}

/* Select a DRM device without making the compositor part of the test. */
static EGLDisplay display_for(const char *node)
{
	PFNEGLQUERYDEVICESEXTPROC devices =
		(PFNEGLQUERYDEVICESEXTPROC)eglGetProcAddress("eglQueryDevicesEXT");
	PFNEGLQUERYDEVICESTRINGEXTPROC query =
		(PFNEGLQUERYDEVICESTRINGEXTPROC)eglGetProcAddress("eglQueryDeviceStringEXT");
	PFNEGLGETPLATFORMDISPLAYEXTPROC platform =
		(PFNEGLGETPLATFORMDISPLAYEXTPROC)eglGetProcAddress("eglGetPlatformDisplayEXT");
	EGLDeviceEXT list[16];
	EGLint count;

	REQUIRE(devices && query && platform);
	REQUIRE(devices(16, list, &count));
	for (int i = 0; i < count; ++i) {
		const char *path = query(list[i], EGL_DRM_RENDER_NODE_FILE_EXT);
		if (path && !strcmp(path, node))
			return platform(EGL_PLATFORM_DEVICE_EXT, list[i], NULL);
	}
	fprintf(stderr, "No EGL device for %s\n", node);
	exit(EXIT_FAILURE);
}

static GLuint compile(GLenum type, const char *body)
{
	GLuint shader = glCreateShader(type);
	GLint ok;
	glShaderSource(shader, 1, &body, NULL);
	glCompileShader(shader);
	glGetShaderiv(shader, GL_COMPILE_STATUS, &ok);
	if (!ok) {
		char log[2048];
		glGetShaderInfoLog(shader, sizeof(log), NULL, log);
		fprintf(stderr, "Compilation failed: %s\n", log);
		exit(EXIT_FAILURE);
	}
	return shader;
}

static GLuint pipeline(const char *fragment)
{
	GLuint prog = glCreateProgram();
	GLuint vs = compile(GL_VERTEX_SHADER, vertex);
	GLuint fs = compile(GL_FRAGMENT_SHADER, fragment);
	GLint ok;
	glAttachShader(prog, vs);
	glAttachShader(prog, fs);
	glBindAttribLocation(prog, 0, "p");
	glLinkProgram(prog);
	glGetProgramiv(prog, GL_LINK_STATUS, &ok);
	if (!ok) {
		char log[2048];
		glGetProgramInfoLog(prog, sizeof(log), NULL, log);
		fprintf(stderr, "Link failed: %s\n", log);
		exit(EXIT_FAILURE);
	}
	glDeleteShader(vs);
	glDeleteShader(fs);
	return prog;
}

static GLuint rgba(int w, int h, GLint filter, const void *data)
{
	GLuint texture;
	glGenTextures(1, &texture);
	glBindTexture(GL_TEXTURE_2D, texture);
	glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, w, h, 0, GL_RGBA, GL_UNSIGNED_BYTE, data);
	glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, filter);
	glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, filter);
	return texture;
}

/* The fullscreen quad and the geometry grid use the same triangle order. */
static GLuint mesh(int cols, int rows)
{
	size_t bytes = (size_t)cols * rows * 12 * sizeof(float);
	float *vertices = malloc(bytes);
	GLuint buffer;
	REQUIRE(vertices);
	for (int y = 0; y < rows; ++y) {
		float bottom = 2.f * y / rows - 1.f;
		float top = 2.f * (y + 1) / rows - 1.f;
		for (int x = 0; x < cols; ++x) {
			float left = 2.f * x / cols - 1.f;
			float right = 2.f * (x + 1) / cols - 1.f;
			float cell[] = { left, bottom, right, bottom, left, top,
					 left, top, right, bottom, right, top };
			memcpy(vertices + 12 * (y * cols + x), cell, sizeof(cell));
		}
	}
	glGenBuffers(1, &buffer);
	glBindBuffer(GL_ARRAY_BUFFER, buffer);
	glBufferData(GL_ARRAY_BUFFER, bytes, vertices, GL_STATIC_DRAW);
	free(vertices);
	return buffer;
}

static void bind_mesh(GLuint program, GLuint buffer)
{
	glUseProgram(program);
	glBindBuffer(GL_ARRAY_BUFFER, buffer);
	glEnableVertexAttribArray(0);
	glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, 0, NULL);
}

static void draw(enum workload test, GLint uniform, int frame, void *data)
{
	switch (test) {
	case BLEND:
		for (int i = 0; i < 8; ++i) {
			float red = i / 8.f;
			glUniform4f(uniform, red, .5f, 1.f - red, .5f);
			glDrawArrays(GL_TRIANGLES, 0, 6);
		}
		break;
	case ALU:
		glUniform1f(uniform, frame * .01f);
		glDrawArrays(GL_TRIANGLES, 0, 6);
		break;
	case TEXTURE:
	case GEOMETRY: {
		int count = test == TEXTURE ? 6 : TRIANGLES * 3;
		glDrawArrays(GL_TRIANGLES, 0, count);
		glDrawArrays(GL_TRIANGLES, 0, count);
		break;
	}
	case UPLOAD:
		glTexSubImage2D(GL_TEXTURE_2D, 0, 0, 0, SIDE, SIDE,
				GL_RGBA, GL_UNSIGNED_BYTE, data);
		glViewport(0, 0, 64, 64);
		glDrawArrays(GL_TRIANGLES, 0, 6);
		glViewport(0, 0, W, H);
		break;
	case READBACK:
		glReadPixels(0, 0, W, H, GL_RGBA, GL_UNSIGNED_BYTE, data);
		break;
	}
	glFinish();
}

static const char *const names[] = {
	[BLEND] = "fill_blend_Mpix_s", [ALU] = "alu_fps",
	[TEXTURE] = "tex_Mtexel_s", [GEOMETRY] = "geom_Mtri_s",
	[UPLOAD] = "upload_MB_s", [READBACK] = "readback_MB_s"
};

static unsigned tests;

static void measure(enum workload test, double scale,
		    GLint uniform, void *data)
{
	int frame = 0, count = 0;
	double start, elapsed;

	if (!(tests & (1u << test))) {
		/* Readback needs the preceding grid and small upload, even alone. */
		if ((tests & (1u << READBACK)) && (test == GEOMETRY || test == UPLOAD))
			draw(test, uniform, 0, data);
		return;
	}
	printf("begin=%s monotonic=%.6f\n", names[test], seconds());
	fflush(stdout);
	REQUIRE(glGetError() == GL_NO_ERROR);
	start = seconds();
	while (seconds() - start < .5)
		draw(test, uniform, frame++, data);

	start = seconds();
	do {
		draw(test, uniform, frame++, data);
		++count;
		elapsed = seconds() - start;
	} while (elapsed < 4.0);
	REQUIRE(glGetError() == GL_NO_ERROR);
	printf("%s %.3f iterations=%d time=%.6f start=%.6f\n",
	       names[test], scale * count / elapsed, count, elapsed, start);
	fflush(stdout);
}

static void run(void)
{
	GLuint fbo, out = rgba(W, H, GL_NEAREST, NULL);
	glGenFramebuffers(1, &fbo);
	glBindFramebuffer(GL_FRAMEBUFFER, fbo);
	glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, out, 0);
	REQUIRE(glCheckFramebufferStatus(GL_FRAMEBUFFER) == GL_FRAMEBUFFER_COMPLETE);
	glViewport(0, 0, W, H);

	GLuint quad = mesh(1, 1);
	GLuint color = pipeline(blend);
	bind_mesh(color, quad);
	GLint c = glGetUniformLocation(color, "c");
	REQUIRE(c >= 0);
	glEnable(GL_BLEND);
	glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA);
	measure(BLEND, 8. * PIXELS / 1e6, c, NULL);
	glDisable(GL_BLEND);

	GLuint alu = 0;
	if (tests & (1u << ALU)) {
		alu = pipeline(maths);
		bind_mesh(alu, quad);
		GLint t = glGetUniformLocation(alu, "t");
		REQUIRE(t >= 0);
		measure(ALU, 1., t, NULL);
	}

	uint8_t *input = malloc(H * H * 4);
	REQUIRE(input);
	for (uint32_t i = 0; i < H * H * 4; ++i)
		input[i] = (uint8_t)((i * UINT64_C(2654435761)) >> 13);
	GLuint texture = rgba(H, H, GL_LINEAR, input);
	GLuint tex = pipeline(sample4);
	bind_mesh(tex, quad);
	GLint sampler = glGetUniformLocation(tex, "s");
	REQUIRE(sampler >= 0);
	glUniform1i(sampler, 0);
	measure(TEXTURE, 2. * 4. * PIXELS / 1e6, -1, NULL);

	GLuint grid = mesh(COLS, ROWS);
	bind_mesh(color, grid);
	glUniform4f(c, .2f, .8f, .4f, 1.f);
	measure(GEOMETRY, 2. * TRIANGLES / 1e6, -1, NULL);

	GLuint small = rgba(SIDE, SIDE, GL_LINEAR, NULL);
	bind_mesh(tex, quad);
	measure(UPLOAD, 4. * SIDE * SIDE / 1e6, -1, input);
	uint8_t *pixels = calloc(PIXELS, 4);
	REQUIRE(pixels);
	measure(READBACK, 4. * PIXELS / 1e6, -1, pixels);

	/* The middle of the grid is untouched by the 64 x 64 upload draw. */
	const uint8_t *center = pixels + 4 * (W * (H / 2) + W / 2);
	if (tests & (1u << READBACK))
		REQUIRE(abs(center[0] - 51) <= 1 && abs(center[1] - 204) <= 1 &&
			abs(center[2] - 102) <= 1 && center[3] == 255);
	free(pixels);
	free(input);
	glDeleteFramebuffers(1, &fbo);
	glDeleteTextures(1, &out);
	glDeleteTextures(1, &small);
	glDeleteTextures(1, &texture);
	glDeleteBuffers(1, &grid);
	glDeleteBuffers(1, &quad);
	glDeleteProgram(color);
	if (alu)
		glDeleteProgram(alu);
	glDeleteProgram(tex);
}

int main(int argc, char **argv)
{
	const EGLint config[] = {
		EGL_RENDERABLE_TYPE, EGL_OPENGL_ES2_BIT, EGL_SURFACE_TYPE, EGL_PBUFFER_BIT,
		EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8, EGL_NONE
	};
	const EGLint context[] = { EGL_CONTEXT_CLIENT_VERSION, 2, EGL_NONE };
	const EGLint surface[] = { EGL_WIDTH, 16, EGL_HEIGHT, 16, EGL_NONE };
	EGLConfig chosen;
	EGLint count;

	if (argc < 2) {
		fprintf(stderr, "Usage: %s /dev/dri/renderDNNN [metric ...]\n", argv[0]);
		return EXIT_FAILURE;
	}
	if (argc == 2)
		tests = (1u << (READBACK + 1)) - 1;
	for (int arg = 2; arg < argc; ++arg) {
		int i;
		for (i = BLEND; i <= READBACK; ++i)
			if (!strcmp(names[i], argv[arg]))
				break;
		if (i > READBACK) {
			fprintf(stderr, "Unknown metric: %s\n", argv[arg]);
			return EXIT_FAILURE;
		}
		tests |= 1u << i;
	}
	EGLDisplay dpy = display_for(argv[1]);
	REQUIRE(dpy != EGL_NO_DISPLAY && eglInitialize(dpy, NULL, NULL));
	REQUIRE(eglBindAPI(EGL_OPENGL_ES_API));
	REQUIRE(eglChooseConfig(dpy, config, &chosen, 1, &count) && count == 1);
	EGLContext ctx = eglCreateContext(dpy, chosen, EGL_NO_CONTEXT, context);
	REQUIRE(ctx != EGL_NO_CONTEXT);
	EGLSurface buf = eglCreatePbufferSurface(dpy, chosen, surface);
	REQUIRE(buf != EGL_NO_SURFACE && eglMakeCurrent(dpy, buf, buf, ctx));
	const char *renderer = (const char *)glGetString(GL_RENDERER);
	REQUIRE(renderer && !strstr(renderer, "llvmpipe") && !strstr(renderer, "softpipe"));
	printf("renderer=%s version=%s\n", renderer, glGetString(GL_VERSION));
	fflush(stdout);
	run();
	REQUIRE(eglMakeCurrent(dpy, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT));
	eglDestroySurface(dpy, buf);
	eglDestroyContext(dpy, ctx);
	eglTerminate(dpy);
	return 0;
}
