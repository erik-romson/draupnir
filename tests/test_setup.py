from __future__ import annotations

import dataclasses
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import Env
from helpers import (
    FakeStdin,
    commit,
    logger,
    push_from_other_clone,
    rebase_merge_on_github,
    sh,
    write_executable,
)

from draupnir.cli import main
from draupnir.config import load_config
from draupnir.errors import OperationError
from draupnir.runner import NETWORK_HINT
from draupnir.setup import (
    folder_for_branch,
    forced_loss_note,
    forced_remove_command,
    ignored_files_note,
    init,
    new_clone,
    other_branches_note,
    prepare,
    remove_clone,
    unsaved_work,
)


def _configure_local_files(root: Path, paths: list[str]) -> None:
    _configure_workspace(root, "local-files", paths)


def _configure_keep_on_remove(root: Path, paths: list[str]) -> None:
    _configure_workspace(root, "keep-on-remove", paths)


def _configure_workspace(root: Path, key: str, paths: list[str]) -> None:
    quoted = ", ".join(f'"{path}"' for path in paths)
    line = f"{key} = [{quoted}]"
    path = root / "draupnir.toml"
    lines = path.read_text().splitlines()
    for i, existing_line in enumerate(lines):
        if existing_line.strip() == "[workspace]":
            lines.insert(i + 1, line)
            path.write_text("\n".join(lines) + "\n")
            return
    lines.extend(["", "[workspace]", line])
    path.write_text("\n".join(lines) + "\n")


def _clone(env: Env, name: str) -> Path:
    folder = env.root / name
    sh(env.root, "git", "clone", "-q", str(env.remote), str(folder))
    return folder


def _exclude_lines(folder: Path) -> list[str]:
    exclude_path = folder / ".git" / "info" / "exclude"
    if not exclude_path.is_file():
        return []
    return exclude_path.read_text().splitlines()


def test_prepare_copies_missing_local_files_and_keeps_existing_ones(env: Env) -> None:
    (env.main / "missing.properties").write_text("from main\n")
    (env.main / "present.properties").write_text("from main too\n")
    _configure_local_files(env.root, ["missing.properties", "present.properties"])
    feature = _clone(env, "feature-a")
    (feature / "present.properties").write_text("already here\n")

    _, log = logger()
    prepare(env.ws(), feature, log)

    assert (feature / "missing.properties").read_text() == "from main\n"
    assert (feature / "present.properties").read_text() == "already here\n"


def test_prepare_copies_a_folder_with_its_files(env: Env) -> None:
    run_configs = env.main / "runConfigurations"
    run_configs.mkdir()
    (run_configs / "app.xml").write_text("<configuration/>\n")
    (run_configs / "sub").mkdir()
    (run_configs / "sub" / "nested.xml").write_text("<nested/>\n")
    _configure_local_files(env.root, ["runConfigurations"])
    feature = _clone(env, "feature-b")

    _, log = logger()
    prepare(env.ws(), feature, log)

    assert (feature / "runConfigurations" / "app.xml").read_text() == "<configuration/>\n"
    assert (feature / "runConfigurations" / "sub" / "nested.xml").read_text() == "<nested/>\n"


def test_prepare_copies_the_files_that_a_gitignore_pattern_matches(env: Env) -> None:
    (env.main / ".gitignore").write_text("*.local.json\n")
    sh(env.main, "git", "add", ".gitignore")
    sh(env.main, "git", "commit", "-qm", "ignore local json")
    claude = env.main / ".claude"
    claude.mkdir()
    (claude / "settings.local.json").write_text("{}\n")
    nested = env.main / "src" / "main" / "resources"
    nested.mkdir(parents=True)
    (nested / "local.properties").write_text("value\n")
    (env.main / "other.properties").write_text("not wanted\n")
    _configure_local_files(env.root, ["**/*.local.json", "**/local.properties"])
    feature = _clone(env, "feature-patterns")

    _, log = logger()
    prepare(env.ws(), feature, log)

    assert (feature / ".claude" / "settings.local.json").read_text() == "{}\n"
    assert (feature / "src" / "main" / "resources" / "local.properties").read_text() == "value\n"
    assert not (feature / "other.properties").exists()
    exclude = _exclude_lines(feature)
    assert "/.claude/settings.local.json" in exclude
    assert "/src/main/resources/local.properties" in exclude


def test_prepare_takes_a_file_back_with_a_negation_pattern(env: Env) -> None:
    (env.main / "keep.properties").write_text("keep\n")
    (env.main / "skip.properties").write_text("skip\n")
    _configure_local_files(env.root, ["*.properties", "!skip.properties"])
    feature = _clone(env, "feature-negated")

    _, log = logger()
    prepare(env.ws(), feature, log)

    assert (feature / "keep.properties").read_text() == "keep\n"
    assert not (feature / "skip.properties").exists()


def test_prepare_says_when_a_pattern_matches_nothing(env: Env) -> None:
    _configure_local_files(env.root, ["*.nothing"])
    feature = _clone(env, "feature-no-match")

    lines, log = logger()
    prepare(env.ws(), feature, log)

    assert any("*.nothing" in line and "no file in main/ matches it" in line for line in lines)


def test_prepare_skips_files_that_git_tracks(env: Env) -> None:
    _configure_local_files(env.root, ["pom.xml"])
    feature = _clone(env, "feature-c")

    lines, log = logger()
    prepare(env.ws(), feature, log)

    assert "/pom.xml" not in _exclude_lines(feature)
    assert any("pom.xml" in line and "tracks" in line for line in lines)


def test_prepare_adds_local_files_and_maven_files_to_exclude(env: Env) -> None:
    (env.main / "local.properties").write_text("value\n")
    _configure_local_files(env.root, ["local.properties"])
    feature = _clone(env, "feature-d")

    _, log = logger()
    prepare(env.ws(), feature, log)

    exclude = _exclude_lines(feature)
    assert "/local.properties" in exclude
    assert "/.mvn/maven.config" in exclude
    assert "/.m2repo/" in exclude


def test_prepare_hides_but_does_not_copy_into_main(env: Env) -> None:
    (env.main / "local.properties").write_text("value\n")
    _configure_local_files(env.root, ["local.properties"])

    lines, log = logger()
    prepare(env.ws(), env.main, log)

    assert "/local.properties" in _exclude_lines(env.main)
    assert (env.main / "local.properties").read_text() == "value\n"
    assert not any("Copied" in line for line in lines)


def test_prepare_copies_a_git_hook_without_excluding_it(env: Env) -> None:
    hook = env.main / ".git" / "hooks" / "commit-msg"
    write_executable(hook, "#!/bin/sh\nexit 0\n")
    _configure_local_files(env.root, [".git/hooks/commit-msg"])
    feature = _clone(env, "feature-e")

    _, log = logger()
    prepare(env.ws(), feature, log)

    copied = feature / ".git" / "hooks" / "commit-msg"
    assert copied.is_file()
    assert copied.stat().st_mode & stat.S_IEXEC
    assert not any(".git/hooks/commit-msg" in line for line in _exclude_lines(feature))


def test_prepare_adds_the_exclude_lines_of_main_to_a_clone(env: Env) -> None:
    main_exclude = env.main / ".git" / "info" / "exclude"
    main_exclude.write_text("# notes of my own\n/scratch/\n")
    _configure_local_files(env.root, [".git/info/exclude"])
    feature = _clone(env, "feature-x")
    (feature / ".git" / "info" / "exclude").write_text("/only-here\n")

    lines, log = logger()
    prepare(env.ws(), feature, log)

    exclude = _exclude_lines(feature)
    assert "/scratch/" in exclude
    assert "# notes of my own" in exclude
    assert "/only-here" in exclude
    assert any("Added the ignore lines of main/.git/info/exclude." in line for line in lines)
    assert not any("Copied" in line for line in lines)


def test_prepare_adds_the_exclude_lines_of_main_only_once(env: Env) -> None:
    main_exclude = env.main / ".git" / "info" / "exclude"
    main_exclude.write_text("/scratch/\n")
    _configure_local_files(env.root, [".git/info/exclude"])
    feature = _clone(env, "feature-y")

    _1, log1 = logger()
    prepare(env.ws(), feature, log1)
    after_first = _exclude_lines(feature)
    _2, log2 = logger()
    prepare(env.ws(), feature, log2)

    assert _exclude_lines(feature) == after_first
    assert after_first.count("/scratch/") == 1


def test_prepare_keeps_the_exclude_file_of_main_itself(env: Env) -> None:
    main_exclude = env.main / ".git" / "info" / "exclude"
    main_exclude.write_text("/scratch/\n")
    _configure_local_files(env.root, [".git/info/exclude"])

    lines, log = logger()
    prepare(env.ws(), env.main, log)

    assert _exclude_lines(env.main).count("/scratch/") == 1
    assert not any("Added the ignore lines" in line for line in lines)


def test_prepare_can_run_twice_without_changes(env: Env) -> None:
    (env.main / "local.properties").write_text("value\n")
    _configure_local_files(env.root, ["local.properties"])
    feature = _clone(env, "feature-f")

    _1, log1 = logger()
    prepare(env.ws(), feature, log1)
    exclude_after_first = _exclude_lines(feature)
    config_mtime = (feature / ".mvn" / "maven.config").stat().st_mtime_ns

    _2, log2 = logger()
    prepare(env.ws(), feature, log2)

    assert _exclude_lines(feature) == exclude_after_first
    assert (feature / ".mvn" / "maven.config").stat().st_mtime_ns == config_mtime


def test_prepare_refuses_the_workspace_root(env: Env) -> None:
    lines, log = logger()

    with pytest.raises(OperationError) as exc_info:
        prepare(env.ws(), env.root, log)

    assert str(env.root) in str(exc_info.value)
    assert lines == []


def test_prepare_gives_main_its_own_m2repo(env: Env) -> None:
    _, log = logger()

    prepare(env.ws(), env.main, log)

    assert (env.main / ".m2repo").is_dir()
    config = (env.main / ".mvn" / "maven.config").read_text()
    assert str(env.main / ".m2repo") in config


def test_prepare_refuses_when_maven_config_is_tracked_and_changes_nothing(env: Env) -> None:
    (env.main / "local.properties").write_text("value\n")
    _configure_local_files(env.root, ["local.properties"])
    feature = _clone(env, "feature-g")
    tracked_content = "-Dmaven.repo.local=/somewhere\n"
    (feature / ".mvn").mkdir()
    (feature / ".mvn" / "maven.config").write_text(tracked_content)
    sh(feature, "git", "add", ".mvn/maven.config")
    sh(feature, "git", "commit", "-q", "-m", "track maven config")
    exclude_before = _exclude_lines(feature)

    _, log = logger()

    with pytest.raises(OperationError):
        prepare(env.ws(), feature, log)

    assert (feature / ".mvn" / "maven.config").read_text() == tracked_content
    assert not (feature / ".m2repo").exists()
    assert not (feature / "local.properties").exists()
    assert _exclude_lines(feature) == exclude_before


def test_prepare_refuses_an_old_maven_and_changes_nothing(env: Env) -> None:
    write_executable(env.bin / "mvn", '#!/bin/sh\necho "Apache Maven 3.8.1 (old)"\n')
    (env.main / "local.properties").write_text("value\n")
    _configure_local_files(env.root, ["local.properties"])
    feature = _clone(env, "feature-h")
    exclude_before = _exclude_lines(feature)

    _, log = logger()

    with pytest.raises(OperationError) as exc_info:
        prepare(env.ws(), feature, log)

    assert "3.8.1" in str(exc_info.value)
    assert not (feature / "local.properties").exists()
    assert not (feature / ".mvn").exists()
    assert not (feature / ".m2repo").exists()
    assert _exclude_lines(feature) == exclude_before


def test_prepare_skips_maven_when_main_has_no_pom(env: Env) -> None:
    (env.main / "pom.xml").unlink()
    feature = _clone(env, "feature-i")

    _, log = logger()
    prepare(env.ws(), feature, log)

    assert not (feature / ".mvn").exists()
    assert not (feature / ".m2repo").exists()


def test_prepare_sets_up_maven_in_a_clone_whose_branch_removed_the_pom(env: Env) -> None:
    feature = _clone(env, "feature-j")
    (feature / "pom.xml").unlink()
    sh(feature, "git", "add", "-A")
    sh(feature, "git", "commit", "-q", "-m", "remove pom")

    _, log = logger()
    prepare(env.ws(), feature, log)

    assert (feature / ".mvn" / "maven.config").is_file()
    assert (feature / ".m2repo").is_dir()


def test_prepare_skips_maven_in_a_clone_whose_branch_added_a_pom(env: Env) -> None:
    (env.main / "pom.xml").unlink()
    feature = _clone(env, "feature-k")
    assert (feature / "pom.xml").is_file()

    _, log = logger()
    prepare(env.ws(), feature, log)

    assert not (feature / ".mvn").exists()
    assert not (feature / ".m2repo").exists()


def test_init_clones_main_and_writes_the_workspace_files(env: Env) -> None:
    root = env.tmp / "fresh-workspace"
    root.mkdir()
    _, log = logger()

    ws = init(root, str(env.remote), log)

    assert ws.root == root
    assert ws.main == root / "main"
    assert (root / "main" / ".git").is_dir()
    assert (root / "main" / "pom.xml").is_file()
    gitignore = (root / ".gitignore").read_text()
    assert "/*" in gitignore
    assert "!/draupnir.toml" in gitignore
    assert (root / "draupnir.toml").is_file()


def test_init_writes_the_repository_url_into_the_config(env: Env) -> None:
    root = env.tmp / "fresh-workspace-config"
    root.mkdir()
    _, log = logger()

    init(root, str(env.remote), log)

    content = (root / "draupnir.toml").read_text()
    assert f'repository = "{env.remote}"' in content


def test_init_template_holds_the_cmux_section_with_its_header_commented_out(env: Env) -> None:
    root = env.tmp / "fresh-workspace-cmux"
    root.mkdir()
    _, log = logger()

    init(root, str(env.remote), log)

    lines = (root / "draupnir.toml").read_text().splitlines()
    assert "# [cmux]" in lines
    assert "# session = true" in lines
    assert "# clone-workspace = true" in lines
    assert "[cmux]" not in lines
    config = load_config(root)
    assert config.cmux.session is True
    assert config.cmux.clone_workspace is True


def test_init_in_a_cloned_workspace_uses_the_url_from_the_config(env: Env) -> None:
    cloned = env.tmp / "cloned-workspace"
    cloned.mkdir()
    (cloned / "draupnir.toml").write_text(f'[workspace]\nrepository = "{env.remote}"\n')
    sh(cloned, "git", "init", "-q")
    sh(cloned, "git", "add", "draupnir.toml")
    sh(cloned, "git", "commit", "-q", "-m", "workspace config")
    _, log = logger()

    ws = init(cloned, None, log)

    assert ws.main == cloned / "main"
    assert (cloned / "main" / ".git").is_dir()


def test_init_adopts_an_existing_main_folder(env: Env) -> None:
    root = env.tmp / "adopt-workspace"
    root.mkdir()
    main = root / "main"
    sh(root, "git", "clone", "-q", str(env.remote), str(main))
    before_sha = sh(main, "git", "rev-parse", "HEAD")
    _, log = logger()

    ws = init(root, None, log)

    assert ws.main == main
    assert sh(main, "git", "rev-parse", "HEAD") == before_sha
    assert f'repository = "{env.remote}"' in (root / "draupnir.toml").read_text()


def test_init_refuses_a_url_that_differs_from_main(env: Env) -> None:
    root = env.tmp / "mismatch-workspace"
    root.mkdir()
    main = root / "main"
    sh(root, "git", "clone", "-q", str(env.remote), str(main))
    other_source = env.tmp / "other-source"
    other_source.mkdir()
    sh(other_source, "git", "init", "-q")
    commit(other_source, "file.txt", "x\n", "initial")
    other_remote = env.tmp / "other.git"
    sh(env.tmp, "git", "clone", "-q", "--bare", str(other_source), str(other_remote))
    _, log = logger()

    with pytest.raises(OperationError) as exc_info:
        init(root, str(other_remote), log)

    assert str(root) in str(exc_info.value)


def test_init_refuses_to_run_inside_a_project_clone(env: Env) -> None:
    _, log = logger()

    with pytest.raises(OperationError) as exc_info:
        init(env.main, None, log)

    assert str(env.main) in str(exc_info.value)


def test_init_sets_origin_head_when_it_is_missing(env: Env) -> None:
    sh(env.main, "git", "symbolic-ref", "-d", "refs/remotes/origin/HEAD")
    _, log = logger()

    init(env.root, None, log)

    assert (
        sh(env.main, "git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD") == "origin/main"
    )


def _push_develop(env: Env) -> None:
    other = env.tmp / "pusher-develop"
    sh(env.tmp, "git", "clone", "-q", str(env.remote), str(other))
    sh(other, "git", "push", "-q", "origin", "main:develop")


def test_init_writes_githubs_default_branch_as_the_main_branch(env: Env) -> None:
    root = env.tmp / "default-branch-workspace"
    root.mkdir()
    _, log = logger()

    ws = init(root, str(env.remote), log)

    assert 'main-branch = "main"' in (root / "draupnir.toml").read_text()
    assert ws.main_branch() == "main"


def test_init_with_a_main_branch_checks_it_out_in_a_new_main(env: Env) -> None:
    _push_develop(env)
    root = env.tmp / "develop-workspace"
    root.mkdir()
    _, log = logger()

    ws = init(root, str(env.remote), log, main_branch="develop")

    content = (root / "draupnir.toml").read_text()
    assert 'main-branch = "develop"' in content
    assert "# main-branch" not in content
    assert ws.main_branch() == "develop"
    assert sh(ws.main, "git", "branch", "--show-current") == "develop"


def test_init_with_a_main_branch_leaves_an_adopted_main_on_its_branch(env: Env) -> None:
    _push_develop(env)
    lines, log = logger()

    ws = init(env.root, None, log, main_branch="develop")

    assert ws.main_branch() == "develop"
    assert 'main-branch = "develop"' in (env.root / "draupnir.toml").read_text()
    assert sh(env.main, "git", "branch", "--show-current") == "main"
    assert any("switch develop" in line for line in lines)


def test_init_refuses_a_main_branch_that_github_does_not_have(env: Env) -> None:
    _, log = logger()

    with pytest.raises(OperationError) as exc_info:
        init(env.root, None, log, main_branch="no-such-branch")

    assert "no-such-branch" in str(exc_info.value)
    assert "no-such-branch" not in (env.root / "draupnir.toml").read_text()


def test_init_can_run_twice(env: Env) -> None:
    _, log = logger()

    ws = init(env.root, str(env.remote), log)

    assert ws.root == env.root
    assert ws.main == env.main
    assert (env.main / ".git").is_dir()


def test_workspace_gitignore_hides_main_and_clones(env: Env) -> None:
    root = env.tmp / "gitignore-workspace"
    root.mkdir()
    _, log = logger()
    init(root, str(env.remote), log)

    sh(root, "git", "init", "-q")
    status = sh(root, "git", "status", "--porcelain")

    names = {line.split(maxsplit=1)[-1] for line in status.splitlines()}
    assert names == {".gitignore", "draupnir.toml"}


def _push_new_branch(env: Env, branch: str, base: str = "main") -> None:
    other = env.tmp / f"pusher-{folder_for_branch(branch)}"
    sh(env.tmp, "git", "clone", "-q", str(env.remote), str(other))
    sh(other, "git", "checkout", "-q", "-b", branch, f"origin/{base}")
    commit(other, "feature.txt", "feature work\n", "feature commit")
    sh(other, "git", "push", "-q", "origin", branch)


def test_new_clone_tracks_a_branch_that_exists_on_github(env: Env) -> None:
    _push_new_branch(env, "feature/tracked")
    _, log = logger()

    folder = new_clone(env.ws(), "feature/tracked", None, log)

    assert folder == env.root / "feature-tracked"
    assert sh(folder, "git", "branch", "--show-current") == "feature/tracked"
    assert sh(folder, "git", "rev-parse", "feature/tracked@{upstream}") == sh(
        folder, "git", "rev-parse", "origin/feature/tracked"
    )
    assert (folder / "feature.txt").is_file()


def test_new_clone_checks_out_a_branch_named_like_a_folder_in_the_project(env: Env) -> None:
    other = env.tmp / "pusher-docs"
    sh(env.tmp, "git", "clone", "-q", str(env.remote), str(other))
    (other / "docs").mkdir()
    commit(other, "docs/readme.txt", "docs\n", "add docs folder")
    sh(other, "git", "push", "-q", "origin", "main")
    sh(other, "git", "push", "-q", "origin", "main:docs")
    sh(env.main, "git", "pull", "-q")
    _, log = logger()

    folder = new_clone(env.ws(), "docs", None, log)

    assert sh(folder, "git", "branch", "--show-current") == "docs"
    assert sh(folder, "git", "rev-parse", "docs@{upstream}") == sh(
        folder, "git", "rev-parse", "origin/docs"
    )


def test_new_clone_removes_the_folder_when_the_checkout_fails(env: Env) -> None:
    real_git = shutil.which("git")
    write_executable(
        env.bin / "git",
        f'#!/bin/sh\n[ "$1" = checkout ] && exit 1\nexec {real_git} "$@"\n',
    )
    _, log = logger()

    with pytest.raises(OperationError):
        new_clone(env.ws(), "feature/broken-checkout", None, log)

    assert not (env.root / "feature-broken-checkout").exists()


def test_new_clone_creates_a_branch_from_the_base(env: Env) -> None:
    _, log = logger()

    folder = new_clone(env.ws(), "feature/from-base", None, log)

    assert sh(folder, "git", "branch", "--show-current") == "feature/from-base"
    assert sh(folder, "git", "rev-parse", "HEAD") == sh(env.main, "git", "rev-parse", "origin/main")
    with pytest.raises(subprocess.CalledProcessError):
        sh(folder, "git", "rev-parse", "feature/from-base@{upstream}")


def test_new_clone_refuses_a_base_that_is_not_on_github(env: Env) -> None:
    _, log = logger()

    with pytest.raises(OperationError) as exc_info:
        new_clone(env.ws(), "feature/x", "no-such-base", log)

    assert "no-such-base" in str(exc_info.value)


def test_new_clone_points_origin_at_github_not_at_main(env: Env) -> None:
    _, log = logger()

    folder = new_clone(env.ws(), "feature/origin-check", None, log)

    assert sh(folder, "git", "remote", "get-url", "origin") == str(env.remote)


def test_new_clone_does_not_get_local_only_branches_from_main(env: Env) -> None:
    sh(env.main, "git", "branch", "local-only-branch")
    _, log = logger()

    folder = new_clone(env.ws(), "feature/no-local-only", None, log)

    refs = sh(folder, "git", "for-each-ref", "--format=%(refname)")
    assert "local-only-branch" not in refs


def test_new_clone_has_only_its_own_local_branch(env: Env) -> None:
    _, log = logger()

    folder = new_clone(env.ws(), "feature/only-branch", None, log)

    branches = sh(folder, "git", "branch", "--format=%(refname:short)").splitlines()
    assert branches == ["feature/only-branch"]


def test_new_clone_works_after_main_is_moved_away(env: Env) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/independent", None, log)

    shutil.move(str(env.main), str(env.tmp / "main-moved-away"))

    sh(folder, "git", "log", "--oneline", "-1")
    sh(folder, "git", "fsck")


def test_new_clone_refuses_an_existing_folder(env: Env) -> None:
    (env.root / "feature-taken").mkdir()
    _, log = logger()

    with pytest.raises(OperationError) as exc_info:
        new_clone(env.ws(), "feature/taken", None, log)

    assert "feature-taken" in str(exc_info.value)


def test_new_clone_refuses_a_bad_branch_name(env: Env) -> None:
    _, log = logger()

    with pytest.raises(OperationError) as exc_info:
        new_clone(env.ws(), "bad..branch", None, log)

    assert "bad..branch" in str(exc_info.value)


def test_new_clone_folder_name_replaces_slashes(env: Env) -> None:
    _, log = logger()

    folder = new_clone(env.ws(), "feature/vessel-owner", None, log)

    assert folder == env.root / "feature-vessel-owner"
    assert folder.is_dir()


def test_new_clone_uses_the_folder_name_it_is_given(env: Env) -> None:
    _, log = logger()

    folder = new_clone(env.ws(), "feature/vessel-owner", None, log, "owner")

    assert folder == env.root / "owner"
    assert sh(folder, "git", "branch", "--show-current") == "feature/vessel-owner"
    assert not (env.root / "feature-vessel-owner").exists()


@pytest.mark.parametrize("name", ["", ".", "..", "main", "a/b"])
def test_new_clone_refuses_a_folder_name_that_is_not_a_plain_name(env: Env, name: str) -> None:
    _, log = logger()

    with pytest.raises(OperationError) as exc_info:
        new_clone(env.ws(), "feature/odd-folder", None, log, name)

    assert "plain folder name" in str(exc_info.value)
    assert not (env.root / "feature-odd-folder").exists()


def test_new_clone_refuses_a_folder_name_that_exists(env: Env) -> None:
    (env.root / "taken").mkdir()
    _, log = logger()

    with pytest.raises(OperationError) as exc_info:
        new_clone(env.ws(), "feature/free", None, log, "taken")

    assert "taken already exists" in str(exc_info.value)


def test_new_clone_keeps_the_folder_and_explains_when_prepare_fails(env: Env) -> None:
    write_executable(env.bin / "mvn", '#!/bin/sh\necho "Apache Maven 3.8.1 (old)"\n')
    _, log = logger()

    with pytest.raises(OperationError) as exc_info:
        new_clone(env.ws(), "feature/broken-setup", None, log)

    message = str(exc_info.value)
    assert "was created" in message
    assert "draupnir prepare" in message
    folder = env.root / "feature-broken-setup"
    assert folder.is_dir()
    assert (folder / ".git").is_dir()


def _refused_removal(env: Env, folder: Path) -> str:
    """Calls remove_clone without force, checks that it refused, and returns the message."""
    _, log = logger()
    with pytest.raises(OperationError) as exc_info:
        remove_clone(env.ws(), folder, False, log)
    assert folder.is_dir()
    return str(exc_info.value)


def test_remove_deletes_a_clean_clone_with_its_m2repo(env: Env) -> None:
    lines, log = logger()
    folder = new_clone(env.ws(), "feature/clean", None, log)
    artifact = folder / ".m2repo" / "com" / "example" / "shop" / "shop-1.0.jar"
    artifact.parent.mkdir(parents=True)
    artifact.write_text("built\n")

    assert unsaved_work(env.ws(), folder, log) == []
    remove_clone(env.ws(), folder, False, log)

    assert not folder.exists()
    assert (env.main / ".git").is_dir()
    assert any(line.startswith(f"Deleting {folder}.") for line in lines)


def test_remove_refuses_uncommitted_changes(env: Env) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/uncommitted", None, log)

    (folder / "App.java").write_text("changed but not committed\n")
    message = _refused_removal(env, folder)
    assert "not committed" in message

    sh(folder, "git", "checkout", "--", "App.java")
    (folder / "notes.txt").write_text("a file that git does not track\n")
    message = _refused_removal(env, folder)
    assert "1 file has changes that are not committed" in message


def test_a_refused_removal_names_the_command_that_forces_it(env: Env) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/refused", None, log)
    (folder / "App.java").write_text("changed but not committed\n")

    message = _refused_removal(env, folder)

    assert f"run: cd {env.ws().root} && draupnir remove {folder.name} --force" in message


def test_forced_remove_command_quotes_a_root_with_a_space(env: Env, tmp_path: Path) -> None:
    root = tmp_path / "my projects" / "shop"
    ws = dataclasses.replace(env.ws(), root=root)

    command = forced_remove_command(ws, root / "feature-a")

    assert command == f"cd '{root}' && draupnir remove feature-a --force"


def test_remove_refuses_when_a_stash_exists(env: Env) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/stashed", None, log)
    (folder / "App.java").write_text("stashed change\n")
    sh(folder, "git", "stash", "-q")
    assert sh(folder, "git", "status", "--porcelain") == ""

    message = _refused_removal(env, folder)

    assert "1 stash" in message


def test_remove_ignores_unpushed_commits_on_a_branch_that_is_not_checked_out(env: Env) -> None:
    """A branch the clone does not have checked out goes with the clone (R31, D62)."""
    _, log = logger()
    folder = new_clone(env.ws(), "feature/checked-out", None, log)
    sh(folder, "git", "checkout", "-q", "-b", "side-work")
    commit(folder, "side.txt", "side work\n", "work on a branch that is not checked out")
    sh(folder, "git", "checkout", "-q", "feature/checked-out")

    lines, log = logger()
    remove_clone(env.ws(), folder, False, log)

    assert not folder.exists()
    output = "\n".join(lines)
    assert "The removal also deletes 1 other local branch" in output
    assert "  side-work" in output
    assert "work on a branch that is not checked out" not in output


def test_the_remove_question_names_the_branches_it_does_not_check(env: Env) -> None:
    """The branches go with the clone, so the question names them first (R31, D62)."""
    _, log = logger()
    folder = new_clone(env.ws(), "feature/asked", None, log)
    sh(folder, "git", "branch", "backup/feature/asked-20260101")
    sh(folder, "git", "branch", "side-work")

    lines = other_branches_note(folder)

    assert lines == [
        "It holds 2 other local branches that draupnir does not check: "
        "backup/feature/asked-20260101 and side-work.",
        "They are deleted with the clone. Push the ones you want to keep first.",
    ]


def test_the_remove_question_says_nothing_when_the_clone_has_one_branch(env: Env) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/only", None, log)

    assert other_branches_note(folder) == []


def test_the_remove_question_says_nothing_about_a_folder_it_cannot_read(tmp_path: Path) -> None:
    """The question has to be asked even when the branches cannot be read."""
    assert other_branches_note(tmp_path / "gone") == []


def test_remove_names_every_branch_it_deletes_without_checking(env: Env) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/many", None, log)
    sh(folder, "git", "branch", "backup/feature/many-20260101")
    sh(folder, "git", "branch", "side-work")

    lines, log = logger()
    remove_clone(env.ws(), folder, False, log)

    output = "\n".join(lines)
    assert "The removal also deletes 2 other local branches" in output
    assert "  backup/feature/many-20260101" in output
    assert "  side-work" in output
    # The checked-out branch is checked, so it is not one of the branches that are listed.
    assert "  feature/many\n" not in output


def test_remove_says_nothing_about_branches_when_the_clone_has_only_one(env: Env) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/alone", None, log)

    lines, log = logger()
    remove_clone(env.ws(), folder, False, log)

    assert "also deletes" not in "\n".join(lines)


def test_remove_refuses_unpushed_commits_on_the_checked_out_branch(env: Env) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/checked-out", None, log)
    commit(folder, "work.txt", "work\n", "work that nobody pushed")

    message = _refused_removal(env, folder)

    assert "Branch feature/checked-out has 1 commit that is not on GitHub" in message


def test_remove_logs_the_checked_out_branch_with_the_case_it_has(env: Env) -> None:
    """A branch name is case sensitive, so the log never lowercases it."""
    _, log = logger()
    folder = new_clone(env.ws(), "feature/CBS-2655-Slow-Open", None, log)
    commit(folder, "work.txt", "work\n", "work that nobody pushed")

    lines, log = logger()
    with pytest.raises(OperationError):
        remove_clone(env.ws(), folder, False, log)

    assert "These commits of branch feature/CBS-2655-Slow-Open are not on GitHub:" in lines


def test_remove_accepts_commits_that_were_rebase_merged_and_whose_branch_was_deleted(
    env: Env,
) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/rebase-merged", None, log)
    commit(folder, "first.txt", "first\n", "first feature commit")
    commit(folder, "second.txt", "second\n", "second feature commit")
    sh(folder, "git", "push", "-q", "-u", "origin", "feature/rebase-merged")
    push_from_other_clone(env, "main")

    new_commits = rebase_merge_on_github(env, "feature/rebase-merged")

    assert len(new_commits) == 2
    assert sh(env.remote, "git", "branch", "--list", "feature/rebase-merged") == ""
    assert unsaved_work(env.ws(), folder, log) == []
    # The check of the prototype only looked for commits that are on no remote branch. It
    # would find both commits here, because GitHub gave them new shas.
    assert sh(folder, "git", "rev-list", "--count", "--branches", "--not", "--remotes") == "2"

    remove_clone(env.ws(), folder, False, log)

    assert not folder.exists()


def test_remove_refuses_an_unpushed_merge_commit_whose_parents_are_on_github(env: Env) -> None:
    _, log = logger()
    branch = "feature/merged-main"
    folder = new_clone(env.ws(), branch, None, log)
    commit(folder, "App.java", "line 1\nfeature change\nline 3\n", "change line 2 on the branch")
    sh(folder, "git", "push", "-q", "-u", "origin", branch)

    teammate = env.tmp / "teammate"
    sh(env.tmp, "git", "clone", "-q", str(env.remote), str(teammate))
    commit(teammate, "App.java", "line 1\nmain change\nline 3\n", "change line 2 on main")
    sh(teammate, "git", "push", "-q", "origin", "main")

    sh(folder, "git", "fetch", "-q", "origin")
    merge = subprocess.run(
        ["git", "merge", "--no-edit", "origin/main"], cwd=folder, capture_output=True, text=True
    )
    assert merge.returncode != 0
    (folder / "App.java").write_text("line 1\nfeature change and main change\nline 3\n")
    sh(folder, "git", "add", "App.java")
    sh(folder, "git", "commit", "-q", "--no-edit")

    parents = sh(folder, "git", "rev-list", "--parents", "-n", "1", "HEAD").split()[1:]
    assert parents == [
        sh(env.remote, "git", "rev-parse", f"refs/heads/{branch}"),
        sh(env.remote, "git", "rev-parse", "refs/heads/main"),
    ]

    message = _refused_removal(env, folder)

    assert f"Branch {branch} has 1 commit that is not on GitHub, and it is a merge commit." in (
        message
    )
    assert "Push the branch first, or use --force when the merge is no longer needed." in message


def test_remove_refuses_when_the_fetch_fails(env: Env) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/offline", None, log)
    env.remote.rename(env.tmp / "project-moved-away.git")

    message = _refused_removal(env, folder)

    first_line = message.splitlines()[0]
    assert "could not fetch" in first_line
    assert str(folder) in first_line
    assert message.endswith(NETWORK_HINT)


def test_remove_message_lists_every_reason_and_the_next_step(env: Env) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/many-reasons", None, log)
    commit(folder, "unpushed.txt", "not pushed\n", "commit that is not pushed")
    (folder / "App.java").write_text("stashed change\n")
    sh(folder, "git", "stash", "-q")
    (folder / "notes.txt").write_text("not committed\n")

    reasons = unsaved_work(env.ws(), folder, log)
    message = _refused_removal(env, folder)

    assert len(reasons) == 3
    for reason in reasons:
        assert f"- {reason}" in message
    assert str(folder) in message.splitlines()[0]
    assert "Branch feature/many-reasons" in message
    assert "stash" in message
    assert "not committed" in message
    assert "Commit and push" in message
    assert "--force" in message


def test_remove_with_force_deletes_anyway(env: Env) -> None:
    _, clone_log = logger()
    folder = new_clone(env.ws(), "feature/forced", None, clone_log)
    commit(folder, "unpushed.txt", "not pushed\n", "commit that is not pushed")
    (folder / "notes.txt").write_text("not committed\n")
    env.remote.rename(env.tmp / "project-offline.git")

    lines, log = logger()
    remove_clone(env.ws(), folder, True, log)

    assert not folder.exists()
    assert not any(line.startswith("$ git fetch") for line in lines)


# ----- The work a forced removal deletes, in the question before it (R32) ----------------

_FORCED_FIRST = (
    "The removal is forced, so it also deletes this work, which is not on GitHub as of the "
    "last fetch:"
)


def test_the_forced_removal_question_names_every_file_with_changes(env: Env) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/forced-files", None, log)
    (folder / "App.java").write_text("changed but not committed\n")
    (folder / "pom.xml").unlink()
    (folder / "Added.java").write_text("staged\n")
    sh(folder, "git", "add", "Added.java")
    (folder / "blaj.txt").write_text("a file that git does not track\n")

    lines = forced_loss_note(env.ws(), folder)

    assert lines == [
        _FORCED_FIRST,
        "  4 files have changes that are not committed, counting files that git does not "
        "track yet.",
        "    added      Added.java",
        "    modified   App.java",
        "    deleted    pom.xml",
        "    untracked  blaj.txt",
    ]


def test_the_forced_removal_question_names_a_renamed_file_with_its_old_path(env: Env) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/forced-rename", None, log)
    sh(folder, "git", "mv", "App.java", "Shop App.java")

    lines = forced_loss_note(env.ws(), folder)

    assert "    renamed  Shop App.java (was App.java)" in lines


def test_the_forced_removal_question_names_the_commits_that_github_does_not_have(
    env: Env,
) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/forced-commits", None, log)
    first = commit(folder, "one.txt", "one\n", "first commit nobody pushed")
    second = commit(folder, "two.txt", "two\n", "second commit nobody pushed")
    short = {sha: sh(folder, "git", "rev-parse", "--short", sha) for sha in (first, second)}

    lines = forced_loss_note(env.ws(), folder)

    assert lines == [
        _FORCED_FIRST,
        "  Branch feature/forced-commits has 2 commits that are not on GitHub, and none of "
        "them is a merge commit.",
        f"    {short[second]} second commit nobody pushed",
        f"    {short[first]} first commit nobody pushed",
    ]


def test_the_forced_removal_question_counts_the_files_it_does_not_name(env: Env) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/forced-many", None, log)
    for number in range(25):
        (folder / f"note-{number:02}.txt").write_text("not tracked\n")

    lines = forced_loss_note(env.ws(), folder)

    assert lines[-1] == "    There are 5 more."
    assert len(lines) == 2 + 20 + 1


def test_the_forced_removal_question_names_stashes(env: Env) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/forced-stash", None, log)
    (folder / "App.java").write_text("stashed change\n")
    sh(folder, "git", "stash", "-q")

    lines = forced_loss_note(env.ws(), folder)

    assert lines == [
        _FORCED_FIRST,
        "  The clone has 1 stash, and git never pushes stashes to GitHub.",
    ]


def test_the_forced_removal_question_says_when_nothing_is_lost(env: Env) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/forced-clean", None, log)

    assert forced_loss_note(env.ws(), folder) == [
        "The removal is forced, but nothing in the clone is missing on GitHub, as of the last "
        "fetch."
    ]


def test_the_forced_removal_question_says_when_it_cannot_compare_the_commits(env: Env) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/forced-no-main", None, log)
    sh(folder, "git", "update-ref", "-d", "refs/remotes/origin/main")

    lines = forced_loss_note(env.ws(), folder)

    assert lines == [
        _FORCED_FIRST,
        "  The clone has no origin/main, so draupnir cannot tell which of its commits GitHub has.",
    ]


def test_the_forced_removal_question_is_asked_when_the_clone_cannot_be_read(
    env: Env, tmp_path: Path
) -> None:
    """The question has to be asked even when the clone cannot be read."""
    assert forced_loss_note(env.ws(), tmp_path / "gone") == [
        "draupnir could not read the clone, so it cannot say which work the forced removal deletes."
    ]


def test_a_refused_removal_names_the_files_with_changes(env: Env) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/refused-files", None, log)
    (folder / "App.java").write_text("changed but not committed\n")
    (folder / "blaj.txt").write_text("a file that git does not track\n")

    lines, log = logger()
    with pytest.raises(OperationError):
        remove_clone(env.ws(), folder, False, log)

    assert (
        "These files have changes that are not committed, or git does not track them yet:" in lines
    )
    assert "  modified   App.java" in lines
    assert "  untracked  blaj.txt" in lines


def test_remove_force_names_the_lost_work_in_the_question_without_a_fetch(
    env: Env, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """--force skips the check, so the question is the last place that says what goes (D32)."""
    _, log = logger()
    folder = new_clone(env.ws(), "feature/forced-question", None, log)
    commit(folder, "work.txt", "work\n", "work that nobody pushed")
    (folder / "blaj.txt").write_text("a file that git does not track\n")
    env.remote.rename(env.tmp / "project-offline.git")
    monkeypatch.chdir(env.root)
    monkeypatch.setattr(sys, "stdin", FakeStdin(is_a_tty=True))
    questions: list[str] = []

    def answer_no(prompt: str = "") -> str:
        questions.append(prompt)
        return "n"

    monkeypatch.setattr("builtins.input", answer_no)

    assert main(["remove", folder.name, "--force"]) == 0

    question = questions[0]
    assert f"  {_FORCED_FIRST}" in question
    assert "      untracked  blaj.txt" in question
    assert "    Branch feature/forced-question has 1 commit that is not on GitHub" in question
    assert " work that nobody pushed" in question
    assert "$ git fetch" not in capsys.readouterr().out
    assert folder.is_dir()


def test_remove_without_force_leaves_the_lost_work_out_of_the_question(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without --force, the removal refuses when work would be lost, so the question is short."""
    _, log = logger()
    folder = new_clone(env.ws(), "feature/not-forced", None, log)
    (folder / "blaj.txt").write_text("a file that git does not track\n")
    monkeypatch.chdir(env.root)
    monkeypatch.setattr(sys, "stdin", FakeStdin(is_a_tty=True))
    questions: list[str] = []

    def answer_no(prompt: str = "") -> str:
        questions.append(prompt)
        return "n"

    monkeypatch.setattr("builtins.input", answer_no)

    assert main(["remove", folder.name]) == 0

    assert questions == [f"Delete {folder} with its .m2repo and local files? [y/N] "]


def test_remove_refuses_main_and_folders_outside_the_workspace(env: Env) -> None:
    _, log = logger()
    ws = env.ws()
    clone = new_clone(ws, "feature/keep-me", None, log)
    nested = clone / "src"
    nested.mkdir()
    outside = env.tmp / "outside-clone"
    sh(env.tmp, "git", "clone", "-q", str(env.remote), str(outside))
    plain = env.root / "plain-folder"
    plain.mkdir()
    other_project = env.root / "other-project"
    other_project.mkdir()
    sh(other_project, "git", "init", "-q")
    sh(other_project, "git", "remote", "add", "origin", "git@github.example.com:acme/other.git")

    for target in (env.main, env.root, outside, nested, plain, other_project):
        with pytest.raises(OperationError) as exc_info:
            remove_clone(ws, target, True, log)
        assert str(target) in str(exc_info.value).splitlines()[0]
        assert target.is_dir()

    assert (env.main / ".git").is_dir()
    assert (clone / ".git").is_dir()


def test_remove_refuses_commits_on_a_detached_head(env: Env) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/detached", None, log)
    sh(folder, "git", "checkout", "-q", "--detach")
    commit(folder, "detached.txt", "on no branch\n", "commit on a detached HEAD")

    message = _refused_removal(env, folder)

    assert "The detached HEAD has 1 commit that is not on GitHub" in message


def test_remove_refuses_while_a_rebase_is_in_progress(env: Env) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/rebasing", None, log)
    commit(folder, "work.txt", "work\n", "work to rebase")
    sh(folder, "git", "push", "-q", "-u", "origin", "feature/rebasing")
    rebase = subprocess.run(
        ["git", "rebase", "--force-rebase", "--exec", "false", "origin/main"],
        cwd=folder,
        capture_output=True,
        text=True,
    )
    assert rebase.returncode != 0

    message = _refused_removal(env, folder)

    assert "A rebase is in progress" in message


def test_remove_command_asks_before_deleting(
    env: Env, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/ask-first", None, log)
    monkeypatch.chdir(env.root)

    monkeypatch.setattr(sys, "stdin", FakeStdin(is_a_tty=False))
    code = main(["remove", folder.name])
    assert code == 1
    assert "--yes" in capsys.readouterr().err
    assert folder.is_dir()

    monkeypatch.setattr(sys, "stdin", FakeStdin(is_a_tty=True))
    questions: list[str] = []

    def answer_no(prompt: str = "") -> str:
        questions.append(prompt)
        return "n"

    monkeypatch.setattr("builtins.input", answer_no)
    code = main(["remove", folder.name])
    assert code == 0
    assert questions == [f"Delete {folder} with its .m2repo and local files? [y/N] "]
    assert "Kept the clone" in capsys.readouterr().out
    assert folder.is_dir()

    monkeypatch.setattr(sys, "stdin", FakeStdin(is_a_tty=False))
    code = main(["remove", folder.name, "--yes"])
    assert code == 0
    assert f"Deleted {folder}." in capsys.readouterr().out
    assert not folder.exists()


# ----- The files git ignores, before a removal (R30) -------------------------------------


def _ignore_in_clone(folder: Path, line: str) -> None:
    """Adds an ignore line to the clone's own exclude file, as a project's .gitignore would."""
    exclude = folder / ".git" / "info" / "exclude"
    exclude.write_text(exclude.read_text() + f"{line}\n")


def _with_notes(env: Env, branch: str) -> Path:
    """A clone that holds two files of notes that git ignores, 1 KB each."""
    _, log = logger()
    folder = new_clone(env.ws(), branch, None, log)
    _ignore_in_clone(folder, "/notes/")
    (folder / "notes").mkdir()
    (folder / "notes" / "plan.md").write_text("x" * 1024)
    (folder / "notes" / "questions.md").write_text("y" * 1024)
    return folder


def test_the_remove_question_names_the_files_that_git_ignores(env: Env) -> None:
    folder = _with_notes(env, "feature/with-notes")

    assert ignored_files_note(env.ws(), folder) == [
        "It holds 2.0 KB in 2 files that git ignores: notes/.",
        "They are deleted with the clone. Set keep-on-remove in draupnir.toml to copy the "
        "ones you want to keep out of it first.",
    ]


def test_the_remove_question_leaves_out_what_draupnir_put_in_the_clone(env: Env) -> None:
    """The .m2repo and the local files are not the user's work, and main/ keeps its copy."""
    _configure_local_files(env.root, ["local.properties"])
    (env.main / "local.properties").write_text("port=8080\n")
    _, log = logger()
    folder = new_clone(env.ws(), "feature/nothing-of-its-own", None, log)

    assert (folder / ".m2repo").is_dir()
    assert (folder / "local.properties").is_file()
    assert ignored_files_note(env.ws(), folder) == []


def test_the_remove_question_says_what_keep_on_remove_will_keep(env: Env) -> None:
    folder = _with_notes(env, "feature/notes-that-are-kept")
    _configure_keep_on_remove(env.root, ["notes/**"])

    assert ignored_files_note(env.ws(), folder) == [
        "It holds 2.0 KB in 2 files that git ignores: notes/.",
        "draupnir copies the 2 files that keep-on-remove matches into removed/ first, and "
        "deletes the rest.",
    ]


def test_remove_copies_what_keep_on_remove_matches_out_of_the_clone(env: Env) -> None:
    folder = _with_notes(env, "feature/keep-the-notes")
    (folder / "scratch.log").write_text("not worth keeping\n")
    _ignore_in_clone(folder, "/scratch.log")
    _configure_keep_on_remove(env.root, ["notes/**"])
    lines, log = logger()

    remove_clone(env.ws(), folder, False, log)

    assert not folder.exists()
    kept = sorted((env.root / "removed").rglob("*.md"))
    assert [path.name for path in kept] == ["plan.md", "questions.md"]
    # The copy keeps the path the file has in the clone, under a folder named after it.
    assert kept[0].parent.name == "notes"
    assert kept[0].parent.parent.name.startswith("feature-keep-the-notes-")
    assert kept[0].read_text() == "x" * 1024
    # What the patterns do not match goes with the clone.
    assert not list((env.root / "removed").rglob("scratch.log"))
    assert any("Copied 2 files into" in line for line in lines)


def test_remove_with_force_still_keeps_the_files(env: Env) -> None:
    """Force skips the check for work GitHub does not have, not the files asked for."""
    folder = _with_notes(env, "feature/forced-but-kept")
    _configure_keep_on_remove(env.root, ["notes/**"])
    commit(folder, "work.txt", "work\n", "work that is on no branch GitHub has")
    _, log = logger()

    remove_clone(env.ws(), folder, True, log)

    assert not folder.exists()
    assert len(list((env.root / "removed").rglob("*.md"))) == 2


def test_remove_keeps_the_clone_when_the_files_cannot_be_copied(env: Env) -> None:
    folder = _with_notes(env, "feature/copy-fails")
    _configure_keep_on_remove(env.root, ["notes/**"])
    # A file where the folder has to go, so the copy cannot start.
    (env.root / "removed").write_text("not a folder\n")
    _, log = logger()

    with pytest.raises(OperationError) as error:
        remove_clone(env.ws(), folder, False, log)

    assert "keep-on-remove" in str(error.value)
    assert folder.is_dir()


def test_the_remove_question_of_the_command_names_the_branches_it_does_not_check(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The removal reads one branch, so the question names the branches it takes anyway."""
    _, log = logger()
    folder = new_clone(env.ws(), "feature/asks-about-branches", None, log)
    sh(folder, "git", "branch", "backup/feature/asks-about-branches-20260101")
    monkeypatch.chdir(env.root)
    monkeypatch.setattr(sys, "stdin", FakeStdin(is_a_tty=True))
    questions: list[str] = []

    def answer_no(prompt: str = "") -> str:
        questions.append(prompt)
        return "n"

    monkeypatch.setattr("builtins.input", answer_no)

    assert main(["remove", folder.name]) == 0

    assert (
        "  It holds 1 other local branch that draupnir does not check: "
        "backup/feature/asks-about-branches-20260101." in questions[0]
    )
    assert folder.is_dir()


def test_the_remove_question_of_the_command_names_the_files_that_git_ignores(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _with_notes(env, "feature/asks-about-notes")
    monkeypatch.chdir(env.root)
    monkeypatch.setattr(sys, "stdin", FakeStdin(is_a_tty=True))
    questions: list[str] = []

    def answer_no(prompt: str = "") -> str:
        questions.append(prompt)
        return "n"

    monkeypatch.setattr("builtins.input", answer_no)

    assert main(["remove", folder.name]) == 0

    assert "  It holds 2.0 KB in 2 files that git ignores: notes/." in questions[0]
    assert folder.is_dir()


# ----- The branch on GitHub (R33, D65) ------------------------------------------------


def _merged_and_pushed(env: Env, branch: str) -> Path:
    """A clone whose branch is on GitHub and in main on GitHub."""
    _, log = logger()
    folder = new_clone(env.ws(), branch, None, log)
    commit(folder, f"{branch.replace('/', '-')}.txt", "merged\n", f"work on {branch}")
    sh(folder, "git", "push", "-q", "-u", "origin", branch)
    sh(folder, "git", "push", "-q", "origin", f"{branch}:main")
    return folder


def _branch_on_github(env: Env, branch: str) -> bool:
    return sh(env.remote, "git", "branch", "--list", branch) != ""


def test_remove_deletes_the_branch_on_github_before_it_closes_the_terminal(env: Env) -> None:
    folder = _merged_and_pushed(env, "feature/merged")
    seen_at_close: list[bool] = []
    lines, log = logger()

    remove_clone(
        env.ws(),
        folder,
        False,
        log,
        before_delete=lambda: seen_at_close.append(_branch_on_github(env, "feature/merged")),
        delete_remote_branch=True,
    )

    assert not folder.exists()
    assert not _branch_on_github(env, "feature/merged")
    assert seen_at_close == [False]
    assert "Deleted the branch feature/merged on GitHub." in lines


def test_remove_without_the_choice_keeps_the_branch_on_github(env: Env) -> None:
    folder = _merged_and_pushed(env, "feature/kept")
    lines, log = logger()

    remove_clone(env.ws(), folder, False, log)

    assert not folder.exists()
    assert _branch_on_github(env, "feature/kept")
    assert "Kept the branch feature/kept on GitHub. You chose to keep it." in lines


def test_remove_goes_on_when_the_delete_on_github_fails(env: Env) -> None:
    folder = _merged_and_pushed(env, "feature/refused")
    write_executable(env.remote / "hooks" / "pre-receive", "#!/bin/sh\nexit 1\n")
    lines, log = logger()

    remove_clone(env.ws(), folder, False, log, delete_remote_branch=True)

    assert not folder.exists()
    assert _branch_on_github(env, "feature/refused")
    assert any(line.startswith("Kept the branch feature/refused on GitHub.") for line in lines)


def test_a_forced_remove_keeps_the_branch_on_github(env: Env) -> None:
    folder = _merged_and_pushed(env, "feature/forced-keep")
    sh(folder, "git", "fetch", "-q", "origin")
    lines, log = logger()

    remove_clone(env.ws(), folder, True, log, delete_remote_branch=True)

    assert not folder.exists()
    assert _branch_on_github(env, "feature/forced-keep")
    assert any(
        line.startswith("Kept the branch feature/forced-keep on GitHub. A forced removal")
        for line in lines
    )


def test_remove_yes_deletes_a_merged_branch_on_github_by_default(
    env: Env, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """remove --yes now deletes a merged branch on GitHub, and the output says so (D65)."""
    folder = _merged_and_pushed(env, "feature/cli-merged")
    monkeypatch.chdir(env.root)
    monkeypatch.setattr(sys, "stdin", FakeStdin(is_a_tty=False))

    assert main(["remove", folder.name, "--yes"]) == 0

    assert not folder.exists()
    assert not _branch_on_github(env, "feature/cli-merged")
    assert "Deleted the branch feature/cli-merged on GitHub." in capsys.readouterr().out


def test_remove_keep_remote_branch_keeps_a_merged_branch(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _merged_and_pushed(env, "feature/cli-keep")
    monkeypatch.chdir(env.root)

    assert main(["remove", folder.name, "--yes", "--keep-remote-branch"]) == 0

    assert not folder.exists()
    assert _branch_on_github(env, "feature/cli-keep")


def test_remove_follows_the_key_and_the_delete_flag_overrides_it(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _merged_and_pushed(env, "feature/cli-key-off")
    second = _merged_and_pushed(env, "feature/cli-key-override")
    with (env.root / "draupnir.toml").open("a") as handle:
        handle.write("\n[actions]\ndelete-remote-branch = false\n")
    monkeypatch.chdir(env.root)

    assert main(["remove", first.name, "--yes"]) == 0
    assert main(["remove", second.name, "--yes", "--delete-remote-branch"]) == 0

    assert _branch_on_github(env, "feature/cli-key-off")
    assert not _branch_on_github(env, "feature/cli-key-override")


def test_remove_refuses_both_remote_branch_flags_together(
    env: Env, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(env.root)

    with pytest.raises(SystemExit):
        main(["remove", "x", "--keep-remote-branch", "--delete-remote-branch"])

    assert "not allowed with argument" in capsys.readouterr().err


def test_the_remove_question_says_what_happens_to_the_branch_on_github(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _merged_and_pushed(env, "feature/cli-question")
    sh(folder, "git", "fetch", "-q", "origin")
    monkeypatch.chdir(env.root)
    monkeypatch.setattr(sys, "stdin", FakeStdin(is_a_tty=True))
    questions: list[str] = []

    def answer_no(prompt: str = "") -> str:
        questions.append(prompt)
        return "n"

    monkeypatch.setattr("builtins.input", answer_no)
    main(["remove", folder.name])
    main(["remove", folder.name, "--keep-remote-branch"])
    main(["remove", folder.name, "--force"])

    assert questions[0].endswith(
        "\n  It also deletes the branch feature/cli-question on GitHub. Use "
        "--keep-remote-branch to keep it. [y/N] "
    )
    assert questions[1].endswith("\n  It keeps the branch feature/cli-question on GitHub. [y/N] ")
    assert questions[2].endswith(
        "\n  It keeps the branch feature/cli-question on GitHub, because a forced removal does "
        "not fetch. [y/N] "
    )
    assert folder.is_dir()


def test_the_remove_question_names_why_a_branch_is_kept(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, log = logger()
    folder = new_clone(env.ws(), "feature/cli-open", None, log)
    commit(folder, "open.txt", "open\n", "work that main does not have")
    sh(folder, "git", "push", "-q", "-u", "origin", "feature/cli-open")
    monkeypatch.chdir(env.root)
    monkeypatch.setattr(sys, "stdin", FakeStdin(is_a_tty=True))
    questions: list[str] = []

    def answer_no(prompt: str = "") -> str:
        questions.append(prompt)
        return "n"

    monkeypatch.setattr("builtins.input", answer_no)
    main(["remove", folder.name])

    assert questions[0].endswith(
        "\n  It keeps the branch feature/cli-open on GitHub. main does not have every change "
        "of the branch feature/cli-open yet. [y/N] "
    )
