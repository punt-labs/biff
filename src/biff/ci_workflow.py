"""CI workflow deployment for biff.

Deploys a standalone ``biff-notify.yml`` workflow that fires on
``workflow_run`` completion and posts a ``biff wall`` on failure.
No existing workflow files are touched.
"""

from __future__ import annotations

import importlib.resources
import json
import re
from pathlib import Path
from typing import Self, cast, final

import yaml

from biff._stdlib import ensure_real_dir, exists_nofollow, is_regular_file
from biff.config import find_git_root

_WORKFLOW_NAME = "biff-notify.yml"

# The notify workflow's own ``name:`` -- excluded from the watched list so it
# never triggers itself (a workflow_run on its own completion).
_NOTIFY_WORKFLOW_NAME = "Biff CI Notifications"

# The line in the bundled template that carries the watched-workflows list.
# ``NotifyWorkflow.render`` swaps it for a list parameterized to the target
# repo -- the template value is a placeholder, never deposited verbatim.
_WORKFLOWS_INDENT = "    "
_WORKFLOWS_PLACEHOLDER = f"{_WORKFLOWS_INDENT}workflows: []  # BIFF_RENDER"
_NO_WORKFLOWS = (
    f"{_WORKFLOWS_INDENT}# No sibling workflows to watch yet; "
    "re-run `biff enable --scope project --replace-workflow` after adding one.\n"
    f"{_WORKFLOWS_INDENT}workflows: []"
)
_LEGACY_NO_WORKFLOWS = (
    _NO_WORKFLOWS.replace(" --replace-workflow", ""),
    _NO_WORKFLOWS.replace(" --scope project --replace-workflow", ""),
)
_WATCHED_WORKFLOWS = re.compile(
    rb"(?m)^(?:    # No sibling workflows to watch yet; "
    rb"re-run `biff enable(?: --scope project(?: --replace-workflow)?)?` "
    rb"after adding one\.\n)?"
    rb"    workflows: \[.*\]$"
)

# The ``astral-sh/setup-uv`` step's ``uses:`` line.  Dependabot bumps the
# full-SHA pin (and its ``# vX.Y.Z`` comment) in each consumer repo, so the
# render carries the DEPLOYED line over rather than reverting the bump to the
# template's SHA.  Only a 40-hex SHA pin is treated as a Dependabot-owned pin;
# anything else in the deployed file falls back to the template's line.
_SETUP_UV_LINE = re.compile(
    r"^[ \t]*-[ \t]+uses:[ \t]+astral-sh/setup-uv@[0-9a-f]{40}\b.*$", re.MULTILINE
)

# The ``# vX.Y.Z`` version comment Dependabot writes beside the pin.  It is the
# ordering key: a deployed pin is preserved only when its version is at least
# the template's, so a genuine forward bump is kept but an *older* or broken
# deployed pin is repaired to the template on the next enable.
# Preserving every SHA unconditionally would strand a consumer on a bad pin
# biff itself distributed, defeating the template's role as the repair path.
_SETUP_UV_VERSION = re.compile(r"#\s*v(\d+)\.(\d+)\.(\d+)\b")

# GitHub Actions reads workflows with either extension.
_WORKFLOW_SUFFIXES = frozenset({".yml", ".yaml"})


def _template_content() -> str:
    """Read the bundled workflow template (with the unrendered placeholder)."""
    return (
        importlib.resources.files("biff.data")
        .joinpath(_WORKFLOW_NAME)
        .read_text(encoding="utf-8")
    )


@final
class NotifyWorkflow:
    """The per-repo render of the ``biff-notify.yml`` CI-notification workflow.

    ``workflow_run`` matches a workflow's ``name:`` field, so the trigger list
    must name the TARGET repo's own workflows -- a fixed list (the retired
    ``["Lint", "Tests", "Docs"]``) watched the wrong set in every repo but the
    one it was written for.  :meth:`render` substitutes the bundled template's
    placeholder line with the sorted, unique ``name:`` fields found in
    ``<root>/.github/workflows`` (excluding this workflow itself), so a repo
    whose workflow names change re-renders on the next ``biff enable --scope project``.
    """

    __slots__ = ("_root",)

    _root: Path

    def __new__(cls, repo_root: Path) -> Self:
        """Create a workflow manager rooted at the repository."""
        self = super().__new__(cls)
        self._root = repo_root
        return self

    def render(self) -> str:
        """Return the deposited workflow content for this repo.

        Fails loud if the bundled template and ``_WORKFLOWS_PLACEHOLDER`` have
        drifted: ``str.replace`` on a missing placeholder silently no-ops, which
        would deposit an unrendered template that watches nothing -- the exact
        defect this render exists to prevent.
        """
        template = _template_content()
        if template.count(_WORKFLOWS_PLACEHOLDER) != 1:
            raise ValueError(
                "biff-notify.yml template is missing its "
                f"{_WORKFLOWS_PLACEHOLDER!r} placeholder line; the bundled "
                "template and _WORKFLOWS_PLACEHOLDER have drifted. Refusing to "
                "deposit a workflow that would watch nothing."
            )
        rendered = template.replace(_WORKFLOWS_PLACEHOLDER, self._workflows_block())
        return self._with_deployed_setup_uv(rendered)

    def _with_deployed_setup_uv(self, rendered: str) -> str:
        """Graft the deployed ``setup-uv`` pin onto ``rendered``.

        The one line in the file another system (Dependabot) maintains.  A
        repo with no deployed file, or none carrying a SHA pin, keeps the
        template's default.  A deployed pin is preserved only when its
        ``# vX.Y.Z`` version is at least the template's: a genuine forward bump
        is kept, but an older or broken deployed pin is repaired
        to the template rather than stranded.  Everything else in the render
        stays deterministic.
        """
        # Fail loud on template drift, symmetric with the BIFF_RENDER placeholder
        # guard: if the bundled template's setup-uv line is ever edited to a form
        # the SHA regex no longer matches, a silent sub() would discard a deployed
        # pin we read and revert every consumer repo. Catch it here.
        template_match = _SETUP_UV_LINE.search(rendered)
        if template_match is None:
            msg = (
                "biff-notify.yml template has no SHA-pinned setup-uv line to "
                "graft the deployed pin onto; the bundled template drifted."
            )
            raise ValueError(msg)
        deployed = self._deployed_setup_uv_line()
        if deployed is None:
            return rendered
        if not self._deployed_pin_is_newer(deployed, template_match.group(0)):
            # Older, equal-but-stale, or unversioned deployed pin: let the
            # template repair it. (Equal SHAs are a no-op either way.)
            return rendered
        # A function replacement: the deployed line is data, not a regex template.
        return _SETUP_UV_LINE.sub(lambda _m: deployed, rendered, count=1)

    @staticmethod
    def _deployed_pin_is_newer(deployed: str, template: str) -> bool:
        """Check whether the deployed version meets or exceeds the template version.

        A deployed pin with no parseable version comment is not treated as
        newer: biff cannot prove it is a forward Dependabot bump, so the
        template (the repair path) wins.
        """
        dep = _SETUP_UV_VERSION.search(deployed)
        tmpl = _SETUP_UV_VERSION.search(template)
        if dep is None or tmpl is None:
            return False
        dep_version = tuple(int(part) for part in dep.groups())
        tmpl_version = tuple(int(part) for part in tmpl.groups())
        return dep_version >= tmpl_version

    def _deployed_setup_uv_line(self) -> str | None:
        """Return the deployed file's ``setup-uv`` line, or ``None`` if absent.

        ``None`` is the contract for "nothing to preserve" (first deploy, an
        unreadable file, or no SHA-pinned line): the template default applies.
        Never follows a symlinked ``.github``, ``.github/workflows``, or
        workflow file -- the read must stay inside the repo, matching the
        write path's guards.
        """
        github_dir = self._root / ".github"
        workflows_dir = github_dir / "workflows"
        target = workflows_dir / _WORKFLOW_NAME
        if github_dir.is_symlink() or workflows_dir.is_symlink():
            return None
        if not is_regular_file(target):
            return None
        try:
            text = target.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        match = _SETUP_UV_LINE.search(text)
        return match.group(0) if match else None

    def _workflows_block(self) -> str:
        """Render the ``workflows:`` line (with a comment when nothing to watch)."""
        names = self._watched_names()
        if not names:
            return _NO_WORKFLOWS
        # json.dumps yields a JSON array of double-quoted strings, which is a
        # valid YAML flow sequence and safely quotes names with odd characters.
        return f"{_WORKFLOWS_INDENT}workflows: {json.dumps(list(names))}"

    def _watched_names(self) -> tuple[str, ...]:
        """Sorted, unique workflow ``name:`` fields, minus the notify workflow."""
        github_dir = self._root / ".github"
        workflows_dir = github_dir / "workflows"
        # Self-guard against a symlinked directory component so render() is safe
        # regardless of caller: deploy_ci_workflow runs ensure_real_dir first,
        # but check_ci_workflow renders with no such guard. A symlinked .github
        # or .github/workflows would let the scan read name: values from OUTSIDE
        # the repo. Refuse to traverse: an empty list makes check report
        # not-current, and the next deploy's ensure_real_dir replaces the
        # symlink and renders correctly. (root is the trusted base, matching
        # ensure_real_dir's contract -- don't inspect above .github.)
        if github_dir.is_symlink() or workflows_dir.is_symlink():
            return ()
        names: set[str] = set()
        for path in workflows_dir.glob("*"):
            # Regular files only: a symlinked workflow is not ours -- never
            # follow it to read (and parse) an arbitrary target, matching the
            # write path's ensure_real_dir / is_regular_file discipline.
            if (
                path.name == _WORKFLOW_NAME
                or path.suffix not in _WORKFLOW_SUFFIXES
                or not is_regular_file(path)
            ):
                continue
            name = self._workflow_name(path)
            if name is not None and name != _NOTIFY_WORKFLOW_NAME:
                names.add(name)
        return tuple(sorted(names))

    def _workflow_name(self, path: Path) -> str | None:
        """Return a workflow file's top-level ``name:`` field, or ``None``.

        ``None`` is the documented contract for "no watchable name": a
        malformed or nameless workflow is skipped rather than aborting the whole
        render, since this reads arbitrary committed files in the target repo.
        """
        try:
            raw: object = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            return None
        if isinstance(raw, dict):
            name = cast("dict[str, object]", raw).get("name")
            if isinstance(name, str):
                return name
        return None


def check_workflow_destination(root: Path, *, replace: bool) -> None:
    """Refuse an occupied workflow that differs from biff's current render."""
    target = root / ".github" / "workflows" / _WORKFLOW_NAME
    if not exists_nofollow(target) or replace:
        return
    if check_ci_workflow(root):
        return
    msg = f"Preserving existing {target}. Use --replace-workflow to replace it."
    raise ValueError(msg)


def deploy_ci_workflow(repo_root: Path | None = None) -> bool:
    """Deploy biff-notify.yml to ``.github/workflows/``.

    Returns ``True`` if the file was created or updated, ``False`` if it was
    already current (a no-op).  Raises ``ValueError`` when no usable repo root
    can be determined -- a real failure, distinct from the ``False`` no-op, so
    callers (e.g. ``enable``) can fail safe on it rather than mistaking it for
    "already deployed".
    """
    root = repo_root or find_git_root()
    if root is None or not root.is_dir():
        raise ValueError(
            "cannot deploy the CI workflow: no usable repo root "
            f"(got {root!r}); run inside a git repository."
        )

    workflows_dir = root / ".github" / "workflows"
    # Parent-dir symlink guard: a committed symlinked `.github` (or
    # `.github/workflows`) would let `mkdir -p` + the write escape the repo.
    # ensure_real_dir validates every component below `root` and replaces any
    # symlinked one with a real directory, so the write stays inside the repo.
    ensure_real_dir(root, workflows_dir)

    target = workflows_dir / _WORKFLOW_NAME
    # Rendered against THIS repo's workflow names (see NotifyWorkflow): a repo
    # whose names changed re-renders on the next enable rather than keeping a
    # stale watched list.  ensure_real_dir ran first, so the workflows dir the
    # render scans exists (empty -> empty watched list).
    rendered = NotifyWorkflow(root).render()

    # Symlink guard (mirrors write_enabled_marker): an untrusted checkout could
    # commit biff-notify.yml as a symlink; replace it with a real file rather
    # than following it and clobbering the link's target. Done before the
    # freshness read so a symlink is never left in place as "up to date".
    if target.is_symlink():
        target.unlink()

    if is_regular_file(target) and target.read_text(encoding="utf-8") == rendered:
        return False  # Already up to date

    target.write_text(rendered, encoding="utf-8")
    return True


def remove_ci_workflow(repo_root: Path | None = None) -> bool:
    """Remove biff-notify.yml from ``.github/workflows/``.

    Returns ``True`` if the file was removed.
    """
    root = repo_root or find_git_root()
    if root is None:
        return False

    target = root / ".github" / "workflows" / _WORKFLOW_NAME
    # Regular file OR symlink → remove it. unlink() removes a symlink without
    # following it, so a committed symlinked workflow is cleaned up rather than
    # its target being touched. Anything else at the path (absent, or a
    # directory we don't own) → nothing of ours to remove; leave it, report
    # False, and never misreport a directory as removed.
    if target.is_symlink() or is_regular_file(target):
        target.unlink()
        return True
    return False


def check_ci_workflow(
    repo_root: Path | None = None, *, allow_stale_triggers: bool = False
) -> bool:
    """Check if biff-notify.yml exists and is current.

    Returns ``True`` when the deployed file matches the render for THIS repo --
    so a repo whose workflow names changed reports not-current and re-renders
    on the next ``deploy_ci_workflow``.
    """
    root = repo_root or find_git_root()
    if root is None:
        return False

    target = root / ".github" / "workflows" / _WORKFLOW_NAME
    # Regular file only: a symlinked (or otherwise non-regular) workflow path is
    # not ours — don't follow it to read an arbitrary target; report not-current.
    if target.parent.is_symlink() or target.parent.parent.is_symlink():
        return False
    if not is_regular_file(target):
        return False

    deployed = target.read_bytes().replace(b"\r\n", b"\n")
    for legacy in _LEGACY_NO_WORKFLOWS:
        deployed = deployed.replace(legacy.encode(), _NO_WORKFLOWS.encode(), 1)
    rendered = NotifyWorkflow(root).render().encode()
    if allow_stale_triggers:
        deployed = _WATCHED_WORKFLOWS.sub(b"", deployed, count=1)
        rendered = _WATCHED_WORKFLOWS.sub(b"", rendered, count=1)
    return deployed == rendered
