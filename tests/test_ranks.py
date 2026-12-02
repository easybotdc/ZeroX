"""Rank system: Bot Member < Bot Mod < Bot Admin < Bot Controller (regressions for the 'ranks are bugged' report)."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class Role:
    def __init__(self, rid, name, position):
        self.id, self.name, self.position = rid, name, position

    def __lt__(self, other):
        return self.position < other.position

    def __ge__(self, other):
        return self.position >= other.position


class FakeDB:
    def __init__(self, cached=None, member_role=None):
        self.cached = cached
        self.member_role = member_role
        self.writes = []

    def get_guild_roles(self, gid):
        return self.cached

    def set_guild_roles(self, gid, *ids):
        self.cached = tuple(ids)
        self.writes.append(tuple(ids))

    def get_member_role(self, gid):
        return self.member_role


def make_guild(roles, owner_id=999):
    g = SimpleNamespace(id=1, owner_id=owner_id, roles=roles)
    g.get_role = lambda rid: next((r for r in roles if r.id == rid), None)
    return g


def make_member(guild, roles, admin=False, uid=5):
    return SimpleNamespace(id=uid, guild=guild, roles=roles, guild_permissions=SimpleNamespace(administrator=admin))


@pytest.fixture
def perms(monkeypatch):
    import utils.permissions as p

    # get_user_tier checks isinstance(member, discord.Member); let our stand-ins pass
    monkeypatch.setattr(p.discord, "Member", SimpleNamespace)
    return p


def test_stale_empty_cache_no_longer_hides_staff_roles(perms, monkeypatch):
    """A (None, None, None) cache saved before the roles existed used to be trusted forever."""
    fake = FakeDB(cached=(None, None, None))
    monkeypatch.setattr(perms, "db", fake)
    ctrl = Role(30, "Bot Controller", 3)
    g = make_guild([Role(1, "@everyone", 0), ctrl])
    assert perms.get_user_tier(make_member(g, [ctrl])) == perms.TIER_CONTROLLER
    assert fake.cached[2] == 30  # cache healed


def test_names_are_case_insensitive_and_duplicates_count(perms, monkeypatch):
    monkeypatch.setattr(perms, "db", FakeDB())
    a1, a2 = Role(20, "bot admin", 2), Role(21, "Bot Admin ", 4)
    g = make_guild([a1, a2])
    assert perms.get_user_tier(make_member(g, [a1])) == perms.TIER_ADMIN
    assert perms.get_user_tier(make_member(g, [a2])) == perms.TIER_ADMIN


def test_discord_admins_and_owner_are_controllers(perms, monkeypatch):
    monkeypatch.setattr(perms, "db", FakeDB())
    g = make_guild([], owner_id=5)
    assert perms.get_user_tier(make_member(g, [])) == perms.TIER_CONTROLLER  # owner
    g2 = make_guild([])
    assert perms.get_user_tier(make_member(g2, [], admin=True)) == perms.TIER_CONTROLLER


def test_deleted_member_gate_role_does_not_lock_everyone_out(perms, monkeypatch):
    monkeypatch.setattr(perms, "db", FakeDB(member_role=777))
    g = make_guild([])
    assert perms.get_user_tier(make_member(g, [])) == perms.TIER_MEMBER


def test_member_gate_still_works(perms, monkeypatch):
    gate = Role(777, "Verified", 1)
    monkeypatch.setattr(perms, "db", FakeDB(member_role=777))
    g = make_guild([gate])
    assert perms.get_user_tier(make_member(g, [])) == perms.TIER_NO_ACCESS
    assert perms.get_user_tier(make_member(g, [gate])) == perms.TIER_MEMBER


def test_staff_roles_get_reordered_controller_on_top(monkeypatch):
    """Discord creates roles at the bottom, so Mod→Admin→Controller ended up Controller LOWEST."""
    import utils.staff_roles as staff

    mod, adm, ctrl = Role(10, "Bot Mod", 5), Role(20, "Bot Admin", 4), Role(30, "Bot Controller", 3)
    me = SimpleNamespace(top_role=Role(99, "ZeroX", 10), guild_permissions=SimpleNamespace(manage_roles=True, administrator=False))
    edits = {}

    async def edit_role_positions(positions, reason=None):
        edits.update({r.name: p for r, p in positions.items()})

    g = make_guild([mod, adm, ctrl, me.top_role])
    g.me = me
    g.name = "test"
    g.edit_role_positions = edit_role_positions
    monkeypatch.setattr(staff, "db", FakeDB())
    assert asyncio.run(staff.order_staff_roles(g))
    assert edits == {"Bot Mod": 3, "Bot Admin": 4, "Bot Controller": 5}


def test_correct_order_is_left_alone(monkeypatch):
    import utils.staff_roles as staff

    mod, adm, ctrl = Role(10, "Bot Mod", 3), Role(20, "Bot Admin", 4), Role(30, "Bot Controller", 5)
    g = make_guild([mod, adm, ctrl])

    async def boom(**_):
        raise AssertionError("should not reorder")

    g.edit_role_positions = boom
    g.me = None
    monkeypatch.setattr(staff, "db", FakeDB())
    assert asyncio.run(staff.order_staff_roles(g))
