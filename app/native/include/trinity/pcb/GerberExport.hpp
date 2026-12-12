#pragma once

// Gerber RS-274X + Excellon manufacturing export. Produces the standard
// two-layer fabrication set:
//
//   <project>-F_Cu.gtl            top copper (tracks, pads, vias, zones)
//   <project>-B_Cu.gbl            bottom copper
//   <project>-F_Mask.gts          top solder-mask openings
//   <project>-B_Mask.gbs          bottom solder-mask openings
//   <project>-F_Silkscreen.gto    top silkscreen body outlines
//   <project>-Edge_Cuts.gko       board outline (optional rounded corners)
//   <project>-PTH.drl             plated drill file (only when holes exist)
//
// Coordinates are Mo=2 / Nd=6 (int64 micro-millimetres written as
// %FSLAX46Y46*%), millimetres, absolute mode. Self-verification rejects
// malformed output rather than shipping it.

#include <string>
#include <vector>

#include "PcbDesign.hpp"

namespace trinity::pcb {

struct GerberLayer {
    std::string name;      // e.g. "F_Cu"
    std::string fileName;  // e.g. "<project>-F_Cu.gtl"
    std::string content;
    bool isDrill = false;  // Excellon file instead of RS-274X

    core::Json toJson() const;
};

struct GerberExport {
    std::vector<GerberLayer> layers;
    bool ok = false;
    std::string error;  // human reason when !ok
};

/// Full fabrication export for a validated PCB design.
GerberExport exportGerber(const PcbDesign& design,
                          const std::string& projectName);

/// RS-274X syntax check: headers, aperture definitions, balanced `%...%`
/// blocks, every command ends with '*' or '%', M02 terminator.
bool verifyGerber(const std::string& content, std::string& errorOut);

/// Excellon syntax check: M48 header, metric units, tool table, M30 end.
bool verifyDrill(const std::string& content, std::string& errorOut);

}  // namespace trinity::pcb
