"""The open questions: each dialog pi asked for and nobody has answered.

pi sends a dialog request once and says nothing when it closes on its side
(an abort or a timeout resolves it silently: pi 1.1.0 and 1.5.2, rpc-mode.js,
createDialogPromise). So the bridge keeps the open ones, shows them to every
client that connects later, and closes them itself: when a client answers,
when the tool call they belong to ends, at their own timeout, when the
session changes and when pi exits. After jmfederico/pi-web's
pendingExtensionDialogStore.ts (MIT).
"""

import json
from dataclasses import dataclass

# The extension UI methods that wait for an answer (docs/rpc-extension-ui.md);
# the others (notify, setStatus, ...) are passed on and not kept.
DIALOG_METHODS = {"select", "confirm", "input", "editor"}


def ask_operator_call(request: dict) -> str | None:
    """The tool call an `ask_operator` dialog belongs to: its title is JSON,
    `{"ask_operator": "<toolCallId>", "deadline": ...}` (lab-agent-ask's
    logic.ts, dialogTitle)."""
    try:
        title = json.loads(request.get("title", ""))
    except (TypeError, ValueError):
        return None
    call = title.get("ask_operator") if isinstance(title, dict) else None
    return call if isinstance(call, str) else None


@dataclass
class Dialog:
    request: dict            # pi's extension_ui_request
    tool: dict | None        # the tool_execution_start it belongs to, if any

    @property
    def id(self) -> str:
        return self.request["id"]

    @property
    def tool_call_id(self) -> str | None:
        return ask_operator_call(self.request)

    def closed(self, reason: str, answer: dict | None = None) -> dict:
        """The bridge's record that tells every client it is gone; with
        reason `answered`, the answer and who gave it (not for a hold)."""
        record = {"type": "dialog_closed", "id": self.id, "reason": reason, "toolCallId": self.tool_call_id}
        if answer is not None:
            record["answer"] = answer
        return record

    def snapshot(self) -> dict:
        return {"request": self.request, "tool": self.tool}


class Dialogs:
    """The open dialogs, in the order they were asked."""

    def __init__(self) -> None:
        self.open: dict[str, Dialog] = {}

    def add(self, request: dict, running_tools: dict[str, dict]) -> Dialog:
        dialog = Dialog(request, None)
        if dialog.tool_call_id is not None:
            dialog.tool = running_tools.get(dialog.tool_call_id)
        self.open[dialog.id] = dialog
        return dialog

    def get(self, dialog_id) -> Dialog | None:
        return self.open.get(dialog_id) if isinstance(dialog_id, str) else None

    def remove(self, dialog_id: str) -> Dialog | None:
        return self.open.pop(dialog_id, None)

    def of_tool(self, tool_call_id: str) -> list[Dialog]:
        """Remove and give the dialogs of a tool call that ended."""
        ended = [d for d in self.open.values() if d.tool_call_id == tool_call_id]
        for d in ended:
            del self.open[d.id]
        return ended

    def all(self) -> list[Dialog]:
        """Remove and give every open dialog."""
        ended = list(self.open.values())
        self.open.clear()
        return ended

    def snapshot(self) -> list[dict]:
        return [d.snapshot() for d in self.open.values()]
