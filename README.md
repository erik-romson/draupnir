# draupnir

draupnir is a terminal dashboard and a command line tool for working on several branches of one
git repository at the same time. Each branch lives in its own full clone, next to a clone of the
default branch called `main/`. Every clone can run its own build, IDE and Claude Code session.

The dashboard shows the state of every clone. It runs the common steps: fetch, rebase, push,
follow the build, fast-forward the default branch, merge through a pull request, and remove a
clone. Every dashboard action is also a subcommand.

## Requirements

- git 2.31 or newer.
- [`gh`](https://cli.github.com), logged in to your GitHub host (`gh auth login`, or
  `gh auth login --hostname github.example.com` for GitHub Enterprise Server).
- [uv](https://docs.astral.sh/uv/). It installs Python and the dependencies.
- For Maven projects: Maven 3.9.0 or newer, or a `mvnw` wrapper of that version.
- For the cmux features, the `cmux` command line tool. A terminal that cmux started already has
  it on the `PATH`. In every other terminal, open cmux, press `⌘ ⇧ P` and run
  `Shell Command: Install 'cmux' in PATH`.
- macOS, Linux or WSL. Native Windows is not supported.

## Install

```
uv tool install git+https://github.com/erik-romson/draupnir
uv tool upgrade draupnir    # later, to update
```

## Quick start

```
mkdir shop && cd shop
draupnir init git@github.example.com:acme/shop.git   # writes draupnir.toml, clones main/
draupnir new feature/vessel-owner --open             # a clone for the branch, opened in the IDE
draupnir                                             # the dashboard
```

The result:

```
shop/
  .gitignore
  draupnir.toml
  main/                   clone on the default branch
  feature-vessel-owner/   clone of feature/vessel-owner
```

## Running locally

```
uv run --project [path to local checkout] draupnir init 
```


### Copy text from the output area

The dashboard reads the mouse itself, so hold `shift` and drag with the mouse to select text in
the output area. The selection belongs to the terminal, so copy it the way you always copy in
your terminal.

### A terminal for every clone

`draupnir new` gives each clone a terminal session of its own, through `cmux local-tmux`. The
session is named after the folders, such as `shop-feature-login`, and runs your login shell in the
clone. It survives a cmux restart. `draupnir remove` closes it together with the clone.

Inside cmux, `new` also opens a cmux workspace for the clone. It has the title of the IDE project,
it shows the session, and it joins the sidebar group of the workspace that you ran `new` in. `new`
does not switch to it. The `w` key of the dashboard goes to it. `--no-workspace` skips it for one
clone, and `[cmux]` in `draupnir.toml` turns the session or the workspace off for good.

To join the session from any other terminal, such as the console of an IDE, print the line that
attaches to it:

```
draupnir attach                  # prints: tmux -S <socket> attach-session -t '=shop-feature-login'
eval "$(draupnir attach)"        # joins the session of the clone you are in
```

You can also paste the printed line. `draupnir attach` starts the session when the clone has none,
for example after a reboot. The line runs tmux itself, so the session follows when you resize the
terminal. Two terminals in one session share one window size. By default, the terminal that you
typed in last decides it. See [Two terminals show one session](docs/troubleshooting.md). After cmux relaunches, `bin/cmux-resume` types the line into the clone's tab and
brings the tab back. See [Restart the dashboards after cmux relaunches](#restart-the-dashboards-after-cmux-relaunches).

### When a clone is finished

The `In progress` column says `done` when a clone has nothing left to do: the branch was pushed,
the default branch on GitHub has every change it has, the working tree is clean, and no rebase or
merge is in progress. draupnir works this out from git, so there is nothing to set and nothing to
keep up to date.

A clone that was only just made is ahead of the default branch by nothing either, so the push is
what tells the two apart:

| vs origin/main | vs upstream | Local changes | In progress |
|---|---|---|---|
| `↑0 ↓0` | `not pushed` | `clean` | empty. Nothing has been done in it yet |
| `↑0 ↓0` | `↑0 ↓0` | `clean` | `done` |
| `↑3 ↓0` | `deleted on GitHub` | `clean` | `done`, after a rebase and merge on GitHub |

The changes are compared by what they do, not by the name of the commit, so a branch that GitHub
merged with "rebase and merge" still counts as done. A squash merge does not: it turns the whole
branch into one commit that matches nothing.

A finished clone is usually one to remove, and that is where the notes and the plan written for
the change are at risk. They live in a folder that `.gitignore` covers, so no check before a
removal sees them. The question names them before anything is deleted:

```
Delete /work/shop/feature-login with its .m2repo and local files?
  It holds 408 KB in 11 files that git ignores: notes/.
  They are deleted with the clone. Set keep-on-remove in draupnir.toml to copy the ones you
  want to keep out of it first.
```

`keep-on-remove` under `[workspace]` in `draupnir.toml` copies them out of the clone before it
is deleted, into `removed/` next to `main/`. See
[Removing a clone](docs/configuration.md#removing-a-clone).

**Changed: remove deletes a merged branch on GitHub.** A removal now also deletes the clone's
branch on GitHub, when the default branch has every change of it and no open pull request uses
it. This includes `draupnir remove --yes` in a script. The dashboard shows it as a checkbox in the
remove dialog, checked by default. Set `delete-remote-branch = false` under `[actions]`, or pass
`--keep-remote-branch`, to keep the branch as before. A forced removal always keeps it. See
[The branch on GitHub](docs/configuration.md#the-branch-on-github).

A removal also stops while the branch the clone has checked out holds commits GitHub does not
have. The other local branches in the clone, such as a backup kept before a rebase, go with it,
and the question before the removal names them. See
[Which branch a removal reads](docs/configuration.md#which-branch-a-removal-reads).

### The status in the cmux sidebar

A dashboard that runs in cmux writes one line about its clones into the sidebar row of its own
workspace. You see which project needs you without opening its dashboard:

```
rebase in feature-login               red, something stops the work
2 clones are changed                  yellow, unfinished work
clean                                 green, every clone is clean and in sync
```

The line carries an icon of its own, so you can tell it from the lines cmux writes itself.

Red covers an operation in progress, a failed build of the current commit, and a clone draupnir
cannot read. Yellow covers local changes, commits that are not on GitHub, and a branch GitHub no
longer has that the clone is not finished with. The line holds the three most important parts,
worst first. draupnir writes it again only when it changes, and takes it away when the dashboard
quits.

Set `cmux-status = false` under `[ui]` in `draupnir.toml` to turn it off.

#### The order of the sidebar

draupnir does not sort the sidebar. It only places a new clone workspace in the dashboard's
group, right after the dashboard. cmux decides the rest of the order.

cmux keeps the sidebar in the order you leave it, with one exception. When a workspace gets a
notification, cmux moves it to the top of its group, just below the group's header. It also moves
the whole group to the top of the sidebar. A Claude Code session sends a notification each time it
finishes or waits for input, so the groups change place often.

To keep a group in place, pin it with `cmux workspace-group pin <group>`. Pinned groups stay in a
section of their own above the others. To stop the moves completely, turn off Reorder on
Notification in the settings of cmux, or set `"reorderOnNotification": false` under `app` in
`~/.config/cmux/cmux.json`.

### Restart the dashboards after cmux relaunches

cmux restores its tabs after an update, a crash or a quit, but it does not start a dashboard
again. A command that was saved from the command line stays manual, because only a choice made in
the cmux window can let cmux run it on its own. So draupnir saves the command for each dashboard,
and a script types it into the tab after cmux relaunches.

#### The dashboard saves its command

When the dashboard starts in a cmux tab, it saves the command that starts it again for that tab,
with `cmux surface resume set`. The folder of the command is the workspace root. A dashboard that
runs from a source checkout saves `uv run --project [checkout] draupnir`. An installed one saves
the path of its `draupnir` command. A tab whose saved command already starts draupnir in the same
workspace keeps that command, so a command that you saved by hand, with its own environment,
stays. A dashboard that runs inside a tmux session saves nothing.

Set `resume-dashboard = false` under `[cmux]` in `draupnir.toml` to turn it off. When you no
longer want a dashboard in a tab, quit it and run `cmux surface resume clear` in the tab. Two tabs
that run a dashboard on the same workspace both come back, so close the one you do not need.

Three commands show and change what cmux saved for the tab you are in:

```
cmux surface resume show                 # the command, the tab and the folder
cmux surface resume set --cwd [path] -- uv run --project [checkout] draupnir
cmux surface resume clear                # the tab starts nothing again
```

#### Restart them after each relaunch

Add this line to `~/.zshrc`, with the path of your draupnir checkout:

```
[[ -n $CMUX_SOCKET_PATH && -z $TMUX ]] && ([path to checkout]/bin/cmux-resume --once &>/dev/null &)
```

Every new terminal in cmux then runs the script in the background, and the script does its work
only for the first terminal after cmux launched. cmux makes its socket again at each launch, so
the script names the launch after the socket, and keeps a marker in `~/.cache/draupnir/`. It
waits 3 seconds, so cmux has restored every tab, and writes its lines to
`~/.cache/draupnir/cmux-resume.log`.

The first time after you add the line, the script also runs for the cmux that already runs. It
then starts a dashboard in every idle tab that has a saved dashboard command.

You can also run the script by hand from the checkout:

```
bin/cmux-resume
```

It prints one line for each saved command. `start` means that it typed the command into the tab.
`busy` means that the tab already runs something, so the script left it alone. A tab that runs a
tmux client is always busy. `missing` means that the tab is gone. `gone` means that the folder of
the saved command no longer exists, so the script typed nothing. The script never types into a
tab that runs a program, and it leaves the agent sessions to cmux, which restarts those itself.
The tab of a clone gets its attach line the same way, so it joins the clone's session again.

| Option | What it does |
|---|---|
| `--dry-run` | Prints the lines and types nothing |
| `--match <text>` | Only saved commands whose command line contains the text |
| `--open-missing` | Opens a new workspace for a saved command whose tab is gone |
| `--config <file>` | Reads another cmux config file |
| `--once` | Runs once for each cmux launch, waits first, and writes the lines to the log |
| `--delay <seconds>` | How long `--once` waits first. The default is 3 |
| `--state-dir <folder>` | Where `--once` keeps its marker and its log |

## Commands

| Command | What it does |
|---|---|
| `draupnir`, `draupnir ui [branch]` | Start the dashboard |
| `init [url] [--main-branch b]` | Write the workspace files and clone the project into `main/` |
| `new <branch> [--base b] [--folder name] [--open] [--workspace\|--no-workspace]` | Create a clone next to `main/`, with its terminal session |
| `attach [folder]` | Print the line that joins the clone's terminal session, and start the session when it has none |
| `prepare [folder]` | Copy the local files and set up Maven again |
| `status` | Print the state of every clone |
| `fetch` | Fetch every clone |
| `rebase [folder]` | Fetch and rebase on the main branch |
| `push [folder] [--follow]` | Push, and optionally wait for the build |
| `build [folder]` | Read the build result once |
| `ff-main [folder]` | Push the clone's head to the main branch, after a green build |
| `pr [folder] [--remove\|--keep]` | Push, open a pull request, wait for the build, merge |
| `remove [folder] [--force] [--keep-remote-branch]` | Delete a clone after checking for unsaved work, and its merged branch on GitHub |
| `open [folder]` | Start the IDE in a clone |

`draupnir --help` lists the commands, and `draupnir <command> --help` shows the options of one
command. A folder argument defaults to the clone you are in. `-C <folder>` runs a command as if it was
started in that folder. `--yes` skips confirmations, which scripts and Claude Code need.

## Documentation

- [User guide](docs/guide.md): workspaces, daily work, the dashboard, exit codes.
- [Configuration](docs/configuration.md): `draupnir.toml` and environment variables.
- [Troubleshooting](docs/troubleshooting.md): common problems, and what draupnir does not manage.
- For contributors: [AGENTS.md](AGENTS.md), [architecture](docs/architecture.md),
  [requirements](docs/requirements.md) and [decisions](docs/decisions.md).

## License

MIT. See [LICENSE](LICENSE).
