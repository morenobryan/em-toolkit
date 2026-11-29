"""Memoised `compute_team` for the comparison tests: it is the slow part of building a comparison world."""

import hashlib

import pytest

from em.compare import values as values_mod


@pytest.fixture(autouse=True, scope="module")
def memo_compute_team():
    """compute_team is the slow part; identical (config, data) inputs give identical rows."""
    import em.compute as compute_mod
    cache, real = {}, values_mod.compute_team
    from dataclasses import replace as dc_replace
    saved = compute_mod.compute_estimation

    def quick_estimation(ctx):  # the bootstrap CI is the slow part; rho (the compared value) ignores it
        params = ctx.catalogue.params.model_copy(update={"bootstrap_resamples": 10})
        return saved(dc_replace(ctx, catalogue=ctx.catalogue.model_copy(update={"params": params})))

    compute_mod.compute_estimation = quick_estimation

    def digest(records) -> str:
        """Ids plus updated_at (where a record has one): an edited record changes the key, not only a
        changed count."""
        h = hashlib.sha256()
        for line in sorted(f"{r.id}|{getattr(r, 'updated_at', '')}" for r in records):
            h.update(line.encode() + b"\n")
        return h.hexdigest()

    def cached(ctx):
        key = (ctx.team.model_dump_json(), ctx.now, tuple(w.id for w in ctx.weeks), digest(ctx.issues),
               digest(ctx.events), digest(ctx.reviews), digest(ctx.deploys), digest(ctx.cycles),
               tuple((p.id, p.updated_at, p.merged_at, tuple(p.linear_keys)) for p in ctx.prs),
               tuple(sorted(ctx.series_start.items())))
        if key not in cache:
            cache[key] = real(ctx)
        return cache[key]

    values_mod.compute_team = cached
    yield
    values_mod.compute_team = real
    compute_mod.compute_estimation = saved


