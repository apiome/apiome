"""Worker pools: configuration, kind matching and the running count (JOB-1.5, #7903)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.job_contract import JobKind
from app.job_handlers import HandlerRegistry, JobHandler
from app.job_pools import (
    DEFAULT_POOL,
    SCHEDULED_POOL,
    JobPool,
    PoolState,
    active_pool_names,
    configured_pools,
    default_pools,
    pool_for,
)


def _settings(**kw):
    base = {
        "job_runner_concurrency": 4,
        "job_pool_default_size": 4,
        "job_pool_default_per_tenant": 2,
        "job_pools": "",
        "job_worker_pools": "",
    }
    return SimpleNamespace(**{**base, **kw})


def _handler(name: str, **kw) -> JobHandler:
    return JobHandler(JobKind(name), lambda context: None, **kw)


def test_two_pools_exist_without_any_configuration():
    scheduled, default = default_pools(_settings(job_runner_concurrency=6))
    assert (scheduled.name, scheduled.kinds, scheduled.size, scheduled.per_tenant) == (
        SCHEDULED_POOL,
        ("sweep.*", "retention.*"),
        6,
        None,
    )
    assert (default.name, default.kinds, default.size, default.per_tenant) == (DEFAULT_POOL, ("*",), 4, 2)
    assert configured_pools(_settings()) == default_pools(_settings())


def test_configured_pools_come_first_and_can_change_the_defaults():
    pools = configured_pools(
        _settings(
            job_pools='{"heavy": {"kinds": ["export.*", "import.*"], "size": 2, "per_tenant": 1},'
            ' "io": {"kinds": ["webhook.*"], "size": 16},'
            ' "default": {"size": 8, "per_tenant": null}}'
        )
    )
    assert [pool.name for pool in pools] == ["heavy", "io", SCHEDULED_POOL, DEFAULT_POOL]
    assert pools[0] == JobPool("heavy", ("export.*", "import.*"), 2, 1)
    assert pools[1].per_tenant is None
    assert (pools[3].kinds, pools[3].size, pools[3].per_tenant) == (("*",), 8, None)
    assert pool_for("export.archive", pools).name == "heavy"
    assert pool_for("webhook.deliver", pools).name == "io"
    assert pool_for("sweep.usage_index", pools).name == SCHEDULED_POOL
    assert pool_for("lint.run", pools).name == DEFAULT_POOL


@pytest.mark.parametrize(
    "text, message",
    [
        ("{not json", "not JSON"),
        ('["heavy"]', "JSON object"),
        ('{"heavy": 2}', "expected an object"),
        ('{"heavy": {"size": 2}}', "kinds must be a list"),
        ('{"heavy": {"kinds": [], "size": 2}}', "kinds must be a list"),
        ('{"heavy": {"kinds": ["export.*"]}}', "size must be a whole number"),
        ('{"heavy": {"kinds": ["export.*"], "size": "2"}}', "size must be a whole number"),
        ('{"heavy": {"kinds": ["export.*"], "size": 0}}', "size must be at least 1"),
        ('{"heavy": {"kinds": ["export.*"], "size": 2, "per_tenant": 0}}', "per_tenant must be at least 1"),
        ('{"heavy": {"kinds": ["export.*"], "size": 2, "per_tenant": true}}', "per_tenant must be a whole number"),
        ('{"heavy": {"kinds": ["export.*"], "size": 2, "slots": 3}}', "unknown setting 'slots'"),
        ('{"Heavy Pool": {"kinds": ["export.*"], "size": 2}}', "not a pool name"),
    ],
)
def test_bad_pool_settings_are_refused(text, message):
    with pytest.raises(ValueError, match=message):
        configured_pools(_settings(job_pools=text))


def test_a_worker_runs_every_pool_unless_told_which():
    pools = configured_pools(_settings(job_pools='{"heavy": {"kinds": ["export.*"], "size": 2}}'))
    assert active_pool_names(pools, _settings()) == {"heavy", SCHEDULED_POOL, DEFAULT_POOL}
    assert active_pool_names(pools, _settings(job_worker_pools=" heavy , default ")) == {"heavy", DEFAULT_POOL}
    with pytest.raises(ValueError, match="unknown pool: 'hevy'"):
        active_pool_names(pools, _settings(job_worker_pools="hevy"))


def test_a_kind_of_a_pool_this_worker_does_not_run_is_not_its_to_claim():
    pools = [JobPool("heavy", ("export.*",), 1), JobPool("default", ("*",), 2, 1)]
    handlers = HandlerRegistry([_handler("export.archive"), _handler("webhook.deliver")])
    state = PoolState(pools, handlers, active={"default"})
    assert [pool.name for pool in state.pools] == ["default"]
    assert state.handles("webhook.deliver") and not state.handles("export.archive")
    # The export kind still belongs to `heavy`: it must not fall through to `default`.
    assert state.pool_of("export.archive") is None
    assert [h.name for h in state.claimable(pools[1])] == ["webhook.deliver"]


def test_the_running_count_decides_what_may_be_claimed_and_started():
    pool = JobPool("default", ("*",), 3, 2)
    capped = _handler("import.convert", max_running=1)
    laned_a = _handler("retention.a", lane="retention")
    laned_b = _handler("retention.b", lane="retention")
    free = _handler("webhook.deliver")
    state = PoolState([pool], HandlerRegistry([capped, laned_a, laned_b, free]))
    assert state.free_slots(pool) == 3
    assert len(state.claimable(pool)) == 4

    state.start(capped, "tenant-1")
    assert not state.admits(capped, "tenant-2")  # the kind's cap holds across tenants
    assert capped not in state.claimable(pool)

    state.start(laned_a, None)
    assert not state.admits(laned_b, None)  # one job per lane
    assert [h.name for h in state.claimable(pool)] == ["webhook.deliver"]

    assert state.saturated_tenants(pool) == []
    assert state.admits(free, "tenant-1")
    state.start(free, "tenant-1")
    assert state.saturated_tenants(pool) == ["tenant-1"]  # two of the pool's slots
    assert state.free_slots(pool) == 0
    assert not state.admits(free, "tenant-2")  # the pool is full
    assert state.snapshot() == {"default": {"size": 3, "running": 3}}

    state.finish(free, "tenant-1")
    state.finish(laned_a, None)
    state.finish(capped, "tenant-1")
    assert state.free_slots(pool) == 3
    assert state.saturated_tenants(pool) == []
    assert len(state.claimable(pool)) == 4


def test_a_tenant_at_its_share_is_refused_while_others_and_tenantless_jobs_are_admitted():
    pool = JobPool("default", ("*",), 4, 1)
    handler = _handler("export.build")
    state = PoolState([pool], HandlerRegistry([handler]))
    state.start(handler, "tenant-1")
    assert not state.admits(handler, "tenant-1")
    assert state.admits(handler, "tenant-2")
    assert state.admits(handler, None)


def test_two_pools_cannot_share_a_name():
    with pytest.raises(ValueError, match="share a name"):
        PoolState([JobPool("a", ("x.*",), 1), JobPool("a", ("*",), 1)], HandlerRegistry())
