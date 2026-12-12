#include "trinity/pcb/GerberExport.hpp"

#include <algorithm>
#include <cmath>
#include <iomanip>
#include <map>
#include <sstream>
#include <string>
#include <utility>
#include <vector>

namespace trinity::pcb {

namespace {

// %FSLAX46Y46*%: four integer digits, six fractional digits, millimetres.
// Coordinates are written as integer micro-millimetres.
constexpr double kPi = 3.14159265358979323846;
constexpr double kMaskExpansionMm = 0.1;
constexpr double kSilkWidthMm = 0.12;
constexpr double kEdgeWidthMm = 0.05;
constexpr int kArcSegmentsPerQuarter = 12;

std::string fixed(double value, int decimals = 6) {
    std::ostringstream out;
    out << std::fixed << std::setprecision(decimals) << value;
    return out.str();
}

std::string gerberCoord(double mm) {
    return std::to_string(std::llround(mm * 1e6));
}

std::string commonHead(const std::string& comment) {
    std::ostringstream body;
    body << "G04 " << comment << "*\n";
    body << "%MOMM*%\n";
    body << "%LPD*%\n";
    body << "%FSLAX46Y46*%\n";
    body << "G01*\n";
    return body.str();
}

/// Per-file aperture table. Aperture D-codes start at 10 and are emitted in
/// first-use order before the body.
class ApertureTable {
public:
    int add(const std::string& macro) {
        const auto it = ids_.find(macro);
        if (it != ids_.end()) {
            return it->second;
        }
        const int id = next_++;
        ids_[macro] = id;
        definitions_ << "%ADD" << id << macro << "*%\n";
        return id;
    }

    std::string definitions() const { return definitions_.str(); }

private:
    std::map<std::string, int> ids_;
    int next_ = 10;
    std::ostringstream definitions_;
};

bool rotated90(const Placement& place) {
    return std::fabs(std::fmod(std::fabs(place.rotationDeg), 180.0) - 90.0) < 1e-9;
}

/// Local footprint coordinates to board coordinates. Bottom-side components
/// are mirrored in X (the physical part is flipped over), then rotated.
Vec2 localToWorld(const Placement& place, const Vec2& local) {
    double dx = local.x;
    const double dy = local.y;
    if (place.layer == "B.Cu") {
        dx = -dx;
    }
    const double rad = place.rotationDeg * kPi / 180.0;
    const double c = std::cos(rad);
    const double s = std::sin(rad);
    return Vec2{place.xMm + dx * c - dy * s, place.yMm + dx * s + dy * c};
}

std::string padMacro(const FootprintPad& pad, const Placement& place,
                     double expansionMm) {
    double w = pad.sizeMm.x + 2.0 * expansionMm;
    double h = pad.sizeMm.y + 2.0 * expansionMm;
    if (rotated90(place)) {
        std::swap(w, h);
    }
    if (pad.shape == "circle") {
        return "C," + fixed(pad.sizeMm.x + 2.0 * expansionMm);
    }
    if (pad.shape == "oval") {
        return "O," + fixed(w) + "X" + fixed(h);
    }
    return "R," + fixed(w) + "X" + fixed(h);
}

void flashPad(std::ostringstream& body, ApertureTable& apertures,
              const Placement& place, const FootprintPad& pad,
              double expansionMm) {
    const int aperture = apertures.add(padMacro(pad, place, expansionMm));
    const Vec2 world = localToWorld(place, pad.posMm);
    body << "D" << aperture << "*\n"
         << "X" << gerberCoord(world.x) << "Y" << gerberCoord(world.y)
         << "D03*\n";
}

std::string finishGerber(const std::string& comment, ApertureTable& apertures,
                         const std::string& body) {
    std::ostringstream out;
    out << commonHead(comment) << apertures.definitions() << body << "M02*\n";
    return out.str();
}

std::string buildCopper(const PcbDesign& design, const std::string& layer,
                        const std::string& project) {
    ApertureTable apertures;
    std::ostringstream body;

    for (const auto& track : design.tracks) {
        if (track.layer != layer) {
            continue;
        }
        const int aperture =
            apertures.add("C," + fixed(track.widthMm));
        body << "D" << aperture << "*\n"
             << "X" << gerberCoord(track.x1Mm) << "Y"
             << gerberCoord(track.y1Mm) << "D02*\n"
             << "X" << gerberCoord(track.x2Mm) << "Y"
             << gerberCoord(track.y2Mm) << "D01*\n";
    }

    // Copper zones/pours as filled RS-274X regions.
    for (const auto& zone : design.zones) {
        if (zone.layer != layer || zone.points.size() < 3) {
            continue;
        }
        const int aperture = apertures.add("C,0.100000");
        body << "D" << aperture << "*\n"
             << "G36*\n"
             << "X" << gerberCoord(zone.points.front().x) << "Y"
             << gerberCoord(zone.points.front().y) << "D02*\n";
        for (size_t i = 1; i < zone.points.size(); ++i) {
            body << "X" << gerberCoord(zone.points[i].x) << "Y"
                 << gerberCoord(zone.points[i].y) << "D01*\n";
        }
        body << "X" << gerberCoord(zone.points.front().x) << "Y"
             << gerberCoord(zone.points.front().y) << "D01*\n"
             << "G37*\n";
    }

    for (const auto& place : design.placements) {
        const Component* comp = design.findComponent(place.ref);
        if (comp == nullptr) {
            continue;
        }
        const auto fp = design.footprints.find(comp->footprint);
        if (fp == design.footprints.end()) {
            continue;
        }
        const bool front = place.layer != "B.Cu";
        for (const auto& pad : fp->second.pads) {
            const bool thru = pad.kind == "thru_hole";
            if (!thru && ((layer == "F.Cu") != front)) {
                continue;
            }
            flashPad(body, apertures, place, pad, 0.0);
        }
    }

    for (const auto& via : design.vias) {
        const int aperture = apertures.add("C," + fixed(via.diameterMm));
        body << "D" << aperture << "*\n"
             << "X" << gerberCoord(via.xMm) << "Y" << gerberCoord(via.yMm)
             << "D03*\n";
    }

    return finishGerber("project " + project + " copper " + layer, apertures,
                        body.str());
}

std::string buildMask(const PcbDesign& design, const std::string& layer,
                      const std::string& project) {
    const bool front = layer == "F_Mask";
    ApertureTable apertures;
    std::ostringstream body;
    for (const auto& place : design.placements) {
        const Component* comp = design.findComponent(place.ref);
        if (comp == nullptr) {
            continue;
        }
        const auto fp = design.footprints.find(comp->footprint);
        if (fp == design.footprints.end()) {
            continue;
        }
        const bool placeFront = place.layer != "B.Cu";
        for (const auto& pad : fp->second.pads) {
            if (pad.kind != "thru_hole" && (placeFront != front)) {
                continue;
            }
            flashPad(body, apertures, place, pad, kMaskExpansionMm);
        }
    }
    return finishGerber("project " + project + " solder mask " + layer,
                        apertures, body.str());
}

struct Rect {
    double x0 = 0.0;
    double y0 = 0.0;
    double x1 = 0.0;
    double y1 = 0.0;
};

/// Axis-aligned world box of a pad on one side, grown by `expansionMm`.
/// Rotations are 90-degree multiples, so swapping w/h keeps the box exact.
Rect padWorldRect(const Placement& place, const FootprintPad& pad,
                  double expansionMm) {
    double w = pad.sizeMm.x + 2.0 * expansionMm;
    double h = pad.sizeMm.y + 2.0 * expansionMm;
    if (rotated90(place)) {
        std::swap(w, h);
    }
    const Vec2 center = localToWorld(place, pad.posMm);
    return Rect{center.x - w / 2.0, center.y - h / 2.0, center.x + w / 2.0,
                center.y + h / 2.0};
}

/// Liang-Barsky segment/rectangle intersection. Returns the covered parameter
/// interval [t0, t1] or false when the segment misses the rectangle.
bool clipSegmentToRect(const Vec2& a, const Vec2& b, const Rect& rect,
                       double& t0, double& t1) {
    const double dx = b.x - a.x;
    const double dy = b.y - a.y;
    const double p[4] = {-dx, dx, -dy, dy};
    const double q[4] = {a.x - rect.x0, rect.x1 - a.x, a.y - rect.y0,
                         rect.y1 - a.y};
    double enter = 0.0;
    double exit = 1.0;
    for (int i = 0; i < 4; ++i) {
        if (std::fabs(p[i]) < 1e-15) {
            if (q[i] < 0.0) {
                return false;  // parallel and outside this edge
            }
            continue;
        }
        const double t = q[i] / p[i];
        if (p[i] < 0.0) {
            if (t > exit) return false;
            enter = std::max(enter, t);
        } else {
            if (t < enter) return false;
            exit = std::min(exit, t);
        }
    }
    t0 = enter;
    t1 = exit;
    return enter <= exit;
}

/// Draw a segment with the portions inside any obstacle rectangle removed.
/// Used so silkscreen never sits on an exposed pad (a real DFM defect).
void drawSegmentAvoiding(std::ostringstream& body, int aperture, const Vec2& a,
                         const Vec2& b, const std::vector<Rect>& obstacles) {
    std::vector<std::pair<double, double>> blocked;
    for (const auto& rect : obstacles) {
        double t0 = 0.0;
        double t1 = 0.0;
        if (clipSegmentToRect(a, b, rect, t0, t1)) {
            blocked.emplace_back(t0, t1);
        }
    }
    std::sort(blocked.begin(), blocked.end());
    std::vector<std::pair<double, double>> free;
    double cursor = 0.0;
    for (const auto& [start, stop] : blocked) {
        if (start > cursor) {
            free.emplace_back(cursor, start);
        }
        cursor = std::max(cursor, stop);
    }
    if (cursor < 1.0) {
        free.emplace_back(cursor, 1.0);
    }
    for (const auto& [start, stop] : free) {
        if (stop - start < 1e-6) {
            continue;
        }
        const Vec2 p0{a.x + (b.x - a.x) * start, a.y + (b.y - a.y) * start};
        const Vec2 p1{a.x + (b.x - a.x) * stop, a.y + (b.y - a.y) * stop};
        body << "D" << aperture << "*\n"
             << "X" << gerberCoord(p0.x) << "Y" << gerberCoord(p0.y)
             << "D02*\n"
             << "X" << gerberCoord(p1.x) << "Y" << gerberCoord(p1.y)
             << "D01*\n";
    }
}

std::string buildTopSilk(const PcbDesign& design, const std::string& project) {
    ApertureTable apertures;
    std::ostringstream body;

    // Every top-side mask opening, grown by half the silk stroke so the
    // printed line cannot touch bare copper.
    std::vector<Rect> openings;
    for (const auto& place : design.placements) {
        const Component* comp = design.findComponent(place.ref);
        if (comp == nullptr) {
            continue;
        }
        const auto fp = design.footprints.find(comp->footprint);
        if (fp == design.footprints.end()) {
            continue;
        }
        const bool placeFront = place.layer != "B.Cu";
        for (const auto& pad : fp->second.pads) {
            if (pad.kind != "thru_hole" && !placeFront) {
                continue;
            }
            openings.push_back(padWorldRect(
                place, pad, kMaskExpansionMm + kSilkWidthMm / 2.0));
        }
    }

    const int aperture = apertures.add("C," + fixed(kSilkWidthMm));
    for (const auto& place : design.placements) {
        if (place.layer == "B.Cu") {
            continue;  // top silkscreen only
        }
        const Component* comp = design.findComponent(place.ref);
        if (comp == nullptr) {
            continue;
        }
        const auto fp = design.footprints.find(comp->footprint);
        if (fp == design.footprints.end() || fp->second.widthMm <= 0.0 ||
            fp->second.heightMm <= 0.0) {
            continue;
        }
        const double hw = fp->second.widthMm / 2.0;
        const double hh = fp->second.heightMm / 2.0;
        const Vec2 corners[4] = {localToWorld(place, Vec2{-hw, -hh}),
                                 localToWorld(place, Vec2{hw, -hh}),
                                 localToWorld(place, Vec2{hw, hh}),
                                 localToWorld(place, Vec2{-hw, hh})};
        for (int i = 0; i < 4; ++i) {
            drawSegmentAvoiding(body, aperture, corners[i],
                                corners[(i + 1) % 4], openings);
        }
    }
    return finishGerber("project " + project + " silkscreen F.SilkS", apertures,
                        body.str());
}

void appendArc(std::vector<Vec2>& points, double cx, double cy, double radius,
               double startRad, double endRad, int segments) {
    for (int i = 1; i <= segments; ++i) {
        const double angle =
            startRad + (endRad - startRad) * static_cast<double>(i) / segments;
        points.push_back(Vec2{cx + radius * std::cos(angle),
                              cy + radius * std::sin(angle)});
    }
}

std::vector<Vec2> outlinePoints(const BoardOutline& board) {
    const double x0 = board.originMm.x;
    const double y0 = board.originMm.y;
    const double x1 = x0 + board.widthMm;
    const double y1 = y0 + board.heightMm;
    const double r = board.cornerRadiusMm;
    std::vector<Vec2> points;
    if (r <= 0.0) {
        points = {Vec2{x0, y0}, Vec2{x1, y0}, Vec2{x1, y1}, Vec2{x0, y1}};
        return points;
    }
    const double halfPi = kPi / 2.0;
    points.push_back(Vec2{x0 + r, y0});
    points.push_back(Vec2{x1 - r, y0});
    appendArc(points, x1 - r, y0 + r, r, -halfPi, 0.0, kArcSegmentsPerQuarter);
    points.push_back(Vec2{x1, y1 - r});
    appendArc(points, x1 - r, y1 - r, r, 0.0, halfPi, kArcSegmentsPerQuarter);
    points.push_back(Vec2{x0 + r, y1});
    appendArc(points, x0 + r, y1 - r, r, halfPi, 2.0 * halfPi,
              kArcSegmentsPerQuarter);
    points.push_back(Vec2{x0, y0 + r});
    appendArc(points, x0 + r, y0 + r, r, 2.0 * halfPi, 3.0 * halfPi,
              kArcSegmentsPerQuarter);
    // The final arc returns to the first point; drop the duplicate and let
    // the draw loop close explicitly.
    if (!points.empty()) {
        const Vec2& first = points.front();
        const Vec2& last = points.back();
        if (std::fabs(first.x - last.x) < 1e-9 &&
            std::fabs(first.y - last.y) < 1e-9) {
            points.pop_back();
        }
    }
    return points;
}

std::string buildOutline(const PcbDesign& design, const std::string& project) {
    ApertureTable apertures;
    std::ostringstream body;
    const std::vector<Vec2> points = outlinePoints(design.board);
    const int aperture = apertures.add("C," + fixed(kEdgeWidthMm));
    body << "D" << aperture << "*\n"
         << "X" << gerberCoord(points.front().x) << "Y"
         << gerberCoord(points.front().y) << "D02*\n";
    for (size_t i = 1; i < points.size(); ++i) {
        body << "X" << gerberCoord(points[i].x) << "Y"
             << gerberCoord(points[i].y) << "D01*\n";
    }
    body << "X" << gerberCoord(points.front().x) << "Y"
         << gerberCoord(points.front().y) << "D01*\n";
    return finishGerber("project " + project + " board outline Edge.Cuts",
                        apertures, body.str());
}

std::string buildDrill(const PcbDesign& design, const std::string& project,
                       int& holeCountOut) {
    std::map<double, std::vector<Vec2>> holes;
    for (const auto& place : design.placements) {
        const Component* comp = design.findComponent(place.ref);
        if (comp == nullptr) {
            continue;
        }
        const auto fp = design.footprints.find(comp->footprint);
        if (fp == design.footprints.end()) {
            continue;
        }
        for (const auto& pad : fp->second.pads) {
            if (pad.kind != "thru_hole") {
                continue;
            }
            holes[pad.drillMm].push_back(localToWorld(place, pad.posMm));
        }
    }
    for (const auto& via : design.vias) {
        holes[via.drillMm].push_back(Vec2{via.xMm, via.yMm});
    }
    holeCountOut = 0;
    for (const auto& [diameter, points] : holes) {
        (void)diameter;
        holeCountOut += static_cast<int>(points.size());
    }
    if (holes.empty()) {
        return "";
    }

    std::ostringstream out;
    out << "M48\n"
        << ";DRILL file " << project << "\n"
        << ";FORMAT={-:-/ absolute / metric / decimal}\n"
        << "FMAT,2\n"
        << "METRIC,TZ\n";
    int tool = 1;
    std::map<double, int> toolIds;
    for (const auto& [diameter, points] : holes) {
        (void)points;
        toolIds[diameter] = tool;
        out << "T" << tool << "C" << fixed(diameter, 3) << "\n";
        ++tool;
    }
    out << "%\nG90\nG05\n";
    for (const auto& [diameter, points] : holes) {
        out << "T" << toolIds[diameter] << "\n";
        for (const auto& point : points) {
            out << "X" << fixed(point.x, 3) << "Y" << fixed(point.y, 3)
                << "\n";
        }
    }
    out << "T0\nM30\n";
    return out.str();
}

}  // namespace

core::Json GerberLayer::toJson() const {
    return core::Json{{"name", name},
                      {"file_name", fileName},
                      {"content", content},
                      {"kind", isDrill ? "drill" : "gerber"}};
}

bool verifyGerber(const std::string& content, std::string& errorOut) {
    if (content.find("%FSLAX") == std::string::npos) {
        errorOut = "Missing %FSLAX format header";
        return false;
    }
    if (content.find("%MOMM*%") == std::string::npos) {
        errorOut = "Missing %MOMM*% unit header";
        return false;
    }
    if (content.find("%LPD*%") == std::string::npos) {
        errorOut = "Missing %LPD*% polarity header";
        return false;
    }
    size_t percentSigns = 0;
    for (char c : content) {
        if (c == '%') ++percentSigns;
    }
    if (percentSigns % 2 != 0) {
        errorOut = "Unbalanced extended command % pair";
        return false;
    }
    // Every command line ends with '*' or closes a block with '%'.
    std::istringstream lines(content);
    std::string line;
    while (std::getline(lines, line)) {
        if (!line.empty() && line.back() == '\r') line.pop_back();
        if (line.empty()) continue;
        if (line.back() != '*' && line.back() != '%') {
            errorOut = "Command without terminator '*' or '%': " + line;
            return false;
        }
    }
    if (content.find("M02*") == std::string::npos) {
        errorOut = "Missing M02* end-of-program";
        return false;
    }
    return true;
}

bool verifyDrill(const std::string& content, std::string& errorOut) {
    if (content.rfind("M48", 0) != 0) {
        errorOut = "Missing M48 drill header";
        return false;
    }
    if (content.find("METRIC") == std::string::npos) {
        errorOut = "Missing METRIC units header";
        return false;
    }
    if (content.find("%\nG90") == std::string::npos) {
        errorOut = "Missing tool-table terminator / absolute mode";
        return false;
    }
    if (content.find("M30") == std::string::npos) {
        errorOut = "Missing M30 end-of-program";
        return false;
    }
    return true;
}

GerberExport exportGerber(const PcbDesign& design,
                          const std::string& projectName) {
    GerberExport out;
    if (design.board.widthMm <= 0.0 || design.board.heightMm <= 0.0) {
        out.error = "Cannot export a board with non-positive dimensions";
        return out;
    }
    if (!std::isfinite(design.board.cornerRadiusMm) ||
        design.board.cornerRadiusMm < 0.0 ||
        design.board.cornerRadiusMm >
            std::min(design.board.widthMm, design.board.heightMm) / 2.0 +
                1e-9) {
        out.error = "Board corner radius must be in [0, min(width, height)/2]";
        return out;
    }
    for (const auto& place : design.placements) {
        const Component* comp = design.findComponent(place.ref);
        if (comp == nullptr) {
            out.error = "Placement references unknown component '" + place.ref +
                        "'";
            return out;
        }
        const auto fp = design.footprints.find(comp->footprint);
        if (fp == design.footprints.end()) {
            out.error = "Component '" + comp->ref + "' uses unknown footprint '" +
                        comp->footprint + "'";
            return out;
        }
        for (const auto& pad : fp->second.pads) {
            if (pad.kind == "thru_hole" &&
                (!std::isfinite(pad.drillMm) || pad.drillMm <= 0.0 ||
                 pad.drillMm >= std::min(pad.sizeMm.x, pad.sizeMm.y))) {
                out.error = "Through-hole pad '" + comp->ref + "." + pad.number +
                            "' needs 0 < drill < pad size";
                return out;
            }
        }
    }
    for (const auto& via : design.vias) {
        if (!std::isfinite(via.xMm) || !std::isfinite(via.yMm) ||
            !std::isfinite(via.diameterMm) || !std::isfinite(via.drillMm) ||
            via.diameterMm <= 0.0 || via.drillMm <= 0.0 ||
            via.drillMm >= via.diameterMm) {
            out.error = "Via needs positive drill < diameter";
            return out;
        }
    }
    for (const auto& zone : design.zones) {
        if (zone.points.size() < 3) {
            out.error = "Copper zone needs at least 3 points";
            return out;
        }
        if (zone.layer != "F.Cu" && zone.layer != "B.Cu") {
            out.error = "Copper zone layer must be 'F.Cu' or 'B.Cu'";
            return out;
        }
    }

    const std::string project =
        projectName.empty() ? std::string("trinity_pcb") : projectName;

    out.layers.push_back(GerberLayer{"F_Cu", project + "-F_Cu.gtl",
                                     buildCopper(design, "F.Cu", project),
                                     false});
    out.layers.push_back(GerberLayer{"B_Cu", project + "-B_Cu.gbl",
                                     buildCopper(design, "B.Cu", project),
                                     false});
    out.layers.push_back(GerberLayer{"F_Mask", project + "-F_Mask.gts",
                                     buildMask(design, "F_Mask", project),
                                     false});
    out.layers.push_back(GerberLayer{"B_Mask", project + "-B_Mask.gbs",
                                     buildMask(design, "B_Mask", project),
                                     false});
    out.layers.push_back(GerberLayer{"F_Silkscreen",
                                     project + "-F_Silkscreen.gto",
                                     buildTopSilk(design, project), false});
    out.layers.push_back(GerberLayer{"Edge_Cuts", project + "-Edge_Cuts.gko",
                                     buildOutline(design, project), false});

    int holeCount = 0;
    const std::string drill = buildDrill(design, project, holeCount);
    if (!drill.empty()) {
        out.layers.push_back(GerberLayer{"PTH_Drill", project + "-PTH.drl",
                                         drill, true});
    }

    // Self-verify every layer before reporting success �?" never ship
    // malformed manufacturing data.
    for (const auto& layer : out.layers) {
        std::string problem;
        const bool ok = layer.isDrill ? verifyDrill(layer.content, problem)
                                      : verifyGerber(layer.content, problem);
        if (!ok) {
            out.layers.clear();
            out.error = "Generated " +
                        std::string(layer.isDrill ? "drill" : "Gerber") +
                        " for " + layer.name +
                        " failed self-verification: " + problem;
            return out;
        }
    }
    out.ok = true;
    return out;
}

}  // namespace trinity::pcb
