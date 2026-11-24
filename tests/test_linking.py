from em.sources.linking import extract_linear_keys, parse_revert


def test_extract_keys():
    assert extract_linear_keys("feat/eng-12 fixes ENG-7 and OPS-1", ["ENG"]) == ["ENG-12", "ENG-7"]


def test_extract_keys_dedupes_and_word_boundary():
    assert extract_linear_keys("ENG-1 eng-1 XENG-2", ["ENG"]) == ["ENG-1"]


def test_parse_revert():
    assert parse_revert('Revert "Add x"', "This reverts commit abc1234.") == (["abc1234"], None)
    assert parse_revert("Add x", "This reverts commit abc1234.") == ([], None)


def test_parse_revert_pr_number():
    body = "Reverts acme/web#42\nThis reverts commit " + "a" * 40
    assert parse_revert('Revert "Add x"', body) == (["a" * 40], 42)
