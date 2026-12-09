// SPDX-License-Identifier: GPL-2.0-or-later
#include <emscripten.h>
#include <vector>
#include "PrinterInk.h"
#include "PrinterPaper.h"

namespace {
printer::Face face;
printer::PrintMotion motion;
CGraph graph;
char error[160];
std::vector<uint32_t> composed;
std::vector<uint32_t> rgba;
printer::Frame frame{};
int paperTop = 0;
int paperBottom = 0;
}

extern "C" {
EMSCRIPTEN_KEEPALIVE const char *printerLoadFace() {
    return face.load(error, sizeof error) ? nullptr : error;
}

EMSCRIPTEN_KEEPALIVE unsigned char *printerInk() { return graph.ink; }

EMSCRIPTEN_KEEPALIVE int printerTick(double ms, int completed, int pending, bool reset) {
    graph.rows = std::clamp(completed + (pending ? printer::bandRows : 0), 0, CGraph::maxRows);
    // PrintMotion uses coordinates that include the blank leader.
    if (graph.rows) completed += printer::bandRows;
    if (reset) {
        motion.restore(completed, pending);
        return false;
    }
    return motion.tick(ms, completed, pending);
}

EMSCRIPTEN_KEEPALIVE int printerPaperTop() { return paperTop; }
EMSCRIPTEN_KEEPALIVE int printerPaperBottom() { return paperBottom; }

EMSCRIPTEN_KEEPALIVE uint32_t *printerPaint(int width, int height, bool on, double position) {
    if (width < 2 || height < 4 || width > 3986 || height > 8192) return nullptr;
    frame = {width, height};
    if (!face.prepare(frame, on, position)) return nullptr;
    composed.resize(size_t(width) * height);
    rgba.resize(composed.size());
    printer::compose(frame, face, composed.data(), {0,0,width,height}, graph, motion.pass, 0);
    const RECT paper = printer::paperBounds(frame, motion.pass, 0);
    paperTop = paper.top;
    paperBottom = paper.bottom;
    for (size_t i = 0; i < composed.size(); ++i) {
        uint32_t pixel = composed[i];
        const unsigned alpha = pixel >> 24;
        const auto straight = [alpha](unsigned channel) {
            return alpha ? std::min(255u, (channel * 255 + alpha / 2) / alpha) : 0u;
        };
        rgba[i] = (alpha << 24) | straight((pixel >> 16) & 255) |
            (straight((pixel >> 8) & 255) << 8) | (straight(pixel & 255) << 16);
    }
    return rgba.data();
}
}
