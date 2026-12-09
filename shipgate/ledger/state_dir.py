"""The `.shipgate/` folder itself, as opposed to what is stored in it.

Kept apart from `shipgate.ledger.paths` on purpose: that module holds the dogfood
corpus root, and no hook may import it.

Zero Claude-Code-specific imports — core-purity contract, `pyproject.toml`.
"""

from __future__ import annotations

import os
from pathlib import Path


def keep_state_dir_out_of_git(state_dir: Path) -> None:
    """Writes `<state_dir>/.gitignore` containing `*` if there is none, so git never
    offers ShipGate's own folder to be added (D43). The project's own `.gitignore` is
    not touched, and a note that is already there is left as it is.

    Runs on every tool call: one existence check when the note is there. Never raises
    for a folder that refuses the write; a hook must not fail over this note."""
    note = os.path.join(state_dir, ".gitignore")
    if os.path.exists(note):
        return
    try:
        with open(note, "x", encoding="utf-8") as handle:
            handle.write("*\n")
    except OSError:
        pass
