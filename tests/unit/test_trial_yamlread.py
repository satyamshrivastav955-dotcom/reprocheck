"""The small YAML reader must agree with PyYAML on everything it accepts."""

from __future__ import annotations

from typing import Any

import pytest
import yaml

from worksthere.trial.yamlread import parse_yaml

CASES = {
    "scalars stay text": "python: 3.10\non: yes\nempty:\nnull: ~\n",
    "comments": "# top\na: 1 # one\nb: 'x # y' # two\nc: x#y\n# end\n",
    "nested": "a:\n  b:\n    c: 1\n  d: 2\ne: 3\n",
    "list under key": "steps:\n- run: a\n- run: b\n  name: c\nnext: 1\n",
    "indented list": "steps:\n  - run: a\n    with:\n      x: 1\n  - b\n",
    "list of lists": "- - a\n  - b\n- - c\n",
    "dash alone": "-\n  a: 1\n-\n  - b\n- c\n",
    "literal": "run: |\n  one\n    two\n\n  three\nnext: 1\n",
    "literal strip": "run: |-\n  one\n  two\n\nnext: 1\n",
    "literal keep": "run: |+\n  one\n\n\nnext: 1\n",
    "literal with comment": "run: | # why\n  # kept\n  one\nnext: 1\n",
    "literal width": "run: |2\n    one\n   two\nnext: 1\n",
    "literal at the end": "run: |\n  one",
    "literal at the end with break": "run: |\n  one\n",
    "literal in a list": "- |\n  one\n  two\n- >\n  three\n  four\n",
    "folded": "text: >\n  one\n  two\n\n  three\n    four\n  five\nnext: 1\n",
    "folded strip": "text: >-\n  one\n  two\n\n\n  three\nnext: 1\n",
    "empty literal": "a: |\nb: 1\n",
    "plain over lines": "a: one\n  two\n\n  three\nb: 1\n",
    "double quotes": 'a: "x\\ty \\"z\\" \\u00e9 \\x41"\n',
    "double over lines": 'a: "one\n  two\n\n  three \\\n  four"\nb: 1\n',
    "single quotes": "a: 'it''s'\nb: 'one\n  two'\n",
    "flow": "a: [1, 'two', \"three\", {x: y, z: [q]}]\nb: {k: v, 'q r': \"s\"}\nc: []\nd: {}\n",
    "flow over lines": "a: [\n  1,  # first\n  2,\n]\nb: {\n  x: 1,\n  y: 2\n}\nc: 1\n",
    "flow with colons": "a: [http://x.y, a:b]\nb: {u: http://x.y/z}\n",
    "quoted keys": "\"a b\": 1\n'c:d': 2\ne f: 3\n",
    "colon inside": "a: b:c\nurl: http://example.com:80/x\ntime: 12:30\n",
    "anchors": "a: &x\n  k: 1\nb: *x\nc: &y text\nd: [*y, other]\ne:\n  - &z one\n  - *z\n",
    "tags": "a: !custom 1\nb: !!str 2\n",
    "document markers": "%YAML 1.2\n---\na: 1\n...\n",
    "comment before a marker": "# note\n--- # start\na: 1\n",
    "expressions": "if: ${{ matrix.os == 'x' && github.ref != 'y' }}\nrun: echo ${{ env.A }} # x\n",
    "windows line ends": "a: 1\r\nrun: |\r\n  one\r\n  two\r\n",
    "special first characters": "a: -1\nb: ?x\nc: :x\nd: -x\n",
    "key with spaces before the colon": "a : 1\nb: 2\n",
    "only a scalar": "hello world\n",
    "blank lines between items": "a:\n\n  - 1\n\n  - 2\n\nb: 1\n",
    "comment between items": "a:\n  - 1\n# note\n  - 2\nb: 1\n",
}


def _plain(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return value


@pytest.mark.parametrize("text", CASES.values(), ids=CASES.keys())
def test_agrees_with_pyyaml(text: str) -> None:
    assert parse_yaml(text) == _plain(yaml.load(text, yaml.BaseLoader))  # noqa: S506


def test_merge_keys_are_applied_and_do_not_replace_own_keys() -> None:
    text = "base: &b\n  image: x\n  port: 1\nweb:\n  <<: *b\n  port: 2\nall:\n  <<: [*b, {z: 3}]\n"
    value = parse_yaml(text)
    assert value["web"] == {"image": "x", "port": "2"}
    assert value["all"] == {"image": "x", "port": "1", "z": "3"}


def test_an_empty_file_is_empty_text() -> None:
    assert parse_yaml("") == ""
    assert parse_yaml("# only a note\n") == ""


@pytest.mark.parametrize(
    "text",
    [
        "a: 1\n   b: 2\n",
        "a: [1, 2\n",
        'a: "open\n',
        "a: *missing\n",
        "a: b: c\n",
        "\ta: 1\n",
        "a: 'x' y\n",
        "a: {b: 1 c: 2}\n",
        "- a\nb: 1\n",
        "a: " + "[" * 100 + "]" * 100 + "\n",
    ],
)
def test_text_outside_the_supported_part_is_refused(text: str) -> None:
    with pytest.raises(ValueError):
        parse_yaml(text)
