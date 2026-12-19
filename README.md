# beam

Work on remote hosts from your local editor. You connect with `beam ssh HOST`, and then on the remote `beam open src/foo.cpp:42` opens the file in the editor on your machine. Files live in a local mirror under `~/remote/HOST/...` and are synced with rsync. They are copied over when opened, and an editor plugin pushes them back when saved.

It works with any editor that has a command line. There are presets for VS Code, Cursor, VSCodium, Windsurf, Zed, Sublime Text, the JetBrains IDEs, Emacs, TextMate and Kate, and anything else can be set with a command template.

Nothing needs to be installed on the remote host. When you connect, beam sends a small script over the tunnel and puts it on the `PATH` of the remote shell as `beam`.

## Install

```sh
pipx install beam-remote
```

Or from a checkout:

```sh
pipx install .
```

It needs `python3`(3.6 or newer), `ssh` and `rsync` on your machine, and `python3` and `rsync` on the remote host. `et` and `mosh` are only needed for `beam et` and `beam mosh`.

Shell completions are in the `completions` directory. For zsh, put `completions/_beam` in a directory on your `fpath`. For bash(4 or newer), source `completions/beam.bash` from your `~/.bashrc`, or if you have the bash-completion package, install it as:

```sh
mkdir -p ~/.local/share/bash-completion/completions
cp completions/beam.bash ~/.local/share/bash-completion/completions/beam
```

## Connecting

```sh
beam ssh devbox
beam et devbox
beam mosh devbox
```

The mirror path tells beam where you are, so from `~/remote/devbox/home/paul/proj` you can just run `beam ssh` and it starts in `/home/paul/proj` on `devbox`. Use `-d` to start somewhere else. Arguments after `--` go to `ssh`, `et` or `mosh`, so port forwards still work:

```sh
beam ssh devbox -- -L 8888:localhost:8888
```

`beam mosh` runs the tunnel back over `et`, since an ssh tunnel wouldn't survive roaming the way the mosh session does. `-J` runs mosh from a jump host, reached with `et`.

## On the remote host

```sh
beam open src/main.cpp:42:7    # also -l 42, or +42
beam open .                    # opens the directory as a project
beam open -w notes.txt         # waits until the file is closed
beam push build/report.html    # copy from the remote into the mirror
beam pull src                  # copy from the mirror to the remote
beam browse report.html        # open in the local browser
beam status
```

The `beam` on the remote only has these commands and `beam env`. To connect to another host from there, install beam on it as well and run that one by its full path, since the one from the session comes first on the `PATH`.

`pull` and `push` are from the point of view of the machine you type them on. On your machine `beam pull` copies from the remote into the mirror. On the remote it copies from your machine to the remote.

`BROWSER` is set to `beam browse`, so anything that opens a browser on the remote, like `gh` or Python's `webbrowser`, opens it locally instead. A path is copied into the mirror first. Note that a URL to a server on the remote, like `http://localhost:8888`, still needs a port forward.

`beam open -w` copies the file back after the editor closes it, so it works as `EDITOR` for `git commit` and friends:

```json
"remote_env": {"EDITOR": "$BEAM_BIN/beam open --wait"}
```

## Syncing

Opening a file copies it from the remote into the mirror, unless the mirror copy is newer, since that means there are edits that haven't been pushed yet. Opening a directory syncs the whole directory, minus the excluded files(`.git`, build directories, binaries and so on, see `exclude`).

Saved files are pushed to the remote by a plugin in the editor, which runs `beam hook` when a file is opened or saved:

```sh
beam hook open FILE      # copy it from the remote, unless the mirror copy is newer
beam hook save FILE      # push it, unless the remote copy is newer
beam hook create FILE    # a new file was saved, push it unless the remote has it already
```

Files outside the mirror are ignored, so a plugin can run it for every file. A few rules keep it from clobbering work on the remote:

- A saved file is pushed with `--update`, so a file that is newer on the remote is left alone.
- A file that is new in the mirror is never copied over a file that already exists on the remote.
- Deletes and renames are not sent to the remote.

When a file is not pushed, `beam hook` says why and exits with an error. It doesn't need a session, but while one is up it uses the ssh connection of the session, so it doesn't connect again for every save. It gives up after 10 seconds on a host that doesn't answer, and within 30 seconds on a connection that has stalled, so the editor is never left waiting.

For Sublime Text, install the plugin with:

```sh
beam hook --install sublime
```

This links the plugin into the `Packages` directory of Sublime Text as `Beam`, so it is updated when beam is. `beam hook --uninstall sublime` removes the link. Run the install again if the link breaks, which can happen when beam is reinstalled with a different version of Python.

The plugin runs the hooks one at a time on a thread of its own, so a slow host doesn't hold up Sublime Text or other plugins. A push that fails stays in the status bar until the next one works, and the reason is in the console. The plugin also adds `Beam: pull` and `Beam: push` to the command palette. They run `beam pull` and `beam push` on the folders of the window, or on the current file when no folder is open, and show the output in the build results panel. If Sublime Text doesn't find `beam` on its `PATH`, set the full path in the settings:

```json
"beam_command": "/home/paul/.local/bin/beam"
```

For an editor without a plugin, `beam watch PATH` pushes the files under `PATH` as they change, with the same rules, until it is interrupted. It also skips editor scratch files(`*.swp`, `*~`, `.#*` and so on). It polls every file under `PATH` once a second, so it gets slow for a large directory.

`-d` deletes files that are missing from the source. When the mirror is the destination, excluded files are deleted too. When the remote is the destination they never are, so `beam pull -d` on the remote won't remove its `.git` or build directories.

## Editors

With no settings, beam uses the editor in `VISUAL` or `EDITOR` if it's one of the presets, then `code` when run from a VS Code terminal, then the first preset it finds on the `PATH`. `beam status --local` shows what it picked. To choose one, name it in the config:

```json
{"editor": "zed"}
```

A preset at a different path works as well, like `"/opt/zed/bin/zed"`. For anything else, give the commands to run. `{file}`, `{dir}`, `{line}` and `{col}` are filled in:

```json
{
  "editor": {
    "file": "kitty @ launch --type=tab nvim +{line} {file}",
    "dir": "kitty @ launch --type=tab nvim {dir}"
  }
}
```

`file` is required. `dir` is used for directories and defaults to `file`. `wait` is the command for `beam open -w`, and it should block until the file is closed, like `code --wait`. When the line or column isn't known, it is dropped from the command: `{file}:{line}` becomes `{file}`, `+{line}` is removed, and `--line {line}` is removed along with its flag. The editor can also be set for one session with `-e` or `BEAM_EDITOR`.

The browser defaults to `open` on macOS and `xdg-open` on Linux. Set `browser` to change it, like `"open -a Firefox {url}"`.

## Configuration

Settings are read from `~/.config/beam/config.json`(or `BEAM_CONFIG`):

| Setting | Default | |
|---|---|---|
| `editor` | detected | preset name, command, or `{"file", "dir", "wait"}` templates |
| `browser` | `open`/`xdg-open` | command for `beam browse`, with `{url}` |
| `set_browser` | `true` | set `BROWSER` on the remote |
| `mirror` | `~/remote` | where remote files are mirrored |
| `mounts` | `{}` | hosts that are mounted instead of mirrored, `{"HOST": ["/local/path", "/remote/path"]}` |
| `exclude` | build and VCS directories, binaries | rsync patterns left out when syncing directories |
| `watch_interval` | `1.0` | seconds between checks for `beam watch` |
| `socket` | `false` | with ssh, tunnel through a unix socket instead of a TCP port |
| `port` | random | remote port for the tunnel |
| `rmate` | `false` | forward `52699` on the remote to rmate on `52698`, or `[remote, local]` |
| `remote_env` | `{}` | extra environment for the remote shell, `$BEAM_BIN` is expanded |
| `remote_bin` | `~/.cache/beam/bin` | where the remote copy of beam goes |
| `ssh`, `et`, `mosh` | `ssh`, `et`, `mosh` | commands to run |
| `wrapper` | `[]` | command to wrap the session in, like `["localecho"]` |

Paths under a mount are mapped instead of synced, which is useful for hosts that are already mounted with sshfs or NFS.

## How it works

`beam ssh` starts a small server on your machine, listening on localhost, and forwards a port on the remote back to it. Instead of starting the login shell directly, the remote runs a short Python bootstrap that connects back through the tunnel. It proves it knows a one-time key, the local side proves it back, and the bootstrap gets a token for the session. If the script in `~/.cache/beam/bin` doesn't match the one the local side has, the local side sends it, and it is checked against its sha256 before it is installed. Then the bootstrap sets `BEAM_ADDR`, `BEAM_TOKEN` and `PATH`, and execs your login shell.

After that, `beam` on the remote is just a client. Each command sends its paths to the local side, which maps them into the mirror, runs rsync and starts the editor. The script comes from the local install, so there is nothing to keep in sync between the two ends.

If python3 is missing or the tunnel doesn't come up, you get a normal shell with a warning.

With `et`, the bootstrap is typed into the login shell, the same as any `et -c` command. It is about 2KB, so it fits in a terminal line.

Other users on a shared host can connect to the TCP port, but every request needs the session token, which only lives in your shell's environment and in `~/.cache/beam/session`(mode `600`). `--socket` uses a unix socket that only you can open instead. That only works with ssh, and only where `AllowStreamLocalForwarding` is enabled.

## tmux

Shells that were started before you reconnected still have the old `BEAM_ADDR`. When that fails, beam falls back to the latest session in `~/.cache/beam/session`, so they keep working. A shell with no session at all can attach with:

```sh
eval "$(beam env)"
```

To have new panes pick up the session, add the variables to `update-environment`:

```
set-option -ga update-environment 'BEAM_ADDR BEAM_TOKEN BEAM_BIN BROWSER'
```

Note that beam is only on the `PATH` of shells started by the session. If your login profile resets `PATH`, as Debian's `/etc/profile` does for bash, set `remote_bin` to a directory that is already on it, like `~/.local/bin`. Don't do this when beam itself is installed in that directory, since it would be replaced by the one from the session. The installed one works in a session too, so it isn't needed there.

## Docker

Inside a container on the remote, pass the session through and tell beam where the project is mounted, so it can map paths back to the host:

```sh
docker run --network host \
    -e BEAM_ADDR -e BEAM_TOKEN -e BEAM_BIN -e BROWSER \
    -e BEAM_DOCKER_MOUNT=/data:$PWD \
    -v $BEAM_BIN:$BEAM_BIN:ro -v $PWD:/data ...
```

`--network host` is needed so the container can reach the tunnel port.

## clangd

`beam clangd` runs clangd on the remote host for the project you are in, with `--path-mappings` set so the local editor sees mirror paths. Use it as the clangd command in your editor's LSP settings:

```json
"command": ["beam", "clangd", "clangd", "--compile-commands-dir=build/"]
```

A `clangd.json` in the project can set the `command`, and an `image` to run it in docker.

