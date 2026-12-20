# Biff for OpenCode V2

Use `/biff` inside an existing session to exchange mail through the Biff CLI
on the OpenCode server. This package targets OpenCode 2.6.4 and Biff 1.28.1.
It requires a trusted, single-user server, `biff` on its PATH, and `biffd`.
Use a checkout where you have already enabled Biff. The plugin leaves
activation, permissions and MCP configuration unchanged.

## Install from a local package

Run `npm ci`, then `npm pack`. In an empty install directory run
`npm install /absolute/path/punt-labs-biff-opencode-1.28.1.tgz`.
Append the absolute path of `node_modules/@punt-labs/biff-opencode` there to
`plugins` in your OpenCode `opencode.json` or `opencode.jsonc`. One entry
loads both parts. Keep your other entries. Remove that entry to uninstall.
The package also exports its typed RPC contract at `./rpc`.

## Send and receive

1. Run `/biff connect` and confirm. Each top-level session gets a separate
   daemon-issued ID. Creating a mailbox changes this checkout's default Biff
   CLI session. Keep using `biff --session ID` for other shell sessions.
2. `/biff status` shows your user, terminal name and unread count.
   `/biff who` lists teammates. Use a full address such as `kai:tty2`.
3. `/biff write` prompts for the address and message. Check the destination
   before confirming. On uncertain delivery, check with the recipient before
   sending again. The Biff CLI takes the message as a process argument.
4. `/biff read` asks before marking all mail read. The CLI acknowledges mail
   before the terminal displays it. Large results may exceed the dialog.
5. `/biff detach` ends the session and moves unread mail to your user mailbox.
   Detach before deleting an OpenCode session. Closing a tab keeps the binding.

OpenCode evaluates the `biff` action for each request. Resources are the verb
or `write user:tty`. Use only trusted clients on a private server. OpenCode
2.6.4 supplies no caller identity in the RPC handler. On first connection the
terminal saves a random credential in its plugin storage. The server stores
its digest with the Biff session ID. A session ID alone cannot reopen mail.
Other profiles cannot reuse the binding. Protect local OpenCode data and use
an encrypted connection for remote access. An authorized client can claim an
unbound session, so this package is unsuitable for multi-user servers.
No agent tools, model turns, MCP transport, proxy or automatic replies are used.

If access is denied, check the session, permission rules and checkout markers.
Run `biff doctor` and `biff session ls` on the server to diagnose failures.
An expired or externally ended binding fails closed. After an interrupted
creation, check `biff session ls` for an orphan before creating another.
End it with `biff session end NAME` if needed. Use a new OpenCode
session to reconnect. To restore a previous shell default use
`biff session use NAME`.

## Evidence and limits

Release target: Tier 3 (full native). This local artifact provides manual
mail and presence. Release tier remains unverified pending the installed
cross-harness checks. No push, idle wake, automatic deletion cleanup, plan,
talk, wall, live footer or panel. Use `/biff status` to check for arrivals.

With Node 22.23 or newer, `npm run check` checks types and `npm test` runs
unit tests. `npm run test:installed` packs and installs in a temporary home,
starts isolated `opencode serve` and `biffd` processes, then checks activation,
permission prompts, two mailboxes, delivery, detach and session execution.
It requires Git, npm registry access and the host binaries on PATH.
Set `BIFF_TEST_TUI=1` to exercise `/biff` in a private tmux terminal too.

## Dependency advisory

`npm audit --omit=dev` flags `tar` 7.5.24 as high severity, including
[GHSA-9239-v992-p74f](https://github.com/advisories/GHSA-9239-v992-p74f).
The combined advisory range extends through 8.0.1. `npm ls tar --omit=dev`
shows `@opencode/util` pulling it through `pacote` and `node-gyp`.
The npm manifests for OpenCode SDK 2.6.4, 2.6.5 and 2.6.6 all pin `pacote`
21.5.1 through the matching `@opencode/util`. Its `tar` range is `^7.4.3`.
No supported update in those releases clears the advisory. Recheck when the
SDK supports a patched version. The package uses no dependency overrides.
