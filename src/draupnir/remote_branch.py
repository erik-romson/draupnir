"""Deletes the branch of a clone on GitHub when the clone is removed, if that loses nothing (D65).

The question before a removal reads the branch with read_remote_branch, against the last fetch
(D32). The removal itself calls settle_remote_branch after its fetch, and that checks it all
again before it deletes. A branch that is kept never stops a removal, so nothing here raises
OperationError: every outcome is one line in the output.

This module must not import setup.py, because setup.py imports it.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from pathlib import Path

from draupnir import github
from draupnir.errors import OperationError
from draupnir.runner import PUSH_TIMEOUT_SECONDS, CommandError, LogFn, git, git_network
from draupnir.status import main_has_every_change
from draupnir.workspace import Workspace

_REMOTE = "origin"


@dataclass(frozen=True)
class RemoteBranch:
    """The branch on GitHub that a clone tracks, as the last fetch saw it.

    name is the branch's name on GitHub, which can differ from the local name. sha is the
    commit the last fetch saw. deletable is true when every check that needs no network
    passed. reason is one full sentence: why the branch is kept, or, when it is deletable,
    that the default branch has every change of it.
    """

    name: str
    sha: str
    deletable: bool
    reason: str


def delete_command(name: str) -> str:
    """The command that deletes the branch on GitHub by hand."""
    return f"git push {_REMOTE} --delete {name}"


def _config_value(folder: Path, key: str) -> str:
    return git(folder, "config", "--get", key, check=False).stdout.strip()


def _protected_names(ws: Workspace) -> set[str]:
    """The branches draupnir never deletes: the workspace's main and base branch, and GitHub's
    default branch."""
    names = {ws.main_branch()}
    if ws.config.workspace.base_branch:
        names.add(ws.config.workspace.base_branch)
    with contextlib.suppress(OperationError):
        names.add(ws.github_default_branch())
    return names


def _other_clone_using(ws: Workspace, folder: Path, name: str) -> Path | None:
    """Another clone of the workspace that has name checked out or tracks it, or None."""
    tracking = f"refs/remotes/{_REMOTE}/{name}"
    for other in ws.project_paths():
        if other.resolve() == folder.resolve():
            continue
        refs = git(
            other,
            "for-each-ref",
            "--format=%(HEAD)%00%(refname:short)%00%(upstream)",
            "refs/heads/",
            check=False,
        )
        for line in refs.stdout.splitlines():
            parts = line.split("\0")
            if len(parts) != 3:
                continue
            head, local, upstream = parts
            if upstream == tracking or (head == "*" and local == name):
                return other
    return None


def _inspect(ws: Workspace, folder: Path) -> RemoteBranch | str:
    """The branch on GitHub with the result of the local checks, or why there is none.

    The local checks are the ones that need no network: the branch is not one draupnir never
    deletes, the default branch has every change of it, and no other clone uses it.
    """
    branch = git(folder, "symbolic-ref", "--quiet", "--short", "HEAD", check=False).stdout.strip()
    if not branch:
        return "The clone has no branch checked out, so there is no branch to delete on GitHub."
    remote = _config_value(folder, f"branch.{branch}.remote")
    merge = _config_value(folder, f"branch.{branch}.merge")
    if remote != _REMOTE or not merge.startswith("refs/heads/"):
        return f"The branch {branch} was never pushed to GitHub, so there is nothing to delete."
    name = merge.removeprefix("refs/heads/")
    sha = git(
        folder, "rev-parse", "--verify", "--quiet", f"refs/remotes/{_REMOTE}/{name}", check=False
    ).stdout.strip()
    if not sha:
        return f"The branch {name} is no longer on GitHub, so there is nothing to delete."

    def kept(reason: str) -> RemoteBranch:
        return RemoteBranch(name=name, sha=sha, deletable=False, reason=reason)

    if name in _protected_names(ws):
        return kept(f"{name} is a main branch of the workspace, and draupnir never deletes it.")
    main = ws.main_branch()
    main_ref = f"refs/remotes/{_REMOTE}/{main}"
    if git(folder, "rev-parse", "--verify", "--quiet", main_ref, check=False).code != 0:
        return kept(
            f"The clone has no {_REMOTE}/{main}, so draupnir cannot tell whether {main} has "
            "every change of the branch."
        )
    if not main_has_every_change(folder, main_ref, sha):
        return kept(f"{main} does not have every change of the branch {name} yet.")
    other = _other_clone_using(ws, folder, name)
    if other is not None:
        return kept(f"The clone {other.name} also uses the branch {name}.")
    return RemoteBranch(
        name=name,
        sha=sha,
        deletable=True,
        reason=f"{main} has every change of the branch, as of the last fetch.",
    )


def read_remote_branch(ws: Workspace, folder: Path) -> RemoteBranch | None:
    """The clone's branch on GitHub with the local checks, against the last fetch (D32).

    Returns None when there is no branch on GitHub to delete: the clone is on a detached
    HEAD, its branch was never pushed, or GitHub no longer has it. It also returns None when
    the clone cannot be read, because the question before a removal must open anyway. It
    never fetches and never asks gh.
    """
    try:
        found = _inspect(ws, folder)
    except (CommandError, OperationError, OSError):
        return None
    return found if isinstance(found, RemoteBranch) else None


def _first_line(exc: Exception) -> str:
    lines = str(exc).strip().splitlines()
    return lines[0] if lines else type(exc).__name__


def _open_pr_reason(folder: Path, name: str) -> tuple[str, bool] | None:
    """Why an open pull request keeps the branch, or None when there is none.

    The bool is true when gh could not answer, because then the user can delete the branch
    by hand later.
    """
    try:
        github.require_gh(folder)
        prs = github.open_prs_with_head(folder, name)
    except OperationError as exc:
        return (
            "draupnir could not ask GitHub whether an open pull request uses it, and a delete "
            f"would close such a pull request. gh said: {_first_line(exc)}",
            True,
        )
    if not prs:
        return None
    pr = prs[0]
    more = f" and {len(prs) - 1} more" if len(prs) > 1 else ""
    return (
        f"The open pull request #{pr.number}{more} uses it, and a delete would close it: {pr.url}",
        False,
    )


def _push_outcome(output: str, name: str) -> str | None:
    """None when `git push --porcelain` deleted the branch, otherwise why it did not.

    `git push --porcelain` prints one tab-separated line per ref. The first field is a flag:
    `-` for a deleted ref, `!` for a rejected one. That is stable output meant for programs
    (rule 3).
    """
    # The ref field is ":refs/heads/<name>" for a delete, and "(delete):refs/heads/<name>"
    # for a delete that was rejected.
    ref = f":refs/heads/{name}"
    for line in output.splitlines():
        fields = line.split("\t")
        if len(fields) < 3 or not fields[1].endswith(ref):
            continue
        if fields[0] == "-":
            return None
        if fields[0] == "!":
            summary = fields[2].strip()
            if "stale info" in summary:
                return (
                    f"The branch on GitHub changed since the fetch, for example by a push. "
                    f"GitHub said: {summary}."
                )
            return (
                f"GitHub refused the delete, so the branch may be protected. GitHub said: "
                f"{summary}."
            )
    return "git push did not report that it deleted the branch."


def _log_kept(log: LogFn, name: str, reason: str, *, later: bool) -> None:
    log(f"Kept the branch {name} on GitHub. {reason}")
    if later:
        log(f"To delete it later, run this in a clone: {delete_command(name)}")


def delete_remote_branch(ws: Workspace, folder: Path, log: LogFn) -> None:
    """Deletes the clone's branch on GitHub, after a fetch, when that loses nothing (D65).

    It repeats the local checks of read_remote_branch, then asks gh whether an open pull
    request uses the branch, and then pushes the delete with a lease on the commit the fetch
    saw. A push that someone made after the fetch is therefore never lost. Every outcome is
    one line in the output, and nothing raises.
    """
    try:
        found = _inspect(ws, folder)
    except (CommandError, OperationError, OSError) as exc:
        log(
            "Kept the branch on GitHub, because draupnir could not read the clone's branch. "
            f"The error was: {_first_line(exc)}"
        )
        return
    if isinstance(found, str):
        log(found)
        return
    if not found.deletable:
        _log_kept(log, found.name, found.reason, later=False)
        return

    pr_reason = _open_pr_reason(folder, found.name)
    if pr_reason is not None:
        reason, later = pr_reason
        _log_kept(log, found.name, reason, later=later)
        return

    try:
        result = git_network(
            folder,
            "push",
            "--porcelain",
            f"--force-with-lease=refs/heads/{found.name}:{found.sha}",
            _REMOTE,
            f":refs/heads/{found.name}",
            check=False,
            log=log,
            timeout=PUSH_TIMEOUT_SECONDS,
        )
    except CommandError as exc:
        _log_kept(log, found.name, f"git push failed: {_first_line(exc)}", later=True)
        return
    failure = _push_outcome(result.stdout, found.name)
    if result.code != 0 and failure is None:
        failure = f"git push failed with exit code {result.code}."
    if failure is not None:
        _log_kept(log, found.name, failure, later=True)
        return
    log(f"Deleted the branch {found.name} on GitHub.")


def settle_remote_branch(
    ws: Workspace, folder: Path, *, delete: bool, forced: bool, log: LogFn
) -> None:
    """Deletes or keeps the clone's branch on GitHub, and says which in the output (D65).

    It deletes only when the user asked for it and the removal is not forced, because a
    forced removal does not fetch. Otherwise it names the branch it keeps, when there is one.
    """
    if delete and not forced:
        delete_remote_branch(ws, folder, log)
        return
    branch = read_remote_branch(ws, folder)
    if branch is None:
        return
    if delete:
        reason = (
            "A forced removal does not fetch, so draupnir cannot tell whether the branch is "
            "safe to delete."
        )
    else:
        reason = "You chose to keep it."
    _log_kept(log, branch.name, reason, later=delete)
