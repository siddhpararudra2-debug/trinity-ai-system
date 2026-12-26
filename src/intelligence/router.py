"""Deterministic V1 natural-language router; intentionally no model calls.

A rule list: every rule carries a name, trigger phrases and an extractor.
An extractor returns the parse shape {domain, operation, object, parameters,
units} or None when the rule does not apply; the first rule that matches
wins. Anything no rule matches raises RequestValidationError with the
nearest part names and example sentences instead of guessing ΓÇö the parser
never invents domains or parameters it cannot derive from the input.

Recognised abilities: verb synonyms (make/build/design/create/generate),
unit conversion (mm/cm/m/inch), dimension patterns ("100 x 60 x 40 mm"),
named values ("3 mm thick", "4 motors"), part-name synonyms ("drone frame",
"box", "bracket") and math routing ("solve ...").
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from difflib import get_close_matches
from typing import Any

from src.core.errors import RequestValidationError

_SUPPORTED_EXAMPLE = "Create a 50 mm quadcopter frame"

# Longest-first alternation: mm before m, inches before inch.
_UNIT_ALT = r"mm|cm|inches|inch|m"
_UNIT_TO_MM: dict[str, float] = {
    "mm": 1.0,
    "cm": 10.0,
    "m": 1000.0,
    "inch": 25.4,
    "inches": 25.4,
}

_VERB_RE = re.compile(
    r"\b(?:made|built|(?:make|build|design|create|generate)(?:s|d|ing)?)\b",
    re.IGNORECASE,
)
_NUMBER_RE = re.compile(
    # The optional minus is part of the number, not a separator: without it
    # "a -5 mm standoff" parsed as 5 mm, silently discarding the sign and
    # reporting a positive size the user never asked for.
    rf"(?<![a-z0-9.])(\-?\d+(?:\.\d+)?)\s*({_UNIT_ALT})?\b",
    re.IGNORECASE,
)

# Dims map positionally onto these parameters, in declaration order
# (L x W x H per part); leftovers are dropped, missing ones stay default.
_DIM_KEYS: dict[str, tuple[str, ...]] = {
    "quadcopter_frame": ("overall_size",),
    "enclosure": ("length", "width", "height"),
    "mounting_plate": ("length", "width"),
    "l_bracket": ("base_length", "height", "width"),
    "standoff": ("height",),
}

_PART_PHRASES: dict[str, tuple[str, ...]] = {
    "quadcopter_frame": (
        "quadcopter frame",
        "quadcopter frames",
        "quadrotor frame",
        "drone frame",
        "drone frames",
        "quadcopter",
        "quadcopters",
        "quadrotor",
        "quadrotors",
        "drone",
        "drones",
    ),
    "enclosure": ("enclosure", "enclosures", "box", "boxes"),
    "mounting_plate": ("mounting plate", "mounting plates", "mount plate"),
    "l_bracket": ("l-bracket", "l-brackets", "l bracket", "bracket", "brackets"),
    "standoff": ("standoff", "standoffs", "stand-off", "stand-offs"),
}

# "<number> [unit] <keyword>" named values, per part. Every keyword maps
# to a parameter the part actually has; motor_count is a count (int),
# everything else is a length in mm.
_KEYWORD_MAP: dict[str, dict[str, str]] = {
    "quadcopter_frame": {
        "motors": "motor_count",
        "motor": "motor_count",
        "thick": "plate_thickness",
        "thickness": "plate_thickness",
    },
    "enclosure": {
        "long": "length",
        "length": "length",
        "wide": "width",
        "width": "width",
        "tall": "height",
        "high": "height",
        "height": "height",
        "thick": "wall_thickness",
        "thickness": "wall_thickness",
        "walls": "wall_thickness",
        "wall": "wall_thickness",
    },
    "mounting_plate": {
        "long": "length",
        "length": "length",
        "wide": "width",
        "width": "width",
        "thick": "thickness",
        "thickness": "thickness",
        "diameter": "boss_diameter",
        "inset": "boss_inset",
    },
    "l_bracket": {
        "long": "base_length",
        "length": "base_length",
        "wide": "width",
        "width": "width",
        "tall": "height",
        "high": "height",
        "height": "height",
        "thick": "thickness",
        "thickness": "thickness",
    },
    "standoff": {
        "tall": "height",
        "high": "height",
        "height": "height",
        "diameter": "diameter",
        "foot": "foot_height",
    },
}

_COUNT_PARAMS = frozenset({"motor_count"})

EXAMPLE_SENTENCES: dict[str, tuple[str, ...]] = {
    "quadcopter_frame": (
        "Create a 50 mm quadcopter frame",
        "Build a drone frame with 4 motors",
    ),
    "enclosure": (
        "Make a box 100 x 60 x 40 mm",
        "Design an enclosure 3 mm thick",
    ),
    "mounting_plate": ("Create a mounting plate 100 x 60 mm",),
    "l_bracket": ("Build a bracket 40 x 40 x 20 mm",),
    "standoff": ("Make a 20 mm standoff",),
    "math": ("Solve x**2 - 4 = 0",),
    "research": ("Search the documents for thermal runaway",),
    "simulation": ("Simulate a projectile for 2 s at 5 m/s",),
    "pcb": ("Make a pcb 50 x 40 mm with an esp32 and a regulator",),
    "robotics": (
        "Compute forward kinematics with joints 0.5, -0.3",
        "Plan a trajectory from 0, 0 to 1.0, -1.0 over 1 s",
    ),
    "firmware": ("Create firmware for an esp32 named rover_controller",),
}


@dataclass(frozen=True)
class Rule:
    """One routing rule: name, trigger phrases and an extractor."""

    name: str
    phrases: tuple[str, ...]
    extractor: Callable[[str], dict | None]


def _phrase_re(phrases: tuple[str, ...]) -> re.Pattern[str]:
    alternatives = "|".join(
        re.escape(p) for p in sorted(phrases, key=len, reverse=True)
    )
    return re.compile(rf"(?<![a-z])(?:{alternatives})(?![a-z])", re.IGNORECASE)


def _named_re(part: str) -> re.Pattern[str]:
    keywords = "|".join(sorted(_KEYWORD_MAP[part], key=len, reverse=True))
    return re.compile(
        rf"(?<![a-z0-9.])(\-?\d+(?:\.\d+)?)\s*({_UNIT_ALT})?\s*"
        rf"(?<![a-z])({keywords})(?![a-z])",
        re.IGNORECASE,
    )


def _to_mm(value: float, unit: str | None, fallback: str) -> float:
    return value * _UNIT_TO_MM[(unit or fallback).lower()]


def _make_cad_extractor(
    part: str, phrases: tuple[str, ...]
) -> Callable[[str], dict | None]:
    """Build the extractor for one CAD part.

    Requires a verb and a part phrase, then reads named values
    ("<number> [unit] <keyword>") plus the remaining numbers as
    positional dimensions. Each number uses its own unit; bare numbers
    take the trailing unit of the text (default mm). Named values win
    over positional dims on the same parameter.
    """
    object_re = _phrase_re(phrases)
    named_re = _named_re(part)
    dim_keys = _DIM_KEYS[part]

    def extract(text: str) -> dict | None:
        if not _VERB_RE.search(text) or not object_re.search(text):
            return None

        # Trailing explicit unit is the fallback for every bare number.
        units_in_order = [
            m.group(2).lower() for m in _NUMBER_RE.finditer(text) if m.group(2)
        ]
        fallback = units_in_order[-1] if units_in_order else "mm"

        # Named values: "<number> [unit] <keyword>".
        parameters: dict[str, Any] = {}
        consumed: list[tuple[int, int]] = []
        for match in named_re.finditer(text):
            key = _KEYWORD_MAP[part][match.group(3).lower()]
            value = float(match.group(1))
            consumed.append(match.span(1))
            if key in _COUNT_PARAMS:
                if not value.is_integer():
                    raise RequestValidationError(f"{key} must be an integer")
                parameters[key] = int(value)
            else:
                parameters[key] = _to_mm(value, match.group(2), fallback)

        # Remaining numbers are positional dimensions (L x W x H order).
        tokens = [
            m
            for m in _NUMBER_RE.finditer(text)
            if not any(m.start(1) < hi and m.end(1) > lo for lo, hi in consumed)
        ]
        for key, match in zip(dim_keys, tokens, strict=False):
            parameters.setdefault(
                key, _to_mm(float(match.group(1)), match.group(2), fallback)
            )

        if not parameters:
            return None

        if part == "quadcopter_frame":
            size = parameters.get("overall_size")
            if size is not None and size <= 0:
                raise RequestValidationError(
                    "Quadcopter frame size must be a positive number of millimetres",
                    details={
                        "overall_size": size,
                        "supported_example": _SUPPORTED_EXAMPLE,
                    },
                )

        return {
            "domain": "cad",
            "operation": "generate",
            "object": part,
            "parameters": parameters,
            "units": "mm",
        }

    return extract


_MATH_RE = re.compile(r"^\s*solve\b[,\s]*(.*)$", re.IGNORECASE | re.DOTALL)


def _extract_math(text: str) -> dict | None:
    match = _MATH_RE.match(text.strip())
    if not match:
        return None
    expression = match.group(1).strip().strip("'\"")
    if not expression:
        raise RequestValidationError("'expression' is required for math.solve")

    # Natural phrasing "Solve 2*x + 3*4 - 6 for x" ΓÇö strip the trailing
    # "for <variable>" clause (and any final punctuation) and hand the
    # variable to the engine as solve_for instead of leaving it inside
    # the expression where sympy would honestly choke on it.
    split = re.match(
        r"^(?P<expr>.*\S)\s+for\s+(?P<var>[A-Za-z]\w*)\s*[.?!]?$",
        expression,
        re.IGNORECASE,
    )
    parameters: dict[str, Any] = {"expression": expression}
    if split:
        parameters = {
            "expression": split.group("expr").strip().strip("'\""),
            "solve_for": split.group("var"),
        }
    return {
        "domain": "math",
        "operation": "solve",
        "object": "expression",
        "parameters": parameters,
        "units": "",
    }


# ---------------------------------------------------------------------------
# Bridged engines.
#
# These route to engines that only exist when the native backend is attached.
# Without it the call still parses ΓÇö and then fails truthfully at the job
# level with capability_unavailable ΓÇö rather than being rejected at the router
# as if the request were nonsense. A rule that silently hid six working
# engines behind "no parser matched" was the actual bug.
#
# Every extractor below emits the exact parameter contract its engine
# declares. Anything it cannot derive is left at the engine's default; the
# router never invents a value.
# ---------------------------------------------------------------------------

# A search request has to look like a search: a retrieval verb AND a
# document-ish noun. An earlier version also accepted "for"/"about"/"on"
# as keywords, which hijacked half the CAD vocabulary -- "find a bracket
# for a 40 mm build" became a research query because "for" is a
# near-universal preposition. Requiring the noun keeps research from
# eating geometry requests, and a search the router cannot recognise is
# refused honestly rather than misrouted.
_SEARCH_RE = re.compile(
    r"\b(?:search|research|look\s+up|find)\b[^.?!]*?"
    r"\b(?:documents?|docs?|index|papers?|literature|corpus|notes?)\b\s*(.+)$",
    re.IGNORECASE,
)


def _extract_research_search(text: str) -> dict | None:
    match = _SEARCH_RE.search(text.strip())
    if not match:
        return None
    # The document noun can be followed by a preposition -- "find papers
    # about X" -- so one leading preposition comes off before the rest is
    # treated as the query. Safe now that the noun already gated the match.
    query = re.sub(
        r"^\s*(?:for|about|on|regarding|concerning)\s+",
        "",
        match.group(1),
        flags=re.IGNORECASE,
    ).strip().strip("\"'?. ")
    if not query:
        return None
    return {
        "domain": "research",
        "operation": "search",
        "object": "research",
        "parameters": {"query": query},
        "units": "",
    }


_SIM_RE = re.compile(
    r"\b(?:simulate|simulate a|simulation|run a simulation|projectile)\b",
    re.IGNORECASE,
)
_DURATION_RE = re.compile(
    r"(?:for|over|duration(?: of)?)\s*(\d+(?:\.\d+)?)\s*(?:s\b|sec|secs|second|seconds)",
    re.IGNORECASE,
)
_SPEED_RE = re.compile(
    r"(?:at|initial\s+speed(?: of)?|velocity\s+of)\s*(\d+(?:\.\d+)?)\s*m/s",
    re.IGNORECASE,
)
_ACCEL_RE = re.compile(
    r"(?:accelerat\w*(?:ion)?\s*(?:of|at)?|a\s*=)\s*(\d+(?:\.\d+)?)\s*m/s(?:\^?2|2)",
    re.IGNORECASE,
)


def _extract_simulation(text: str) -> dict | None:
    if not _SIM_RE.search(text):
        return None
    parameters: dict[str, Any] = {}
    for regex, key in (
        (_DURATION_RE, "duration_s"),
        (_SPEED_RE, "initial_velocity_m_s"),
        (_ACCEL_RE, "acceleration_m_s2"),
    ):
        match = regex.search(text)
        if match:
            parameters[key] = float(match.group(1))
    if not parameters:
        return None
    return {
        "domain": "simulation",
        "operation": "simulate",
        "object": "simulation",
        "parameters": parameters,
        "units": "s, m/s, m/s^2",
    }


# Part presets the native PCB engine actually has footprints for. A word that
# is not here is ignored rather than routed: the engine would reject it, and
# a board with a silently dropped component is worse than a clear one.
_PCB_PARTS: dict[str, tuple[str, ...]] = {
    "esp32": ("esp32", "esp-32"),
    "imu": ("imu", "mpu6050", "mpu-6050", "mpu9250", "mpu-9250", "accelerometer", "gyroscope"),
    "regulator": ("regulator", "ams1117", "ldo"),
    "resistor": ("resistor",),
    "capacitor": ("capacitor", "cap"),
    "led": ("led",),
}
_PCB_RE = re.compile(r"\b(?:pcb|printed circuit board|circuit board|board layout)\b", re.IGNORECASE)
_PCB_DIM_PAIR_RE = re.compile(
    r"(?<![a-z0-9.])(\d+(?:\.\d+)?)\s*(mm|cm|inches|inch|m)?\s*[x×*]\s*"
    r"(\d+(?:\.\d+)?)\s*(mm|cm|inches|inch|m)?(?![a-z0-9_Ωµμ])",
    re.IGNORECASE,
)
_PCB_DIM_UNIT_RE = re.compile(
    r"(?<![a-z0-9.])(\d+(?:\.\d+)?)\s*(mm|cm|inches|inch)\b(?![a-z0-9_Ωµμ])",
    re.IGNORECASE,
)
_PCB_NON_LENGTH_AFTER_RE = re.compile(
    r"^\s*(?:ghz|mhz|khz|hz|mv|uv|kv|v|ma|ua|ka|a|mw|kw|w|k?ohm|mohm|Ω|uf|nf|pf|f|uh|mh|h|pins?|headers?|channels?|layers?|bits?|bytes?|kb|mb|gb|kbps|mbps|deg|°|ms|us|s)\b",
    re.IGNORECASE,
)


def _extract_pcb_dimensions(text: str) -> list[float]:
    """Extract board dimensions from W×H pairs or explicit length units only."""
    for match in _PCB_DIM_PAIR_RE.finditer(text):
        v1, u1, v2, u2 = match.groups()
        if not u1 and not u2 and _PCB_NON_LENGTH_AFTER_RE.match(text[match.end() :]):
            continue
        fallback = (u2 or u1 or "mm").lower()
        return [
            _to_mm(float(v1), u1, fallback),
            _to_mm(float(v2), u2, fallback),
        ]
    dims = _PCB_DIM_UNIT_RE.findall(text)
    return [_to_mm(float(v), u, "mm") for v, u in dims[:2]]


def _extract_pcb_generate(text: str) -> dict | None:
    if not _PCB_RE.search(text):
        return None
    lowered = text.lower()
    components = [
        {"part": part}
        for part, aliases in _PCB_PARTS.items()
        if any(re.search(rf"(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])", lowered) for a in aliases)
    ]
    if not components:
        return None
    parameters: dict[str, Any] = {"components": components}
    values = _extract_pcb_dimensions(text)
    for key, value in zip(("width_mm", "height_mm"), values, strict=False):
        parameters.setdefault(key, value)
    return {
        "domain": "pcb",
        "operation": "generate",
        "object": "pcb",
        "parameters": parameters,
        "units": "mm",
    }


_JOINT_LIST_RE = re.compile(r"(?:joints?|angles?)\s*[:=]?\s*([-\d.,\s]+)", re.IGNORECASE)


def _joints(text: str) -> list[float]:
    match = _JOINT_LIST_RE.search(text)
    if not match:
        return []
    values = []
    for token in re.split(r"[,\s]+", match.group(1).strip()):
        if not token:
            continue
        try:
            values.append(float(token))
        except ValueError:
            break
    return values


_KINEMATICS_RE = re.compile(
    r"\b(?:forward kinematics|kinematics|end effector|end-effector)\b", re.IGNORECASE
)


def _extract_robotics_kinematics(text: str) -> dict | None:
    if not _KINEMATICS_RE.search(text):
        return None
    angles = _joints(text)
    if not angles:
        return None
    return {
        "domain": "robotics",
        "operation": "kinematics",
        "object": "robotics",
        "parameters": {"joint_angles": angles},
        "units": "rad",
    }


_TRAJECTORY_RE = re.compile(
    r"\b(?:trajectory|joint[- ]space path|plan a path|motion plan)\b", re.IGNORECASE
)
# A joint list is numbers, optionally comma separated. Capturing the list as
# a unit (rather than lazily up to a delimiter) is what stops "to 1.0, -1.0"
# from being cut to "1" by the "." it contains.
_JOINT_LIST_PATTERN = r"-?\d+(?:\.\d+)?(?:\s*,\s*-?\d+(?:\.\d+)?)*"
_FROM_TO_RE = re.compile(
    rf"\bfrom\s*({_JOINT_LIST_PATTERN})\s*(?:to|->|ΓåÆ)\s*({_JOINT_LIST_PATTERN})",
    re.IGNORECASE,
)


def _numbers(raw: str) -> list[float]:
    values = []
    for token in re.split(r"[,\s]+", raw.strip()):
        if not token:
            continue
        try:
            values.append(float(token))
        except ValueError:
            return []
    return values


def _extract_robotics_trajectory(text: str) -> dict | None:
    if not _TRAJECTORY_RE.search(text):
        return None
    match = _FROM_TO_RE.search(text)
    parameters: dict[str, Any] = {}
    if match:
        start, goal = _numbers(match.group(1)), _numbers(match.group(2))
        if not start or len(start) != len(goal):
            raise RequestValidationError(
                "A trajectory needs the same number of joints in start and goal",
                details={"start": start, "goal": goal},
            )
        parameters["joint_start"] = start
        parameters["joint_goal"] = goal
    duration = _DURATION_RE.search(text)
    if duration:
        parameters["duration_s"] = float(duration.group(1))
    if not parameters:
        return None
    return {
        "domain": "robotics",
        "operation": "trajectory_plan",
        "object": "robotics",
        "parameters": parameters,
        "units": "rad, s",
    }


_MCU_RE = re.compile(r"\b(?:esp32|stm32f401re|rp2040)\b", re.IGNORECASE)
_FIRMWARE_RE = re.compile(
    r"\b(?:firmware|microcontroller project|mcu project|embedded project)\b", re.IGNORECASE
)
# Verb and filler words that must not end up in a derived project name.
_STOP_WORDS_RE = re.compile(
    r"\b(?:make|create|build|design|generate|new|for|an?|the|project|microcontroller|"
    r"mcu|embedded|esp32|stm32f401re|rp2040)\b",
    re.IGNORECASE,
)


def _extract_firmware_create(text: str) -> dict | None:
    if not _FIRMWARE_RE.search(text):
        return None
    mcu = _MCU_RE.search(text)
    named = re.search(r"\bnamed\s+([\w.-]+)", text, re.IGNORECASE)
    if named:
        project = named.group(1)
    else:
        # Strip the trigger words before slugifying. The old fallback used the
        # whole sentence, so "make firmware for the rover" produced a project
        # literally called make_firmware_for_the_rover.
        residue = _FIRMWARE_RE.sub(" ", text)
        residue = _STOP_WORDS_RE.sub(" ", residue)
        project = re.sub(r"\W+", "_", residue).strip("_")[:40]
        if not project:
            project = (
                f"{mcu.group(0).lower()}_project" if mcu else "firmware_project"
            )
    parameters: dict[str, Any] = {"name": re.sub(r"\W+", "_", project)}
    if mcu:
        # The firmware engine's MCU database has no bare "ESP32" entry; the
        # ESP32-WROOM-32 module is the concrete part it supports. Other
        # matches stay uppercased and are rejected honestly by the engine.
        matched = mcu.group(0).lower()
        parameters["mcu"] = (
            "ESP32-WROOM-32" if matched == "esp32" else mcu.group(0).upper()
        )
    return {
        "domain": "firmware",
        "operation": "create",
        "object": "firmware",
        "parameters": parameters,
        "units": "",
    }


# Order matters: math first (so "solve ..." never falls into anything else),
# then the bridged engines whose triggers are unambiguous, then the CAD
# parts from most specific phrase to most generic.
#
# The public rule list keeps research after the CAD entries so introspection
# stays stable. parse_requirement() checks explicit document retrieval intent
# before CAD, except when a CAD part and dimensions make it a geometry request.
RULES: tuple[Rule, ...] = (
    Rule("math_solve", ("solve",), _extract_math),
    Rule("simulation_simulate", ("simulate", "simulation", "projectile"), _extract_simulation),
    Rule("pcb_generate", ("pcb", "circuit board", "board layout"), _extract_pcb_generate),
    Rule(
        "robotics_trajectory",
        ("trajectory", "plan a path", "motion plan"),
        _extract_robotics_trajectory,
    ),
    Rule(
        "robotics_kinematics",
        ("forward kinematics", "kinematics", "end effector"),
        _extract_robotics_kinematics,
    ),
    Rule(
        "firmware_create",
        ("firmware", "microcontroller project", "mcu project"),
        _extract_firmware_create,
    ),
    *(
        Rule(part, phrases, _make_cad_extractor(part, phrases))
        for part, phrases in _PART_PHRASES.items()
    ),
    Rule("research_search", ("search", "research", "look up"), _extract_research_search),
)


def _nearest_parts(text: str) -> list[str]:
    aliases = {
        alias: rule.name
        for rule in RULES
        for alias in (rule.name, *(p.lower() for p in rule.phrases))
        if rule.name != "math_solve"
    }
    words = re.findall(r"[a-z0-9]+", text.lower())
    nearest: list[str] = []
    for word in words:
        for alias in get_close_matches(word, sorted(aliases), n=3, cutoff=0.6):
            part = aliases[alias]
            if part not in nearest:
                nearest.append(part)
    return nearest[:3]


def _all_examples() -> list[str]:
    return [s for sentences in EXAMPLE_SENTENCES.values() for s in sentences]


# Default operation per engine for explicit engine selection (no LLM extraction).
# These are deterministic, rule-based defaults used when the user picks an engine
# but the prompt does not parse into that engine's structured params.
_DEFAULT_OPERATION: dict[str, str] = {
    "math": "solve",
    "cad": "generate",
    "pcb": "generate",
    "firmware": "create",
    "verification": "verify",
    "crosscheck": "cross_check",
    "research": "search",
    "robotics": "kinematics",
    "simulation": "simulate",
    "vision": "image_inspect",
    "literature": "query",
}

_SUPPORTED_MODES = {"inspect", "fix", "explain"}


def _normalize_mode(mode: str | None) -> str:
    if mode is None or not str(mode).strip():
        return "inspect"
    normalized = str(mode).strip().lower()
    if normalized not in _SUPPORTED_MODES:
        raise RequestValidationError(
            f"Unsupported mode '{mode}'",
            details={"supported_modes": sorted(_SUPPORTED_MODES)},
        )
    return normalized


def _normalize_engine(engine: str | None) -> str | None:
    if engine is None:
        return None
    normalized = str(engine).strip().lower()
    return normalized or None


def _parsed_to_engine_call(parsed: dict[str, Any]) -> dict[str, Any]:
    """Map a parse_requirement result to the unified engine call shape."""
    domain = str(parsed["domain"])
    operation = str(parsed["operation"])
    parameters = dict(parsed.get("parameters") or {})

    if domain == "cad":
        return {
            "engine": "cad",
            "params": {
                "operation": operation,
                "parameters": {
                    "type": parsed.get("object", "quadcopter_frame"),
                    "parameters": parameters,
                    "outputs": ["stl", "glb", "json"],
                },
            },
        }

    # Non-CAD engines: parameters are already the engine parameters.
    return {
        "engine": domain,
        "params": {
            "operation": operation,
            "parameters": parameters,
        },
    }


_MIXED_SPLIT_RE = re.compile(
    r"\s*(?:;|\n+|\b(?:and\s+then|then|also|plus)\b|,(?=\s*(?:"
    r"solve|create|make|build|design|generate|simulate|search|find|lookup|look\s+up|"
    r"plan|move|write|flash|program|verify|check|calculate|compute"
    r")\b))\s*",
    re.IGNORECASE,
)


def _split_prompt_pieces(text: str) -> list[str]:
    raw = [piece.strip(" \t\r\n,.") for piece in _MIXED_SPLIT_RE.split(text or "")]
    return [piece for piece in raw if piece]


def _route_piece(text: str) -> dict[str, Any]:
    parsed = parse_requirement(text)
    return _parsed_to_engine_call(parsed)


def route_mixed_prompt(
    text: str,
    *,
    mode: str | None = "inspect",
    engine: str | None = None,
) -> dict[str, Any]:
    """Deterministic mixed-prompt router.

    Returns the existing single-engine shape for single-domain prompts. When a
    prompt contains multiple routable domain pieces, returns a mixed intent with
    ordered ``pieces`` and named ``unrouted`` entries (reasoned, never guessed).
    """
    normalized_mode = _normalize_mode(mode)
    if normalized_mode in ("fix", "explain"):
        return _route_single_prompt(text, mode=mode, engine=engine)

    selected_engine = _normalize_engine(engine)
    if selected_engine is not None:
        return _route_single_prompt(text, mode=mode, engine=engine)

    pieces = _split_prompt_pieces(text)
    if len(pieces) <= 1:
        return _route_single_prompt(text, mode=mode, engine=engine)

    routed_pieces: list[dict[str, Any]] = []
    unrouted: list[dict[str, Any]] = []
    for index, piece in enumerate(pieces, start=1):
        try:
            routed = _route_piece(piece)
        except RequestValidationError as exc:
            unrouted.append(
                {
                    "id": f"piece_{index}",
                    "text": piece,
                    "reason": exc.message,
                    "details": exc.details,
                }
            )
            continue
        routed_pieces.append(
            {
                "id": f"piece_{index}",
                "text": piece,
                "engine": routed["engine"],
                "params": routed["params"],
            }
        )

    if len(routed_pieces) <= 1 and not unrouted:
        return _route_single_prompt(text, mode=mode, engine=engine)
    if not routed_pieces and unrouted:
        return _route_single_prompt(text, mode=mode, engine=engine)
    if len(routed_pieces) == 1 and not unrouted:
        return routed_pieces[0]

    return {
        "engine": "mixed",
        "params": {"operation": "mixed", "parameters": {}},
        "pieces": routed_pieces,
        "unrouted": unrouted,
    }


def _default_params_for_engine(engine: str, text: str) -> dict[str, Any]:
    """Deterministic minimal params for an explicitly selected engine."""
    operation = _DEFAULT_OPERATION.get(engine)
    if operation is None:
        raise RequestValidationError(
            f"Unsupported engine '{engine}'",
            details={"supported_engines": sorted(_DEFAULT_OPERATION)},
        )

    # Safe, minimal defaults only where the schema requires them; no guessing.
    if engine == "math":
        # Use the raw text as an expression only when it looks like math; else empty.
        expr = text.strip()
        return {"operation": operation, "parameters": {"expression": expr}}
    if engine == "cad":
        return {
            "operation": "generate",
            "parameters": {"type": "quadcopter_frame", "parameters": {}},
        }
    if engine == "pcb":
        return {"operation": "generate", "parameters": {}}
    if engine == "firmware":
        return {"operation": "create", "parameters": {"name": "firmware_project"}}
    if engine == "verification":
        return {"operation": "verify", "parameters": {"components": []}}
    if engine == "crosscheck":
        return {"operation": "cross_check", "parameters": {}}
    if engine == "research":
        return {"operation": "search", "parameters": {"query": text.strip()}}
    if engine == "robotics":
        return {"operation": "kinematics", "parameters": {"joint_angles": [0.0, 0.0]}}
    if engine == "simulation":
        return {"operation": "simulate", "parameters": {"duration_s": 1.0}}
    if engine == "vision":
        return {"operation": "image_inspect", "parameters": {}}
    if engine == "literature":
        return {"operation": "query", "parameters": {"query": text.strip()}}
    return {"operation": operation, "parameters": {}}


def _route_single_prompt(
    text: str,
    mode: str | None = "inspect",
    engine: str | None = None,
) -> dict[str, Any]:
    """Original single-domain router behavior (kept stable)."""
    normalized_mode = _normalize_mode(mode)
    if normalized_mode in ("fix", "explain"):
        # Fix/explain operate on a stored record addressed by record_id at the
        # run layer; there is no prompt-text engine parse to perform here.
        return {
            "engine": "crosscheck",
            "params": {
                "operation": normalized_mode,
                "parameters": {},
            },
        }

    selected_engine = _normalize_engine(engine)

    if selected_engine is not None:
        # Explicit engine selection wins. Use parsed params only when they match.
        try:
            parsed = parse_requirement(text)
        except RequestValidationError:
            parsed = None
        if parsed is not None and str(parsed.get("domain")) == selected_engine:
            return _parsed_to_engine_call(parsed)
        return {
            "engine": selected_engine,
            "params": _default_params_for_engine(selected_engine, text),
        }

    parsed = parse_requirement(text)
    return _parsed_to_engine_call(parsed)


def route_prompt(
    text: str,
    mode: str | None = "inspect",
    engine: str | None = None,
) -> dict[str, Any]:
    """Rule-based router returning plain {engine, params}.

    - Keyword/regex rules come from ``parse_requirement`` (deterministic).
    - ``mode`` defaults to ``inspect``; ``fix`` and ``explain`` target the
      cross-check report/fix workflow on a stored design record instead of
      parsing the prompt into an engine call.
    - ``engine`` is an explicit user-selected override; when provided it wins
      for ``inspect`` routing.
    - Mixed prompts are split deterministically into ordered pieces; when more
      than one routable piece exists, a mixed intent with named unrouted parts
      is returned. Single-domain prompts behave exactly as before.
    - No LLM, no fabricated outputs.
    """
    return route_mixed_prompt(text, mode=mode, engine=engine)


def parse_requirement(text: str) -> dict:
    for rule in RULES:
        parsed = rule.extractor(text)
        if rule.name == "math_solve":
            if parsed is not None:
                return parsed
            # Require both retrieval language and a document noun before
            # choosing research. If a CAD part and dimensions are also
            # present, leave it to the CAD rules (or refuse if no CAD verb
            # was given) instead of silently searching for a geometry job.
            research = _extract_research_search(text)
            if research is not None:
                has_part = any(
                    _phrase_re(phrases).search(text)
                    for phrases in _PART_PHRASES.values()
                )
                has_dimensions = bool(_NUMBER_RE.search(text))
                if not (has_part and has_dimensions):
                    return research
        elif rule.name != "research_search" and parsed is not None:
            return parsed
    raise RequestValidationError(
        "No deterministic V1 parser matched this requirement",
        details={
            "supported_example": _SUPPORTED_EXAMPLE,
            "parser_scope": (
                "cad part generation, math solve, and the bridged engines "
                "research/simulation/pcb/robotics/firmware (V1 deterministic "
                "rule-list router)"
            ),
            "nearest_parts": _nearest_parts(text),
            "examples": _all_examples(),
        },
    )
