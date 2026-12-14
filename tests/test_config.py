from __future__ import annotations

from pathlib import Path

import pytest

from draupnir.config import load_config
from draupnir.errors import OperationError


def _write(root: Path, text: str) -> None:
    (root / "draupnir.toml").write_text(text)


def test_empty_config_gives_defaults(tmp_path: Path) -> None:
    config = load_config(tmp_path)

    assert config.workspace.repository is None
    assert config.workspace.base_branch is None
    assert config.workspace.local_files == ()
    assert config.workspace.keep_on_remove == ()
    assert config.maven.enabled is None
    assert config.maven.shared_repository == Path("~/.m2/repository").expanduser()
    assert config.build.poll_seconds == 15
    assert config.build.grace_seconds == 180
    assert config.build.timeout_seconds == 3600
    assert config.actions.fast_forward_main is True
    assert config.actions.fast_forward_needs_green_build is True
    assert config.actions.offer_remove_after_merge is True
    assert config.actions.delete_remote_branch is True
    assert config.ui.refresh_seconds == 10
    assert config.ui.cmux_status is True
    assert config.ide.java is None
    assert config.ide.android is None
    assert config.ide.python is None
    assert config.cmux.session is True
    assert config.cmux.clone_workspace is True
    assert config.cmux.resume_dashboard is True


def test_config_reads_every_section(tmp_path: Path) -> None:
    _write(
        tmp_path,
        """
[workspace]
repository = "git@github.example.com:acme/shop.git"
base-branch = "develop"
local-files = ["src/main/resources/local.properties"]
keep-on-remove = ["notes/**"]

[maven]
enabled = false
shared-repository = "~/shared-repo"

[build]
poll-seconds = 5
grace-seconds = 30
timeout-seconds = 900

[actions]
fast-forward-main = false
fast-forward-needs-green-build = false
offer-remove-after-merge = false
delete-remote-branch = false

[ui]
refresh-seconds = 2
cmux-status = false

[ide]
java = "idea-custom"
android = "studio-custom"
python = "pycharm-custom"

[cmux]
session = false
clone-workspace = false
resume-dashboard = false
""",
    )

    config = load_config(tmp_path)

    assert config.workspace.repository == "git@github.example.com:acme/shop.git"
    assert config.workspace.base_branch == "develop"
    assert config.workspace.local_files == ("src/main/resources/local.properties",)
    assert config.workspace.keep_on_remove == ("notes/**",)
    assert config.maven.enabled is False
    assert config.maven.shared_repository == Path("~/shared-repo").expanduser()
    assert config.build.poll_seconds == 5
    assert config.build.grace_seconds == 30
    assert config.build.timeout_seconds == 900
    assert config.actions.fast_forward_main is False
    assert config.actions.fast_forward_needs_green_build is False
    assert config.actions.offer_remove_after_merge is False
    assert config.actions.delete_remote_branch is False
    assert config.ui.refresh_seconds == 2
    assert config.ui.cmux_status is False
    assert config.ide.java == "idea-custom"
    assert config.ide.android == "studio-custom"
    assert config.ide.python == "pycharm-custom"
    assert config.cmux.session is False
    assert config.cmux.clone_workspace is False
    assert config.cmux.resume_dashboard is False


def test_config_rejects_an_unknown_key_with_its_name(tmp_path: Path) -> None:
    _write(tmp_path, "[build]\npoll-second = 1\n")

    with pytest.raises(OperationError) as exc_info:
        load_config(tmp_path)

    message = str(exc_info.value)
    assert "build.poll-second" in message
    assert "poll-seconds, grace-seconds and timeout-seconds" in message


def test_config_reads_each_cmux_key_on_its_own(tmp_path: Path) -> None:
    _write(tmp_path, "[cmux]\nsession = false\n")
    config = load_config(tmp_path)
    assert config.cmux.session is False
    assert config.cmux.clone_workspace is True

    _write(tmp_path, "[cmux]\nclone-workspace = false\n")
    config = load_config(tmp_path)
    assert config.cmux.session is True
    assert config.cmux.clone_workspace is False


def test_config_rejects_a_cmux_value_that_is_not_a_boolean(tmp_path: Path) -> None:
    _write(tmp_path, '[cmux]\nsession = "no"\n')

    with pytest.raises(OperationError) as exc_info:
        load_config(tmp_path)

    message = str(exc_info.value)
    assert "cmux.session" in message
    assert "is not a boolean" in message


def test_config_rejects_an_unknown_cmux_key_and_lists_the_known_keys(tmp_path: Path) -> None:
    _write(tmp_path, "[cmux]\ncolour = 1\n")

    with pytest.raises(OperationError) as exc_info:
        load_config(tmp_path)

    message = str(exc_info.value)
    assert "cmux.colour" in message
    assert "session, clone-workspace and resume-dashboard" in message


def test_config_rejects_an_unknown_section_and_lists_the_known_sections(tmp_path: Path) -> None:
    _write(tmp_path, "[cmuxx]\nsession = true\n")

    with pytest.raises(OperationError) as exc_info:
        load_config(tmp_path)

    message = str(exc_info.value)
    assert "[cmuxx]" in message
    assert "cmux" in message.split("The known sections are")[1]


def test_config_rejects_a_wrong_type_with_the_key(tmp_path: Path) -> None:
    _write(tmp_path, '[build]\npoll-seconds = "soon"\n')

    with pytest.raises(OperationError) as exc_info:
        load_config(tmp_path)

    assert "build.poll-seconds" in str(exc_info.value)


def test_config_rejects_a_local_file_outside_the_project(tmp_path: Path) -> None:
    _write(tmp_path, '[workspace]\nlocal-files = ["../secret.txt"]\n')

    with pytest.raises(OperationError) as exc_info:
        load_config(tmp_path)

    assert "../secret.txt" in str(exc_info.value)


def test_config_rejects_a_file_to_keep_outside_the_project(tmp_path: Path) -> None:
    _write(tmp_path, '[workspace]\nkeep-on-remove = ["../secret.txt"]\n')

    with pytest.raises(OperationError) as exc_info:
        load_config(tmp_path)

    assert "../secret.txt" in str(exc_info.value)
    assert "workspace.keep-on-remove" in str(exc_info.value)


def test_config_syntax_error_names_the_file_and_line(tmp_path: Path) -> None:
    _write(tmp_path, "[build\npoll-seconds = 1\n")

    with pytest.raises(OperationError) as exc_info:
        load_config(tmp_path)

    message = str(exc_info.value)
    assert "draupnir.toml" in message
    assert "line" in message


def test_config_accepts_zero_refresh_seconds(tmp_path: Path) -> None:
    _write(tmp_path, "[ui]\nrefresh-seconds = 0\n")

    config = load_config(tmp_path)

    assert config.ui.refresh_seconds == 0


def test_config_rejects_negative_refresh_seconds_and_non_positive_build_times(
    tmp_path: Path,
) -> None:
    _write(tmp_path, "[ui]\nrefresh-seconds = -1\n")
    with pytest.raises(OperationError):
        load_config(tmp_path)

    _write(tmp_path, "[build]\npoll-seconds = 0\n")
    with pytest.raises(OperationError):
        load_config(tmp_path)

    _write(tmp_path, "[build]\ngrace-seconds = -5\n")
    with pytest.raises(OperationError):
        load_config(tmp_path)


def test_environment_overrides_ide_and_shared_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(
        tmp_path,
        """
[maven]
shared-repository = "~/from-file"

[ide]
java = "idea-from-file"
android = "studio-from-file"
python = "pycharm-from-file"
""",
    )
    monkeypatch.setenv("DRAUPNIR_MAVEN_SHARED_REPO", "~/from-env")
    monkeypatch.setenv("DRAUPNIR_IDEA", "idea-from-env")
    monkeypatch.setenv("DRAUPNIR_STUDIO", "studio-from-env")
    monkeypatch.setenv("DRAUPNIR_PYCHARM", "pycharm-from-env")

    config = load_config(tmp_path)

    assert config.maven.shared_repository == Path("~/from-env").expanduser()
    assert config.ide.java == "idea-from-env"
    assert config.ide.android == "studio-from-env"
    assert config.ide.python == "pycharm-from-env"


def test_config_rejects_a_delete_remote_branch_that_is_not_a_boolean(tmp_path: Path) -> None:
    _write(tmp_path, '[actions]\ndelete-remote-branch = "yes"\n')

    with pytest.raises(OperationError) as exc_info:
        load_config(tmp_path)

    message = str(exc_info.value)
    assert "actions.delete-remote-branch" in message
    assert "is not a boolean" in message
