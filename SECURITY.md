# Security

Report security problems privately using [GitHub's vulnerability reporting form](https://github.com/khajiev13/terminal-copy/security/advisories/new). Include the affected version and what you observed. Keep publisher keys, service credentials and student information out of reports.

## What to share with your class

- Every snippet is readable without signing in. Anyone who knows or guesses the username and snippet ID can fetch the text. Publish material suitable for public distribution.
- Usernames are first-come. Share your exact pull command with students. The owner can change what a command retrieves at any time.
- `pulltext` writes text to the desktop clipboard. Paste into an editor and read it before running any commands it contains.
- The publishing key controls updates to all snippets under your username. Keep a private backup if you need to retain access. There is no self-service recovery, rotation, expiration or deletion.

## Hosting

The server verifies ownership on every write to a claimed username and stores a digest of the key. Clients require HTTPS for remote service URLs. The local Compose override allows loopback HTTP for development.

The standard deployment puts MongoDB on an internal Docker network and publishes no database port. Database access relies on network isolation. A service attached to that network can read or modify the database without a password. Restrict access to the host, storage network and backups.

The default limits are 256 KiB per snippet, 16 MiB per publisher document, 64 MiB of publisher documents in total and 120 write attempts per minute across the service. All users share the last two limits, so one user can prevent others from publishing. The application has no per-reader throttle.
