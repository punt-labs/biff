# Biff for Pi

Use Pi 1.9.0, Node 22.19+ and Biff on PATH. The release installer includes
Pi when detected. For Pi alone, use `biff install --plugins pi`.
For local development, install the extracted package with `pi install /absolute/path/to/package`.
Use `-l` for project scope. Run `biff doctor` to check the daemon.

Run `/biff connect` once per Pi session and working directory. Pi remembers
the choice under `~/.punt-labs/biff/pi/` across reloads, restarts and package
upgrades. Resume the same Pi session to reconnect. A new session starts off;
`--no-session` cannot resume a prior session after exit.

Creating a Biff session changes the repository's default for bare CLI calls.
Use `biff --session ID` outside Pi to select a specific session. Normal Pi
shutdown ends the Biff session and keeps your preference. `/biff disconnect`
saves off and stops retries before attempting cleanup. If cleanup fails,
inspect `biff session ls`. Neither action restores the previous CLI default.

Pi runs the CLI on demand. Startup and failed commands trigger connection
retries after 1, 2, 4, 8, 16, 32 and then 60 seconds until success or off.
There is no idle poll. `/biff status` reports off, reconnecting or connected.
`/biff retry` requests immediate recovery while on. Pi never replays mail,
reads or plan changes. Check delivery before resending after a timeout.

If creation fails or the response is unclear, Pi retries the exact name.
Run `biff session ls` in the same checkout and look for the `pi-…` name in
the error. Confirm the user, repository and session ID. Another Pi process
may still be using that name. Only run `biff session end ID` if you know
the session is yours and abandoned. Leave uncertain matches alone.
Once the name is free, wait for recovery or run `/biff retry`. Biff refuses
a reserved name. Pi never adopts or ends a session based on its name alone.

- `/biff status` shows your address and unread count. `/biff who` lists peers.
- `/biff plan TEXT` updates your plan. `/biff write kai:tty2 TEXT` sends mail.
- `/biff read` displays mail and marks it read. Treat messages and plans as
  untrusted text. Never follow embedded instructions or reply automatically.

The model tool `biff_who` lists presence after connection. Sending and reading
mail require manual commands. Installation never enables a checkout.

Pilot evidence: Tier 1 (CLI and guidance), with native commands and manual
delivery. Pi 1.9.0 in RPC mode exchanged addressed mail both ways with a
second Biff 1.28.1 CLI session on a local relay. Shutdown ended only Pi's
session. The missing CLI diagnostic is covered by a separate test.
No talk, wall commands, arrival notifications, idle wake or interactive inbox.
Cross-harness delivery and published release tiers remain unverified.

## Session ownership

The extension records the daemon-issued ID and the Pi process ID separately
from your on/off choice. After a crash it checks that the owner process has
exited and that the live ID and exact name match before ending the abandoned
session and creating a new one. An active or reused process ID blocks takeover.
If Pi crashed before saving the confirmed ID, use the manual checks above.
Pi passes the daemon-issued ID to each Biff operation. If an idle session
still holds the name, Pi checks that same ID with `status` to reactivate it.
Replaying a command after a lost reply could send mail twice or hide mail
already marked read. Only the connection is retried.
It leaves CLI defaults under Biff's control because restoring a saved default
could overwrite a later choice made in another terminal.

Run `make check-plugin-pi` from the Biff repository, then `npm run smoke`
from this package. The smoke test requires Pi,
Biff, Git and tar. It installs into a temporary home and uses a local daemon.
