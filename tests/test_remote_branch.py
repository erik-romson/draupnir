from __future__ import annotations

from pathlib import Path

from conftest import Env
from fake_gh import rebase_merge
from helpers import commit, logger, push_from_other_clone, sh, write_executable

from draupnir.remote_branch import (
    delete_remote_branch,
    read_remote_branch,
    settle_remote_branch,
)
from draupnir.setup import new_clone


def _on_github(env: Env, branch: str) -> bool:
    return sh(env.remote, "git", "branch", "--list", branch) != ""


def _pushed_clone(env: Env, branch: str) -> Path:
    """A clone of branch with one commit, pushed to GitHub with an upstream."""
    _, log = logger()
    folder = new_clone(env.ws(), branch, None, log)
    commit(folder, f"{branch.replace('/', '-')}.txt", "work\n", f"work on {branch}")
    sh(folder, "git", "push", "-q", "-u", "origin", branch)
    return folder


def _merge_on_github(env: Env, folder: Path, branch: str) -> None:
    """Fast-forwards main on GitHub to the branch, and fetches the clone."""
    sh(folder, "git", "push", "-q", "origin", f"{branch}:main")
    sh(folder, "git", "fetch", "-q", "origin")


def _merged_clone(env: Env, branch: str) -> Path:
    folder = _pushed_clone(env, branch)
    _merge_on_github(env, folder, branch)
    return folder


def test_read_finds_a_merged_branch_that_can_be_deleted(env: Env) -> None:
    folder = _merged_clone(env, "feature/done")

    found = read_remote_branch(env.ws(), folder)

    assert found is not None
    assert found.name == "feature/done"
    assert found.sha == sh(folder, "git", "rev-parse", "HEAD")
    assert found.deletable
    assert "as of the last fetch" in found.reason


def test_delete_removes_a_merged_branch_on_github(env: Env) -> None:
    folder = _merged_clone(env, "feature/done")
    lines, log = logger()

    delete_remote_branch(env.ws(), folder, log)

    assert not _on_github(env, "feature/done")
    assert "Deleted the branch feature/done on GitHub." in lines
    assert env.gh.calls()[-1].args[:4] == ["pr", "list", "--head", "feature/done"]


def test_a_branch_that_was_never_pushed_has_nothing_to_delete(env: Env) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/local", None, log)
    lines, log = logger()

    assert read_remote_branch(env.ws(), folder) is None
    delete_remote_branch(env.ws(), folder, log)

    assert lines == [
        "The branch feature/local was never pushed to GitHub, so there is nothing to delete."
    ]


def test_a_branch_that_github_deleted_has_nothing_to_delete(env: Env) -> None:
    folder = _merged_clone(env, "feature/gone")
    sh(env.remote, "git", "branch", "-D", "feature/gone")
    sh(folder, "git", "fetch", "-q", "--prune", "origin")
    lines, log = logger()

    assert read_remote_branch(env.ws(), folder) is None
    delete_remote_branch(env.ws(), folder, log)

    assert lines == [
        "The branch feature/gone is no longer on GitHub, so there is nothing to delete."
    ]


def test_the_main_branch_is_never_deleted(env: Env) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "main", None, log, folder_name="on-main")
    lines, log = logger()

    found = read_remote_branch(env.ws(), folder)
    delete_remote_branch(env.ws(), folder, log)

    assert found is not None
    assert not found.deletable
    assert "never deletes it" in found.reason
    assert _on_github(env, "main")
    assert lines[0].startswith("Kept the branch main on GitHub.")


def test_a_branch_that_main_does_not_have_yet_is_kept(env: Env) -> None:
    folder = _pushed_clone(env, "feature/open")
    lines, log = logger()

    found = read_remote_branch(env.ws(), folder)
    delete_remote_branch(env.ws(), folder, log)

    assert found is not None
    assert not found.deletable
    assert found.reason == "main does not have every change of the branch feature/open yet."
    assert _on_github(env, "feature/open")
    assert lines == [
        "Kept the branch feature/open on GitHub. main does not have every change of the "
        "branch feature/open yet."
    ]


def test_commits_that_someone_else_pushed_to_the_branch_count_too(env: Env) -> None:
    folder = _merged_clone(env, "feature/shared")
    push_from_other_clone(env, "feature/shared")
    sh(folder, "git", "fetch", "-q", "origin")
    _, log = logger()

    found = read_remote_branch(env.ws(), folder)
    delete_remote_branch(env.ws(), folder, log)

    assert found is not None
    assert not found.deletable
    assert _on_github(env, "feature/shared")


def test_a_rebase_merged_branch_counts_as_merged(env: Env) -> None:
    folder = _pushed_clone(env, "feature/rebased")
    push_from_other_clone(env, "main")
    rebase_merge(env.remote, env.tmp, "feature/rebased", "main", delete_branch=False)
    sh(folder, "git", "fetch", "-q", "origin")
    lines, log = logger()

    delete_remote_branch(env.ws(), folder, log)

    assert not _on_github(env, "feature/rebased")
    assert "Deleted the branch feature/rebased on GitHub." in lines


def test_a_branch_that_another_clone_uses_is_kept(env: Env) -> None:
    folder = _merged_clone(env, "feature/twice")
    other = env.root / "second"
    sh(env.root, "git", "clone", "-q", "--branch", "feature/twice", str(env.remote), str(other))
    lines, log = logger()

    found = read_remote_branch(env.ws(), folder)
    delete_remote_branch(env.ws(), folder, log)

    assert found is not None
    assert found.reason == "The clone second also uses the branch feature/twice."
    assert _on_github(env, "feature/twice")
    assert lines[0].startswith("Kept the branch feature/twice on GitHub.")


def test_a_branch_with_an_open_pull_request_is_kept(env: Env) -> None:
    folder = _merged_clone(env, "feature/review")
    env.gh.add_pr("feature/review", "release")
    lines, log = logger()

    delete_remote_branch(env.ws(), folder, log)

    assert _on_github(env, "feature/review")
    assert lines[0].startswith(
        "Kept the branch feature/review on GitHub. The open pull request #1 uses it"
    )
    assert not any("To delete it later" in line for line in lines)


def test_a_branch_is_kept_when_gh_cannot_answer(env: Env) -> None:
    folder = _merged_clone(env, "feature/no-gh")
    write_executable(env.bin / "gh", "#!/bin/sh\necho 'gh broke' >&2\nexit 1\n")
    lines, log = logger()

    delete_remote_branch(env.ws(), folder, log)

    assert _on_github(env, "feature/no-gh")
    assert lines[0].startswith("Kept the branch feature/no-gh on GitHub. draupnir could not ask")
    assert lines[-1] == (
        "To delete it later, run this in a clone: git push origin --delete feature/no-gh"
    )


def test_a_push_after_the_fetch_makes_the_lease_reject_the_delete(env: Env) -> None:
    folder = _merged_clone(env, "feature/late")
    pushed = push_from_other_clone(env, "feature/late")
    lines, log = logger()

    delete_remote_branch(env.ws(), folder, log)

    assert sh(env.remote, "git", "rev-parse", "feature/late") == pushed
    kept = [line for line in lines if line.startswith("Kept the branch feature/late")]
    assert len(kept) == 1
    assert "changed since the fetch" in kept[0]
    assert "stale info" in kept[0]


def test_a_rejected_delete_names_what_github_said(env: Env) -> None:
    folder = _merged_clone(env, "feature/protected")
    hook = env.remote / "hooks" / "pre-receive"
    write_executable(hook, "#!/bin/sh\necho 'protected' >&2\nexit 1\n")
    lines, log = logger()

    delete_remote_branch(env.ws(), folder, log)

    assert _on_github(env, "feature/protected")
    kept = [line for line in lines if line.startswith("Kept the branch feature/protected")]
    assert len(kept) == 1
    assert "GitHub refused the delete" in kept[0]


def test_settle_keeps_the_branch_when_the_user_chose_to(env: Env) -> None:
    folder = _merged_clone(env, "feature/keep")
    lines, log = logger()

    settle_remote_branch(env.ws(), folder, delete=False, forced=False, log=log)

    assert _on_github(env, "feature/keep")
    assert lines == ["Kept the branch feature/keep on GitHub. You chose to keep it."]


def test_settle_keeps_the_branch_when_the_removal_is_forced(env: Env) -> None:
    folder = _merged_clone(env, "feature/forced")
    lines, log = logger()

    settle_remote_branch(env.ws(), folder, delete=True, forced=True, log=log)

    assert _on_github(env, "feature/forced")
    assert lines[0].startswith(
        "Kept the branch feature/forced on GitHub. A forced removal does not fetch"
    )


def test_settle_says_nothing_when_the_user_kept_a_branch_that_is_not_on_github(
    env: Env,
) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/quiet", None, log)
    lines, log = logger()

    settle_remote_branch(env.ws(), folder, delete=False, forced=False, log=log)

    assert lines == []


def test_the_upstream_name_is_used_when_it_differs_from_the_local_name(env: Env) -> None:
    folder = _merged_clone(env, "feature/upstream")
    sh(folder, "git", "branch", "-m", "local-name")
    lines, log = logger()

    delete_remote_branch(env.ws(), folder, log)

    assert not _on_github(env, "feature/upstream")
    assert "Deleted the branch feature/upstream on GitHub." in lines


def test_a_workspace_base_branch_is_never_deleted(env: Env) -> None:
    folder = _merged_clone(env, "develop")
    config = env.root / "draupnir.toml"
    text = config.read_text().replace("[workspace]\n", '[workspace]\nbase-branch = "develop"\n', 1)
    config.write_text(text)
    lines, log = logger()

    delete_remote_branch(env.ws(), folder, log)

    assert _on_github(env, "develop")
    assert "never deletes it" in lines[0]
