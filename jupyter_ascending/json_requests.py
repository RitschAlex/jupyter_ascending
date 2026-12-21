"""Defines messages and data payloads for the JSON-RPC client-server protocol
+used to send our custom messages to the Jupyter notebook."""

from typing import Any

import attrs


@attrs.define(auto_attribs=True)
class JsonBaseRequest:
    file_name: str

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "JsonBaseRequest":
        valid_fields = {f.name for f in attrs.fields(cls) if f.init}
        return cls(**{k: v for k, v in data.items() if k in valid_fields})


@attrs.define(auto_attribs=True)
class ExecuteRequest(JsonBaseRequest):
    cell_index: int
    contents: str | None = None


@attrs.define()
class ExecuteAllRequest(JsonBaseRequest):
    pass


@attrs.define()
class RestartRequest(JsonBaseRequest):
    pass


@attrs.define()
class InterruptRequest(JsonBaseRequest):
    pass


@attrs.define(auto_attribs=True)
class SyncRequest(JsonBaseRequest):
    contents: str


@attrs.define()
class GetStatusRequest(JsonBaseRequest):
    pass


@attrs.define(auto_attribs=True)
class FocusCellRequest(JsonBaseRequest):
    cell_index: int
