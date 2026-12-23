"""Drawing sheets saved in a design. The rules for annotations are the shared ones; only references differ:
they name a face by the feature that made it, so they survive a change of size."""
from typing import Any, Literal

from pydantic import Field

from ..drawing_contracts import DatumSpec, DimensionSpec, DrawingContract, DrawingSheetSpec, FeatureControlFrame, Id


class FaceReference(DrawingContract):
    kind: Literal["plane", "cylinder"]
    part: Id
    ref: dict[str, Any] = Field(min_length=1, max_length=12)


class Dimension(DimensionSpec):
    reference: FaceReference | None = None
    secondReference: FaceReference | None = None


class Datum(DatumSpec):
    reference: FaceReference


class Control(FeatureControlFrame):
    reference: FaceReference


class Sheet(DrawingSheetSpec):
    componentId: Id | None = None  # a body, or nothing for the whole design
    dimensions: list[Dimension] = Field(default_factory=list, max_length=100)
    datums: list[Datum] = Field(default_factory=list, max_length=20)
    controls: list[Control] = Field(default_factory=list, max_length=100)
