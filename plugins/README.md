# Biff harness catalog

[catalog.json](catalog.json) is the product inventory. Schema 1 keys entries
by harness. `source` and `published_root` are repository-relative directories.
`version_source` names the authoritative file and field: project versions are
relative to the repository, npm versions to the package. The Devin manifest
records the project version, not a source revision. `host_minimum` lists required
host capabilities. `host_target` identifies the native SDK version and
`node_minimum` the Node version used as the lower bound for that package.

`profiles` points to each distribution's profile. Claude and Devin require
MCP Proxy 0.7.0 or later, with separate `biff` and `devin` profiles.
Devin's `optional_runtimes` lists the Node baseline and flag for experimental
wake only. `synthetic-wake` means a test supplied the count, not that mail
woke a session. The v1.29.0 tag contains no watcher.
`required_capabilities` lists the minimum for each transport. `auth` describes
daemon authentication. [Pi](pi/README.md) delegates it to the native CLI.
[OpenCode](opencode/README.md) registers an MCP server for agent tools and
routes each call by the OpenCode session supplied by the host. Its native
plugin authenticates to the daemon, subscribes to notices and serves terminal
actions. Pairing binds one terminal profile to that agent mailbox. Use a
trusted single-user server.

`target_tier` is a goal: 1 means CLI and skills, 2 adds integrated tools and
delivery, and 3 adds native interactive controls. `verified_tier: null` means
no installed release tier has been proven. `tested_capabilities` records only
the local checks. A stub proxy verifies argument forwarding; no live host,
daemon or cross-host messaging is exercised here.

## Edit a host adapter

Edit [Devin](devin/), [OpenCode](opencode/) or [Pi](pi/) here. Claude Code
continues to use [plugin/](../plugin/) for development and installation.

Devin installs `punt-labs/biff#devin-plugin`. Its upgrade check recognizes
that exact source. Keep `devin-plugin/` as a self-contained distribution.
Edit only `plugins/devin/`, including its hidden manifests. From the repository
root, stage your source changes and generate the distribution:

```sh
git add plugins/devin
make sync-devin
make check-devin
```

The sync command applies the staged changes to the distribution and stages
the result. Commit both directories together. `make lint` and release
preparation compare their Git trees, including hidden files and executable
bits. Release preparation stamps both manifests with the project version.

## Validate a candidate

Stage the candidate inputs, then run `uv run pytest tests/test_harness_catalog.py`.
The default test suite runs this on every main push and pull request, including
catalog-only changes. The fixture archives the Git index, runs the release and
restore scripts in a disposable repository and extracts each release directory
alone. Keep the MIT notices identical to the repository license. Changes to
package contents require matching test changes.

The test runs `npm pack` offline with scripts disabled from each clean source
archive. It checks the packed files, imports, license, manifest and versions
without installing dependencies. Pi declares `pi.extensions`; OpenCode exports
the server at `.`, the terminal plugin at `./tui` and the contract at `./rpc`.
CI runs `npm ci --ignore-scripts`, `npm run check --if-present` and `npm test`
in each package separately on Node 22.23.2. Installed-host tests remain manual.

## Release and rollback

`punt release run` bumps `pyproject.toml` in phase 2. During phase 4,
`scripts/release-plugin.sh` copies that version to the Devin manifest,
both npm manifests and
both root version fields in each independent lockfile. It commits these with
the Claude production manifest. Restoring development commands keeps those
versions. This step never publishes to npm.

For a local candidate, compare the source and version in `devin plugins list`
with the extracted archive. After `devin plugins update biff`, compare the
installed directory against the trusted extraction with `diff -qr`. A version
alone cannot distinguish stale scripts from the tagged files. If the source
differs, inspect `devin plugins info biff` before changing the registration.
Check `biff doctor` for a daemon version mismatch.

Ship the compatible daemon, CLI and profile first. Keep the Claude marketplace
on `plugin/` and the [Devin URL](https://github.com/punt-labs/biff/tree/main/devin-plugin)
on `devin-plugin/`. Verify installs and upgrades on real hosts before recording
a tier. Roll back consumers to their previous compatible tag before reverting
the daemon. Restore a managed profile with `biff proxy-profile rollback`.
Retire a legacy path only after its consumers migrate and their owners agree.
