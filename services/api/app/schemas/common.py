from typing import Annotated, Any, ClassVar

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

_TAG_PATTERN = r"^[A-Z0-9][A-Z0-9_-]{0,31}$"


def _upper(value: object) -> object:
    return value.strip().upper() if isinstance(value, str) else value


def _strip(value: object) -> object:
    return value.strip() if isinstance(value, str) else value


# Identifiers like "PMP-01" or "CHN_PLANT": normalised to upper case.
Tag = Annotated[str, BeforeValidator(_upper), Field(pattern=_TAG_PATTERN)]
Name = Annotated[str, BeforeValidator(_strip), Field(min_length=1, max_length=200)]


def _strip_to_none(value: object) -> object:
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


# Optional free text: whitespace trimmed, blank stored as NULL.
OptionalText120 = Annotated[
    Annotated[str, Field(max_length=120)] | None, BeforeValidator(_strip_to_none)
]
OptionalText300 = Annotated[
    Annotated[str, Field(max_length=300)] | None, BeforeValidator(_strip_to_none)
]


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Page[T](BaseModel):
    items: list[T]
    total: int
    limit: int
    offset: int


class PatchModel(BaseModel):
    """Base for PATCH bodies: fields listed in ``required_fields`` may be omitted but not nulled."""

    model_config = ConfigDict(extra="forbid")
    required_fields: ClassVar[frozenset[str]] = frozenset()

    @model_validator(mode="before")
    @classmethod
    def _reject_null_required(cls, data: Any) -> Any:
        if isinstance(data, dict):
            nulled = sorted(k for k in cls.required_fields if k in data and data[k] is None)
            if nulled:
                raise ValueError(f"fields cannot be null: {', '.join(nulled)}")
        return data

    def changes(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)
