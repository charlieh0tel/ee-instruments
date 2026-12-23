from ee_instruments import csv_comments


def test_the_revision_is_a_comment_line() -> None:
    assert csv_comments.revision() == "# revision: abc1234\n"


def test_a_line_is_a_comment_line_with_its_newline() -> None:
    assert csv_comments.line("which way") == "# which way\n"
    assert list(csv_comments.uncommented([csv_comments.line("x"), "a\n"])) == ["a\n"]


def test_uncommented_drops_only_comment_lines() -> None:
    lines = ["# revision: x\n", "a,b\n", "#c,d\n", "1,#2\n"]
    assert list(csv_comments.uncommented(lines)) == ["a,b\n", "1,#2\n"]
