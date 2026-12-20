# Biff harness catalog

[catalog.json](catalog.json) is the product inventory. Schema 1 keys entries
by harness. `source` and `published_root` are repository-relative directories.
`version_source` names the authoritative file and field: project versions are
relative to the repository, npm versions to the package. Devin follows the
release tag without a separate manifest version. `host_minimum` lists required
host capabilities where no tested host version floor exists.

`profiles` points to the CLI distribution's managed resource. Only Claude
requires MCP Proxy. Devin authenticates directly on the session machine.
`required_capabilities` lists the minimum for each transport. Credentials stay
in the private daemon run directory.

`target_tier` is a goal: 1 means CLI and skills, 2 adds integrated tools and
delivery, and 3 adds native interactive controls. `verified_tier: null` means
no installed release tier has been proven. `tested_capabilities` records only
the local checks. A stub proxy verifies argument forwarding; no live host,
daemon or cross-host messaging is exercised here.

## Validate a candidate

Stage the candidate inputs, then run `uv run pytest tests/test_harness_catalog.py`.
The default test suite runs this on every main push and pull request, including
catalog-only changes. The fixture archives the Git index, runs the release and
restore scripts in a disposable repository and extracts each release directory
alone. Keep the MIT notices identical to the repository license. Changes to
package contents require matching test changes.

Pi and OpenCode have reserved paths. To enable either check, stage its npm
package and set `artifact_check` to `true`. The test runs `npm pack` offline
with scripts disabled. Include the built files, license and `package.json`.
Pi declares `pi.extensions`; OpenCode declares `./server`, `./tui` and `./rpc`
exports. Update the test if the agreed package format differs. Keep the
package lock independent and record transport requirements before publishing.

## Release and rollback

Ship the compatible daemon, CLI and profile first. Keep the Claude marketplace
on `plugin/` and the [Devin URL](https://github.com/punt-labs/biff/tree/main/devin-plugin)
on `devin-plugin/`. Verify installs and upgrades on real hosts before recording
a tier. Roll back consumers to their previous compatible tag before reverting
the daemon. Restore a managed profile with `biff proxy-profile rollback`.
Retire a legacy path only after its consumers migrate and their owners agree.
