"""Essay Writer adapter layer over the portable ``decision_model`` package.

Keep this ``__init__.py`` free of submodule re-exports so importing
``essay_writer.decisions.adapter`` or ``essay_writer.decisions.rerank`` never
transitively pulls ``citations.cite_open`` or ``pypdfium2``.
"""

from __future__ import annotations
