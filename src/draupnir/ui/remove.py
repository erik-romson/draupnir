"""The question before a removal, with the checkbox that also deletes the branch on GitHub."""

from __future__ import annotations

from dataclasses import dataclass

from rich.markup import escape
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Static

from draupnir.remote_branch import RemoteBranch


@dataclass(frozen=True)
class RemoveChoice:
    """What the user chose in the remove dialog, after answering yes."""

    delete_remote_branch: bool


class RemoveScreen(ModalScreen[RemoveChoice | None]):
    """Asks whether to remove a clone, and dismisses with a RemoveChoice, or None for "No".

    question is shown as markup, so the caller escapes what it puts in it. When the clone's
    branch is on GitHub, a checkbox asks whether to delete it too (R33). It starts checked
    when the local checks passed and checked_by_default is true. When a check failed, it is
    unchecked and disabled, and the line under it says why. A disabled checkbox never deletes.

    "y" answers yes and escape answers no. Yes has the focus, so enter answers yes, and Tab
    reaches the checkbox, which space toggles.
    """

    DEFAULT_CSS = """
    RemoveScreen { align: center middle; }
    RemoveScreen > Vertical {
        width: 76; height: auto; padding: 1 2;
        border: thick $primary; background: $surface;
    }
    RemoveScreen Checkbox { margin-top: 1; }
    RemoveScreen #remote-branch-reason { color: $text-muted; padding-left: 4; }
    RemoveScreen Horizontal { height: auto; margin-top: 1; align: right middle; }
    RemoveScreen Button { margin-left: 2; }
    """
    AUTO_FOCUS = "#yes"
    BINDINGS = [Binding("escape", "no", "No"), Binding("y", "yes", "Yes")]

    def __init__(
        self, question: str, branch: RemoteBranch | None, checked_by_default: bool
    ) -> None:
        super().__init__()
        self.question = question
        self.branch = branch
        self.checkbox: Checkbox | None = None
        if branch is not None:
            self.checkbox = Checkbox(
                escape(f"Also delete the branch {branch.name} on GitHub"),
                value=branch.deletable and checked_by_default,
                disabled=not branch.deletable,
                id="delete-remote-branch",
            )

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static(self.question)
            if self.checkbox is not None and self.branch is not None:
                yield self.checkbox
                yield Static(escape(self.branch.reason), id="remote-branch-reason")
            with Horizontal():
                yield Button("Yes", id="yes", variant="primary")
                yield Button("No", id="no")

    def _choice(self) -> RemoveChoice:
        checkbox = self.checkbox
        delete = checkbox is not None and not checkbox.disabled and checkbox.value
        return RemoveChoice(delete_remote_branch=delete)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(self._choice() if event.button.id == "yes" else None)

    def action_yes(self) -> None:
        self.dismiss(self._choice())

    def action_no(self) -> None:
        self.dismiss(None)
