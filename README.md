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

## Check how often a snippet was pulled

On the computer you used to publish the snippet, run this with Terminal Copy 0.1.2 or newer. Only the publisher can see the total, using the saved key.

```sh
pushtext --stats selection_sort
```

Each `username/id` has its own total, which carries over when you replace the text. Counting starts when the server starts tracking. Each download it serves to `pulltext` 0.1.1 or newer counts once, including repeat pulls and downloads followed by a clipboard error. The counter stores no student identifiers.

To upgrade with Homebrew, run `brew update` followed by `brew upgrade khajiev13/tap/terminal-copy`. For an existing pipx install, use the new wheel URL. Both upgrades keep your saved publisher key.

```sh
pipx install --force https://terminal-copy.labtutor.app/releases/terminal_copy-0.1.2-py3-none-any.whl
```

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
