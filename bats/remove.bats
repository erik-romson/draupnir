#!/usr/bin/env bats
#
# Removing a clone (R7): the folder goes, with .m2repo and the local files, but only when no
# work would be lost.

load 'helpers/workspace'

setup_file() {
    require_tools
}

setup() {
    setup_workspace
    set_local_files "local.properties"
    printf 'port=8080\n' > "$MAIN/local.properties"
    run draupnir new feature-a
    assert_success
    CLONE="$ROOT/feature-a"
    # new starts a session through the stub cmux. The tests here look at the calls of remove only.
    rm -f "$BATS_CMUX_LOG"
}

# How many times the stub cmux got a local-tmux close.
close_count() {
    if [ -f "$BATS_CMUX_LOG" ]; then
        grep -c "^local-tmux	close	" "$BATS_CMUX_LOG" || true
    else
        echo 0
    fi
}

@test "remove deletes a clone with its private Maven repository and its local files" {
    assert_dir_exist "$CLONE/.m2repo"
    assert_file_exist "$CLONE/local.properties"

    run draupnir remove feature-a --yes
    assert_success

    assert_dir_not_exist "$CLONE"
    # main/ is the source of the local files, so it keeps its own copy.
    assert_file_exist "$MAIN/local.properties"
}

@test "remove refuses a clone with changes that are not committed" {
    change_fixture "$CLONE" edits/name-from-branch

    run draupnir remove feature-a --yes
    assert_failure 1
    assert_output --partial "not on GitHub"

    assert_dir_exist "$CLONE"
}

@test "remove refuses a clone with a file that git does not track yet" {
    printf 'work in progress\n' > "$CLONE/scratch.txt"

    run draupnir remove feature-a --yes
    assert_failure 1
    assert_dir_exist "$CLONE"
}

@test "remove refuses a clone with a stash" {
    change_fixture "$CLONE" edits/name-from-branch
    git -C "$CLONE" stash -q

    run draupnir remove feature-a --yes
    assert_failure 1
    assert_output --partial "stash"

    assert_dir_exist "$CLONE"
}

@test "remove refuses a clone with commits that GitHub does not have" {
    commit_fixture "$CLONE" edits/note "Add a note" > /dev/null

    run draupnir remove feature-a --yes
    assert_failure 1
    assert_output --partial "not on GitHub"

    assert_dir_exist "$CLONE"
}

@test "a refused removal prints the command that deletes the clone anyway" {
    commit_fixture "$CLONE" edits/note "Add a note" > /dev/null

    run draupnir remove feature-a --yes
    assert_failure 1
    command=$(printf '%s\n' "$output" | sed -n 's/.*To delete it anyway, run: //p')
    assert_equal "$command" "cd $ROOT && draupnir remove feature-a --force"

    # The printed command runs draupnir from PATH, from a folder outside the workspace.
    cd "$TEST_DIR" || fail "cannot change to $TEST_DIR"
    PATH="$(dirname "$DRAUPNIR_COMMAND"):$PATH" run bash -c "$command --yes"
    assert_success
    assert_dir_not_exist "$CLONE"
}

@test "remove deletes a clone whose unpushed commits are on a branch it has not checked out" {
    git -C "$CLONE" checkout -q -b backup/feature-a-20260101
    commit_fixture "$CLONE" edits/note "Add a note" > /dev/null
    git -C "$CLONE" checkout -q feature-a

    run draupnir remove feature-a --yes
    assert_success
    assert_output --partial "backup/feature-a-20260101"

    assert_dir_not_exist "$CLONE"
}

@test "remove deletes a clone whose commits are all on GitHub" {
    commit_fixture "$CLONE" edits/note "Add a note" > /dev/null
    run draupnir push feature-a
    assert_success

    run draupnir remove feature-a --yes
    assert_success
    assert_dir_not_exist "$CLONE"
}

@test "remove --force deletes a clone that would lose work" {
    commit_fixture "$CLONE" edits/note "Add a note" > /dev/null

    run draupnir remove feature-a --yes --force
    assert_success
    assert_dir_not_exist "$CLONE"
}

@test "remove refuses main/, because every new clone is made from it" {
    run draupnir remove main --yes
    assert_failure 1

    assert_dir_exist "$MAIN/.git"
}

@test "remove refuses a folder that is not a clone of the project" {
    mkdir -p "$ROOT/notes"

    run draupnir remove notes --yes
    assert_failure 1
    assert_dir_exist "$ROOT/notes"
}

@test "remove asks first, and stops when it cannot ask" {
    run draupnir remove feature-a < /dev/null
    assert_failure 1
    assert_output --partial "--yes"

    assert_dir_exist "$CLONE"
}

@test "remove --yes closes the session of the clone" {
    cmux_session shop-feature-a "$(cd "$CLONE" && pwd -P)"

    run draupnir remove --yes feature-a
    assert_success

    assert_dir_not_exist "$CLONE"
    run grep -Fx "local-tmux	close	shop-feature-a	" "$BATS_CMUX_LOG"
    assert_success
}

@test "a refused removal keeps the session" {
    cmux_session shop-feature-a "$(cd "$CLONE" && pwd -P)"
    change_fixture "$CLONE" edits/name-from-branch

    run draupnir remove --yes feature-a
    assert_failure

    assert_dir_exist "$CLONE"
    assert_equal "$(close_count)" 0
}

@test "remove leaves another folder's session alone" {
    cmux_session shop-feature-a /elsewhere

    run draupnir remove --yes feature-a
    assert_success

    assert_dir_not_exist "$CLONE"
    assert_equal "$(close_count)" 0
}

@test "remove keeps what keep-on-remove matches, next to the clones" {
    set_config workspace 'keep-on-remove = ["notes/**"]'
    printf '/notes/\n' >> "$CLONE/.git/info/exclude"
    mkdir -p "$CLONE/notes"
    printf 'the plan\n' > "$CLONE/notes/plan.md"

    run draupnir remove feature-a --yes
    assert_success

    assert_dir_not_exist "$CLONE"
    local kept
    kept="$(find "$ROOT/removed" -name plan.md)"
    assert_equal "$(cat "$kept")" "the plan"
}

# ----- The branch on GitHub (R33, D65) --------------------------------------------------------

# Pushes the clone's branch with a commit, and lets main on GitHub take it, as a merge would.
merged_on_github() {
    local clone=$1 branch=$2
    commit_fixture "$clone" edits/note "Add a note on $branch" > /dev/null
    git -C "$clone" push -q -u origin "$branch"
    git -C "$clone" push -q origin "$branch:main"
}

@test "remove --yes deletes a branch on GitHub that main already has, and says so" {
    merged_on_github "$CLONE" feature-a

    run draupnir remove feature-a --yes
    assert_success
    assert_output --partial "Deleted the branch feature-a on GitHub."

    assert_dir_not_exist "$CLONE"
    refute_branch_on_github feature-a
}

@test "remove keeps a branch on GitHub that main does not have yet" {
    commit_fixture "$CLONE" edits/note "Add a note" > /dev/null
    git -C "$CLONE" push -q -u origin feature-a

    run draupnir remove feature-a --yes
    assert_success

    assert_dir_not_exist "$CLONE"
    assert_branch_on_github feature-a
}

@test "remove keeps a merged branch that an open pull request uses" {
    merged_on_github "$CLONE" feature-a
    gh_state add-pr feature-a develop

    run draupnir remove feature-a --yes
    assert_success

    assert_dir_not_exist "$CLONE"
    assert_branch_on_github feature-a
}

@test "remove --keep-remote-branch keeps a merged branch on GitHub" {
    merged_on_github "$CLONE" feature-a

    run draupnir remove feature-a --yes --keep-remote-branch
    assert_success

    assert_dir_not_exist "$CLONE"
    assert_branch_on_github feature-a
}

@test "delete-remote-branch = false keeps a merged branch on GitHub" {
    merged_on_github "$CLONE" feature-a
    set_config actions "delete-remote-branch = false"

    run draupnir remove feature-a --yes
    assert_success

    assert_dir_not_exist "$CLONE"
    assert_branch_on_github feature-a
}

@test "remove --delete-remote-branch overrides delete-remote-branch = false" {
    merged_on_github "$CLONE" feature-a
    set_config actions "delete-remote-branch = false"

    run draupnir remove feature-a --yes --delete-remote-branch
    assert_success

    assert_dir_not_exist "$CLONE"
    refute_branch_on_github feature-a
}

@test "remove --force keeps the branch on GitHub" {
    merged_on_github "$CLONE" feature-a

    run draupnir remove feature-a --yes --force
    assert_success

    assert_dir_not_exist "$CLONE"
    assert_branch_on_github feature-a
}
