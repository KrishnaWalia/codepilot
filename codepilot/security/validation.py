"""Strict validation of model-supplied tool arguments.

Uses Pydantic when its native extension is loadable; automatically falls back to a
pure-Python strict validator + JSON-schema generator when ``pydantic`` / ``pydantic_core``
cannot be imported or loaded (for example under OS Application Control policies).
"""
from __future__ import annotations

import json
import types
from typing import Any, Callable, Optional, Union, get_args, get_origin, get_type_hints

from ..utils.errors import ToolError

MAX_ARGS_BYTES = 400_000
_MISSING = object()


# ---------------------------------------------------------------------------
# Pure-Python fallback (always defined so it can also be unit-tested directly)
# ---------------------------------------------------------------------------


class _PureValidationError(Exception):
    """ValidationError-compatible exception for the pure-Python backend."""

    def __init__(self, errors: list[dict[str, Any]]):
        self._errors = errors
        summary = "; ".join(
            f"{'.'.join(map(str, e.get('loc', ()))) or 'arguments'}: {e.get('msg', 'invalid')}"
            for e in errors[:6]
        )
        super().__init__(summary or "Validation failed")

    def errors(self) -> list[dict[str, Any]]:
        return list(self._errors)


class _PureFieldInfo:
    def __init__(
        self,
        default: Any = _MISSING,
        *,
        default_factory: Callable[[], Any] | None = None,
        description: str | None = None,
        ge: int | float | None = None,
        le: int | float | None = None,
        min_length: int | None = None,
        max_length: int | None = None,
    ):
        self.default = _MISSING if default is Ellipsis else default
        self.default_factory = default_factory
        self.description = description
        self.ge = ge
        self.le = le
        self.min_length = min_length
        self.max_length = max_length

    @property
    def is_required(self) -> bool:
        return self.default is _MISSING and self.default_factory is None


def _pure_field(
    default: Any = _MISSING,
    *,
    default_factory: Callable[[], Any] | None = None,
    description: str | None = None,
    ge: int | float | None = None,
    le: int | float | None = None,
    min_length: int | None = None,
    max_length: int | None = None,
    **_: Any,
) -> Any:
    return _PureFieldInfo(
        default=default,
        default_factory=default_factory,
        description=description,
        ge=ge,
        le=le,
        min_length=min_length,
        max_length=max_length,
    )


def _field_specs(cls: type[_PureBaseModel]) -> dict[str, tuple[Any, _PureFieldInfo]]:
    try:
        hints = get_type_hints(cls)
    except NameError:
        hints = get_type_hints(cls, localns={"Optional": Optional, "Union": Union, "Any": Any})
    specs: dict[str, tuple[Any, _PureFieldInfo]] = {}
    for name, tp in hints.items():
        if name.startswith("_"):
            continue
        raw = _MISSING
        for base in cls.__mro__:
            if base in (_PureBaseModel, _PureStrictArgs, object):
                continue
            if name in base.__dict__:
                raw = base.__dict__[name]
                break
        if isinstance(raw, _PureFieldInfo):
            fi = raw
        elif raw is _MISSING:
            fi = _PureFieldInfo()
        else:
            fi = _PureFieldInfo(default=raw)
        specs[name] = (tp, fi)
    return specs


def _unwrap_optional(tp: Any) -> tuple[bool, Any]:
    origin = get_origin(tp)
    if origin in (Union, getattr(types, "UnionType", object())):
        args = get_args(tp)
        none_type = type(None)
        if none_type in args:
            non_none = [a for a in args if a is not none_type]
            if len(non_none) == 1:
                return True, non_none[0]
            return True, Union[tuple(non_none)]  # type: ignore[valid-type]
    return False, tp


def _validate_value(tp: Any, value: Any, loc: tuple[Any, ...]) -> tuple[Any, list[dict[str, Any]]]:
    is_opt, inner = _unwrap_optional(tp)
    if value is None:
        if is_opt or tp is type(None):
            return None, []
        return None, [{"loc": loc, "msg": "Input should not be None"}]

    tp = inner
    origin = get_origin(tp)
    if origin in (Union, getattr(types, "UnionType", object())):
        for candidate in get_args(tp):
            coerced, errs = _validate_value(candidate, value, loc)
            if not errs:
                return coerced, []
        return value, [{"loc": loc, "msg": f"Input does not match any allowed type for {tp}"}]

    if tp is Any or tp is object:
        return value, []
    if tp is bool:
        if isinstance(value, bool):
            return value, []
        return value, [{"loc": loc, "msg": "Input should be a valid boolean"}]
    if tp is int:
        if isinstance(value, int) and not isinstance(value, bool):
            return value, []
        return value, [{"loc": loc, "msg": "Input should be a valid integer"}]
    if tp is float:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value), []
        return value, [{"loc": loc, "msg": "Input should be a valid number"}]
    if tp is str:
        if isinstance(value, str):
            return value, []
        return value, [{"loc": loc, "msg": "Input should be a valid string"}]
    if tp is list or origin is list:
        if not isinstance(value, list):
            return value, [{"loc": loc, "msg": "Input should be a valid list"}]
        item_args = get_args(tp)
        if not item_args:
            return list(value), []
        out_list: list[Any] = []
        errs: list[dict[str, Any]] = []
        for idx, item in enumerate(value):
            coerced, item_errs = _validate_value(item_args[0], item, (*loc, idx))
            if item_errs:
                errs.extend(item_errs)
            else:
                out_list.append(coerced)
        return out_list, errs
    if tp is dict or origin is dict:
        if not isinstance(value, dict):
            return value, [{"loc": loc, "msg": "Input should be a valid dictionary"}]
        kv = get_args(tp)
        if len(kv) != 2:
            return dict(value), []
        out_dict: dict[Any, Any] = {}
        errs = []
        for k, v in value.items():
            ck, ke = _validate_value(kv[0], k, (*loc, k))
            cv, ve = _validate_value(kv[1], v, (*loc, k))
            errs.extend(ke)
            errs.extend(ve)
            if not ke and not ve:
                out_dict[ck] = cv
        return out_dict, errs
    if isinstance(tp, type) and issubclass(tp, _PureBaseModel):
        if not isinstance(value, dict):
            return value, [{"loc": loc, "msg": "Input should be a valid dictionary"}]
        try:
            return tp.model_validate(value), []
        except _PureValidationError as exc:
            nested = [{"loc": (*loc, *e["loc"]), "msg": e["msg"]} for e in exc.errors()]
            return value, nested
    if isinstance(tp, type) and isinstance(value, tp):
        return value, []
    return value, [{"loc": loc, "msg": f"Invalid value for type {tp}"}]


def _check_constraints(fi: _PureFieldInfo, value: Any, loc: tuple[Any, ...]) -> list[dict[str, Any]]:
    if value is None:
        return []
    errs: list[dict[str, Any]] = []
    if fi.ge is not None and isinstance(value, (int, float)) and not isinstance(value, bool) and value < fi.ge:
        errs.append({"loc": loc, "msg": f"Input should be greater than or equal to {fi.ge}"})
    if fi.le is not None and isinstance(value, (int, float)) and not isinstance(value, bool) and value > fi.le:
        errs.append({"loc": loc, "msg": f"Input should be less than or equal to {fi.le}"})
    if fi.min_length is not None and isinstance(value, (str, list, dict)) and len(value) < fi.min_length:
        errs.append({"loc": loc, "msg": f"Input should have at least {fi.min_length} item(s)/character(s)"})
    if fi.max_length is not None and isinstance(value, (str, list, dict)) and len(value) > fi.max_length:
        errs.append({"loc": loc, "msg": f"Input should have at most {fi.max_length} item(s)/character(s)"})
    return errs


def _type_schema(tp: Any) -> dict[str, Any]:
    is_opt, inner = _unwrap_optional(tp)
    if is_opt:
        return {"anyOf": [_type_schema(inner), {"type": "null"}]}
    origin = get_origin(tp)
    if origin in (Union, getattr(types, "UnionType", object())):
        return {"anyOf": [_type_schema(a) for a in get_args(tp)]}
    if tp is str:
        return {"type": "string"}
    if tp is bool:
        return {"type": "boolean"}
    if tp is int:
        return {"type": "integer"}
    if tp is float:
        return {"type": "number"}
    if tp is type(None):
        return {"type": "null"}
    if tp is list or origin is list:
        args = get_args(tp)
        schema: dict[str, Any] = {"type": "array"}
        if args:
            schema["items"] = _type_schema(args[0])
        return schema
    if tp is dict or origin is dict:
        return {"type": "object"}
    if isinstance(tp, type) and issubclass(tp, _PureBaseModel):
        return tp.model_json_schema()
    return {}


class _PureBaseModel:
    """Strict schema & validation base model without external dependencies."""

    def __init__(self, **data: Any) -> None:
        validated = self.__class__.model_validate(data)
        self.__dict__.update(validated.__dict__)

    @classmethod
    def model_validate(cls, data: Any) -> _PureBaseModel:
        if isinstance(data, cls):
            return data
        if not isinstance(data, dict):
            raise _PureValidationError([{"loc": (), "msg": "Input should be a valid dictionary"}])
        specs = _field_specs(cls)
        errors: list[dict[str, Any]] = []
        for extra in data:
            if extra not in specs:
                errors.append({"loc": (extra,), "msg": "Extra inputs are not permitted"})
        parsed: dict[str, Any] = {}
        for name, (tp, fi) in specs.items():
            if name in data:
                val, type_errs = _validate_value(tp, data[name], (name,))
                if type_errs:
                    errors.extend(type_errs)
                else:
                    c_errs = _check_constraints(fi, val, (name,))
                    if c_errs:
                        errors.extend(c_errs)
                    else:
                        parsed[name] = val
            elif fi.default is not _MISSING:
                parsed[name] = fi.default
            elif fi.default_factory is not None:
                parsed[name] = fi.default_factory()
            else:
                errors.append({"loc": (name,), "msg": "Field required"})
        if errors:
            raise _PureValidationError(errors)
        obj = cls.__new__(cls)
        obj.__dict__.update(parsed)
        return obj

    @classmethod
    def model_json_schema(cls) -> dict[str, Any]:
        specs = _field_specs(cls)
        properties: dict[str, Any] = {}
        required: list[str] = []
        for name, (tp, fi) in specs.items():
            prop = _type_schema(tp)
            is_opt, inner = _unwrap_optional(tp)
            target = prop["anyOf"][0] if (is_opt and "anyOf" in prop) else prop
            inner_origin = get_origin(inner)
            if fi.ge is not None:
                target["minimum"] = fi.ge
            if fi.le is not None:
                target["maximum"] = fi.le
            if fi.min_length is not None:
                key = "minItems" if (inner is list or inner_origin is list) else "minLength"
                target[key] = fi.min_length
            if fi.max_length is not None:
                key = "maxItems" if (inner is list or inner_origin is list) else "maxLength"
                target[key] = fi.max_length
            if fi.description is not None:
                prop["description"] = fi.description
            if fi.default is not _MISSING:
                prop["default"] = fi.default
            if fi.is_required:
                required.append(name)
            properties[name] = prop
        schema: dict[str, Any] = {
            "type": "object",
            "title": cls.__name__,
            "properties": properties,
            "additionalProperties": False,
        }
        if required:
            schema["required"] = required
        return schema

    def model_dump(self) -> dict[str, Any]:
        return dict(self.__dict__)

    def __repr__(self) -> str:
        args = ", ".join(f"{k}={v!r}" for k, v in self.__dict__.items())
        return f"{self.__class__.__name__}({args})"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, self.__class__) and self.__dict__ == other.__dict__


class _PureStrictArgs(_PureBaseModel):
    """Pure-Python StrictArgs equivalent."""


# ---------------------------------------------------------------------------
# Backend selection: Pydantic when available, pure-Python otherwise
# ---------------------------------------------------------------------------

try:
    from pydantic import (
        BaseModel as _PydanticBaseModel,
        ConfigDict as _PydanticConfigDict,
        Field as _PydanticField,
        ValidationError as _PydanticValidationError,
    )
except (ImportError, OSError):
    BaseModel = _PureBaseModel  # type: ignore[assignment, misc]
    ValidationError = _PureValidationError  # type: ignore[assignment, misc]
    Field = _pure_field  # type: ignore[assignment]
    StrictArgs = _PureStrictArgs  # type: ignore[assignment, misc]
    VALIDATOR_BACKEND = "pure-python"
else:
    BaseModel = _PydanticBaseModel  # type: ignore[assignment, misc]
    ValidationError = _PydanticValidationError  # type: ignore[assignment, misc]
    Field = _PydanticField  # type: ignore[assignment]
    VALIDATOR_BACKEND = "pydantic"

    class StrictArgs(BaseModel):  # type: ignore[no-redef, valid-type, misc]
        """Base for tool argument models: unknown fields are rejected."""
        model_config = _PydanticConfigDict(extra="forbid", str_strip_whitespace=False)


def decode_arguments(raw: str | dict | None) -> dict[str, Any]:
    if raw is None or raw == "":
        return {}
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or len(raw.encode("utf-8", "ignore")) > MAX_ARGS_BYTES:
        raise ToolError("Tool arguments are missing or too large.")
    try:
        value = json.loads(raw)
    except ValueError as exc:
        raise ToolError(f"Tool arguments are not valid JSON: {exc}") from None
    if not isinstance(value, dict):
        raise ToolError("Tool arguments must be a JSON object.")
    return value


def validate_args(model: type[BaseModel], data: dict[str, Any]) -> BaseModel:
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'arguments'}: {e['msg']}" for e in exc.errors()[:6])
        raise ToolError(f"Invalid arguments: {problems}") from None
