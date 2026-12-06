from em.pagelinks import page_list
from em.plan.published import page_urls
from em.render import rail


def test_page_urls_reads_each_pages_set_url_and_skips_bad_ones(tmp_path, monkeypatch):
    import em.compare.config as cc
    import em.dashboard_config as dc
    import em.plan.config as pc

    class C:
        def __init__(self, url):
            self.artifact_url = url
            self.vp_page = self
    monkeypatch.setattr(dc, "load_dashboard", lambda c, d: C("https://claude.ai/artifact/dash"))
    monkeypatch.setattr(pc, "load_planning", lambda c, d: C("javascript:alert(1)"))

    def boom(c, d):
        raise ValueError("bad yaml")
    monkeypatch.setattr(cc, "load_compare", boom)
    assert page_urls(tmp_path, tmp_path) == {"health": "https://claude.ai/artifact/dash"}


def test_rail_links_sibling_pages_only_when_a_url_exists():
    base = dict(team="T", page="Planning", verdict="v", summary="s", entries=[], label="L", foot="f")
    alone = rail(**base, pages=page_list("plan", {}))
    assert '<p class="page">Planning</p>' in alone and "<a href=\"http" not in alone
    linked = rail(**base, pages=page_list("plan", {"health": "https://x/h", "vp": "https://x/v"}))
    assert '<a href="https://x/h">Team health</a>' in linked and '<a href="https://x/v">Team comparison</a>' in linked
    assert '<span aria-current="page">Planning</span>' in linked
    only_health = rail(**base, pages=page_list("plan", {"health": "https://x/h"}))
    assert "Team comparison" not in only_health
