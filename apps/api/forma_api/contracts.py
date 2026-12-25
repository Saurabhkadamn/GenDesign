"""Pydantic contracts shared by HTTP, agent tools and the isolated CAD runner."""
import re
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from .drawing_contracts import DrawingSheetSpec

Role = Literal["coordinator", "cad", "engineering"]
RunStatus = Literal["queued", "running", "waiting_input", "paused", "succeeded", "failed", "cancelled"]
TERMINAL = {"waiting_input", "paused", "succeeded", "failed", "cancelled"}
SafeId = Annotated[str, Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$")]
Vector = tuple[float, float, float]
NumericList = Annotated[list[float], Field(max_length=1000)]
NumericMatrix = Annotated[list[NumericList], Field(max_length=1000)]
Parameter = float | str | bool | NumericList | NumericMatrix
CalculationValue = float | bool | Annotated[str, Field(max_length=1000)]
SOURCE_PATH_PATTERN = r"^(?:parts|assemblies|calculations)/(?:[a-zA-Z0-9_-]+/)*[a-zA-Z0-9_-]+\.py$"
SourcePath = Annotated[str, Field(pattern=SOURCE_PATH_PATTERN, max_length=180)]
GEOMETRY_SOURCE_PATH_PATTERN = r"^(?:parts|assemblies)/(?:[a-zA-Z0-9_-]+/)*[a-zA-Z0-9_-]+\.py$"
GeometrySourcePath = Annotated[str, Field(pattern=GEOMETRY_SOURCE_PATH_PATTERN, max_length=180)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, json_schema_serialization_defaults_required=True)


def safe_path(path: str) -> str:
    if len(path) > 180 or not re.fullmatch(SOURCE_PATH_PATTERN, path):
        raise ValueError("Use a relative Python path inside parts/, assemblies/ or calculations/.")
    return path


class Frame(Contract):
    position: Vector
    rotation: Vector


class MaterialSpec(Contract):
    """Optional physical properties attached to a CAD definition."""

    name: str = Field(min_length=1, max_length=120)
    densityKgM3: float | None = Field(default=None, gt=0, le=100_000, description=(
        "Physical material density in kg/m^3, greater than zero. Omit or use null when unknown. "
        "Assembly groups have no bulk density; their mass is derived from physical occurrences. Never use zero as unknown."
    ))


class PartMetadata(Contract):
    partNumber: str = Field(default="", max_length=100)
    revision: str = Field(default="", max_length=40)
    variant: str = Field(default="", max_length=100)
    description: str = Field(default="", max_length=500)


class SemanticReference(Contract):
    """Stable, code-authored geometry reference in component-local coordinates.

    ``kind`` deliberately remains an open string.  The CAD agent may introduce
    domain-specific references without waiting for a backend enum migration.
    """

    id: SafeId
    componentId: SafeId
    kind: str = Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z][a-zA-Z0-9_.-]*$")
    origin: Vector | None = None
    direction: Vector | None = None
    radiusMm: float | None = Field(default=None, gt=0)
    description: str = Field(default="", max_length=500)
    frame: Frame | None = None


class JointSpec(Contract):
    """Relationship between semantic references.

    Joint kinds are intentionally extensible (for example rigid, revolute,
    cylindrical, gear, contact or a future specialist relation).
    """

    id: SafeId
    kind: str = Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z][a-zA-Z0-9_.-]*$")
    referenceA: SafeId
    referenceB: SafeId
    lowerLimit: float | None = None
    upperLimit: float | None = None
    unit: str = Field(default="", max_length=32)
    description: str = Field(default="", max_length=500)
    occurrenceA: SafeId | None = None
    occurrenceB: SafeId | None = None


class MotionDriver(Contract):
    """Numeric linear driver: radians for revolute, millimetres for slider."""
    jointId: SafeId
    start: float
    end: float
    durationSeconds: float = Field(default=1, gt=0, le=60)
    steps: int = Field(default=60, ge=2, le=240)


class NativeAssemblySpec(Contract):
    solver: Literal["ondsel"] = "ondsel"
    groundedInstances: list[SafeId] = Field(min_length=1, max_length=1000)
    allowedDof: int = Field(default=0, ge=0, le=600)
    motion: MotionDriver | None = None


class ConfigurationFrame(Contract):
    instanceId: SafeId
    frame: Frame


class ConfigurationSpec(Contract):
    id: SafeId
    name: str = Field(min_length=1, max_length=120)
    frames: list[ConfigurationFrame] = Field(default_factory=list, max_length=1000)
    description: str = Field(default="", max_length=500)


class FeatureOperation(Contract):
    """Auditable modeling intent emitted by generated source."""

    id: SafeId
    componentId: SafeId
    operation: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)


class Component(Contract):
    id: SafeId
    name: str = Field(min_length=1, max_length=100)
    source: GeometrySourcePath
    kind: Literal["solid", "surface", "assembly"]
    dependencies: list[SafeId] = Field(default_factory=list, max_length=100)
    parameters: dict[str, Parameter] = Field(default_factory=dict, max_length=200)
    color: str = Field(default="#b9c4ad", pattern=r"^#[0-9a-fA-F]{6}$",
                       description="Color string in #RRGGBB format, for example #999999. Not 0x999999.")
    material: MaterialSpec | None = None
    partMetadata: PartMetadata | None = None
    bomBehavior: Literal["normal", "purchased", "phantom", "reference"] = "normal"

    @field_validator("source")
    @classmethod
    def geometry_path(cls, path: str) -> str:
        if not re.fullmatch(GEOMETRY_SOURCE_PATH_PATTERN, path):
            raise ValueError("Geometry components must use a Python source inside parts/ or assemblies/.")
        return path


class Instance(Contract):
    id: SafeId
    definitionId: SafeId
    # Top-level instances have no parent. Keeping this optional prevents a
    # model from being forced to invent a sentinel such as "root".
    parentId: SafeId | None = None
    name: str = Field(min_length=1, max_length=100)
    frame: Frame
    bomExclude: bool = False


class Manifest(Contract):
    schemaVersion: Literal[1] = 1
    units: Literal["mm"] = "mm"
    components: list[Component] = Field(default_factory=list, max_length=200)
    instances: list[Instance] = Field(default_factory=list, max_length=1000)
    rootComponentId: SafeId | None = None
    references: list[SemanticReference] = Field(default_factory=list, max_length=4000)
    joints: list[JointSpec] = Field(default_factory=list, max_length=2000)
    configurations: list[ConfigurationSpec] = Field(default_factory=list, max_length=200)
    featureOperations: list[FeatureOperation] = Field(default_factory=list, max_length=4000)
    nativeAssembly: NativeAssemblySpec | None = None
    drawings: list[DrawingSheetSpec] = Field(default_factory=list, max_length=50)


class Snapshot(Contract):
    manifest: Manifest = Field(default_factory=Manifest)
    files: dict[SourcePath, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def graph(self):
        for path, content in self.files.items():
            safe_path(path)
            if len(content) > 150_000:
                raise ValueError("Source file exceeds 150 KB.")
        if len(self.model_dump_json().encode()) > 2_000_000:
            raise ValueError("Workspace source exceeds 2 MB.")
        definitions = {c.id: c for c in self.manifest.components}
        if len({sheet.id for sheet in self.manifest.drawings}) != len(self.manifest.drawings):
            raise ValueError("Duplicate drawing sheet ID.")
        if any(sheet.componentId not in definitions for sheet in self.manifest.drawings):
            raise ValueError("Drawing sheet references an unknown component.")
        if len(definitions) != len(self.manifest.components):
            raise ValueError("Duplicate component ID.")
        visited, visiting = set(), set()

        def visit(cid):
            if cid in visiting:
                raise ValueError("Cyclic component dependencies.")
            if cid in visited:
                return
            if cid not in definitions:
                raise ValueError("Unknown component dependency.")
            item = definitions[cid]
            if item.source not in self.files:
                raise ValueError(f"Missing source: {item.source}")
            visiting.add(cid)
            for dependency in item.dependencies:
                visit(dependency)
            visiting.remove(cid)
            visited.add(cid)

        for cid in definitions:
            visit(cid)
        if self.manifest.rootComponentId and self.manifest.rootComponentId not in definitions:
            raise ValueError("Unknown root component.")
        instances = {i.id: i for i in self.manifest.instances}
        if len(instances) != len(self.manifest.instances):
            raise ValueError("Duplicate instance ID.")
        for item in instances.values():
            if item.definitionId not in definitions:
                raise ValueError("Unknown instance definition.")
            parent, chain = item.parentId, {item.id}
            while parent:
                if parent in chain or parent not in instances:
                    raise ValueError("Invalid assembly hierarchy.")
                chain.add(parent)
                parent = instances[parent].parentId
        references = {item.id: item for item in self.manifest.references}
        if len(references) != len(self.manifest.references):
            raise ValueError("Duplicate semantic reference ID.")
        for item in references.values():
            if item.componentId not in definitions:
                raise ValueError("Unknown semantic-reference component.")
        joints = {item.id: item for item in self.manifest.joints}
        if len(joints) != len(self.manifest.joints):
            raise ValueError("Duplicate joint ID.")
        for item in joints.values():
            if item.referenceA not in references or item.referenceB not in references:
                raise ValueError("Joint references must resolve to semantic references.")
        configuration_ids = set()
        for configuration in self.manifest.configurations:
            if configuration.id in configuration_ids:
                raise ValueError("Duplicate configuration ID.")
            configuration_ids.add(configuration.id)
            configured_instances = set()
            for override in configuration.frames:
                if override.instanceId not in instances:
                    raise ValueError("Configuration references an unknown instance.")
                if override.instanceId in configured_instances:
                    raise ValueError("Configuration repeats an instance frame.")
                configured_instances.add(override.instanceId)
        for item in self.manifest.featureOperations:
            if item.componentId not in definitions:
                raise ValueError("Feature operation references an unknown component.")
        native = self.manifest.nativeAssembly
        if native is not None:
            parents = {i.parentId for i in instances.values() if i.parentId is not None}
            physical = {iid for iid, i in instances.items() if iid not in parents
                        and definitions[i.definitionId].kind != "surface"}
            root_definition = definitions.get(self.manifest.rootComponentId)
            if not physical or root_definition is None or root_definition.kind != "assembly":
                raise ValueError("Native solving requires an assembly root and physical occurrences.")
            if len(set(native.groundedInstances)) != len(native.groundedInstances):
                raise ValueError("Native grounding repeats an occurrence.")
            if not set(native.groundedInstances).issubset(physical):
                raise ValueError("Grounding must name physical leaf occurrences.")
            if len(physical - set(native.groundedInstances)) > 100:
                raise ValueError("Native DOF qualification supports at most 100 movable occurrences.")
            for joint in joints.values():
                if joint.kind not in {"fixed", "revolute", "slider", "spherical", "cylindrical"}:
                    raise ValueError("This joint kind has not been qualified for native solving.")
                for occurrence, reference in ((joint.occurrenceA, joint.referenceA),
                                               (joint.occurrenceB, joint.referenceB)):
                    if occurrence not in physical:
                        raise ValueError("Native joints require occurrence-specific physical endpoints.")
                    ref = references[reference]
                    if ref.componentId != instances[occurrence].definitionId or ref.frame is None:
                        raise ValueError("Native endpoints require a matching component-local reference frame.")
                if joint.occurrenceA == joint.occurrenceB:
                    raise ValueError("A native joint cannot connect an occurrence to itself.")
                if joint.lowerLimit is not None or joint.upperLimit is not None:
                    raise ValueError("Native joint limits have not yet been qualified; do not silently activate them.")
            if native.motion is not None:
                motion = native.motion
                if motion.jointId not in joints or joints[motion.jointId].kind not in {"revolute", "slider"}:
                    raise ValueError("Motion requires one qualified revolute or slider joint.")
                if native.allowedDof != 1:
                    raise ValueError("A single-driver mechanism must declare one allowed DOF.")
                if joints[motion.jointId].kind == "revolute" and abs(motion.end - motion.start) / motion.steps >= 1.5:
                    raise ValueError("Increase motion samples to avoid ambiguous angular winding.")
        return self


class Limits(Contract):
    maxModelCalls: int = Field(default=24, ge=1, le=120)
    maxRepairs: int = Field(default=2, ge=0, le=3)
    commandTimeoutSeconds: int = Field(default=180, ge=30, le=300)
    maxArtifactBytes: int = Field(default=41943040, ge=1024, le=41943040)
    retainedExports: int = Field(default=5, ge=1, le=10)
    monthlySandboxSeconds: int = Field(default=7200, ge=60, le=18000)
    storageBudgetBytes: int = Field(default=800000000, ge=1048576, le=900000000)


class AiPrice(Contract):
    """US dollars per million tokens."""
    input: float = Field(ge=0, le=1000)
    cached: float = Field(ge=0, le=1000)
    output: float = Field(ge=0, le=5000)


class AppSettings(Contract):
    emergencyStop: bool = False
    engineeringEnabled: bool = True
    surfacingEnabled: bool = True
    limits: Limits = Field(default_factory=Limits)
    signupsOpen: bool = False
    trialMonthlyUsd: float = Field(default=5, ge=0, le=100000)
    taskUsd: float = Field(default=3, ge=0.05, le=10000)
    aiPrices: dict[str, AiPrice] = Field(default_factory=dict, max_length=50)


class ChatRequest(Contract):
    message: str = Field(min_length=1, max_length=12000)
    baseRevisionId: UUID | None
    selectedIds: list[SafeId] = Field(default_factory=list, max_length=100)
    idempotencyKey: UUID

    @field_validator("message")
    @classmethod
    def strip_message(cls, value):
        if not value.strip():
            raise ValueError("Enter a design request.")
        return value.strip()


class ResumeRequest(Contract):
    kind: Literal["answer", "approval", "rejection", "continue"]
    message: str | None = Field(default=None, max_length=12000)

    @model_validator(mode="after")
    def message_for_answer(self):
        if self.kind == "answer" and not (self.message or "").strip():
            raise ValueError("An answer is required to resume this run.")
        if self.message is not None:
            self.message = self.message.strip()
        return self


class Quantity(Contract):
    value: CalculationValue
    unit: str


class CalculationCheck(Contract):
    name: str
    passed: bool
    detail: str


class CalculationResult(Contract):
    title: str = Field(min_length=1, max_length=160)
    inputs: dict[str, Quantity]
    assumptions: list[str] = Field(max_length=30)
    equations: list[str] = Field(max_length=30)
    results: dict[str, Quantity]
    checks: list[CalculationCheck]
    conclusion: str = Field(max_length=4000)


class Requirement(Contract):
    """Numeric expectations are coordinator-owned, never mutable by generated CAD code."""
    id: SafeId
    description: str = Field(min_length=1, max_length=500)
    kind: Literal["dimensions", "max_dimensions", "center", "solid_count", "through_holes", "corner_radius", "assembly_preservation", "unverified"]
    componentId: SafeId | None = None
    axis: Literal["X", "Y", "Z"] = "Z"
    dimensions: Vector | None = None
    center: Vector | None = None
    count: int | None = Field(default=None, ge=0, le=1000, description=(
        "Required for solid_count and corner_radius. For through_holes, omission uses "
        "the number of explicitly supplied positions; an explicit count must match them."
    ))
    diameter: float | None = Field(default=None, gt=0)
    radius: float | None = Field(default=None, gt=0)
    positions: list[tuple[float, float]] = Field(default_factory=list, max_length=1000)
    tolerance: float = Field(default=0.02, ge=0, description=(
        "Millimetres for supported geometry checks: greater than zero and at most 0.1. "
        "Ignored for exact solid_count, assembly_preservation and unverified notes; "
        "it cannot loosen an exact count or verify an unsupported requirement."
    ))

    @model_validator(mode="after")
    def values_for_kind(self):
        if self.kind == "through_holes" and self.count is None and self.positions:
            # The supplied centre list already explicitly specifies the hole
            # inventory. Canonicalize that redundant value; never infer positions
            # or a solid count from the description or from generated geometry.
            self.count = len(self.positions)
        if self.kind in {"dimensions", "max_dimensions", "center", "through_holes", "corner_radius"} \
                and not 0 < self.tolerance <= 0.1:
            raise ValueError("Supported geometry checks require a positive millimetre tolerance of at most 0.1.")
        if self.kind in {"solid_count", "assembly_preservation"}:
            self.tolerance = 0  # these checks compare exact inventory/state, never a millimetre delta
        required = {"dimensions": ["dimensions"], "max_dimensions": ["dimensions"],
                    "center": ["center"],
                    "solid_count": ["count"], "through_holes": ["diameter", "count"],
                    "corner_radius": ["radius", "count"], "assembly_preservation": [], "unverified": []}[self.kind]
        missing = [name for name in required if getattr(self, name) is None]
        if missing:
            raise ValueError(f"{self.kind} requires explicit values for: {', '.join(missing)}.")
        if self.kind == "through_holes" and len(self.positions) != self.count:
            raise ValueError("Provide the XY center of every expected through-hole.")
        return self


class Profile(BaseModel):
    id: str
    email: str
    display_name: str
    role: Literal["admin", "engineer"]
    active: bool
    must_change_password: bool
    is_public_demo: bool = False


class SetupView(Contract):
    """A person who has signed in with a confirmed address but has no workspace yet."""
    email: str


class SessionView(Contract):
    configured: bool
    profile: Profile | None
    setup: SetupView | None = None


class RunEvent(BaseModel):
    id: int
    run_id: str
    kind: Literal["status", "tool", "validation", "error"]
    message: str
    created_at: str
    stage: str | None = None
    attempt: int | None = None
    elapsed_ms: float | None = None


class TraceStatus(Contract):
    configured: bool
    project: str
    content: Literal["full", "metadata"]
    available: bool
    provider: Literal["LangSmith"] = "LangSmith"


class Project(BaseModel):
    id: str
    owner_id: str
    name: str
    current_revision_id: str | None
    created_at: str
    updated_at: str


class RequirementCheck(BaseModel):
    id: str
    description: str
    kind: str
    status: Literal["passed", "failed", "unverified", "conflicting", "stale"]
    evidence: dict


class ValidationReport(BaseModel):
    identity: dict[str, str]
    requirements: list[RequirementCheck]
    allRequirementsVerified: bool
    inspection: dict[str, Any] = Field(default_factory=dict)
    review: dict[str, Any] = Field(default_factory=dict)
    bom: dict[str, Any] = Field(default_factory=dict)
    nativeAssembly: dict[str, Any] = Field(default_factory=dict)
    assemblyPlacement: dict[str, Any] = Field(default_factory=dict)
    drawings: dict[str, Any] = Field(default_factory=dict)
    configurationExports: list[dict[str, Any]] = Field(default_factory=list)
    completion: dict[str, Any] = Field(default_factory=dict)


class Revision(BaseModel):
    acceptance_state: Literal["draft", "ready_for_review", "accepted"] = "draft"
    id: str
    project_id: str
    run_id: str
    ordinal: int
    summary: str
    manifest: Manifest
    created_at: str
    restored_from: str | None
    validation: ValidationReport | None = None


class Run(BaseModel):
    task_outcome: Literal["in_progress", "satisfied", "incomplete", "blocked"] = "in_progress"
    research_mode: bool = False
    harness_version: int = 3
    id: str
    project_id: str
    owner_id: str
    base_revision_id: str | None
    status: RunStatus
    message: str
    selected_ids: list[str]
    error: str | None
    created_at: str
    updated_at: str
    workflow_id: str | None
    model_calls: int
    backend_version: int
    execution_environment: str


class ChatMessage(BaseModel):
    id: str
    project_id: str
    run_id: str
    role: Literal["user", "assistant"]
    content: str
    created_at: str


class Artifact(BaseModel):
    id: str
    project_id: str
    revision_id: str
    component_id: str | None
    name: str
    kind: Literal["step", "glb", "plot", "bom", "assembly", "drawing", "notebook", "report"]
    bytes: int
    storage_path: str


class CalculationRecord(BaseModel):
    id: str
    project_id: str
    run_id: str
    revision_id: str | None
    result: CalculationResult
    stale: bool
    reproducible: bool
    created_at: str


class DraftArtifact(BaseModel):
    name: str
    kind: Literal['step', 'glb', 'plot', 'bom', 'assembly', 'drawing', 'notebook', 'report']
    bytes: int
    componentId: str | None = None
    contentHash: str | None = None


class DraftWorkspace(BaseModel):
    runId: str
    candidateHash: str
    current: bool
    savedAt: str
    acceptanceState: Literal['draft'] = 'draft'
    manifest: Manifest
    artifacts: list[DraftArtifact]
    validation: ValidationReport


class WorkspaceState(BaseModel):
    project: Project
    revisions: list[Revision]
    messages: list[ChatMessage]
    runs: list[Run]
    artifacts: list[Artifact]
    calculations: list[CalculationRecord]
    events: list[RunEvent]
    draft: DraftWorkspace | None = None


class ModelOption(BaseModel):
    id: str
    name: str
    contextLength: int


class ModelOptions(BaseModel):
    freeOnly: bool
    syntheticNemotronTesting: bool
    models: list[ModelOption]


class ModelConfigView(BaseModel):
    role: Role
    provider: str = "openrouter"
    base_url: str | None = None
    model_id: str
    max_output_tokens: int | None = None
    key_hint: str
    active: bool
    version: int
    tested_at: str | None
    pending: bool = False
    activeConfig: dict | None = None
    context_length: int | None = None
    reasoning_token_reserve: int = 0
    data_collection: Literal['deny','allow'] = 'deny'
    qualification: dict = Field(default_factory=dict)
    prompt_cache: Literal['auto', 'off'] = 'auto'


class FrontendContracts(BaseModel):
    workspace: WorkspaceState
    session: SessionView
    settings: AppSettings
    models: ModelOptions
    model_config_view: ModelConfigView
    snapshot: Snapshot
    request: ChatRequest
