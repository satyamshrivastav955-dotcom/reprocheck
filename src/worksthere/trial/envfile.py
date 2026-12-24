"""``.env`` files: the variables in them, and whether they look like real secrets."""

from __future__ import annotations

import re
from typing import Final


def read_env(text: str) -> dict[str, str]:
    """The variables of a ``.env`` file."""

    found: dict[str, str] = {}
    for line in text.splitlines():
        match = re.match(r"\s*(?:export\s+)?([A-Za-z_][\w.]*)\s*=\s*(.*?)\s*$", line)
        if match:
            value = match[2]
            if value[:1] in {'"', "'"} and value[-1:] == value[:1] and len(value) > 1:
                value = value[1:-1]
            else:
                value = re.split(r"\s+#", value, maxsplit=1)[0]
            found[match[1]] = value
    return found


_SECRET_NAME: Final = re.compile(
    r"SECRET|TOKEN|PASSWORD|PASSWD|PASSPHRASE|(?:^|_)(?:PWD|PASS|PAT|DSN)(?:_|$)|CREDENTIAL|"
    r"API_?KEY|PRIVATE_?KEY|ACCESS_?KEY|AUTH_?KEY|ENCRYPTION_?KEY|APP_?KEY|SERVICE_?ACCOUNT",
    re.IGNORECASE,
)
# Values that only a service hands out, whatever the variable is called.
_SECRET_VALUE: Final = re.compile(
    r"^(?:sk-[\w-]{20,}|sk_live_\w{10,}|rk_live_\w{10,}|gh[pousr]_\w{30,}|github_pat_\w{30,}|"
    r"glpat-[\w-]{15,}|xox[abprs]-[\w-]{10,}|AKIA[0-9A-Z]{16}|AIza[\w-]{30,}|SG\.[\w-]{15,}\..+|"
    r"npm_\w{30,}|pypi-\w{30,}|hf_\w{25,}|eyJ[\w-]{10,}\.[\w-]{10,}\..+|-----BEGIN .*KEY)"
)
_PLACEHOLDER: Final = re.compile(
    r"^(?:$|<.*>|\$\{?\w+\}?|x+|\*+|\.+|(?:your|my|some|the|insert|add|enter|put|replace|change|"
    r"fill|set|use|dev|test|local|example|sample|dummy|fake|demo|default|temp|foo|not)[\s_.-].*|"
    r"(?:changeme|change.?me|secret|password|passwd|pass|root|admin|user|postgres|mysql|test|dev|"
    r"development|local|localhost|example|sample|dummy|fake|demo|default|none|null|todo|true|"
    r"false|key|token|guest|foo|bar|foobar|abc|laravel|symfony|django|insecure|minioadmin|"
    r"\d{1,8})+)$",
    re.IGNORECASE,
)
_ADDRESS: Final = re.compile(r"^\w[\w+.-]*://[^:/@\s]*:([^@\s]+)@([\w.-]+)")


def secret_names(text: str) -> list[str]:
    """The variables that seem to hold a real secret, not a value for development."""

    found = []
    for name, value in read_env(text).items():
        address = _ADDRESS.match(value)
        if _SECRET_VALUE.match(value):
            found.append(name)
        elif address is not None:
            # A database on a public host with a password that somebody chose.
            public = "." in address[2] and not re.fullmatch(r"[\d.]+", address[2])
            if public and not _PLACEHOLDER.match(address[1]):
                found.append(name)
        elif _SECRET_NAME.search(name) and _looks_random(value):
            found.append(name)
    return found


def _looks_random(value: str) -> bool:
    if len(value) < 12 or _PLACEHOLDER.match(value) or " " in value:
        return False
    kinds = sum(bool(re.search(kind, value)) for kind in (r"[a-z]", r"[A-Z]", r"\d"))
    return kinds >= 2 and len(set(value)) >= 8


__all__ = ["read_env", "secret_names"]
