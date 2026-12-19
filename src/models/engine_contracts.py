"""Typed per-engine request/response contracts for the unified engine surface.

Each ``POST /api/engines/<engine>`` endpoint accepts one JSON object::

    {"operation": "<operation>", "parameters": {...}}

The models below validate the operation name and its parameters at the API
edge. Field names follow what the engines consume (with aliases normalized
before validation where the Python fallback, native bridge, or legacy
frontend used different spellings). Dumping with ``by_alias=True`` and
``exclude_none=True`` produces the exact parameters dict passed to the
engine.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from src.engines.cad.parts import list_supported_types

__all__ = [
    "CadEngineRequest",
    "CrosscheckEngineRequest",
    "FirmwareEngineRequest",
    "LiteratureEngineRequest",
    "MathEngineRequest",
    "PcbEngineRequest",
    "ResearchEngineRequest",
    "RoboticsEngineRequest",
    "SimulationEngineRequest",
    "VerificationEngineRequest",
    "VisionEngineRequest",
]


class _ContractModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        allow_inf_nan=False,
        populate_by_name=True,
    )


def _apply_aliases(
    data: Any,
    aliases: dict[str, tuple[str, ...]],
    wrap_aliases: frozenset[str] = frozenset(),
) -> Any:
    """Normalize known parameter aliases before model validation.

    Every known alias key is popped (so it can never leak into an
    ``extra="forbid"`` error). The canonical field wins when it is present
    and non-None; otherwise the first alias present in the input supplies
    the value. ``wrap_aliases`` wraps a single non-list value in a list
    (for example the string alias ``pin`` for ``pins``).
    """
    if not isinstance(data, dict):
        return data
    normalized = dict(data)
    for canonical, alias_names in aliases.items():
        alias_present = False
        alias_value: Any = None
        for alias in alias_names:
            if alias in normalized:
                value = normalized.pop(alias)
                if not alias_present:
                    alias_present = True
                    alias_value = value
        if canonical in normalized and normalized[canonical] is not None:
            continue
        if alias_present:
            if (
                canonical in wrap_aliases
                and alias_value is not None
                and not isinstance(alias_value, list)
            ):
                alias_value = [alias_value]
            normalized[canonical] = alias_value
    return normalized


# ------------------------------------------------------------------ math ---


class MathParameters(_ContractModel):
    expression: str = Field(..., min_length=1)
    variables: dict[str, float] = Field(default_factory=dict)
    solve_for: str | None = None
    units: dict[str, str] = Field(default_factory=dict)


class MathSolveRequest(_ContractModel):
    operation: Literal["solve"]
    parameters: MathParameters


class MathEvaluateRequest(_ContractModel):
    operation: Literal["evaluate"]
    parameters: MathParameters


MathEngineRequest = Annotated[
    MathSolveRequest | MathEvaluateRequest,
    Field(discriminator="operation"),
]


# ------------------------------------------------------------------- cad ---


class CadBaseParameters(_ContractModel):
    type: str = "quadcopter_frame"
    parameters: dict[str, Any] = Field(default_factory=dict)

    @field_validator("type")
    @classmethod
    def _validate_type(cls, value: str) -> str:
        if value not in list_supported_types():
            raise PydanticCustomError(
                "unsupported_cad_type",
                "Unsupported CAD type '{name}'",
                {"name": value},
            )
        return value


class CadGenerateParameters(CadBaseParameters):
    outputs: list[Literal["stl", "step", "glb", "json"]] = Field(
        default_factory=lambda: ["stl", "json"]
    )


class CadValidateParameters(CadBaseParameters):
    pass


class CadPreviewParameters(CadBaseParameters):
    pass


class CadExportParameters(CadBaseParameters):
    outputs: list[Literal["stl", "step", "glb", "json"]] | None = None

    @model_validator(mode="before")
    @classmethod
    def _normalize_aliases(cls, data: Any) -> Any:
        return _apply_aliases(data, {"outputs": ("formats",)})


class CadParseParameters(_ContractModel):
    path: str | None = None
    artifact_id: str | None = None

    @model_validator(mode="after")
    def _require_input_reference(self) -> CadParseParameters:
        if not (self.path or self.artifact_id):
            raise PydanticCustomError(
                "cad_input_required",
                "Provide 'path' or 'artifact_id'",
                {},
            )
        return self


class CadFamilySelector(_ContractModel):
    parameter: str
    values: list[float] = Field(..., min_length=1, max_length=24)


class CadFamiliesParameters(CadBaseParameters):
    family: CadFamilySelector


class CadNestPart(CadBaseParameters):
    type: str = "mounting_plate"
    quantity: int = Field(default=1, ge=1, le=50)


class CadNestParameters(_ContractModel):
    parts: list[CadNestPart] = Field(..., min_length=1, max_length=12)
    stock_width_mm: float = Field(..., gt=0)
    stock_height_mm: float = Field(..., gt=0)
    spacing_mm: float = Field(default=2.0, ge=0)
    allow_rotation: bool = True


class CadDrawingsParameters(CadBaseParameters):
    views: list[Literal["top", "front", "side", "iso"]] = Field(
        default_factory=lambda: ["top", "front", "side", "iso"]
    )


class CadGenerateRequest(_ContractModel):
    operation: Literal["generate"]
    parameters: CadGenerateParameters


class CadValidateRequest(_ContractModel):
    operation: Literal["validate"]
    parameters: CadValidateParameters


class CadPreviewRequest(_ContractModel):
    operation: Literal["preview"]
    parameters: CadPreviewParameters


class CadExportRequest(_ContractModel):
    operation: Literal["export"]
    parameters: CadExportParameters


class CadFamiliesRequest(_ContractModel):
    operation: Literal["families"]
    parameters: CadFamiliesParameters


class CadNestRequest(_ContractModel):
    operation: Literal["nest"]
    parameters: CadNestParameters


class CadDrawingsRequest(_ContractModel):
    operation: Literal["drawings"]
    parameters: CadDrawingsParameters


class CadParseRequest(_ContractModel):
    operation: Literal["parse"]
    parameters: CadParseParameters


CadEngineRequest = Annotated[
    CadGenerateRequest
    | CadValidateRequest
    | CadPreviewRequest
    | CadExportRequest
    | CadFamiliesRequest
    | CadNestRequest
    | CadDrawingsRequest
    | CadParseRequest,
    Field(discriminator="operation"),
]


# ------------------------------------------------------------------- pcb ---


class PcbGenerateParameters(_ContractModel):
    width_mm: float = Field(default=50.0, gt=0)
    height_mm: float = Field(default=40.0, gt=0)
    thickness_mm: float = Field(default=1.6, gt=0, le=10)
    track_width_mm: float = Field(default=0.2, gt=0)
    clearance_mm: float = Field(default=0.2, ge=0)
    grid_mm: float = Field(default=0.5, gt=0)
    keepout_mm: float = Field(default=2.0, ge=0)
    placement_step_mm: float = Field(default=1.0, gt=0)
    components: list[dict[str, Any]] | None = None
    netlist: dict[str, Any] | None = None


class PcbValidateParameters(_ContractModel):
    design: dict[str, Any]


class PcbExportParameters(_ContractModel):
    design: dict[str, Any]
    project: str | None = None


class PcbAddNetParameters(_ContractModel):
    design: dict[str, Any]
    name: str = Field(..., min_length=1)
    pins: list[str] = Field(..., min_length=1)

    @model_validator(mode="before")
    @classmethod
    def _normalize_aliases(cls, data: Any) -> Any:
        return _apply_aliases(
            data,
            {"name": ("net_name",), "pins": ("pin",)},
            wrap_aliases=frozenset({"pins"}),
        )


class TrackPoint(_ContractModel):
    x: float
    y: float

    @model_validator(mode="before")
    @classmethod
    def _normalize_aliases(cls, data: Any) -> Any:
        return _apply_aliases(data, {"x": ("x_mm",), "y": ("y_mm",)})


class PcbAddTrackParameters(_ContractModel):
    design: dict[str, Any]
    net: str = ""
    from_mm: TrackPoint = Field(..., serialization_alias="from")
    to_mm: TrackPoint = Field(..., serialization_alias="to")
    width_mm: float = Field(default=0.2, gt=0)
    layer: Literal["F.Cu", "B.Cu"] = "F.Cu"

    @model_validator(mode="before")
    @classmethod
    def _normalize_aliases(cls, data: Any) -> Any:
        return _apply_aliases(
            data,
            {
                "net": ("net_name",),
                "from_mm": ("from", "start"),
                "to_mm": ("to", "end"),
            },
        )


class PcbParseParameters(_ContractModel):
    path: str | None = None
    artifact_id: str | None = None

    @model_validator(mode="after")
    def _require_input_reference(self) -> PcbParseParameters:
        if not (self.path or self.artifact_id):
            raise PydanticCustomError(
                "pcb_input_required",
                "Provide 'path' or 'artifact_id'",
                {},
            )
        return self


class PcbGenerateRequest(_ContractModel):
    operation: Literal["generate"]
    parameters: PcbGenerateParameters


class PcbValidateRequest(_ContractModel):
    operation: Literal["validate"]
    parameters: PcbValidateParameters


class PcbExportRequest(_ContractModel):
    operation: Literal["export"]
    parameters: PcbExportParameters


class PcbAddNetRequest(_ContractModel):
    operation: Literal["add_net"]
    parameters: PcbAddNetParameters


class PcbAddTrackRequest(_ContractModel):
    operation: Literal["add_track"]
    parameters: PcbAddTrackParameters


class PcbParseRequest(_ContractModel):
    operation: Literal["parse"]
    parameters: PcbParseParameters


PcbEngineRequest = Annotated[
    PcbGenerateRequest
    | PcbValidateRequest
    | PcbExportRequest
    | PcbAddNetRequest
    | PcbAddTrackRequest
    | PcbParseRequest,
    Field(discriminator="operation"),
]


# -------------------------------------------------------------- firmware ---


class FirmwareCreateParameters(_ContractModel):
    name: str = Field(..., min_length=1)
    board: dict[str, Any] | None = None
    mcu: str | None = None
    features: list[str] | None = None


class FirmwareSelectMcuParameters(_ContractModel):
    project: dict[str, Any] | None = None
    mcu: str | None = None


class FirmwareConfigurePinParameters(_ContractModel):
    project: dict[str, Any] | None = None
    pin: str | None = None
    function: str | None = None
    mcu: str | None = None
    mode: str | None = None
    direction: Literal["in", "out", "inout"] | None = None
    pull: Literal["up", "down", ""] | None = None


class FirmwareConfigurePeripheralParameters(_ContractModel):
    project: dict[str, Any] | None = None
    peripheral: str | None = None
    kind: str | None = None
    config: dict[str, Any] | None = None
    mcu: str | None = None
    tx: str | None = None
    rx: str | None = None
    baud: int | None = Field(default=None, gt=0)
    sda: str | None = None
    scl: str | None = None
    address: int | None = None
    mosi: str | None = None
    miso: str | None = None
    sck: str | None = None
    cs: str | None = None
    freq_hz: int | None = Field(default=None, gt=0)
    pin: str | None = None
    duty: int | None = None


class FirmwareGenerateParameters(_ContractModel):
    project: dict[str, Any] | None = None
    mcu: str | None = None
    project_id: str | None = None
    features: list[str] | None = None
    pins: list[dict[str, Any]] | None = None


class FirmwareValidateParameters(_ContractModel):
    project: dict[str, Any] | None = None
    mcu: str | None = None
    features: list[str] | None = None
    pins: list[dict[str, Any]] | None = None
    peripherals: list[dict[str, Any]] | None = None


class FirmwareBuildParameters(_ContractModel):
    project: dict[str, Any] | None = None
    project_id: str | None = None
    mcu: str | None = None
    source_text: str | None = None
    pins: list[dict[str, Any]] | None = None
    peripherals: list[dict[str, Any]] | None = None
    pio_platform: str | None = None
    pio_board: str | None = None


class FirmwareCreateRequest(_ContractModel):
    operation: Literal["create"]
    parameters: FirmwareCreateParameters


class FirmwareSelectMcuRequest(_ContractModel):
    operation: Literal["select_mcu"]
    parameters: FirmwareSelectMcuParameters


class FirmwareConfigurePinRequest(_ContractModel):
    operation: Literal["configure_pin"]
    parameters: FirmwareConfigurePinParameters


class FirmwareConfigurePeripheralRequest(_ContractModel):
    operation: Literal["configure_peripheral"]
    parameters: FirmwareConfigurePeripheralParameters


class FirmwareGenerateRequest(_ContractModel):
    operation: Literal["generate"]
    parameters: FirmwareGenerateParameters


class FirmwareValidateRequest(_ContractModel):
    operation: Literal["validate"]
    parameters: FirmwareValidateParameters


class FirmwareBuildRequest(_ContractModel):
    operation: Literal["build"]
    parameters: FirmwareBuildParameters


FirmwareEngineRequest = Annotated[
    FirmwareCreateRequest
    | FirmwareSelectMcuRequest
    | FirmwareConfigurePinRequest
    | FirmwareConfigurePeripheralRequest
    | FirmwareGenerateRequest
    | FirmwareValidateRequest
    | FirmwareBuildRequest,
    Field(discriminator="operation"),
]


# ------------------------------------------------------------ verification ---


class VerificationVerifyParameters(_ContractModel):
    components: list[dict[str, Any]] = Field(..., min_length=1)
    part_definitions: dict[str, Any] | None = None


class VerificationVerifyRequest(_ContractModel):
    operation: Literal["verify"]
    parameters: VerificationVerifyParameters


VerificationEngineRequest = VerificationVerifyRequest


# -------------------------------------------------------------- crosscheck ---


class CrosscheckParameters(_ContractModel):
    cad_result: dict[str, Any] | None = None
    pcb_result: dict[str, Any] | None = None
    fw_result: dict[str, Any] | None = None
    enclosure_spec: dict[str, Any] | None = None


class CrosscheckRequest(_ContractModel):
    operation: Literal["cross_check"]
    parameters: CrosscheckParameters


CrosscheckEngineRequest = CrosscheckRequest


# ---------------------------------------------------------------- research ---


class ResearchDocument(_ContractModel):
    title: str = Field(..., min_length=1, max_length=500)
    text: str = Field(..., min_length=1, max_length=200000)
    doc_id: str | None = None
    source: str | None = None


class ResearchSearchParameters(_ContractModel):
    query: str = Field(..., min_length=1)
    limit: int = Field(default=5, ge=1, le=50)
    documents: list[ResearchDocument] | None = Field(
        default=None, max_length=10000
    )


class ResearchSearchRequest(_ContractModel):
    operation: Literal["search"]
    parameters: ResearchSearchParameters


ResearchEngineRequest = ResearchSearchRequest


# ---------------------------------------------------------------- robotics ---


BoundedLinkLength = Annotated[float, Field(ge=-100.0, le=100.0)]
BoundedAngle = Annotated[float, Field(ge=-12.6, le=12.6)]
BoundedJointValue = Annotated[float, Field(ge=-1_000_000.0, le=1_000_000.0)]


class DhLink(_ContractModel):
    a: BoundedLinkLength
    alpha: BoundedAngle
    d: BoundedLinkLength
    theta_offset: BoundedAngle = 0.0
    name: str | None = None


class RoboticsKinematicsParameters(_ContractModel):
    dh_params: list[DhLink] | None = Field(
        default=None, min_length=1, max_length=12
    )
    joint_angles: list[BoundedJointValue] | None = Field(
        default=None, min_length=1, max_length=12
    )

    @model_validator(mode="after")
    def _validate_joint_count(self) -> RoboticsKinematicsParameters:
        if (
            self.dh_params is not None
            and self.joint_angles is not None
            and len(self.dh_params) != len(self.joint_angles)
        ):
            raise PydanticCustomError(
                "joint_count_mismatch",
                "joint_angles must have the same length as dh_params ({rows} rows)",
                {"rows": len(self.dh_params)},
            )
        return self


class RoboticsTrajectoryPlanParameters(_ContractModel):
    joint_start: list[BoundedJointValue] = Field(
        ..., min_length=1, max_length=12
    )
    joint_goal: list[BoundedJointValue] = Field(
        ..., min_length=1, max_length=12
    )
    duration_s: float = Field(default=2.0, gt=0, le=3600)
    dt: float = Field(default=0.01, gt=0, le=10)

    @model_validator(mode="after")
    def _validate_joint_count(self) -> RoboticsTrajectoryPlanParameters:
        if len(self.joint_start) != len(self.joint_goal):
            raise PydanticCustomError(
                "joint_count_mismatch",
                "joint_goal must have the same length as joint_start",
                {"rows": len(self.joint_start)},
            )
        return self


class RoboticsKinematicsRequest(_ContractModel):
    operation: Literal["kinematics"]
    parameters: RoboticsKinematicsParameters


class RoboticsTrajectoryPlanRequest(_ContractModel):
    operation: Literal["trajectory_plan"]
    parameters: RoboticsTrajectoryPlanParameters


RoboticsEngineRequest = Annotated[
    RoboticsKinematicsRequest | RoboticsTrajectoryPlanRequest,
    Field(discriminator="operation"),
]


# -------------------------------------------------------------- simulation ---


SimulationMethod = Literal["semi_implicit_euler", "rk4"]


class Vec3(_ContractModel):
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0


class SpringObject(_ContractModel):
    name: str | None = None
    mass_kg: float | None = Field(default=None, gt=0)
    position_m: Vec3 = Field(default_factory=Vec3)
    velocity_m_s: Vec3 = Field(default_factory=Vec3)


class SimulationCommonParameters(_ContractModel):
    duration_s: float = Field(default=1.0, gt=0, le=3600)
    dt: float | None = Field(default=None, gt=0)
    dt_s: float | None = Field(default=None, gt=0)
    method: SimulationMethod | None = None
    initial: dict[str, Any] | None = None
    position_mm: float | None = None
    initial_velocity_m_s: float | None = None
    initial_velocity_y_m_s: float | None = None
    initial_velocity_z_m_s: float | None = None
    acceleration_m_s2: float | None = None
    acceleration: float | None = None
    project_id: str | None = None
    name: str | None = None
    gravity_m_s2: float | None = None
    original_units: dict[str, Any] | None = None
    boundary_conditions: dict[str, Any] | None = None
    metadata: dict[str, Any] | None = None
    write_artifacts: bool | None = None


class SimulationSimulateParameters(SimulationCommonParameters):
    pass


class SimulationSpringChainParameters(SimulationCommonParameters):
    objects: list[SpringObject] = Field(..., min_length=2)
    spring_k_n_m: float = Field(default=10.0, gt=0)
    rest_length_m: float = Field(default=1.0, gt=0)


class SimulationSimulateRequest(_ContractModel):
    operation: Literal["simulate"]
    parameters: SimulationSimulateParameters


class SimulationSpringChainRequest(_ContractModel):
    operation: Literal["simulate_spring_chain"]
    parameters: SimulationSpringChainParameters


SimulationEngineRequest = Annotated[
    SimulationSimulateRequest | SimulationSpringChainRequest,
    Field(discriminator="operation"),
]


# ----------------------------------------------------------------- vision ---


class VisionBaseParameters(_ContractModel):
    path: str | None = None
    artifact_id: str | None = None

    @model_validator(mode="after")
    def _require_input_reference(self) -> VisionBaseParameters:
        if not (self.path or self.artifact_id):
            raise PydanticCustomError(
                "vision_input_required",
                "Provide 'path' or 'artifact_id'",
                {},
            )
        return self


class VisionImageInspectParameters(VisionBaseParameters):
    pass


class VisionImageGrayscaleParameters(VisionBaseParameters):
    pass


class VisionImageStatsParameters(VisionBaseParameters):
    pass


class VisionImageResizeParameters(VisionBaseParameters):
    width: int = Field(..., ge=1)
    height: int = Field(..., ge=1)


class VisionImageEdgesParameters(VisionBaseParameters):
    low: float = 50.0
    high: float = 150.0


class VisionImageContoursParameters(VisionBaseParameters):
    canny_low: float = 50.0
    canny_high: float = 150.0
    min_area_px2: float = 100.0


class VisionImageMatchFeaturesParameters(VisionBaseParameters):
    second_path: str = Field(..., min_length=1)
    distance_ratio: float = 0.75


class VisionDocumentParseParameters(VisionBaseParameters):
    max_chars: int = Field(default=20000, ge=1, le=200000)


class VisionImageInspectRequest(_ContractModel):
    operation: Literal["image_inspect"]
    parameters: VisionImageInspectParameters


class VisionImageResizeRequest(_ContractModel):
    operation: Literal["image_resize"]
    parameters: VisionImageResizeParameters


class VisionImageGrayscaleRequest(_ContractModel):
    operation: Literal["image_grayscale"]
    parameters: VisionImageGrayscaleParameters


class VisionImageEdgesRequest(_ContractModel):
    operation: Literal["image_edges"]
    parameters: VisionImageEdgesParameters


class VisionImageStatsRequest(_ContractModel):
    operation: Literal["image_stats"]
    parameters: VisionImageStatsParameters


class VisionImageContoursRequest(_ContractModel):
    operation: Literal["image_contours"]
    parameters: VisionImageContoursParameters


class VisionImageMatchFeaturesRequest(_ContractModel):
    operation: Literal["image_match_features"]
    parameters: VisionImageMatchFeaturesParameters


class VisionDocumentParseRequest(_ContractModel):
    operation: Literal["document_parse"]
    parameters: VisionDocumentParseParameters


VisionEngineRequest = Annotated[
    VisionImageInspectRequest
    | VisionImageResizeRequest
    | VisionImageGrayscaleRequest
    | VisionImageEdgesRequest
    | VisionImageStatsRequest
    | VisionImageContoursRequest
    | VisionImageMatchFeaturesRequest
    | VisionDocumentParseRequest,
    Field(discriminator="operation"),
]


# ------------------------------------------------------------- literature ---


class LiteratureIngestParameters(_ContractModel):
    documents: list[dict[str, Any]] = Field(..., min_length=1)

    @model_validator(mode="before")
    @classmethod
    def _normalize_aliases(cls, data: Any) -> Any:
        return _apply_aliases(data, {"documents": ("docs", "chunks")})


class LiteratureQueryParameters(_ContractModel):
    query: str = Field(..., min_length=1)
    k: int = Field(default=5, ge=1)

    @model_validator(mode="before")
    @classmethod
    def _normalize_aliases(cls, data: Any) -> Any:
        return _apply_aliases(
            data,
            {"query": ("question", "text"), "k": ("top_k",)},
        )


class LiteratureIngestRequest(_ContractModel):
    operation: Literal["ingest"]
    parameters: LiteratureIngestParameters


class LiteratureQueryRequest(_ContractModel):
    operation: Literal["query"]
    parameters: LiteratureQueryParameters


LiteratureEngineRequest = Annotated[
    LiteratureIngestRequest | LiteratureQueryRequest,
    Field(discriminator="operation"),
]
