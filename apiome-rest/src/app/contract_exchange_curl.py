"""A curl command into an exchange document — SCT-1.3 (#7376).

The command a ticket, a README or a browser's *Copy as cURL* gives. It is a request only (curl
never shows what came back), so the exchange has no response.

**Quoting** follows bash: single quotes, double quotes (``\\`` escapes ``"``, ``\\``, ``$`` and
`````), ANSI-C ``$'…'`` strings (what Chrome writes), backslash escapes and line continuations
(a ``\\`` at the end of a line). A leading ``$`` prompt is ignored.

**Options read:** ``-X/--request``, ``-H/--header``, ``-d/--data``, ``--data-raw``,
``--data-binary``, ``--data-ascii``, ``--data-urlencode``, ``--json``, ``-G/--get``,
``-I/--head``, ``-u/--user``, ``--oauth2-bearer``, ``-A/--user-agent``, ``-e/--referer``,
``-b/--cookie`` and ``--url``. Options that change only how curl runs (``-s``, ``-L``,
``--compressed``, ``-o file`` …) are ignored. Anything else is refused, as is any option that
reads a file (``-d @body.json``, ``-F``, ``-T``, ``-K``): the parser does no I/O, so paste the
content instead.

**Implicit headers.** curl adds a few headers of its own; the exchange gets the ones a check
cares about, after the ``-H`` headers and only when no ``-H`` set them: ``Authorization`` (from
``-u`` or ``--oauth2-bearer``), ``User-Agent`` (``-A``), ``Referer`` (``-e``), ``Cookie`` (``-b``),
``Content-Type: application/x-www-form-urlencoded`` for ``-d`` and
``Content-Type`` / ``Accept: application/json`` for ``--json``.
"""

from __future__ import annotations

import base64
import re
from typing import Dict, List, Mapping, Optional, Tuple, Union
from urllib.parse import quote

from .contract_exchange import (
    ExchangeParseError,
    Json,
    body_bytes,
    build_document,
    header_value,
    make_body,
    normalize_exchange,
)

__all__ = ["looks_like_curl", "parse_curl", "render_curl", "tokenize"]

#: Options that take a value, by every spelling, mapped to one name.
_WITH_VALUE: Dict[str, str] = {
    "-X": "request",
    "--request": "request",
    "-H": "header",
    "--header": "header",
    "-d": "data",
    "--data": "data",
    "--data-ascii": "data",
    "--data-raw": "data-raw",
    "--data-binary": "data-binary",
    "--data-urlencode": "data-urlencode",
    "--json": "json",
    "-u": "user",
    "--user": "user",
    "--oauth2-bearer": "bearer",
    "-A": "user-agent",
    "--user-agent": "user-agent",
    "-e": "referer",
    "--referer": "referer",
    "-b": "cookie",
    "--cookie": "cookie",
    "--url": "url",
    "-F": "form",
    "--form": "form",
    "--form-string": "form",
    "-T": "upload",
    "--upload-file": "upload",
    "-K": "config",
    "--config": "config",
}

#: Options without a value that change the request.
_FLAGS: Dict[str, str] = {"-G": "get", "--get": "get", "-I": "head", "--head": "head"}

#: Options that only change how curl runs; the first set takes a value.
_IGNORED_WITH_VALUE = frozenset(
    "-o --output -m --max-time --connect-timeout -w --write-out --retry --retry-delay --retry-max-time "
    "-x --proxy -U --proxy-user --cacert --capath --cert -E --key --cert-type --key-type --pass "
    "--resolve --connect-to --limit-rate -c --cookie-jar --max-redirs --interface --dns-servers "
    "-Y --speed-limit -y --speed-time --unix-socket --abstract-unix-socket --trace --trace-ascii "
    "--stderr -D --dump-header --proxy-header --expect100-timeout --keepalive-time -C --continue-at".split()
)
_IGNORED_FLAGS = frozenset(
    "-s --silent -S --show-error -L --location --location-trusted -k --insecure -i --include -v --verbose "
    "--compressed -f --fail --fail-with-body -g --globoff -N --no-buffer -0 --http1.0 --http1.1 --http2 "
    "--http2-prior-knowledge --http3 -# --progress-bar -4 --ipv4 -6 --ipv6 -n --netrc -j "
    "--junk-session-cookies -O --remote-name -J --remote-header-name -Z --parallel -q --disable "
    "--tr-encoding --no-keepalive --ssl-reqd --tlsv1.2 --tlsv1.3 --path-as-is --raw --no-progress-meter "
    "--no-sessionid --no-alpn --no-npn --tcp-nodelay --ssl-no-revoke".split()
)

#: Short options whose cluster member may be followed by its value (``-XPOST``).
_SHORT_WITH_VALUE = {opt[1] for opt in list(_WITH_VALUE) + list(_IGNORED_WITH_VALUE) if len(opt) == 2}

_ANSI_C = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "a": "\a",
    "b": "\b",
    "e": "\x1b",
    "E": "\x1b",
    "f": "\f",
    "v": "\v",
    "\\": "\\",
    "'": "'",
    '"': '"',
    "?": "?",
}


def looks_like_curl(text: str) -> bool:
    """True when the text starts with a ``curl`` command (an optional ``$`` prompt before it)."""
    return bool(re.match(r"^\s*(?:\$\s+)?curl(?:\.exe)?\s", text.lstrip("﻿") + " "))


# ------------------------------------------------------------------------------------- tokenizing


def _ansi_c(text: str, start: int, line: int) -> Tuple[str, int]:
    """Read an ANSI-C ``$'…'`` string starting after the opening quote; returns text and end."""
    out: List[str] = []
    i = start
    while i < len(text):
        char = text[i]
        if char == "'":
            return "".join(out), i + 1
        if char != "\\" or i + 1 >= len(text):
            out.append(char)
            i += 1
            continue
        code = text[i + 1]
        if code in _ANSI_C:
            out.append(_ANSI_C[code])
            i += 2
        elif code in "xuU":
            width = {"x": 2, "u": 4, "U": 8}[code]
            match = re.match(r"[0-9A-Fa-f]{1,%d}" % width, text[i + 2 :])
            if not match:
                out.append("\\" + code)
                i += 2
            else:
                out.append(chr(int(match.group(0), 16)))
                i += 2 + len(match.group(0))
        elif code in "01234567":
            match = re.match(r"[0-7]{1,3}", text[i + 1 :])
            assert match is not None
            out.append(chr(int(match.group(0), 8)))
            i += 1 + len(match.group(0))
        else:
            out.append("\\" + code)
            i += 2
    raise ExchangeParseError(f"line {line}: a $'…' string is not closed", line=line)


def tokenize(command: str) -> List[Tuple[str, int]]:
    """Split a shell command into words the way bash would, without expanding anything.

    Args:
        command: The command text.

    Returns:
        ``(word, line)`` pairs; ``line`` is the 1-based line the word starts on.

    Raises:
        ExchangeParseError: For an unclosed quote, with the line it opened on.
    """
    words: List[Tuple[str, int]] = []
    current: List[str] = []
    in_word = False
    word_line = 1
    line = 1
    i = 0
    text = command.lstrip("﻿")
    while i < len(text):
        char = text[i]
        if char == "\\" and text[i + 1 : i + 2] == "\n":
            i += 2
            line += 1
            continue
        if char == "\\" and text[i + 1 : i + 3] == "\r\n":
            i += 3
            line += 1
            continue
        if char in " \t\r\n":
            if in_word:
                words.append(("".join(current), word_line))
                current, in_word = [], False
            line += char == "\n"
            i += 1
            continue
        if not in_word:
            in_word, word_line = True, line
        if char == "'":
            end = text.find("'", i + 1)
            if end < 0:
                raise ExchangeParseError(f"line {line}: a single quote is not closed", line=line)
            current.append(text[i + 1 : end])
            line += text.count("\n", i, end)
            i = end + 1
        elif char == "$" and text[i + 1 : i + 2] == "'":
            value, end = _ansi_c(text, i + 2, line)
            line += text.count("\n", i, end)
            current.append(value)
            i = end
        elif char == '"':
            j = i + 1
            opened = line
            while j < len(text) and text[j] != '"':
                if text[j] == "\\" and text[j + 1 : j + 2] in ('"', "\\", "$", "`", "\n"):
                    if text[j + 1] != "\n":
                        current.append(text[j + 1])
                    else:
                        line += 1
                    j += 2
                    continue
                line += text[j] == "\n"
                current.append(text[j])
                j += 1
            if j >= len(text):
                raise ExchangeParseError(f"line {opened}: a double quote is not closed", line=opened)
            i = j + 1
        elif char == "\\" and i + 1 < len(text):
            current.append(text[i + 1])
            i += 2
        else:
            current.append(char)
            i += 1
    if in_word:
        words.append(("".join(current), word_line))
    return words


# ---------------------------------------------------------------------------------------- parsing


def _refuse(message: str, line: int, code: str = "INPUT_UNSUPPORTED") -> ExchangeParseError:
    return ExchangeParseError(f"line {line}: {message}", code=code, line=line, index=0)


def _options(words: List[Tuple[str, int]]) -> Tuple[List[Tuple[str, str, int]], List[Tuple[str, int]]]:
    """Split the words after ``curl`` into ``(name, value, line)`` options and positional URLs."""
    options: List[Tuple[str, str, int]] = []
    urls: List[Tuple[str, int]] = []
    i = 0
    while i < len(words):
        word, line = words[i]
        i += 1
        if word == "--":
            urls.extend(words[i:])
            break
        if not word.startswith("-") or word == "-":
            urls.append((word, line))
            continue
        cluster = [word] if word.startswith("--") else []
        if not cluster:
            # A short-option cluster: -sSL, or -XPOST / -H'…' with the value attached.
            for j, letter in enumerate(word[1:], start=1):
                if letter in _SHORT_WITH_VALUE:
                    rest = word[j + 1 :]
                    cluster.append(f"-{letter}" + ("\x00" + rest if rest else ""))
                    break
                cluster.append(f"-{letter}")
        for option in cluster:
            name, attached = (option.split("\x00", 1) + [None])[:2] if "\x00" in option else (option, None)
            if name in _WITH_VALUE or name in _IGNORED_WITH_VALUE:
                if attached is None:
                    if i >= len(words):
                        raise _refuse(f"curl option {name} needs a value", line, "INPUT_MALFORMED")
                    attached = words[i][0]
                    i += 1
                if name in _WITH_VALUE:
                    options.append((_WITH_VALUE[name], attached, line))
            elif name in _FLAGS:
                options.append((_FLAGS[name], "", line))
            elif name not in _IGNORED_FLAGS:
                raise _refuse(f"the curl option {name} is not supported", line)
    return options, urls


def _data_value(kind: str, value: str, line: int) -> str:
    """One ``-d``-family value as the text curl would send."""
    if kind in ("data", "data-binary", "json") and value.startswith("@"):
        raise _refuse(f"`{value}` reads a file; paste the body into the command instead", line)
    if kind != "data-urlencode":
        return value
    equals, at = value.find("="), value.find("@")
    if at >= 0 and (equals < 0 or at < equals):
        raise _refuse(f"`--data-urlencode {value}` reads a file; paste the content instead", line)
    if equals < 0:
        return quote(value, safe="")
    name, content = value[:equals], value[equals + 1 :]
    return f"{name}={quote(content, safe='')}" if name else quote(content, safe="")


def _header(value: str, line: int) -> Optional[Json]:
    """A ``-H`` value as a header pair; ``Name:`` (empty, which removes a header in curl) is
    ``None`` and ``Name;`` is an empty value."""
    if value.startswith("@"):
        raise _refuse(f"`-H {value}` reads a file; give each header with -H", line)
    if ":" in value:
        name, _, rest = value.partition(":")
        rest = rest.strip()
        return {"name": name.strip(), "value": rest} if rest else None
    if value.endswith(";"):
        return {"name": value[:-1].strip(), "value": ""}
    raise _refuse(f"`-H {value}` is not a `Name: value` header", line, "INPUT_MALFORMED")


def parse_curl(command: Union[bytes, str]) -> Json:
    """Read one curl command into a document with one (request-only) exchange.

    Args:
        command: The command text (or UTF-8 bytes).

    Returns:
        A canonical document.

    Raises:
        ExchangeParseError: ``FORMAT_MISMATCH`` when it is not a curl command;
            ``INPUT_UNSUPPORTED`` for an option this reader does not read; ``INPUT_MALFORMED``
            for a missing URL or value — each with the line of the offending word.
    """
    text = command.decode("utf-8") if isinstance(command, bytes) else command
    words = tokenize(text)
    if words and words[0][0] == "$":
        words = words[1:]
    if not words or words[0][0] not in ("curl", "curl.exe"):
        raise ExchangeParseError("Not a curl command: it must start with `curl`", code="FORMAT_MISMATCH")
    options, urls = _options(words[1:])
    for name, value, line in options:
        if name in ("form", "upload", "config"):
            flag = {"form": "-F", "upload": "-T", "config": "-K"}[name]
            raise _refuse(f"curl {flag} is not supported; give the body with --data-raw", line)
    urls += [(value, line) for name, value, line in options if name == "url"]
    if not urls:
        raise ExchangeParseError("The curl command has no URL", line=words[0][1], index=0)
    if len(urls) > 1:
        raise _refuse("the curl command has more than one URL; give one request per command", urls[1][1])
    url = urls[0][0]
    if not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", url):
        url = f"http://{url}"
    headers = [h for name, value, line in options if name == "header" for h in [_header(value, line)] if h]
    data = [_data_value(n, v, ln) for n, v, ln in options if n in ("data", "data-raw", "data-binary", "data-urlencode")]
    json_data = [_data_value(n, v, ln) for n, v, ln in options if n == "json"]
    if data and json_data:
        raise _refuse("--json cannot be mixed with -d", next(ln for n, _, ln in options if n == "json"))
    flags = {name for name, _, _ in options}
    explicit = {h["name"].lower() for h in headers}
    implicit: List[Tuple[str, str]] = []
    for name, value, line in options:
        if name == "user":
            user = value if ":" in value else f"{value}:"
            implicit.append(("Authorization", "Basic " + base64.b64encode(user.encode("utf-8")).decode("ascii")))
        elif name == "bearer":
            implicit.append(("Authorization", f"Bearer {value}"))
        elif name == "user-agent":
            implicit.append(("User-Agent", value))
        elif name == "referer":
            implicit.append(("Referer", value))
        elif name == "cookie":
            if "=" not in value:
                raise _refuse(f"`-b {value}` reads a cookie file; give the cookies as `name=value`", line)
            implicit.append(("Cookie", value))
    body_text: Optional[str] = None
    if json_data:
        body_text = "".join(json_data)
        implicit += [("Content-Type", "application/json"), ("Accept", "application/json")]
    elif data:
        joined = "&".join(data)
        if "get" in flags:
            url += ("&" if "?" in url else "?") + joined
        else:
            body_text = joined
            implicit.append(("Content-Type", "application/x-www-form-urlencoded"))
    for name, value in implicit:
        if name.lower() not in explicit:
            headers.append({"name": name, "value": value})
            explicit.add(name.lower())
    methods = [value for name, value, _ in options if name == "request"]
    if methods:
        method = methods[-1]
    elif "head" in flags:
        method = "HEAD"
    elif body_text is not None:
        method = "POST"
    else:
        method = "GET"
    request: Json = {"method": method, "url": url, "headers": headers}
    if body_text:
        request["body"] = make_body(body_text, header_value(headers, "Content-Type"), where="body", index=0)
    exchange = normalize_exchange({"request": request}, where="exchanges[0]", index=0)
    return build_document([exchange])


# -------------------------------------------------------------------------------------- rendering


def _quote(value: str) -> str:
    """POSIX single-quoting: ``it's`` → ``'it'\\''s'``."""
    return "'" + value.replace("'", "'\\''") + "'"


def render_curl(request: Mapping) -> str:
    """Write a request side as a curl command (the inverse of :func:`parse_curl`).

    Args:
        request: A canonical request with a ``method`` and an absolute ``url``; its body, if any,
            must be text or JSON (a curl command cannot carry binary bytes portably).

    Returns:
        A multi-line command using ``-X``, ``-H`` and ``--data-raw``.

    Raises:
        ValueError: Without a method or URL, or with a base64 body.
    """
    if "method" not in request or "url" not in request:
        raise ValueError("a request needs a method and an absolute url to be written as curl")
    parts = [f"curl -X {request['method']} {_quote(request['url'])}"]
    for header in request.get("headers", []):
        parts.append(f"-H {_quote(header['name'] + (': ' + header['value'] if header['value'] else ';'))}")
    body = request.get("body")
    if body is not None:
        if "base64" in body:
            raise ValueError("a binary body cannot be written as a curl command")
        parts.append(f"--data-raw {_quote(body_bytes(body).decode('utf-8'))}")
    return " \\\n  ".join(parts) + "\n"
