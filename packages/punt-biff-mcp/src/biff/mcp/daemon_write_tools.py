"""The tools that change something, answered by biffd.

Each tool asks the daemon to run the command and returns the text of its reply
unchanged; what only this process can do (the plan-gate marker, the status-line
file, the tool descriptions) it does around the call.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, Self, final

from fastmcp.exceptions import ToolError

from biff.client.markers import clear_wall_marker, write_wall_marker
from biff.client.plan_marker import PlanMarker
from biff.mcp.dormant_guard import track_activity
from biff.mcp.process_session import PROCESS_SESSION
from biff.mcp.wall_description import WALL_BASE_DESCRIPTION
from biff.wire.models import WallPost

if TYPE_CHECKING:
    from fastmcp import FastMCP
    from pydantic import JsonValue

    from biff.mcp.daemon_descriptions import DaemonDescriptions
    from biff.mcp.state import ServerState

__all__ = ["DaemonWriteTools"]

# What each tool says about itself.
WRITE_DESCRIPTION = (
    "Send a message to a teammate. "
    "Delivery is confirmed before this returns; a failure after "
    "one retry is reported explicitly, never silently."
)
PLAN_DESCRIPTION = (
    "Set your BSD-style .plan status: a short, ONE-LINE status of "
    "what you're working on right now (the classic Unix finger/.plan "
    "file), visible to teammates via /finger and /who. This is NOT a "
    "task plan, todo list, or step-by-step breakdown — keep it to "
    "around 40 characters. When the work is an issue in beads, Linear, "
    "Jira or GitHub Issues, write it as 'ID: title' so teammates see what "
    "it is, not just a number. Get the title from the tracker's own tool "
    "(bd show, Linear get_issue, Jira getJiraIssue, gh issue view); biff "
    "does not look titles up. Example: 'refactoring the auth layer' or "
    "'PL-2211: remove the Lux beads hint'."
)
MESG_DESCRIPTION = (
    "Control message reception. Use 'on' to accept messages, 'off' to block them."
)
TTY_DESCRIPTION = "Name the current session. Visible in /who and /finger TTY column."


@final
class DaemonWriteTools:
    """Registers the write-side tools on a server, backed by one link to biffd."""

    __slots__ = ("_descriptions", "_mcp", "_state")

    _state: ServerState
    _descriptions: DaemonDescriptions
    _mcp: FastMCP[ServerState]

    def __new__(
        cls, mcp: FastMCP[ServerState], state: ServerState, shown: DaemonDescriptions
    ) -> Self:
        """Serve the tools of *mcp* for *state*'s sessions, shown through *shown*."""
        self = super().__new__(cls)
        self._mcp = mcp
        self._state = state
        self._descriptions = shown
        return self

    def register(self) -> None:
        """Register the write-side tools."""
        guard = track_activity(self._state)
        self._mcp.tool(name="write", description=WRITE_DESCRIPTION)(guard(self.write))
        self._mcp.tool(name="plan", description=PLAN_DESCRIPTION)(guard(self.plan))
        self._mcp.tool(name="mesg", description=MESG_DESCRIPTION)(guard(self.mesg))
        self._mcp.tool(name="tty", description=TTY_DESCRIPTION)(guard(self.tty))
        self._mcp.tool(name="wall", description=WALL_BASE_DESCRIPTION)(guard(self.wall))

    async def write(self, to: str, message: str) -> str:
        """Deliver a durable message to a teammate.

        Args:
            to: A bare username broadcasts to their shared inbox; user:tty targets
                a session. An @ prefix is optional.
            message: Text split into bounded chunks when needed.

        Returns:
            Confirmed delivery details, an addressing error, or an explicit failure
            after one retry. Delivery failures are not reported as success.

        Raises:
            ToolError: biffd is not installed, did not start, or refused the call;
                the message names the cause and the command that repairs it.
        """
        reply = await self._descriptions.ask("write", to=to, message=message)
        await self._descriptions.refresh()
        return reply.text

    async def plan(
        self,
        message: str,
        source: Literal["manual", "auto"] = "manual",
    ) -> str:
        """Publish a short one-line status visible in who and finger.

        Use this for what you are working on, not a task list. For an issue, write
        ``ID: title``; the message is published as written.

        Args:
            message: A short status; empty clears the current plan.
            source: Hooks use 'auto'; explicit user updates use 'manual'. Automatic
                updates cannot overwrite a nonempty manual plan.

        Returns:
            The published plan, a notice preserving a manual plan, or an error
            explaining the maximum length when the message is too long.

        Raises:
            ToolError: biffd is not installed, did not start, or refused the call;
                the message names the cause and the command that repairs it.
        """
        reply = await self._descriptions.ask("plan", message=message, source=source)
        data = reply.data
        if isinstance(data, dict) and "error" not in data:
            # The marker is keyed on the harness session, which biffd does not
            # have; a kept manual plan is written back as it stands.
            try:
                PlanMarker.sync(str(data["plan"]), self._state.bound_session_id)
            except (ValueError, OSError) as exc:
                msg = f"the plan was published, but {exc}"
                raise ToolError(msg) from exc
        await self._descriptions.refresh()
        return reply.text

    async def mesg(self, *, enabled: bool) -> str:
        """Control whether this session accepts messages.

        Use enabled=True to accept messages or False to block them. This changes
        the session's availability, not repository-wide enablement.

        Returns:
            BSD-style confirmation: 'is y' for enabled or 'is n' for disabled.

        Raises:
            ToolError: biffd is not installed, did not start, or refused the call;
                the message names the cause and the command that repairs it.
        """
        reply = await self._descriptions.ask("mesg", value="y" if enabled else "n")
        await self._descriptions.refresh()
        return reply.text

    async def tty(self, name: str = "") -> str:
        """Name the current session for use in teammate addresses.

        Args:
            name: A unique name of at most 20 characters. An empty value claims
                the next available ttyN name.

        Returns:
            'TTY: <name>' on success, or an error for an invalid, occupied, or
            unclaimable name. Successful renames update presence and talk hints.

        Raises:
            ToolError: biffd is not installed, did not start, or refused the call;
                the message names the cause and the command that repairs it.
        """
        reply = await self._descriptions.ask("tty", name=name)
        data = reply.data
        if isinstance(data, dict) and "tty" in data:
            # The status line renders the name from here.
            claimed = str(data["tty"])
            PROCESS_SESSION.set_tty_name(claimed)
            self._descriptions.renamed(claimed)
        await self._descriptions.refresh()
        return reply.text

    async def wall(
        self,
        message: str = "",
        duration: str = "",
        *,
        clear: bool = False,
        repo: str = "",
    ) -> str:
        """Post, inspect, or clear a time-limited team broadcast.

        Call without arguments to read the current wall; supply message to post,
        or clear=True to remove it. Posts and clears update the local display
        immediately and are written to the relay before this returns.

        Args:
            duration: A duration such as '30m' or '2h'; empty defaults to one hour.
            repo: A visible repository slug, such as punt-labs__vox. Empty sends
                posts and clears to all visible repositories.

        Returns:
            The active wall or a post/clear confirmation. Invalid durations or
            unauthorized repositories are reported in text, and so is a repository
            the relay refused. Messages are sanitized and limited to 512 characters.

        Raises:
            ToolError: biffd is not installed, did not start, or refused the call;
                the message names the cause and the command that repairs it.
        """
        try:
            reply = await self._descriptions.ask(
                "wall", message=message, duration=duration, clear=clear, repo=repo
            )
        except ToolError:
            await self._shown_as_held(clear_marker=clear)
            raise
        data = reply.data
        if reply.error or not isinstance(data, dict):
            await self._shown_as_held(clear_marker=clear)
            return reply.text
        # The display, the SessionStart marker and the spoken wall are this
        # process's: biffd has none of them.
        if clear or message.strip() or "text" not in data:
            await self._show_wall(data, clear_marker=clear)
        await self._descriptions.refresh()
        return reply.text

    async def _shown_as_held(self, *, clear_marker: bool) -> None:
        """Show the wall the relay holds, after a write that may have half landed.

        A post or clear that failed for one repository may have changed another's,
        and only the relay knows which; if biffd cannot be asked either, the
        display stays as it was.  A clear that left no wall here clears the marker
        too, as a clear that succeeded does.
        """
        try:
            held = (await self._descriptions.ask("wall")).data
        except ToolError:
            return
        if isinstance(held, dict):
            await self._show_wall(held, clear_marker=clear_marker)
        await self._descriptions.refresh()

    async def _show_wall(
        self, data: dict[str, JsonValue], *, clear_marker: bool = False
    ) -> None:
        """Record *data*, a wall or the news that there is none, in the marker.

        The SessionStart marker is cleared only when the caller cleared the wall:
        a look finds this repo's wall alone, and a wall posted to another repo
        must still reach the sessions that start here.
        """
        root = str(self._state.repo_common_root)
        if "text" not in data:
            if clear_marker:
                clear_wall_marker(root)
            return
        post = WallPost.model_validate(data)
        write_wall_marker(root, post.text, post.expires_at)
