/*
 * Tiny PipeWire screen-cast capture helper for WigiMod's extra monitor.
 *
 * Why this exists: Mutter 50 (GNOME 50) can deliver cursor-only updates as
 * zero-sized PipeWire buffers carrying SPA_META_Cursor.  GStreamer's
 * pipewiresrc drops those buffers, so moving the host pointer onto the virtual
 * monitor stopped the panel from updating.  This helper consumes the same
 * portal PipeWire node directly, writes complete BGRx frames to stdout and
 * reports the cursor metadata as short lines on stderr:
 *
 *     WIGIMOD-CURSOR <visible 0|1> <x> <y>
 *
 * The mirror worker forwards those lines to MirrorSource, which lets
 * MirrorView draw the host pointer locally at 60 fps while the frames stay
 * damage-driven and cursor-free (portal cursor mode = metadata).
 *
 * Usage: wigimod-mirror-capture <pipewire-fd> <node-id> <width> <height> <fps>
 */
#define _GNU_SOURCE
#include <errno.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include <pipewire/pipewire.h>
#include <spa/param/video/format-utils.h>
#include <spa/param/video/raw.h>
#include <spa/param/props.h>
#include <spa/param/param.h>
#include <spa/buffer/meta.h>
#include <spa/buffer/buffer.h>

#define CURSOR_META_MAX 384

struct capture {
    struct pw_main_loop *loop;
    struct pw_stream *stream;
    int width;
    int height;
    int fps;
    int out_fd;
    int cursor_valid;
    int cursor_x;
    int cursor_y;
    int quit;
    struct spa_hook stream_listener;
};

static struct capture *g_capture;

static void on_signal(int sig)
{
    (void)sig;
    if (g_capture && g_capture->loop)
        pw_main_loop_quit(g_capture->loop);
}

static int write_all(int fd, const void *data, size_t len)
{
    const uint8_t *p = data;
    while (len > 0) {
        ssize_t n = write(fd, p, len);
        if (n < 0) {
            if (errno == EINTR)
                continue;
            return -1;
        }
        if (n == 0)
            return -1;
        p += n;
        len -= (size_t)n;
    }
    return 0;
}

static void report_cursor(struct capture *c, int visible, int x, int y)
{
    if (!visible) {
        x = y = 0;
    }
    if (c->cursor_valid == visible && c->cursor_x == x && c->cursor_y == y)
        return;
    c->cursor_valid = visible;
    c->cursor_x = x;
    c->cursor_y = y;
    char line[96];
    int n = snprintf(line, sizeof(line), "WIGIMOD-CURSOR %d %d %d\n",
                     visible ? 1 : 0, x, y);
    if (n > 0)
        write_all(STDERR_FILENO, line, (size_t)n);
}

static void on_process(void *userdata)
{
    struct capture *c = userdata;
    struct pw_buffer *b;

    while ((b = pw_stream_dequeue_buffer(c->stream)) != NULL) {
        struct spa_buffer *buf = b->buffer;
        int visible = 0;
        int cx = 0, cy = 0;

        if (buf) {
            const struct spa_meta_cursor *cur =
                spa_buffer_find_meta_data(buf, SPA_META_Cursor, sizeof(*cur));
            if (cur && cur->id != 0) {
                visible = 1;
                cx = cur->position.x;
                cy = cur->position.y;
                if (cx < 0 || cy < 0 || cx >= c->width || cy >= c->height) {
                    visible = 0;
                }
            }
            report_cursor(c, visible, cx, cy);

            if (buf->n_datas > 0) {
                struct spa_data *d = &buf->datas[0];
                uint8_t *data = d->data;
                uint32_t size = (d->chunk && data) ? d->chunk->size : 0;
                uint32_t flags = d->chunk ? d->chunk->flags : 0;
                int stride = d->chunk ? d->chunk->stride : 0;
                size_t row = (size_t)c->width * 4;
                size_t need = (size_t)c->height * row;

                if (data && size >= need && !(flags & SPA_CHUNK_FLAG_CORRUPTED)) {
                    uint8_t *src = data + d->chunk->offset;
                    if (stride == (int)row || stride <= 0) {
                        if (write_all(c->out_fd, src, need) < 0) {
                            c->quit = 1;
                        }
                    } else if (stride > (int)row) {
                        int ok = 1;
                        for (int y = 0; y < c->height; y++) {
                            if (write_all(c->out_fd, src + (size_t)y * (size_t)stride, row) < 0) {
                                ok = 0;
                                break;
                            }
                        }
                        if (!ok)
                            c->quit = 1;
                    }
                }
            }
        } else {
            report_cursor(c, 0, 0, 0);
        }

        pw_stream_queue_buffer(c->stream, b);
        if (c->quit) {
            pw_main_loop_quit(c->loop);
            break;
        }
    }
}

static void on_param_changed(void *userdata, uint32_t id, const struct spa_pod *param)
{
    struct capture *c = userdata;
    if (id != SPA_PARAM_Format || param == NULL)
        return;

    /* Ask for system-memory buffers and cursor metadata.  No DmaBuf so the
     * frame can be written straight out without an exporter dependency. */
    uint8_t buffer[4096];
    struct spa_pod_builder b = SPA_POD_BUILDER_INIT(buffer, sizeof(buffer));
    const struct spa_pod *params[6];
    uint32_t n_params = 0;
    uint32_t cursor_size = (uint32_t)(sizeof(struct spa_meta_cursor) +
                                      sizeof(struct spa_meta_bitmap) +
                                      CURSOR_META_MAX * CURSOR_META_MAX * 4);

    params[n_params++] = spa_pod_builder_add_object(&b,
        SPA_TYPE_OBJECT_ParamBuffers, SPA_PARAM_Buffers,
        SPA_PARAM_BUFFERS_buffers, SPA_POD_CHOICE_RANGE_Int(8, 2, 32),
        SPA_PARAM_BUFFERS_blocks, SPA_POD_CHOICE_RANGE_Int(0, 1, INT32_MAX),
        SPA_PARAM_BUFFERS_size, SPA_POD_CHOICE_RANGE_Int(0, 1, INT32_MAX),
        SPA_PARAM_BUFFERS_stride, SPA_POD_CHOICE_RANGE_Int(0, 0, INT32_MAX),
        SPA_PARAM_BUFFERS_dataType,
        SPA_POD_CHOICE_FLAGS_Int((1 << SPA_DATA_MemFd) | (1 << SPA_DATA_MemPtr)));

    params[n_params++] = spa_pod_builder_add_object(&b,
        SPA_TYPE_OBJECT_ParamMeta, SPA_PARAM_Meta,
        SPA_PARAM_META_type, SPA_POD_Id(SPA_META_Header),
        SPA_PARAM_META_size, SPA_POD_Int(sizeof(struct spa_meta_header)));

    params[n_params++] = spa_pod_builder_add_object(&b,
        SPA_TYPE_OBJECT_ParamMeta, SPA_PARAM_Meta,
        SPA_PARAM_META_type, SPA_POD_Id(SPA_META_VideoCrop),
        SPA_PARAM_META_size, SPA_POD_Int(sizeof(struct spa_meta_region)));

    params[n_params++] = spa_pod_builder_add_object(&b,
        SPA_TYPE_OBJECT_ParamMeta, SPA_PARAM_Meta,
        SPA_PARAM_META_type, SPA_POD_Id(SPA_META_Cursor),
        SPA_PARAM_META_size,
        SPA_POD_CHOICE_RANGE_Int((int32_t)cursor_size,
                                 (int32_t)sizeof(struct spa_meta_cursor),
                                 (int32_t)cursor_size));

    pw_stream_update_params(c->stream, params, n_params);
}

static void on_state_changed(void *userdata, enum pw_stream_state old,
                             enum pw_stream_state state, const char *error)
{
    struct capture *c = userdata;
    (void)old;
    if (state == PW_STREAM_STATE_ERROR) {
        if (error)
            fprintf(stderr, "[mirror-capture] stream error: %s\n", error);
        if (c->loop)
            pw_main_loop_quit(c->loop);
    } else if (state == PW_STREAM_STATE_UNCONNECTED) {
        if (c->loop)
            pw_main_loop_quit(c->loop);
    }
}

static const struct pw_stream_events stream_events = {
    PW_VERSION_STREAM_EVENTS,
    .state_changed = on_state_changed,
    .param_changed = on_param_changed,
    .process = on_process,
};

int main(int argc, char **argv)
{
    if (argc < 6) {
        fprintf(stderr, "usage: %s <fd> <node-id> <width> <height> <fps>\n", argv[0]);
        return 2;
    }
    int fd = atoi(argv[1]);
    uint32_t node_id = (uint32_t)strtoul(argv[2], NULL, 10);
    int width = atoi(argv[3]);
    int height = atoi(argv[4]);
    int fps = atoi(argv[5]);
    if (fd < 0 || node_id == 0 || width <= 0 || height <= 0 || fps <= 0) {
        fprintf(stderr, "[mirror-capture] invalid arguments\n");
        return 2;
    }

    signal(SIGPIPE, SIG_IGN);
    struct sigaction sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = on_signal;
    sigaction(SIGINT, &sa, NULL);
    sigaction(SIGTERM, &sa, NULL);

    pw_init(&argc, &argv);

    struct capture c;
    memset(&c, 0, sizeof(c));
    c.width = width;
    c.height = height;
    c.fps = fps;
    c.out_fd = STDOUT_FILENO;
    c.cursor_valid = -1;
    g_capture = &c;

    c.loop = pw_main_loop_new(NULL);
    if (!c.loop) {
        fprintf(stderr, "[mirror-capture] pw_main_loop_new failed\n");
        return 1;
    }

    struct pw_context *context =
        pw_context_new(pw_main_loop_get_loop(c.loop), NULL, 0);
    if (!context) {
        fprintf(stderr, "[mirror-capture] pw_context_new failed\n");
        return 1;
    }

    struct pw_core *core = pw_context_connect_fd(context, fd, NULL, 0);
    if (!core) {
        fprintf(stderr, "[mirror-capture] pw_context_connect_fd failed: %s\n",
                strerror(errno));
        return 1;
    }

    struct pw_properties *props = pw_properties_new(
        PW_KEY_MEDIA_TYPE, "Video",
        PW_KEY_MEDIA_CATEGORY, "Capture",
        PW_KEY_MEDIA_ROLE, "Screen",
        NULL);
    c.stream = pw_stream_new(core, "wigimod-mirror-capture", props);
    if (!c.stream) {
        fprintf(stderr, "[mirror-capture] pw_stream_new failed\n");
        return 1;
    }
    pw_stream_add_listener(c.stream, &c.stream_listener,
                           &stream_events, &c);

    uint8_t podbuf[1024];
    struct spa_pod_builder pod = SPA_POD_BUILDER_INIT(podbuf, sizeof(podbuf));
    struct spa_fraction fr_zero = SPA_FRACTION(0, 1);
    struct spa_fraction fr_min = SPA_FRACTION(1, 1);
    struct spa_fraction fr_max = SPA_FRACTION((uint32_t)fps, 1);
    const struct spa_pod *params[1];
    params[0] = spa_pod_builder_add_object(&pod,
        SPA_TYPE_OBJECT_Format, SPA_PARAM_EnumFormat,
        SPA_FORMAT_mediaType, SPA_POD_Id(SPA_MEDIA_TYPE_video),
        SPA_FORMAT_mediaSubtype, SPA_POD_Id(SPA_MEDIA_SUBTYPE_raw),
        SPA_FORMAT_VIDEO_format, SPA_POD_Id(SPA_VIDEO_FORMAT_BGRx),
        SPA_FORMAT_VIDEO_size,
        SPA_POD_Rectangle(&SPA_RECTANGLE((uint32_t)width, (uint32_t)height)),
        SPA_FORMAT_VIDEO_framerate, SPA_POD_Fraction(&fr_zero),
        SPA_FORMAT_VIDEO_maxFramerate,
        SPA_POD_CHOICE_RANGE_Fraction(&fr_max, &fr_min, &fr_max));

    int res = pw_stream_connect(c.stream, PW_DIRECTION_INPUT, node_id,
                                PW_STREAM_FLAG_AUTOCONNECT |
                                PW_STREAM_FLAG_MAP_BUFFERS,
                                params, 1);
    if (res < 0) {
        fprintf(stderr, "[mirror-capture] pw_stream_connect failed: %s\n",
                strerror(-res));
        return 1;
    }

    pw_main_loop_run(c.loop);

    pw_stream_destroy(c.stream);
    pw_context_destroy(context);
    pw_main_loop_destroy(c.loop);
    pw_deinit();
    return 0;
}
