"""The ``yaml`` module, typed by the part of it biff uses.

types-pyyaml 6.0.12.20261122 annotates every dump function's ``width`` as
``int | _Inf | None``, where ``_Inf`` is ``_typeshed.FloatInt``.  mypy's
bundled typeshed defines ``FloatInt``; pyright 1.1.414's does not, so pyright
reads ``yaml.safe_dump`` as partially unknown and strict mode rejects every
call.  The module itself satisfies :class:`TypedYaml`, so code that reaches
PyYAML through :data:`PYYAML` gets fully known signatures.
"""

from __future__ import annotations

from typing import Protocol

import yaml


class TypedYaml(Protocol):
    """The part of the ``yaml`` module biff uses to read and write YAML text."""

    YAMLError: type[yaml.YAMLError]

    def safe_load(self, stream: str) -> object:
        """Parse YAML text with the safe loader."""
        ...

    def safe_dump(
        self,
        data: object,
        stream: None = None,
        *,
        default_flow_style: bool | None = False,
        sort_keys: bool = True,
    ) -> str:
        """Return *data* as YAML text, using only the safe representer."""
        ...


PYYAML: TypedYaml = yaml
"""The ``yaml`` module, typed as :class:`TypedYaml`."""
