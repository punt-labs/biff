"""Vox integration — optional voice synthesis for biff events.

Biff discovers vox at L0 (sentinel) and L1 (binary). When present,
biff can fire-and-forget voice synthesis for high-signal events like
wall broadcasts. When absent, biff works identically — text only.

Vox has no knowledge of biff. The dependency arrow is unidirectional:
biff → vox (consumer → building block).
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
from contextlib import suppress
from pathlib import Path

logger = logging.getLogger(__name__)

_UNCHECKED = object()
_vox_binary: str | object | None = _UNCHECKED
_vox_once_supported: bool | object = _UNCHECKED


def has_vox(repo_root: Path | None = None) -> bool:
    """L0: Check whether vox is configured in this repo."""
    root = repo_root or Path.cwd()
    return (root / ".punt-labs" / "vox" / "vox.md").is_file()


def vox_binary() -> str | None:
    """L1: Discover vox binary on PATH. Lazy, cached for session."""
    global _vox_binary
    if _vox_binary is _UNCHECKED:
        _vox_binary = shutil.which("vox")
        if _vox_binary is None:
            logger.debug("vox binary not found on PATH")
    if _vox_binary is _UNCHECKED:
        return None  # unreachable, satisfies type checker
    return _vox_binary  # type: ignore[return-value]


def _probe_once_support(binary: str) -> bool:
    """Feature-detect whether ``vox unmute`` accepts ``--once``.

    Cached per session. Binaries without ``--once <seconds>`` support reject the flag
    with ``No such option: --once`` and exit non-zero. Since
    ``speak_fire_and_forget`` does not inspect returncode, passing the
    flag unconditionally would turn audio off entirely on old vox. Probe
    once, cache the answer, and degrade gracefully.
    """
    global _vox_once_supported
    if _vox_once_supported is _UNCHECKED:
        try:
            # binary is the absolute path from shutil.which("vox"); argv is
            # a fixed literal list; no shell involved. Safe by construction.
            result = subprocess.run(  # noqa: S603
                [binary, "unmute", "--help"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            _vox_once_supported = "--once" in result.stdout
        except (OSError, subprocess.SubprocessError):
            logger.debug("vox unmute --help probe failed", exc_info=True)
            _vox_once_supported = False
    return bool(_vox_once_supported)


# ── Emoticon-to-vibe mapping ───────────────────────────────────────

_EMOTICON_VIBES: tuple[tuple[str, str], ...] = (
    (";-)", "[playful] [warm]"),
    (";)", "[playful] [warm]"),
    (":D", "[excited] [cheerful]"),
    (":-D", "[excited] [cheerful]"),
    (":)", "[warm] [friendly]"),
    (":-)", "[warm] [friendly]"),
    (":(", "[sad] [empathetic]"),
    (":-(", "[sad] [empathetic]"),
    (">:(", "[frustrated] [intense]"),
    (":P", "[playful] [cheeky]"),
    (":-P", "[playful] [cheeky]"),
    ("<3", "[warm] [affectionate]"),
    ("!!", "[urgent] [intense]"),
    ("??", "[curious] [confused]"),
)

WALL_DEFAULT_VIBES = "[alert] [serious]"

# Wall broadcasts fan out to N Claude Code sessions in the same repo and
# each session spawns ``vox unmute`` with identical text. Without dedup,
# the user hears the same sentence N times. ``vox unmute --once <seconds>``
# asks voxd to skip the play if the same text
# was spoken within the window. 600 s (10 min) is short enough that a
# deliberately *repeated* wall (same text, re-posted later) plays again,
# and long enough to absorb the full fan-out plus any stragglers from a
# session that reconnects mid-broadcast. The default wall TTL is 1 h, so
# the dedup window is strictly shorter — dedup cannot suppress a later
# repost even while the original wall is still active.
WALL_DEDUP_SECONDS = 600


def vibes_from_text(text: str) -> str:
    """Extract vibe tags from emoticons in *text*.

    Scans for text emoticons (e.g. ``;-)``, ``:D``, ``:(`` ) and
    returns the vibe tags for the first match. Returns
    :data:`WALL_DEFAULT_VIBES` when no emoticon matches.
    """
    for emoticon, vibes in _EMOTICON_VIBES:
        if emoticon in text:
            return vibes
    return WALL_DEFAULT_VIBES


# ── Background task bookkeeping ───────────────────────────────────

# Background tasks must be stored to prevent GC from cancelling them.
_background_tasks: set[asyncio.Task[None]] = set()

# Track spawned processes so we can kill+wait during shutdown.
_spawned_procs: set[asyncio.subprocess.Process] = set()
_creating: set[asyncio.Task[asyncio.subprocess.Process]] = set()
_abandoned: set[asyncio.Task[asyncio.subprocess.Process]] = set()
_drain_lock = asyncio.Lock()
_draining = False
_SHUTDOWN_TIMEOUT = 3.0


async def _stop_process(proc: asyncio.subprocess.Process) -> None:
    """Terminate, escalate to kill, and reap with bounded waits."""
    if proc.returncode is None:
        with suppress(ProcessLookupError):
            proc.terminate()
    try:
        await asyncio.wait_for(proc.wait(), timeout=_SHUTDOWN_TIMEOUT)
    except TimeoutError:
        with suppress(ProcessLookupError):
            proc.kill()
        await asyncio.wait_for(proc.wait(), timeout=_SHUTDOWN_TIMEOUT)
    _spawned_procs.discard(proc)


async def _join_creations() -> None:
    """Adopt completed results; report and retain unfinished creations."""
    failure: BaseException | None = None
    for creation in tuple(_creating):
        if not creation.done():
            creation.cancel()
            _, pending = await asyncio.wait([creation], timeout=_SHUTDOWN_TIMEOUT)
            if pending:
                _abandoned.add(creation)
                failure = failure or TimeoutError("Vox process creation still pending")
                continue
        try:
            if not creation.cancelled():
                _spawned_procs.add(creation.result())
        except OSError:
            logger.warning("Vox process creation failed during drain", exc_info=True)
        finally:
            _creating.discard(creation)
    if failure is not None:
        raise failure


def _creation_done(creation: asyncio.Task[asyncio.subprocess.Process]) -> None:
    """Schedule late-result cleanup while the event loop remains alive.

    A failed bounded drain does not guarantee completed reaping across loop
    closure: the callback and its cleanup task still need time on a live loop.
    """
    _creating.discard(creation)
    abandoned = creation in _abandoned
    _abandoned.discard(creation)
    if creation.cancelled():
        return
    try:
        proc = creation.result()
    except OSError:
        logger.debug("Vox creation failed", exc_info=True)
        return
    _spawned_procs.add(proc)
    if abandoned:
        # No second drain is needed, but completion requires a live loop.
        task = asyncio.create_task(_stop_process(proc))
        _background_tasks.add(task)
        task.add_done_callback(_background_tasks.discard)


async def drain_background_tasks() -> None:
    """Serialize drains so one cannot cancel another's child-reaping task."""
    async with _drain_lock:
        await _drain()


async def _drain() -> None:
    """Kill spawned vox processes and await their background tasks.

    Does not wait for speech to finish: it cancels the speech tasks and stops
    the children.  Every failure is logged; the first is then raised.

    Called during server shutdown to ensure asyncio's child watcher
    deregisters all PIDs before the event loop closes.  Without this,
    SIGCHLD fires ``_do_waitpid`` on a closed loop, producing logging
    errors on Python 3.13+.
    """
    global _draining
    _draining = True
    try:
        # Cancel pending creation as well as process waiters. _spawn's finally
        # owns any child returned during this race and joins its termination.
        tasks = set(_background_tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=3 * _SHUTDOWN_TIMEOUT)
            failures: list[BaseException | None] = [
                task.exception()
                for task in tasks
                if task.done() and not task.cancelled()
            ]
            if pending:
                failures.append(TimeoutError("Vox spawn tasks did not stop"))
        else:
            failures = []
        creation_results = await asyncio.gather(
            _join_creations(), return_exceptions=True
        )
        failures.extend(
            result for result in creation_results if isinstance(result, BaseException)
        )
        # Inspect AFTER the join: failed waiters retain their actual children.
        results = await asyncio.gather(
            *(_stop_process(proc) for proc in tuple(_spawned_procs)),
            return_exceptions=True,
        )
        failures.extend(
            result for result in results if isinstance(result, BaseException)
        )
        _raise_first(failures)
    finally:
        _draining = bool(_creating or _spawned_procs or _background_tasks)


def _raise_first(failures: list[BaseException | None]) -> None:
    """Log every failure, then raise the first: only one can propagate."""
    raised = [failure for failure in failures if failure is not None]
    for failure in raised:
        logger.warning("vox drain failed: %r", failure, exc_info=failure)
    if raised:
        raise raised[0]


async def _spawn(args: list[str]) -> None:
    """Own creation and child termination across cancellation races."""
    proc: asyncio.subprocess.Process | None = None
    try:
        creation = asyncio.create_task(
            asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
        )
        _creating.add(creation)
        creation.add_done_callback(_creation_done)
        try:
            proc = await asyncio.wait_for(
                asyncio.shield(creation), timeout=_SHUTDOWN_TIMEOUT
            )
        except (asyncio.CancelledError, TimeoutError):
            creation.cancel()
            _, pending = await asyncio.wait([creation], timeout=_SHUTDOWN_TIMEOUT)
            if pending:
                _abandoned.add(creation)
                raise TimeoutError("Vox process creation did not stop") from None
            if not creation.cancelled():
                proc = creation.result()
                _spawned_procs.add(proc)
            _creating.discard(creation)
            raise
        _creating.discard(creation)
        if proc is None:
            raise RuntimeError("Vox creation returned no process")
        logger.debug("vox speak spawned (pid=%s)", proc.pid)
        _spawned_procs.add(proc)
        if not _draining:
            await proc.wait()
            _spawned_procs.discard(proc)
    except OSError:
        logger.debug("Failed to spawn vox speak", exc_info=True)
    finally:
        if proc is not None and proc in _spawned_procs:
            await _stop_process(proc)


def speak_fire_and_forget(
    text: str,
    *,
    vibe_tags: str = "",
) -> None:
    """Synthesize speech via vox subprocess, non-blocking.

    Spawns ``vox unmute`` as a detached subprocess using
    ``asyncio.create_subprocess_exec`` (no shell interpolation).
    Does not wait for completion, does not capture output. If vox
    is absent or the subprocess fails, the error is logged and
    swallowed.

    Vibe tags are appended inline to the text (e.g. ``"hello
    [friendly]"``). ElevenLabs resolves inline tags as expressive
    cues without needing a separate ``vox vibe`` call.
    """
    if _draining:
        return
    binary = vox_binary()
    if binary is None:
        return

    utterance = f"{text} {vibe_tags}".strip() if vibe_tags else text
    # --once <seconds> deduplicates fan-out spam at voxd. The only caller
    # is ``VoxWallVoice`` in ``integration/wall_voice.py`` (talk/write skip
    # vox), so the gate is structural — no need to branch on call site.
    # The flag is only appended when the installed vox binary supports
    # it: old binaries would reject --once with a non-zero exit and
    # silently produce no audio, since we don't inspect returncode.
    args = [binary, "unmute"]
    if _probe_once_support(binary):
        args += ["--once", str(WALL_DEDUP_SECONDS)]
    args.append(utterance)

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        logger.debug("No running event loop; skipping vox speak")
        return

    task = loop.create_task(_spawn(args))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
