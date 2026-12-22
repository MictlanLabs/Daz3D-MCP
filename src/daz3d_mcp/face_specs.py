from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field

Expression = Literal["neutral", "smile", "big_smile", "smirk", "sad", "angry", "surprised", "afraid", "disgusted",
                     "pain", "wink", "eyes_closed", "mouth_open", "kiss"]


class FaceSpec(BaseModel):
    expression: Expression | None = None
    strength: Annotated[float, Field(ge=0, le=1.5)] = 1
    values: Annotated[dict[str, float] | None, Field(description="Extra face dials {label or name: value}.")] = None
