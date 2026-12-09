// SPDX-License-Identifier: GPL-2.0-or-later
#include "PrinterFace.h"
#include <cstdio>
#include <algorithm>
#include <cmath>
extern "C" {
#include "face/face_raster.h"
}
namespace printer {
Face::~Face() {
    np_face_layout_free(&layout);
    np_face_free(body);
    np_face_free(carriage);
}
bool Face::load(char *error, size_t size) {
    auto read = [&](const char *path) -> np_face * {
        FILE *file = fopen(path, "rb");
        if (!file) {
            snprintf(error, size, "Could not load %s.", path);
            return nullptr;
        }
        std::vector<char> bytes;
        char buffer[4096];
        size_t count;
        while ((count = fread(buffer, 1, sizeof buffer, file)))
            bytes.insert(bytes.end(), buffer, buffer + count);
        fclose(file);
        return np_printer_face(bytes.data(), bytes.size(), error, size);
    };
    if (!body) body = read("/printer/82240.face");
    if (!carriage) carriage = read("/printer/head.face");
    return body && carriage;
}
bool Face::prepare(Frame f, bool on, double switchPosition) {
    bool resized = !ready || f.w!=layout.width || f.h!=layout.height;
    ready=false;
    if (resized) {
        np_face_layout_free(&layout);
        if (!np_face_resolve(body,f.w,f.h,&layout)) return false;
        pixels.resize(size_t(f.w)*f.h);
        RECT box = f.head(0);
        int w=box.right-box.left, h=box.bottom-box.top;
        headPixels.resize(size_t(w)*h);
        np_face_layout head{};
        bool ok=np_face_resolve(carriage,f.w,f.h,&head) && np_printer_paint_box(&head,{0,0,w,h},headPixels.data(),w);
        np_face_layout_free(&head);
        if (!ok) return false;
        offset=0;
    }
    int next = int(std::lround((switchPosition-int(on))*32*f.w/designWidth));
    if (!resized && power==on && next==offset) { ready=true; return true; }
    for (size_t i=0;i<layout.draw_count;++i) {
        auto &d=layout.draw[i];
        if (d.when==1 && d.kind==NP_FACE_RECT) d.x+=next-offset;
    }
    power=on;
    offset=next;
    layout.position[0]=on;
    if (resized) { ready=np_face_paint(body,&layout,pixels.data()); return ready; }
    auto repaint = [&](RECT r) {
        return np_printer_paint_box(&layout,{int(r.left),int(r.top),int(r.right-r.left),
                                    int(r.bottom-r.top)},pixels.data()+r.top*f.w+r.left,f.w);
    };
    ready=repaint(f.rect(60,1010,226,1105)) && repaint(f.rect(286,1615,340,1642));
    return ready;
}
}
