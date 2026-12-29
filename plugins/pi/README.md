# Biff for Pi

Use Pi 1.9.0, Node 22.19+ and Biff on PATH. The release installer includes
Pi when detected. For Pi alone, use `biff install --plugins pi`.
For local development, install the extracted package with `pi install /absolute/path/to/package`.
Use `-l` for project scope. Run `biff doctor` to check the daemon.

Run `/biff:connect` once per Pi session and working directory. Pi remembers
the choice under `~/.punt-labs/biff/pi/` across reloads, restarts and package
upgrades. Resume the same Pi session to reconnect. A new session starts off;
`--no-session` cannot resume a prior session after exit.

Register `pi` as an agent in the checkout. The plugin runs as `pi`, never as
its human manager. Use a matching CLI and daemon with support for
`biff session allocate`. Connecting
leaves the repository's default CLI session alone. Normal Pi shutdown ends the Biff
session and keeps your preference. `/biff:disconnect` saves off and stops
retries before attempting cleanup. If cleanup fails, inspect `biff session ls`.

Pi runs the CLI on demand. Startup and failed commands trigger connection
retries after 1, 2, 4, 8, 16, 32 and then 60 seconds until success or off.
While connected, Pi keeps `biff watch` attached and checks mail every 15 seconds. `/biff:status` reports
off, reconnecting or connected.
`/biff:retry` requests immediate recovery while on. Pi never replays mail,
reads or plan changes. Check delivery before resending after a timeout.

With punt-panel installed, the panel can ask for a mailbox refresh. Biff
uses `status` and `who` for the connected session, without opening a second
session or marking mail read. Only the session identity, repository, unread
count, messaging setting, and online session count with its observation time
go to the local panel. If the mailbox cannot be verified, the panel gets an
unavailable response, never a guessed count.

Biff assigns the next free address, such as `pi:tty1`. Before asking for a
session, Pi saves a private allocation key. If the reply is lost, it retries
with that key so the daemon can return the same session, even after a rename.
Pi never adopts or ends a session based on its public terminal name.

- `/biff:status` shows your address and unread count. `/biff:who` lists peers.
- `/biff:plan TEXT` updates your plan. `/biff:write kai:tty2 TEXT` sends mail.
- `/biff:read` displays mail and marks it read.
- `/biff:finger USER` checks a teammate. `/biff:last [USER] [COUNT]` shows
  login history. Quote a numeric user, for example `/biff:last "123"`.
- `/biff:mesg y` accepts messages and `/biff:mesg n` blocks them.
- `/biff:tty NAME` renames this terminal without changing its session ID.
- `/biff:wall` reads broadcasts. `/biff:wall "Meet in 2h" 30m` posts one for
  30 minutes. `/biff:wall clear` clears the wall.

- `/biff:talk USER:TTY [OPENING]` invites or accepts a conversation on NATS.
  `/biff:talk-read` checks for invitations and replies, `/biff:talk-send TEXT`
  sends to your active partner, and `/biff:talk-end` hangs up or withdraws.
- `/biff:timestamps on` or `/biff:timestamps off` controls local display times
  for subsequent talk reads. It does not affect the sidebar.
- `/biff:wake` toggles automatic turns. `/biff:wake-on` and `/biff:wake-off`
  set the choice for this Pi conversation. Wake starts off. New mail while
  enabled can start a billed turn. The notice does not contain message text.

Only the user controls the connection. Once connected, Pi exposes `biff_who`,
`biff_status`, `biff_finger`, `biff_last`, `biff_read`, `biff_write`,
`biff_plan`, `biff_wall`, `biff_mesg`, `biff_tty`, `biff_talk_start`,
`biff_talk_read`, `biff_talk_send`, `biff_talk_end` and `biff_timestamps`
to the model. Reading mail
marks it read. Panel refreshes never read mail. Installation never enables a
checkout.

Pi uses native commands and tools with optional inbox wake (DES-160).
Background `status --passive` and `who --passive` polls leave idle time and
mail routing unchanged. The local relay smoke test exercises addressed mail
and checks that shutdown ends only Pi's session. The missing CLI diagnostic
is covered by a separate test.
Cross-harness delivery and published release tiers remain unverified.

## Finding the CLI

Pi uses absolute `PATH` entries owned by you or root. It skips shared
writable directories and executables. Group write is allowed for files and
directories you own when local account records show a private, same-name
primary group. This includes private Linuxbrew and `~/.local/bin` installs.

On macOS a Homebrew directory writable by the shared `admin` group is
excluded, including from the search path inherited by Biff. Put a private
bin directory on `PATH` with links to the trusted, non-writable executables
for Biff and any required helpers such as `gh`, `git` and `ethos`. Do not
change permissions on a shared installation.

## Session ownership

The extension records the daemon-issued ID and the Pi process ID separately
from your on/off choice. After a crash it checks that the owner process has
exited and that the stored ID belongs to `pi` before ending the abandoned
session and creating a new one. An active or reused process ID blocks takeover.
If Pi crashed before saving the confirmed ID, it reuses the pending key.
Pi passes the daemon-issued ID to each Biff operation. If an idle session
still holds the name, Pi checks that same ID with `status` to reactivate it.
Replaying a command after a lost reply could send mail twice or hide mail
already marked read. Only the connection is retried.
Pi never saves and restores a CLI default: that could overwrite a later
choice made in another terminal.

Run `make check-plugin-pi` from the Biff repository, then `npm run smoke`
from this package. The smoke test requires Pi,
Biff, Git and tar. It installs into a temporary home and uses a local daemon.
