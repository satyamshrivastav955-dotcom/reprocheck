"""Redaction covers common credential names without mangling URLs or ordinary output."""

import pytest

from worksthere.verification.redaction import redact_text


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        ("//registry.npmjs.org/:_authToken=npm_abcdef123456", "npm_abcdef123456"),
        ("NPM_TOKEN=abcd1234", "abcd1234"),
        ("AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI/K7MDENG", "wJalrXUtnFEMI"),
        ("token=abc123 next", "abc123"),
        ('password: "hunter2"', "hunter2"),
        ("Authorization: Basic dXNlcjpwYXNz", "dXNlcjpwYXNz"),
        ("GITHUB_TOKEN=ghp_abcdefghijklmnopqrstuvwxyz0123", "ghp_abcdef"),
        ("https://user:pw@example.com/x", ":pw@"),
    ],
)
def test_secrets_are_redacted(text, secret):
    assert secret not in redact_text(text)


@pytest.mark.parametrize(
    "text",
    [
        "max_tokens=100 tokenizer=bert",
        "GET https://registry.npmjs.org/left-pad/-/left-pad-1.0.0.tgz",
        "https://pypi.org/simple/requests/",
    ],
)
def test_ordinary_output_and_urls_are_left_alone(text):
    assert redact_text(text) == text


def test_absolute_paths_are_redacted_in_every_common_form():
    for text in (
        "see C:/Users/satya/project/file.py",
        "see C:\\Users\\satya\\x.py",
        "open /home/satya/project/main.py now",
    ):
        redacted = redact_text(text)
        assert "satya" not in redacted
        assert "<ABSOLUTE_PATH>" in redacted
    assert redact_text("PATH=/usr/bin:/home/satya/bin") == "PATH=<ABSOLUTE_PATH>:<ABSOLUTE_PATH>"


def test_redaction_is_idempotent():
    once = redact_text("NPM_TOKEN=abcd1234 //r/:_authToken=zzz")
    assert redact_text(once) == once
