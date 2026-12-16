"""Bridge tokens expire by themselves: every installer download makes one (the site saw 5 for two PCs)."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from kbe_platform.config import Settings
from kbe_platform.db import init_db
from kbe_platform.models import BridgeToken, User, utcnow
from kbe_platform.nodes.hub import LOCAL_TOKEN, NodeHub, hash_token, unused_too_long
from kbe_platform.services import Services


@pytest.fixture
async def svc(tmp_path):
    svc = Services.build(Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/kbe.db", data_dir=tmp_path, llm_provider="fake"))
    await init_db(svc.engine)
    yield svc
    await svc.aclose()


async def _tokens(svc, *names: str) -> dict[str, str]:
    async with svc.sm() as s:
        u = User(username="zhang")
        s.add(u)
        await s.flush()
        for n in names:
            s.add(BridgeToken(user_id=u.id, name=n, token_hash=hash_token(n), prefix=n[:10]))
        await s.commit()
    return {n: n for n in names}


async def _revoked(svc) -> dict[str, bool]:
    async with svc.sm() as s:
        return {t.name: t.revoked for t in (await s.execute(select(BridgeToken))).scalars()}


async def test_a_new_install_on_a_pc_revokes_that_pcs_earlier_tokens(svc):
    await _tokens(svc, "install-1", "install-2", "other-pc", LOCAL_TOKEN, "install-3")
    hub = NodeHub(svc.sm)
    assert await hub._authenticate({"token": "install-1", "hostname": "PC07"}, "10.0.0.7")
    assert await hub._authenticate({"token": "other-pc", "hostname": "PC12"}, "10.0.0.12")
    assert await hub._authenticate({"token": LOCAL_TOKEN, "hostname": "PC07"}, "")  # the local edition's own bridge
    assert await hub._authenticate({"token": "install-2", "hostname": "PC07"}, "10.0.0.7")
    assert await _revoked(svc) == {
        "install-1": True,  # same user, same PC, older
        "install-2": False,
        "other-pc": False,  # another PC
        LOCAL_TOKEN: False,  # never revoked automatically, and it revokes nothing
        "install-3": False,  # not used yet
    }
    assert await hub._authenticate({"token": "install-1", "hostname": "PC07"}) is None
    # an older install that comes back does not revoke the newer one
    assert await hub._authenticate({"token": "install-3", "hostname": "PC07"})
    assert (await _revoked(svc))["install-2"] is True  # install-3 is newer than install-2


async def test_a_token_unused_for_a_week_expires(svc):
    await _tokens(svc, "old-download", "new-download", LOCAL_TOKEN)
    async with svc.sm() as s:
        for t in (await s.execute(select(BridgeToken))).scalars():
            if t.name != "new-download":
                t.created_at = utcnow() - timedelta(days=8)
        await s.commit()
        rows = {t.name: t for t in (await s.execute(select(BridgeToken))).scalars()}
        assert unused_too_long(rows["old-download"]) and not unused_too_long(rows["new-download"])
        assert not unused_too_long(rows[LOCAL_TOKEN])
    hub = NodeHub(svc.sm)
    assert await hub._authenticate({"token": "old-download", "hostname": "PC07"}) is None
    assert await hub._authenticate({"token": "new-download", "hostname": "PC07"})
    assert await hub._authenticate({"token": LOCAL_TOKEN, "hostname": "SERVER"})
    assert await _revoked(svc) == {"old-download": True, "new-download": False, LOCAL_TOKEN: False}
