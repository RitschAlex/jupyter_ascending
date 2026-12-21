from typing import Any

import attrs


def optional_tuple(val) -> tuple[Any, ...] | None:
    if val is None:
        return None

    if isinstance(val, str):
        return (val, )

    return tuple(val)


@attrs.define(frozen=True)
class JupyterCell:
    # TODO: Should probably be an enum
    cell_type: str = attrs.field()

    #: -1 for unknown
    #: otherwise which cell index they are.
    index: int = attrs.field()

    #: Note that source contains a list of strings,
    #:  but the strings (always?) have a new line at the end if they should have one at all.
    source: tuple[str, ...] = attrs.field(converter=optional_tuple)

    #: Not currently filed?
    output: tuple[str, ...] | None = attrs.field(default=None,
                                                 converter=optional_tuple)

    execution_count: int | None = attrs.field(default=None)
    # metadata: Optional[Dict[str, Any]] = attr.ib(default=None, converter=frozen_dict)

    # occurs in higher versions of nbformat
    id: str | None = attrs.field(default=None)

    @property
    def joined_source(self) -> str:
        return "".join(self.source)

    @property
    def complete_source(self) -> str:
        return f"{self.cell_type}::::{self.joined_source}"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "JupyterCell":
        valid_fields = {f.name for f in attrs.fields(cls) if f.init}
        return cls(**{k: v for k, v in data.items() if k in valid_fields})


@attrs.define(auto_attribs=True)
class NotebookContents:
    cells: list[JupyterCell]

    # TODO: Make sure cells are in the right order

    def _cell_insides(self):
        return [(x.index, x.cell_type, x.source) for x in self.cells]

    def content_equals(self, other: "NotebookContents") -> bool:
        return self._cell_insides() == other._cell_insides()


@attrs.define(auto_attribs=True)
class Movement:
    previous: int
    current: int


@attrs.define(auto_attribs=True)
class CellMovements:
    movements: list[Movement]
