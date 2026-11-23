"""The Projects tab: the action buttons, the status table and the details line."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from rich.style import Style
from rich.text import Text
from textual import events, on
from textual.app import ComposeResult
from textual.containers import Grid
from textual.message import Message
from textual.widget import Widget
from textual.widgets import Button, DataTable, Static
from textual.widgets.button import ButtonVariant

from draupnir.github import PENDING, BuildState
from draupnir.status import ProjectStatus


class Needs(Enum):
    """What an action needs before its button is enabled."""

    NOTHING = "nothing"
    PROJECT = "a selected clone"
    OTHER_CLONE = "a selected clone that is not main/"
    FEATURE_BRANCH = "a selected clone on a feature branch"


@dataclass(frozen=True)
class ActionButton:
    """One button in the grid. name is also the id of the button.

    `{main}` in label and tooltip is replaced with the name of the default branch. The tooltip
    shows when the mouse is over the button.
    """

    name: str
    label: str
    needs: Needs
    tooltip: str
    variant: ButtonVariant = "default"


# Every action from R17, in the order of the grid. The app decides which ones are shown.
ACTION_BUTTONS: tuple[ActionButton, ...] = (
    ActionButton(
        "fetch-all",
        "Fetch all",
        Needs.NOTHING,
        "Fetches every clone from GitHub, then reads the status again. Key: f.",
    ),
    ActionButton(
        "refresh",
        "Refresh",
        Needs.NOTHING,
        "Reads the status of every clone again, without a fetch. Key: r.",
    ),
    ActionButton(
        "config",
        "Edit config",
        Needs.NOTHING,
        "Opens draupnir.toml in the editor from DRAUPNIR_EDITOR, VISUAL or EDITOR, and shows the "
        "file in the output when no editor is set. Key: c.",
    ),
    ActionButton(
        "open-branch",
        "Open branch",
        Needs.NOTHING,
        "Finds a branch on GitHub by typing part of its name, and opens it as a new clone. Key: b.",
    ),
    ActionButton(
        "open-ide",
        "Open IDE",
        Needs.PROJECT,
        "Starts IntelliJ IDEA, Android Studio or PyCharm in the selected clone. Key: o.",
    ),
    ActionButton(
        "cmux-workspace",
        "cmux workspace",
        Needs.PROJECT,
        "Goes to the cmux workspace of the selected clone, or opens it with the clone's terminal "
        "session. Only shown when draupnir runs in cmux. Key: w.",
    ),
    ActionButton(
        "rebase",
        "Rebase on {main}",
        Needs.PROJECT,
        "Fetches, then rebases the selected clone on origin/{main}. Refuses when tracked files "
        "are changed. On a conflict, the rebase stays in progress for you to resolve.",
    ),
    ActionButton(
        "push-follow",
        "Push and follow build",
        Needs.PROJECT,
        "Pushes the branch, with a safe force after a rebase, and then follows its build on "
        "GitHub in the background. The other buttons stay free while the build runs.",
    ),
    ActionButton(
        "ff-main",
        "Fast-forward {main}",
        Needs.FEATURE_BRANCH,
        "Pushes this branch's head to {main} on GitHub without force, after a green build. The "
        "branch must be on top of origin/{main}. Needs a clone on a feature branch.",
        "warning",
    ),
    ActionButton(
        "pr-merge",
        "Pull request and merge",
        Needs.FEATURE_BRANCH,
        "Pushes, opens or reuses a pull request, waits for the build, and merges with rebase "
        "when it is green. Needs a clone on a feature branch.",
        "success",
    ),
    ActionButton(
        "build-status",
        "Build status",
        Needs.PROJECT,
        "Asks GitHub once for the build result of the selected clone's commit.",
    ),
    ActionButton(
        "remove",
        "Remove clone",
        Needs.OTHER_CLONE,
        "Deletes the selected clone's folder, after checking for unsaved work. Removes a clone "
        "on any branch, and never main/.",
        "error",
    ),
)


# How many jobs of a build the details line shows.
DETAILS_JOBS = 4


# The keys of the table columns, in order, and their labels (R16).
COLUMNS: tuple[tuple[str, str], ...] = (
    ("folder", "Folder"),
    ("branch", "Branch"),
    ("main", "vs origin/{main}"),
    ("upstream", "vs upstream"),
    ("changes", "Local changes"),
    ("operation", "In progress"),
    ("build", "Build"),
)

# The Build cell looks like a button, in the colour of the state. A click on it opens the build.
# The colours are hex values, because a terminal theme can change the named colours. White text
# keeps a contrast of about 5:1 on every background.
_BUILD_STYLES = {
    "success": "bold #ffffff on #1a7f37",
    "failure": "bold #ffffff on #cf222e",
    "pending": "bold #ffffff on #9a6700",
}
_OTHER_BUILD_STYLE = "bold #ffffff on #57606a"


def _is_older_commit(status: ProjectStatus, build: BuildState) -> bool:
    """True when the clone's HEAD has moved since build was read."""
    return status.head is not None and build.sha != status.head


def _is_stale(build: BuildState, following: bool) -> bool:
    """True for a pending build that nobody follows, so GitHub may have finished it since.

    Every other state is the end of a build, and it does not change any more.
    """
    return build.state == PENDING and not following


def status_row(
    status: ProjectStatus,
    main_branch: str,
    build: BuildState | None,
    following: bool = False,
) -> list[Text]:
    """The cells of one table row, in the order of COLUMNS.

    build is the last build state the dashboard read for this clone, or None. It is kept in
    memory only (Q12). following is true while draupnir waits for this clone's build (D61).
    """
    if status.error:
        first_line = status.error.strip().splitlines()[0] if status.error.strip() else ""
        return [
            Text(status.name),
            Text("error", style="bold red"),
            Text(""),
            Text(""),
            Text(first_line, style="red"),
            Text(""),
            Text(""),
        ]

    branch_style = "bold" if status.branch == main_branch else ""
    branch = Text(status.branch or "(detached)", style=branch_style)

    main_style = "yellow" if status.behind_main else "green"
    vs_main = Text(f"↑{status.ahead_main} ↓{status.behind_main}", style=main_style)

    if status.upstream_gone:
        vs_upstream = Text("deleted on GitHub", style="red")
    elif status.upstream is None:
        vs_upstream = Text("not pushed", style="yellow")
    else:
        in_sync = not status.ahead_upstream and not status.behind_upstream
        vs_upstream = Text(
            f"↑{status.ahead_upstream} ↓{status.behind_upstream}",
            style="green" if in_sync else "yellow",
        )

    parts: list[str] = []
    if status.changed:
        parts.append(f"{status.changed} changed")
    if status.untracked:
        parts.append(f"{status.untracked} untracked")
    changes = Text(", ".join(parts) or "clean", style="yellow" if parts else "green")

    if status.operation:
        operation = Text(status.operation, style="bold red")
    elif status.finished:
        # The column answers "what is this clone busy with", and done is the end of it (R29).
        operation = Text("done", style="green")
    else:
        operation = Text("")

    build_cell = Text("")
    if build is not None:
        label = build.state
        if _is_older_commit(status, build):
            label += " (older commit)"
        stale = _is_stale(build, following)
        if stale and build.read_at is not None:
            # Nobody waits for this build, so the state is as old as the reading. The time
            # says how old, because a build that ended an hour ago still says pending (D34).
            label += f" {build.read_at:%H:%M}"
        if build.job_to_open() is not None:
            label += " ↗"
        style = _OTHER_BUILD_STYLE if stale else _BUILD_STYLES.get(build.state, _OTHER_BUILD_STYLE)
        build_cell = Text(f" {label} ", style=style)

    return [Text(status.name), branch, vs_main, vs_upstream, changes, operation, build_cell]


def details_text(
    status: ProjectStatus | None, build: BuildState | None, following: bool = False
) -> Text:
    """The details line under the table, for the selected clone.

    A job with a web page is a link: a click on it opens the job in the browser. following is
    true while draupnir waits for this clone's build in the background (D61).
    """
    if status is None:
        return Text("")
    lines = [str(status.folder)]
    if status.error:
        lines.append(f"draupnir could not read this clone: {status.error.strip()}")
        return Text("\n".join(lines))
    commit = status.head[:10] if status.head else "none"
    lines.append(f"Commit {commit}   Upstream {status.upstream or 'none'}")
    if status.operation:
        lines.append(
            f"A {status.operation} is in progress. Finish it or abort it before you start an "
            "action on this clone."
        )
    if following:
        lines.append("draupnir is following this build. Stop waiting ends that.")
    elif build is not None and _is_stale(build, following):
        lines.append(
            "draupnir is not following this build, so it shows the state it read. Refresh "
            "reads it again."
        )
    text = Text("\n".join(lines))
    if build is None:
        return text
    older = " (older commit)" if _is_older_commit(status, build) else ""
    read = f", read at {build.read_at:%H:%M}" if build.read_at is not None else ""
    text.append(f"\nBuild of {build.sha[:10]}{older}{read}: {build.summary()}")
    for item in build.items[:DETAILS_JOBS]:
        text.append("\n  ")
        if item.has_web_page():
            text.append(f"{item.name}: {item.state} ↗", style=_link_style(item.url))
        else:
            text.append(f"{item.name}: {item.state}")
    hidden = len(build.items) - DETAILS_JOBS
    if hidden > 0:
        text.append(f"\n  and {hidden} more. Build status shows every job in the output.")
    return text


def _link_style(url: str) -> Style:
    """A style that opens url in the browser when the text is clicked."""
    return Style(underline=True, meta={"@click": f"app.open_url({url!r})"})


class StatusTable(DataTable[Text]):
    """The status table. A click on a Build cell posts `BuildClicked`, and selects the row."""

    class BuildClicked(Message):
        """The user clicked the Build cell of the row at index row."""

        def __init__(self, row: int) -> None:
            super().__init__()
            self.row = row

    def on_click(self, event: events.Click) -> None:
        # DataTable's own click handler runs after this one, and moves the cursor to the row.
        meta = event.style.meta
        row = meta.get("row")
        column = meta.get("column")
        if isinstance(row, int) and row >= 0 and column == self.get_column_index("build"):
            self.post_message(self.BuildClicked(row))


class ProjectsView(Widget):
    """The buttons, the table and the details line of the Projects tab.

    The widget holds no logic. The app gives it the statuses, the known builds and whether an
    action runs, and the widget shows them. Button presses and a new selection are posted to the
    app as `ActionRequested` and `ProjectSelected`, and a click on a Build cell as `BuildRequested`.
    """

    DEFAULT_CSS = """
    ProjectsView { height: 1fr; }
    ProjectsView #project-buttons { grid-size: 6; grid-gutter: 0 1; height: auto; padding: 0 1; }
    ProjectsView #project-buttons Button { width: 100%; }
    ProjectsView #table { height: 1fr; }
    ProjectsView #details { height: auto; max-height: 10; padding: 0 1; color: $text-muted; }
    """

    class ActionRequested(Message):
        """The user pressed the button of the action called `action`."""

        def __init__(self, action: str) -> None:
            super().__init__()
            self.action = action

    class BuildRequested(Message):
        """The user clicked the Build cell of the clone called name."""

        def __init__(self, name: str) -> None:
            super().__init__()
            self.name = name

    class ProjectSelected(Message):
        """The user selected another row. status is None when the table is empty."""

        def __init__(self, status: ProjectStatus | None) -> None:
            super().__init__()
            self.status = status

    def __init__(
        self,
        *,
        main_folder: Path,
        main_branch: str,
        shown_actions: Collection[str],
        id: str | None = None,
    ) -> None:
        super().__init__(id=id)
        self.main_folder = main_folder
        self.main_branch = main_branch
        self.shown_actions = frozenset(shown_actions)
        self.table = StatusTable(id="table", cursor_type="row", zebra_stripes=True)
        self.details = Static(id="details")
        self.buttons = {
            spec.name: Button(
                spec.label.format(main=main_branch),
                id=spec.name,
                variant=spec.variant,
                tooltip=spec.tooltip.format(main=main_branch),
            )
            for spec in ACTION_BUTTONS
        }
        self._statuses: list[ProjectStatus] = []
        self._builds: dict[str, BuildState] = {}
        self._busy = False
        self._following: frozenset[str] = frozenset()

    def compose(self) -> ComposeResult:
        with Grid(id="project-buttons"):
            for spec in ACTION_BUTTONS:
                button = self.buttons[spec.name]
                button.display = spec.name in self.shown_actions
                yield button
        yield self.table
        yield self.details

    def on_mount(self) -> None:
        for key, label in COLUMNS:
            self.table.add_column(label.format(main=self.main_branch), key=key)
        self._update_buttons()

    def show_statuses(
        self,
        statuses: Sequence[ProjectStatus],
        builds: Mapping[str, BuildState],
        busy: bool,
    ) -> None:
        """Shows statuses in the table, and keeps the selected clone selected."""
        selected = self.selected_status()
        selected_name = selected.name if selected else None
        old_names = [status.name for status in self._statuses]
        self._statuses = list(statuses)
        self._builds = dict(builds)
        self._busy = busy

        new_names = [status.name for status in self._statuses]
        rows = [
            status_row(
                status,
                self.main_branch,
                self._builds.get(status.name),
                status.name in self._following,
            )
            for status in self._statuses
        ]
        if new_names == old_names and self.table.row_count == len(new_names):
            # The same clones as before: change the cells, so the cursor and the scroll stay.
            for name, row in zip(new_names, rows, strict=True):
                for (column_key, _), cell in zip(COLUMNS, row, strict=True):
                    self.table.update_cell(name, column_key, cell, update_width=True)
        else:
            self.table.clear()
            for name, row in zip(new_names, rows, strict=True):
                self.table.add_row(*row, key=name)
            if selected_name in new_names:
                self.table.move_cursor(row=new_names.index(selected_name))
        self._update_details()
        self._update_buttons()

    def set_busy(self, busy: bool) -> None:
        """Enables or disables the buttons for an action that starts or ends."""
        self._busy = busy
        self._update_buttons()

    def set_following(self, names: Collection[str]) -> None:
        """Names the clones whose build draupnir follows in the background (D61).

        The rows are drawn again, because a pending build that nobody follows looks different
        from one draupnir waits for (D34).
        """
        self._following = frozenset(names)
        self.show_statuses(self._statuses, self._builds, self._busy)

    def selected_status(self) -> ProjectStatus | None:
        """The status of the selected row, or None when the table is empty."""
        row = self.table.cursor_row
        if 0 <= row < len(self._statuses) and row < self.table.row_count:
            return self._statuses[row]
        return None

    def _is_other_clone(self, status: ProjectStatus) -> bool:
        """True for every clone but main/, whatever branch it is on."""
        return status.folder != self.main_folder

    def _is_feature_branch(self, status: ProjectStatus) -> bool:
        return self._is_other_clone(status) and status.branch != self.main_branch

    def _update_buttons(self) -> None:
        selected = self.selected_status()
        for spec in ACTION_BUTTONS:
            if spec.needs is Needs.NOTHING:
                disabled = self._busy
            elif spec.needs is Needs.PROJECT:
                disabled = self._busy or selected is None
            elif spec.needs is Needs.OTHER_CLONE:
                disabled = self._busy or selected is None or not self._is_other_clone(selected)
            else:
                disabled = self._busy or selected is None or not self._is_feature_branch(selected)
            self.buttons[spec.name].disabled = disabled

    def _update_details(self) -> None:
        selected = self.selected_status()
        build = self._builds.get(selected.name) if selected else None
        following = selected is not None and selected.name in self._following
        self.details.update(details_text(selected, build, following))

    @on(DataTable.RowHighlighted, "#table")
    def _row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        event.stop()
        self._update_details()
        self._update_buttons()
        self.post_message(self.ProjectSelected(self.selected_status()))

    @on(StatusTable.BuildClicked)
    def _build_clicked(self, event: StatusTable.BuildClicked) -> None:
        event.stop()
        if 0 <= event.row < len(self._statuses):
            self.post_message(self.BuildRequested(self._statuses[event.row].name))

    @on(Button.Pressed)
    def _button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id in self.buttons:
            event.stop()
            self.post_message(self.ActionRequested(event.button.id))
