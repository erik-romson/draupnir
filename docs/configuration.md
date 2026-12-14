# Configuration

## draupnir.toml

`draupnir.toml` lives in the workspace root and is committed. Every key has a default, so an
empty file is valid. `draupnir init` writes the file with `repository` and `main-branch` set, and
the other keys commented out. An unknown key or a wrong type stops draupnir with a message that names the key.

```toml
[workspace]
# The project's URL. Only init uses it, to clone main/ on a new machine.
repository = "git@github.example.com:acme/shop.git"
# The branch that clones rebase on, fast-forward main pushes to, pull requests go into, and main/
# stays on. init writes it. Default: the default branch on GitHub.
main-branch = "develop"
# The branch new clones start from. Default: main-branch.
base-branch = "develop"
# Files that are not in git but every clone needs. Each line is a pattern, written the way a
# line in .gitignore is written. The files that match in main/ are copied into a new clone
# once, never overwritten, and hidden from git there. Never list secrets, because this file
# is committed.
local-files = [
  "**/local.properties",
  ".claude/settings.local.json",
  ".idea/runConfigurations",
  ".git/hooks/commit-msg",
  ".git/info/exclude",
]
# Files that git ignores and that remove copies out of the clone before it deletes it. Each
# line is a pattern, written the way a line in .gitignore is written. What matches is copied
# into removed/<clone>-<date>/ in the workspace root, with the paths it has in the clone.
# Default: nothing is kept. See "Removing a clone" below.
keep-on-remove = [
  "notes/**",
]

[maven]
# Default: true when main/ has a pom.xml.
enabled = true
# The shared, read-only repository. Default: ~/.m2/repository.
shared-repository = "~/.m2/repository"

[build]
# The shortest time between two reads of the build. draupnir polls less often when it can: it
# waits for the expected end of the build, and backs off. See "Following a build" below.
# grace-seconds is how long to wait for a build to appear, timeout-seconds when to give up.
poll-seconds = 15
grace-seconds = 180
timeout-seconds = 3600

[actions]
# Set to false when the default branch requires a review. The button is then hidden.
fast-forward-main = true
# Fast-forward main refuses a commit whose build is not green.
fast-forward-needs-green-build = true
# After a merged pull request, ask whether to remove the clone.
offer-remove-after-merge = true
# Remove also deletes the clone's branch on GitHub. It does so only when the default branch
# has every change of the branch and no open pull request uses it. The default true applies
# to the dashboard, to draupnir remove, also with --yes, and to the remove after a merge.
# Set it to false to keep the branch. --keep-remote-branch and --delete-remote-branch
# override it for one run.
delete-remote-branch = true

[ui]
# Read the status again after this many seconds. 0 turns it off. The timer never fetches.
refresh-seconds = 10
# Write one line about the clones into the sidebar of cmux. Only acts inside cmux.
cmux-status = true

[ide]
# Commands that start the IDE. Default: idea, studio and pycharm from PATH, JetBrains
# Toolbox or /Applications.
java = "idea"
android = "studio"
python = "pycharm"

[cmux]
# Give every new clone a terminal session through cmux local-tmux.
session = true
# Inside cmux, open a cmux workspace for every new clone, with its terminal session.
clone-workspace = true
# Inside cmux, save the command that starts the dashboard again in the dashboard's tab.
resume-dashboard = true
```

With `session = false`, `new` starts no session. `draupnir attach` still starts one, because you
asked for it, and `remove` still closes the clone's own session. A workspace that `new` opens is
then a plain shell, as the `w` key made before, with no saved command. `clone-workspace = false`
stops `new` from opening a workspace. `--workspace` and `--no-workspace` override it for one run.
`resume-dashboard = false` stops the dashboard from saving the command that `bin/cmux-resume`
types into its tab after cmux relaunches. See
[Restart the dashboards after cmux relaunches](../README.md#restart-the-dashboards-after-cmux-relaunches).

A draupnir version without the `[cmux]` section refuses a `draupnir.toml` that has a real
`[cmux]` header. So `draupnir init` writes the header commented out. Remove the `# ` only when
everyone who shares the file has a draupnir version that knows the section.

draupnir picks the IDE from the files in the clone. A Gradle project whose `build.gradle.kts`,
`settings.gradle.kts` or `gradle/libs.versions.toml` names the Android Gradle plugin opens in
Android Studio. Any other Maven or Gradle project opens in IntelliJ IDEA, and a Python project
opens in PyCharm. To open an Android project in IntelliJ IDEA instead, set `android = "idea"`.

`local-files` patterns work like the lines of a `.gitignore` file, because git itself matches
them in `main/`. So `**/local.properties` matches the file in every folder, a folder name matches
the files in it, and a line that starts with `!` takes a file back that an earlier line matched. A
file that git tracks never matches, because every clone already has it. draupnir copies each
matched file into the new clone and writes its path into that clone's `.git/info/exclude`, so git
keeps ignoring it.

`local-files` can also list what `git clone` leaves out, such as hooks in `.git/hooks/`. A pattern
that starts with `.git/` is a path, not a pattern, because git does not list the files in the git
folder. Such a file is copied, but it needs no exclude line.

`.git/info/exclude` is the one path that is not copied. Every clone already has its own exclude
file, and draupnir writes the local files it copied into it, so a copy would throw those lines
away. When `local-files` lists it, draupnir adds the lines of `main/.git/info/exclude` to the
clone's own exclude file instead. A line that is already there stays as it is, so the ignore rules
written by hand in `main/` reach every clone, and running `prepare` again adds nothing twice.

## Removing a clone

A clone can read clean in every column and still hold work, because git ignores it. The notes
and the plan written for a change often live in a folder that `.gitignore` covers, and the
checks before a removal never see such a file. So the question that `remove` asks names them:

```
Delete /work/shop/feature-login with its .m2repo and local files?
  It holds 408 KB in 11 files that git ignores: notes/.
  They are deleted with the clone. Set keep-on-remove in draupnir.toml to copy the ones you
  want to keep out of it first.
  Its terminal session shop-feature-login is open, with 1 client attached.
  The session is closed together with the clone. [y/N]
```

The count leaves out what draupnir itself put in the clone, which is `.m2repo` and
`.mvn/maven.config`, and the files of `local-files`, because `main/` keeps its own copy of
those. The folders are named largest first, and a clone with a build tree in it has more than
fit on one line, so the line ends in "and 6 more". The names alone cannot say which of them
hold work, which is why the line after them names the setting that keeps files. The same lines
come with the question after a merged pull request, which is the moment a clone is usually
removed.

`keep-on-remove` copies files out of the clone before it is deleted. What the patterns match
goes into `removed/<clone>-<date>/` in the workspace root, with the paths the files have in
the clone. The workspace root is no git clone, so nothing there is committed by accident, and
draupnir never deletes anything in `removed/` itself. A copy that fails stops the removal, so
the clone is still there to copy from. `--force` skips the check for work that GitHub does not
have, not the files you asked to keep.

A plan written for a change belongs with the change once the work is done: in the issue it was
written for, or in the commit history. `removed/` is the safety net for the day the clone goes
before that happened.

### The branch on GitHub

A removal also deletes the clone's branch on GitHub. This is new: before, `remove` never changed
anything on GitHub. With the default `delete-remote-branch = true`, `draupnir remove --yes`, a
removal without a terminal, and `pr --remove` delete a merged branch without asking about it.
Set `delete-remote-branch = false` under `[actions]` to keep the old behaviour.

The delete loses nothing. After its fetch, the removal deletes the branch only when all of these
hold:

- the removal is not forced, because a forced removal does not fetch;
- the branch has an upstream on origin, and that upstream is not a main branch of the workspace;
- the default branch has every change of the branch on GitHub, also of commits that someone
  else pushed. A branch that GitHub merged with "rebase and merge" counts as merged;
- no other clone in the workspace has the branch checked out or tracks it;
- no open pull request has the branch as its head. When `gh` cannot answer, the branch is kept.

The push has a lease on the commit that the fetch saw, so a push made after the fetch makes
GitHub refuse the delete. A branch that is kept never stops the removal. The output says what
happened in one line:

```
Deleted the branch feature-login on GitHub.
Kept the branch feature-login on GitHub. main does not have every change of the branch feature-login yet.
```

After a delete that failed, it adds the command to run later, `git push origin --delete
<branch>`. On the command line, `--keep-remote-branch` and `--delete-remote-branch` override the
key for one run. In the dashboard, the key sets whether the checkbox starts checked.

### Which branch a removal reads

`remove` also refuses while the clone holds commits that GitHub does not have. It reads the
branch the clone has checked out, and no other. A clone is made for one branch, and the rest of
its local branches are that branch's scaffolding, such as the backup a tool writes before a
rebase. They are deleted with the clone, so the question names them before you answer it:

```
Delete /work/shop/feature-login with its .m2repo and local files?
  It holds 2 other local branches that draupnir does not check:
  backup/feature-login-20260101 and backup/feature-login-before-fold.
  They are deleted with the clone. Push the ones you want to keep first.
```

The output names them a second time while the removal runs, which is what a removal answered
with `--yes` shows. The work in the working tree, the stashes and an operation in progress
still count, whichever branch they belong to.

`remove --force` is the way out when the checked-out branch itself holds commits you do not
want to push.

### Where to keep plans

`keep-on-remove` is only as good as the places it names, so it is worth writing plans and notes
somewhere a pattern can find them. What works is one folder for each piece of work, under one
root, named after something that still identifies the work a year later:

```
tmp/plans/<key>-<slug>/
```

`<key>` is the issue key when the work has one, such as `SHOP-412`, and the date in
`YYYY-MM-DD` form when it does not. `<slug>` is two to four words. Everything written about
that piece of work goes in beside it: the plan, the questions it raised, the review, the step
files, the report at the end.

Then one line covers every workspace:

```toml
keep-on-remove = ["tmp/plans/**"]
```

A tool that drives the work from an issue may own a root of its own, such as `tmp/jira/<KEY>/`.
Name those roots too, rather than moving what the tool writes:

```toml
keep-on-remove = ["tmp/plans/**", "tmp/jira/**", "tmp/github/**"]
```

Two habits make the setting miss. A plan written in `main/` is not in the clone that does the
work, so the clone's removal never asks about it and it stays in `main/tmp/` for good. And a
folder of plans at the clone root that `.gitignore` covers reads as committed documentation
and is not: it is deleted with the clone like anything else git ignores.

## Environment variables

These hold values that differ per machine, so they are never committed.

| Variable | Meaning |
|---|---|
| `DRAUPNIR_IDEA` | The command that starts IntelliJ IDEA. It wins over `ide.java`. |
| `DRAUPNIR_STUDIO` | The command that starts Android Studio. It wins over `ide.android`. |
| `DRAUPNIR_PYCHARM` | The command that starts PyCharm. It wins over `ide.python`. |
| `DRAUPNIR_EDITOR` | The command that opens `draupnir.toml` from the dashboard. It wins over `VISUAL` and `EDITOR`. |
| `DRAUPNIR_MAVEN_SHARED_REPO` | The shared Maven repository, when it is not `~/.m2/repository`. |
| `DRAUPNIR_CMUX` | The command that runs the cmux command line tool. It wins over the tool on `PATH` and over `CMUX_BUNDLED_CLI_PATH`. |

## Following a build

A wait for a build asks GitHub as little as it can, so it stays far below the rate limit:

- Until a build appears, it asks every `poll-seconds`, so a missing build is noticed after
  `grace-seconds`.
- It estimates the build time from the finished build of one of the last three earlier commits.
  It then waits until 80% of that time has passed, and asks every twentieth of it after that.
- The estimate counts only the first run of each job. A job that starts more than 15 minutes
  after the rest of the build has ended belongs to a later run, such as a scheduled analysis,
  and does not count.
- Without an estimate, the pause grows with the time already waited.
- Between two reads, it waits at most 2 minutes. The exception is the wait for the expected end
  of the build, which lasts at most 15 minutes at a time.
- Before each read, it checks GitHub's rate limit, which costs nothing. When fewer than 50
  requests are left, it waits until the limit resets.

## Maven

`draupnir prepare`, which `init` and `new` run, writes `.mvn/maven.config` in each clone:

```
-Dmaven.repo.local=/abs/path/shop/feature-x/.m2repo
-Dmaven.repo.local.tail=/Users/you/.m2/repository
```

Maven reads this file from the terminal, `mvnw`, IntelliJ and Claude Code alike. The paths are
absolute, because Maven does not expand `~` there.
