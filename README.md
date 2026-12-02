# Terminal Copy

Share a source file during class. A teacher runs `pushtext` from the folder containing the file. A student runs `pulltext` to copy the latest version to their desktop clipboard. Anyone can publish or pull without an invitation.

## Try it

On macOS or Linux with Homebrew, install the commands and copy a working example.

```sh
brew install khajiev13/tap/terminal-copy
pulltext classroom-demo/selection_sort
```

Paste into your editor to see the code. Windows, macOS and Linux also have a Python installer and a Docker client. [Installation instructions](https://terminal-copy.labtutor.app/)

To publish your own file, run this in the directory containing `selection.c`.

```sh
pushtext selection_sort selection.c
```

The first push asks for a username and saves a private publishing key on your computer. If someone has claimed the name, the command asks for another. Share the pull command it prints, such as `pulltext khajiev13/selection_sort`. Pushing the same ID again replaces the text at that address.

Every published snippet is public. Use this for material you would share openly, and review copied code in an editor before running it. [Security policy](SECURITY.md)

## Run your own server

From a clone of this repository, start Flask and MongoDB with Docker Compose.

```sh
docker compose -f compose.yaml -f deploy/compose.local.yaml up -d --build --wait
```

Open the [local service](http://127.0.0.1:8000/) or its [readiness check](http://127.0.0.1:8000/healthz). The database persists in a Docker volume. The desktop CLI defaults to the public classroom service. To use your own server from a POSIX shell, give it a separate local identity directory.

```sh
export TERMINAL_COPY_SERVER=http://127.0.0.1:8000
export TERMINAL_COPY_CONFIG_DIR="$HOME/.config/terminal-copy-local"
```

In PowerShell, set the same variables for your session.

```powershell
$env:TERMINAL_COPY_SERVER = "http://127.0.0.1:8000"
$env:TERMINAL_COPY_CONFIG_DIR = Join-Path $env:LOCALAPPDATA "terminal-copy-local"
```

Run `python3 tests/docker_check.py` on a Docker host with Python 3.10 or later for an isolated end-to-end check. It publishes and downloads a snippet, checks ownership, recreates the containers, and compares the downloadable release files with their recorded hashes. [Deployment guide](deploy/operations.html)

![A publisher sends source through the Flask API to MongoDB. A student's pull copies the stored text to their desktop clipboard.](docs/superpowers/specs/classroom-text-sharing-architecture.png)

## License

The project source is available under the [MIT license](LICENSE). People who upload snippets retain their rights to the material they share.
