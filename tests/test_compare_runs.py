"""Tests for the comparison page of the sensors' runs."""

import re

import compare_runs


def test_the_page_is_the_one_the_runs_and_the_template_give() -> None:
    text = compare_runs.values(
        {stem: compare_runs.load(stem) for stem in compare_runs.E4418B_RUNS}
    )
    page = compare_runs.fill((compare_runs.HERE / "template.html").read_text(), text)
    assert (compare_runs.HERE / "index.html").read_bytes() == page
    assert not re.search(rb"\{\{\w+\}\}", page)


def test_the_levels_near_the_minimum_are_left_out_of_the_differences() -> None:
    sensor = compare_runs.load(compare_runs.S8481H_09730)
    found = compare_runs.differences(
        sensor, compare_runs.SMB_E4418B, compare_runs.SMB_436A
    )
    assert found
    assert min(level for level, _, _ in found) > 0
