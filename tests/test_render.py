from em.render import CSS, FONT_LINK, TOKENS_DARK, TOKENS_LIGHT


def _lum(h: str) -> float:
    def ch(i: int) -> float:
        c = int(h[1 + 2 * i:3 + 2 * i], 16) / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(0) + 0.7152 * ch(1) + 0.0722 * ch(2)


def _contrast(a: str, b: str) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def test_tokens_have_the_same_keys_and_are_in_css():
    assert set(TOKENS_LIGHT) == set(TOKENS_DARK) >= {"bg", "surface", "line", "muted", "text", "red", "red-soft",
        "amber", "amber-soft", "green", "green-soft", "grey", "range-1", "range-2", "range-3", "range-4"}
    for k, v in TOKENS_LIGHT.items():
        assert f"--{k}:{v}" in CSS
    dark = CSS[CSS.index("prefers-color-scheme:dark"):]
    for k, v in TOKENS_DARK.items():
        assert f"--{k}:{v}" in dark


def test_text_tokens_keep_4_5_contrast_in_both_modes():
    for t in (TOKENS_LIGHT, TOKENS_DARK):
        for fg in ("muted", "text", "red", "amber", "green", "grey"):
            for bg in ("bg", "surface", "red-soft", "amber-soft"):
                assert _contrast(t[fg], t[bg]) >= 4.5, (fg, bg)


def test_spacing_scale_and_width():
    for i, px in enumerate((4, 8, 12, 16, 24, 32, 48, 64), start=1):
        assert f"--s{i}:{px}px" in CSS
    assert "--max:1200px" in CSS


def test_font_link_and_fallbacks():
    assert FONT_LINK.startswith('<link rel="stylesheet" href="https://fonts.googleapis.com/css2?')
    assert "Atkinson+Hyperlegible+Next:wght@400;700;800" in FONT_LINK and "display=swap" in FONT_LINK
    assert '"Atkinson Hyperlegible Next","Atkinson Hyperlegible",system-ui' in CSS and "tabular-nums" in CSS
    assert "Source Serif" not in CSS and "Inter," not in CSS


def test_css_keeps_charts_and_tables_inside_the_page():
    assert ".tw{overflow-x:auto}" in CSS and "max-width:900px" in CSS


def test_pages_use_no_legacy_tokens():
    from em.compare.vp_page import VP_CSS
    from em.health.page import LEARNING_CSS
    from em.plan.page import CSS as PLAN_CSS
    for css in (CSS, LEARNING_CSS, PLAN_CSS, VP_CSS):
        for old in ("var(--fg)", "var(--card)", "var(--yellow)", "var(--banner)"):
            assert old not in css
