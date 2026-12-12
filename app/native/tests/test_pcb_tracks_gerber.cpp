#include <doctest.h>

#include <cmath>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>

#include "trinity/engines/PcbEngine.hpp"
#include "trinity/pcb/GerberExport.hpp"
#include "trinity/pcb/PcbDesign.hpp"
#include "trinity/pcb/Validators.hpp"

namespace fs = std::filesystem;

namespace {

trinity::engines::EngineRequest makeReq(const std::string& op,
                                        const trinity::core::Json& params) {
    trinity::engines::EngineRequest req;
    req.engine = "pcb";
    req.operation = op;
    req.parameters = params;
    return req;
}

trinity::pcb::PcbDesign simpleDesign() {
    trinity::pcb::PcbDesign design;
    design.board.widthMm = 30.0;
    design.board.heightMm = 40.0;
    trinity::pcb::Net netA;
    netA.id = 1;
    netA.name = "netA";
    netA.pins = {"U1.1"};
    design.nets.push_back(netA);
    trinity::pcb::Net netB;
    netB.id = 2;
    netB.name = "netB";
    design.nets.push_back(netB);
    trinity::pcb::Component comp;
    comp.ref = "U1";
    comp.value = "test";
    comp.footprint = "SOT-23";
    trinity::pcb::Pin pin;
    pin.number = "1";
    pin.name = "A";
    pin.posMm = {0.0, 0.0};
    pin.net = "netA";
    comp.pins.push_back(pin);
    design.components.push_back(comp);
    trinity::pcb::Footprint sot;
    sot.name = "SOT-23";
    sot.widthMm = 3.0;
    sot.heightMm = 3.0;
    trinity::pcb::FootprintPad pad;
    pad.number = "1";
    pad.posMm = {0.0, 0.0};
    pad.sizeMm = {0.5, 0.8};
    pad.shape = "rect";
    pad.kind = "smd";
    sot.pads.push_back(pad);
    design.footprints["SOT-23"] = sot;
    trinity::pcb::Placement place;
    place.ref = "U1";
    place.xMm = 10.0;
    place.yMm = 10.0;
    design.placements.push_back(place);
    return design;
}

trinity::pcb::TrackSegment track(const std::string& net, double x1, double y1,
                                 double x2, double y2, double width = 0.3) {
    trinity::pcb::TrackSegment t;
    t.net = net;
    t.widthMm = width;
    t.layer = "F.Cu";
    t.x1Mm = x1;
    t.y1Mm = y1;
    t.x2Mm = x2;
    t.y2Mm = y2;
    return t;
}

}  // namespace

TEST_CASE("track segment serializes and round-trips") {
    const trinity::pcb::TrackSegment original =
        track("netA", 1.5, 2.5, 8.75, 40.0, 0.25);
    const auto json = original.toJson();
    const auto restored = trinity::pcb::TrackSegment::fromJson(json);
    CHECK(restored.net == "netA");
    CHECK(restored.widthMm == doctest::Approx(0.25));
    CHECK(restored.x1Mm == doctest::Approx(1.5));
    CHECK(restored.y1Mm == doctest::Approx(2.5));
    CHECK(restored.x2Mm == doctest::Approx(8.75));
    CHECK(restored.y2Mm == doctest::Approx(40.0));
    CHECK(restored.layer == "F.Cu");

    // The whole design round-trips tracks too.
    trinity::pcb::PcbDesign design = simpleDesign();
    design.tracks.push_back(original);
    const auto restoredDesign =
        trinity::pcb::PcbDesign::fromJson(design.toJson());
    REQUIRE(restoredDesign.tracks.size() == 1);
    CHECK(restoredDesign.tracks.front().net == "netA");
    CHECK(restoredDesign.tracks.front().widthMm == doctest::Approx(0.25));
}

TEST_CASE("trace width below the design rule is rejected") {
    trinity::pcb::PcbDesign design = simpleDesign();
    design.tracks.push_back(track("netA", 0.0, 0.0, 10.0, 0.0, 0.05));
    const auto result = trinity::pcb::validatePcbDesign(design);
    CHECK_FALSE(result.passed());
    bool found = false;
    for (const auto& msg : result.messages) {
        if (msg.rule == "trace.width") {
            found = true;
            CHECK(msg.details.value("width_mm", 0.0) ==
                  doctest::Approx(0.05));
        }
    }
    CHECK(found);
}

TEST_CASE("inter-net clearance violation between tracks is rejected") {
    trinity::pcb::PcbDesign design = simpleDesign();
    // Parallel horizontal tracks: centers 0.15 mm apart with 0.25 mm
    // widths → the swept edge gap is −0.10 (overlap), far below the
    // 0.2 mm minimum; off-edge coords keep the board-bounds rule out.
    design.tracks.push_back(track("netA", 2.0, 5.0, 20.0, 5.0, 0.25));
    design.tracks.push_back(track("netB", 2.0, 5.15, 20.0, 5.15, 0.25));
    const auto result = trinity::pcb::validatePcbDesign(design);
    CHECK_FALSE(result.passed());
    bool found = false;
    for (const auto& msg : result.messages) {
        if (msg.rule == "trace.clearance") found = true;
    }
    CHECK(found);
}

TEST_CASE("same-net segments stacked meet (series routing is legal)") {
    trinity::pcb::PcbDesign design = simpleDesign();
    design.tracks.push_back(track("netA", 2.0, 5.0, 20.0, 5.0));
    design.tracks.push_back(track("netA", 20.0, 5.0, 20.0, 20.0));
    // Overlapping same-net segments must not matter (series routing).
    design.tracks.push_back(track("netA", 2.0, 5.0, 10.0, 5.0));
    const auto result = trinity::pcb::validatePcbDesign(design);
    CHECK(result.passed());
}

TEST_CASE("track leaving the board is rejected") {
    trinity::pcb::PcbDesign design = simpleDesign();
    design.tracks.push_back(track("netA", 28.0, 10.0, 40.0, 10.0));
    const auto result = trinity::pcb::validatePcbDesign(design);
    CHECK_FALSE(result.passed());
    bool found = false;
    for (const auto& msg : result.messages) {
        if (msg.rule == "trace.in_bounds") found = true;
    }
    CHECK(found);
}

TEST_CASE("segment distance helper handles touching parallel and crossing") {
    CHECK(trinity::pcb::trackSegmentDistanceMm(0, 0, 10, 0, 5, 0, 5, 5) ==
          doctest::Approx(0.0));  // T-junction touches
    CHECK(trinity::pcb::trackSegmentDistanceMm(0, 0, 10, 0, 0, 2, 10, 2) ==
          doctest::Approx(2.0));  // parallel
    CHECK(trinity::pcb::trackSegmentDistanceMm(0, 0, 10, 0, 5, 2, 5, 8) ==
          doctest::Approx(2.0));  // floor clearance of a true crossing
}

TEST_CASE("gerber file has RS-274X headers, apertures, draws and flashes") {
    trinity::pcb::PcbDesign design = simpleDesign();
    design.tracks.push_back(track("netA", 1.0, 2.0, 9.5, 2.0, 0.25));
    design.tracks.push_back(track("netB", 1.0, 5.0, 9.5, 5.0, 0.5));
    const auto gerber = trinity::pcb::exportGerber(design, "demo");
    REQUIRE(gerber.ok);
    REQUIRE(gerber.layers.size() == 6);
    CHECK(gerber.layers[0].name == "F_Cu");
    CHECK(gerber.layers[0].fileName == "demo-F_Cu.gtl");
    CHECK(gerber.layers[1].name == "B_Cu");
    CHECK(gerber.layers[1].fileName == "demo-B_Cu.gbl");
    CHECK(gerber.layers[2].name == "F_Mask");
    CHECK(gerber.layers[2].fileName == "demo-F_Mask.gts");
    CHECK(gerber.layers[3].name == "B_Mask");
    CHECK(gerber.layers[3].fileName == "demo-B_Mask.gbs");
    CHECK(gerber.layers[4].name == "F_Silkscreen");
    CHECK(gerber.layers[4].fileName == "demo-F_Silkscreen.gto");
    CHECK(gerber.layers[5].name == "Edge_Cuts");
    CHECK(gerber.layers[5].fileName == "demo-Edge_Cuts.gko");
    const std::string& copper = gerber.layers[0].content;
    CHECK(copper.find("%FSLAX46Y46*%") != std::string::npos);
    CHECK(copper.find("%MOMM*%") != std::string::npos);
    CHECK(copper.find("%LPD*%") != std::string::npos);
    CHECK(copper.find("%ADD10C,0.250000*%") != std::string::npos);
    CHECK(copper.find("%ADD11C,0.500000*%") != std::string::npos);
    CHECK(copper.find("D02*") != std::string::npos);
    CHECK(copper.find("D01*") != std::string::npos);
    // One pad flash: U1 placed at (10,10) with the pad at its origin,
    // so the flash lands at exactly 10.0 mm -> 1e6-axis 10000000.
    CHECK(copper.find("X10000000Y10000000D03*") != std::string::npos);
    CHECK(copper.rfind("M02*") == copper.size() - std::string("M02*\n").size());

    // Bottom copper has no tracks or top-side pads, but is still a valid
    // (header-only) file so the fabrication set is complete.
    CHECK(gerber.layers[1].content.find("%FSLAX46Y46*%") != std::string::npos);
    CHECK(gerber.layers[1].content.find("D03*") == std::string::npos);
    // Solder masks carry the pad openings, expanded by 0.1 mm per side.
    CHECK(gerber.layers[2].content.find("%ADD10R,0.700000X1.000000*%") !=
          std::string::npos);
    CHECK(gerber.layers[2].content.find("X10000000Y10000000D03*") !=
          std::string::npos);
    // Top silk draws the 3 x 3 mm body outline.
    CHECK(gerber.layers[4].content.find("%ADD10C,0.120000*%") !=
          std::string::npos);
    CHECK(gerber.layers[4].content.find("D01*") != std::string::npos);
    // One outline aperture + 4 D01 draws on Edge.Cuts.
    const std::string& edge = gerber.layers[5].content;
    CHECK(edge.find("%ADD10C,0.050000*%") != std::string::npos);
    CHECK(edge.rfind("M02*") == edge.size() - std::string("M02*\n").size());
    std::string problem;
    for (const auto& layer : gerber.layers) {
        CHECK(trinity::pcb::verifyGerber(layer.content, problem));
    }
}

TEST_CASE("top silkscreen is clipped away from exposed pads") {
    trinity::pcb::PcbDesign design = simpleDesign();
    design.footprints["SOT-23"].heightMm = 1.0;  // 3.0 x 1.0 body, pad 0.5 x 0.8
    const auto gerber = trinity::pcb::exportGerber(design, "demo");
    REQUIRE(gerber.ok);
    const std::string& silk = gerber.layers[4].content;
    // The pad opening (0.5 x 0.8) grown by the 0.1 mm mask expansion and half
    // the 0.12 mm silk stroke blocks world x [9.59, 10.41], y [9.44, 10.56].
    // The top/bottom body edges at y = 10 +/- 0.5 must be split, not run
    // straight across the pad.
    CHECK(silk.find("X11500000Y10500000D02*\nX8500000Y10500000D01*") ==
          std::string::npos);
    CHECK(silk.find("X11500000Y10500000D02*\nX10410000Y10500000D01*") !=
          std::string::npos);
    CHECK(silk.find("X9590000Y10500000D02*\nX8500000Y10500000D01*") !=
          std::string::npos);
    CHECK(silk.find("X8500000Y9500000D02*\nX9590000Y9500000D01*") !=
          std::string::npos);
    CHECK(silk.find("X10410000Y9500000D02*\nX11500000Y9500000D01*") !=
          std::string::npos);
    size_t draws = 0;
    size_t pos = 0;
    while ((pos = silk.find("D01*", pos)) != std::string::npos) {
        ++draws;
        pos += 4;
    }
    CHECK(draws == 6);  // two split horizontals + two full vertical sides
    std::string problem;
    CHECK(trinity::pcb::verifyGerber(silk, problem));
}

TEST_CASE("gerber export emits vias, copper zone, drill and rounded outline") {
    trinity::pcb::PcbDesign design = simpleDesign();
    design.board.cornerRadiusMm = 2.0;
    design.footprints["SOT-23"].pads[0].kind = "thru_hole";
    design.footprints["SOT-23"].pads[0].drillMm = 0.3;
    trinity::pcb::Via via;
    via.xMm = 5.0;
    via.yMm = 5.0;
    via.diameterMm = 0.8;
    via.drillMm = 0.4;
    via.net = "netA";
    design.vias.push_back(via);
    trinity::pcb::Zone zone;
    zone.net = "netA";
    zone.layer = "B.Cu";
    zone.points = {{1.0, 1.0}, {28.0, 1.0}, {28.0, 38.0}, {1.0, 38.0}};
    design.zones.push_back(zone);

    // IR round-trip keeps the new fields.
    const auto restored = trinity::pcb::PcbDesign::fromJson(design.toJson());
    CHECK(restored.board.cornerRadiusMm == doctest::Approx(2.0));
    REQUIRE(restored.vias.size() == 1);
    CHECK(restored.vias[0].drillMm == doctest::Approx(0.4));
    REQUIRE(restored.zones.size() == 1);
    CHECK(restored.zones[0].points.size() == 4);

    const auto gerber = trinity::pcb::exportGerber(design, "demo");
    REQUIRE(gerber.ok);
    REQUIRE(gerber.layers.size() == 7);
    const auto& bottom = gerber.layers[1].content;
    CHECK(bottom.find("G36*") != std::string::npos);
    CHECK(bottom.find("G37*") != std::string::npos);
    CHECK(bottom.find("X1000000Y1000000D02*") != std::string::npos);
    // Via flash (5 mm) and through-hole pad flash (10 mm) on both coppers.
    CHECK(bottom.find("X5000000Y5000000D03*") != std::string::npos);
    CHECK(gerber.layers[0].content.find("X5000000Y5000000D03*") !=
          std::string::npos);
    CHECK(gerber.layers[0].content.find("X10000000Y10000000D03*") !=
          std::string::npos);
    // Rounded outline uses many short segments, not just four corners.
    const auto& edge = gerber.layers[5].content;
    size_t draws = 0;
    size_t pos = 0;
    while ((pos = edge.find("D01*", pos)) != std::string::npos) {
        ++draws;
        pos += 4;
    }
    CHECK(draws > 4);
    // Drill file holds the TH pad and the via.
    CHECK(gerber.layers[6].name == "PTH_Drill");
    CHECK(gerber.layers[6].fileName == "demo-PTH.drl");
    CHECK(gerber.layers[6].isDrill);
    const auto& drill = gerber.layers[6].content;
    CHECK(drill.find("M48") == 0);
    CHECK(drill.find("METRIC,TZ") != std::string::npos);
    CHECK(drill.find("T1C0.300") != std::string::npos);
    CHECK(drill.find("T2C0.400") != std::string::npos);
    CHECK(drill.find("X10.000Y10.000") != std::string::npos);
    CHECK(drill.find("X5.000Y5.000") != std::string::npos);
    std::string problem;
    CHECK(trinity::pcb::verifyDrill(drill, problem));
    for (const auto& layer : gerber.layers) {
        if (!layer.isDrill) {
            CHECK(trinity::pcb::verifyGerber(layer.content, problem));
        }
    }
}

TEST_CASE("gerber self-verification rejects malformed output") {
    std::string err;
    CHECK_FALSE(trinity::pcb::verifyGerber("not gerber", err));
    CHECK_FALSE(trinity::pcb::verifyGerber(
        "%FSLAX26Y26*%\n%MOMM*%\n%LPD*%\nG01*\nX1000Y1000D01\n", err));
}

TEST_CASE("engine add_track builds tracks and refuses nonsense") {
    trinity::engines::PcbEngine engine;
    auto design =
        engine.execute(makeReq("create_board",
                               {{"name", "t"}, {"width_mm", 30.0},
                                {"height_mm", 40.0}}))
            .result["design"];
    // Unconnected track (empty net) accepted.
    REQUIRE(
        engine.execute(makeReq("add_track",
                               {{"design", design},
                                {"net", ""},
                                {"from", {{"x", 2.0}, {"y", 2.0}}},
                                {"to", {{"x", 10.0}, {"y", 2.0}}},
                                {"width_mm", 0.3}}))
            .success);
    // Unknown net refused.
    const auto bad = engine.execute(makeReq(
        "add_track", {{"design", design}, {"net", "ghost"},
                      {"from", {{"x", 2.0}, {"y", 5.0}}},
                      {"to", {{"x", 10.0}, {"y", 5.0}}}, {"width_mm", 0.3}}));
    CHECK_FALSE(bad.success);
    // Width below the rule minimum refused.
    const auto thin = engine.execute(makeReq(
        "add_track", {{"design", design}, {"net", ""},
                      {"from", {{"x", 2.0}, {"y", 8.0}}},
                      {"to", {{"x", 10.0}, {"y", 8.0}}}, {"width_mm", 0.05}}));
    CHECK_FALSE(thin.success);
}
