"""A NATS relay discovers the repos of an org (DES-034)."""

from __future__ import annotations

from biff.nats_relay import NatsRelay


async def test_nats_relay_unions_the_repos_of_every_org() -> None:
    relay = NatsRelay(url="nats://localhost:4222", repo_name="r")

    async def per_org(org: str) -> frozenset[str]:
        return frozenset({f"{org}__one", f"{org}__two"})

    relay.discover_repos_for_org = per_org  # type: ignore[method-assign]
    found = await relay.discover_repos_for_orgs(["a", "b"])
    assert found == {"a__one", "a__two", "b__one", "b__two"}


async def test_no_orgs_find_no_repos() -> None:
    relay = NatsRelay(url="nats://localhost:4222", repo_name="r")
    assert await relay.discover_repos_for_orgs([]) == frozenset()
