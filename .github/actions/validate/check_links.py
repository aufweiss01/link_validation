#!/usr/bin/env python3
"""
check_links.py - checks external links in DITA files (.dita, .ditamap).

Usage:
  Full check of a folder (recursive, *.dita and *.ditamap):
    python check_links.py --path . [--shared-path contents/shared]
  Check of selected files or folders only (e.g. the files changed in a
  pull request; a folder is checked recursively):
    python check_links.py --path . --files a.dita contents/shared
  Further options: --timeout 10 (seconds per link), --workers 8 (links
  checked at the same time), --summary.

Checked links:
  - every href that starts with http://, https:// or mailto:,
    independent of the element (xref, link, keydef in maps, ...)

Classification (ticket DITA-053, decision of the user, 10/11 Dec 2026):
  ERROR (blocks, exit code 1):
    - HTTP 404, 410 (also at the end of a redirect)
    - domain does not exist (DNS answer "name not known")
    - invalid address, found without network access: reserved domain
      ending .invalid, .test, .example, .localhost or host localhost,
      no host, invalid host name or port
    - mailto: address not of the form local@domain.tld, or domain
      invalid as above (mail links are never requested over the network)
  OK:
    - HTTP 2xx, 401, 403 (server reachable, access restricted)
  WARNING (does not block):
    - HTTP 429, 5xx and every other status
    - timeout, connection failure, temporary DNS failure, TLS/SSL problem
  Every link is requested with GET; only the status line and headers are
  read, not the page itself.

"A wins" (--shared-path): when B is included in A as a submodule, its
folder is passed as --shared-path. Links in B are checked as well. A
link element in B whose keys are all defined in a map of A (outside
--shared-path) is overridden by A and is not checked (note in the log).

Exit codes:
  0  no blocking finding (warnings possible)
  1  at least one blocking finding
  2  call error (e.g. path missing) or unexpected crash - an incomplete
     run must never pass as "all OK"
"""

import argparse
import concurrent.futures
import http.client
import ipaddress
import os
import re
import socket
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

OK = "ok"
WARNING = "warning"
ERROR = "error"

RESERVED_TLDS = {"invalid", "test", "example", "localhost"}
BLOCKING_HTTP = {404: "page not found", 410: "page removed"}
REACHABLE_HTTP = {401: "login required", 403: "access denied"}
DEFAULT_TIMEOUT = 10
DEFAULT_WORKERS = 8
USER_AGENT = "Mozilla/5.0 (compatible; DITA link check)"
LINK_PREFIXES = ("http://", "https://", "mailto:")
LABEL_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?$")


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

def clean(value):
    """Replaces control characters (line breaks etc.) with '?'.

    Values from files (URLs, file names) must never start a new log line:
    a line beginning with '::' would be a GitHub workflow command.
    """
    return "".join("?" if ord(c) < 32 or ord(c) == 127 else c for c in str(value))


def _escape_data(value):
    return str(value).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_property(value):
    return _escape_data(value).replace(":", "%3A").replace(",", "%2C")


def annotate(level, filename, message):
    """Writes a GitHub annotation (shown in the pull request), only in Actions."""
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::{level} file={_escape_property(filename)}::{_escape_data(message)}")


def display(path):
    try:
        return Path(path).resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return Path(path).as_posix()


# ---------------------------------------------------------------------------
# Files and links
# ---------------------------------------------------------------------------

def find_link_files(root):
    """Finds *.dita and *.ditamap below root recursively, without .git."""
    root = Path(root)
    found = []
    for pattern in ("*.dita", "*.ditamap"):
        for f in root.rglob(pattern):
            if ".git" in f.relative_to(root).parts:
                continue
            if f.is_file():
                found.append(f)
    return sorted(found)


def collect_files(path, files):
    """Returns the files to check. Entries in files may be folders."""
    result = []
    if files:
        for entry in files:
            p = Path(entry)
            if p.is_dir():
                result.extend(find_link_files(p))
            elif p.is_file():
                result.append(p)
            else:
                print(f"[WARNING] File not found, not checked: {clean(entry)}")
    else:
        result = find_link_files(path)
    unique, seen = [], set()
    for f in result:
        key = f.resolve()
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return unique


def is_under(path, folder):
    try:
        Path(path).resolve().relative_to(Path(folder).resolve())
        return True
    except ValueError:
        return False


def collect_project_keys(path, shared_path):
    """Collects all keys defined in maps of A (below path, outside shared_path)."""
    keys = set()
    for f in Path(path).rglob("*.ditamap"):
        if ".git" in f.relative_to(path).parts or is_under(f, shared_path):
            continue
        try:
            root = ET.parse(f).getroot()
        except ET.ParseError:
            continue  # reported when the file itself is checked
        for elem in root.iter():
            keys.update(elem.get("keys", "").split())
    return keys


def extract_links(filepath):
    """Returns ([(url, keys), ...], parse_error) for one file."""
    try:
        root = ET.parse(filepath).getroot()
    except ET.ParseError as e:
        return [], str(e)
    links, seen = [], set()
    for elem in root.iter():
        href = elem.get("href", "").strip()
        if not href.lower().startswith(LINK_PREFIXES):
            continue
        entry = (href, tuple(elem.get("keys", "").split()))
        if entry not in seen:
            seen.add(entry)
            links.append(entry)
    return links, None


# ---------------------------------------------------------------------------
# Checks without network access
# ---------------------------------------------------------------------------

def host_problem(host, mail=False):
    """Returns the reason why a host is invalid, or None."""
    if not mail:
        try:
            ipaddress.ip_address(host)
            return None
        except ValueError:
            pass
    try:
        ascii_host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return "invalid host name"
    labels = ascii_host.rstrip(".").split(".")
    if not all(LABEL_RE.match(label) for label in labels):
        return "invalid host name"
    if labels[-1] in RESERVED_TLDS:
        return f"reserved domain .{labels[-1]} (never reachable)"
    if mail and len(labels) < 2:
        return "domain without top-level domain"
    return None


def static_problem(url):
    """Returns the reason why a link is invalid regardless of the network, or None."""
    parts = urllib.parse.urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme == "mailto":
        addresses = urllib.parse.unquote(parts.path).split(",")
        for address in addresses:
            address = address.strip()
            if not address:
                return "mailto link without e-mail address"
            if address.count("@") != 1:
                return f"invalid e-mail address '{address}'"
            local, domain = address.split("@")
            if not local or not domain or any(c.isspace() for c in address):
                return f"invalid e-mail address '{address}'"
            problem = host_problem(domain, mail=True)
            if problem:
                return f"e-mail address '{address}': {problem}"
        return None
    try:
        parts.port
    except ValueError:
        return "invalid port"
    host = parts.hostname
    if not host:
        return "address without host"
    return host_problem(host)


# ---------------------------------------------------------------------------
# Check over the network
# ---------------------------------------------------------------------------

def request_url(url):
    """Returns the URL in a form urllib can send (IDN host, encoded path)."""
    parts = urllib.parse.urlsplit(url)
    netloc = parts.netloc
    host = parts.hostname or ""
    try:
        ascii_host = host.encode("idna").decode("ascii")
        if ascii_host != host:
            userinfo = parts.netloc.rpartition("@")[0]
            netloc = (userinfo + "@" if userinfo else "") + ascii_host
            if parts.port is not None:
                netloc += f":{parts.port}"
    except UnicodeError:
        pass
    safe = "/%:@!$&'()*+,;=-._~"
    return urllib.parse.urlunsplit((
        parts.scheme, netloc,
        urllib.parse.quote(parts.path, safe=safe),
        urllib.parse.quote(parts.query, safe=safe + "?"),
        "",  # the fragment is never sent to the server
    ))


def classify_http(code):
    if code in BLOCKING_HTTP:
        return ERROR, f"HTTP {code} ({BLOCKING_HTTP[code]})"
    if code in REACHABLE_HTTP:
        return OK, f"HTTP {code} (reachable, {REACHABLE_HTTP[code]})"
    if code == 429:
        return WARNING, "HTTP 429 (too many requests)"
    if 500 <= code < 600:
        return WARNING, f"HTTP {code} (server error)"
    return WARNING, f"HTTP {code}"


def classify_reason(reason):
    if isinstance(reason, socket.gaierror):
        if reason.errno == socket.EAI_NONAME:
            return ERROR, "domain does not exist (DNS)"
        return WARNING, f"DNS lookup failed temporarily ({clean(reason)})"
    if isinstance(reason, ssl.SSLError):
        return WARNING, f"TLS/SSL problem ({clean(reason)})"
    if isinstance(reason, TimeoutError):
        return WARNING, "timeout"
    return WARNING, f"connection failed ({clean(reason)})"


def check_link(url, timeout):
    """Requests a link with GET. Returns (status, reason)."""
    request = urllib.request.Request(
        request_url(url),
        headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return OK, f"HTTP {response.status}"
    except urllib.error.HTTPError as e:
        e.close()
        return classify_http(e.code)
    except urllib.error.URLError as e:
        return classify_reason(e.reason)
    except TimeoutError:
        return WARNING, f"timeout after {timeout} s"
    except ssl.SSLError as e:
        return WARNING, f"TLS/SSL problem ({clean(e)})"
    except (OSError, http.client.HTTPException, ValueError) as e:
        return WARNING, f"could not be checked ({clean(e)})"


def safe_check_link(url, timeout):
    try:
        return check_link(url, timeout)
    except Exception as e:  # one link must never stop the whole run
        return WARNING, f"could not be checked ({clean(e)})"


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------

def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Checks external links (http, https, mailto) in DITA files."
    )
    parser.add_argument("--path", default=".",
                        help="Repository folder (default: .). Checked completely "
                             "unless --files is given.")
    parser.add_argument("--files", nargs="+",
                        help="Check only these files; a folder is checked recursively.")
    parser.add_argument("--shared-path", default="",
                        help="Folder of B as a submodule in A (e.g. contents/shared). "
                             "Link keys of B that A defines again are not checked.")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT,
                        help=f"Timeout in seconds per link (default: {DEFAULT_TIMEOUT}).")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS,
                        help=f"Links checked at the same time (default: {DEFAULT_WORKERS}).")
    parser.add_argument("--summary", action="store_true",
                        help="Print a summary at the end.")
    args = parser.parse_args(argv)
    if args.timeout < 1 or args.workers < 1:
        parser.error("--timeout and --workers must be at least 1")
    return args


def run(args):
    path = Path(args.path)
    if not path.is_dir():
        print(f"[ERROR] Path not found: {clean(args.path)}")
        return 2

    shared = Path(args.shared_path) if args.shared_path else None
    if shared is not None and not shared.is_dir():
        print(f"[NOTE] Shared path not found, no keys of B are overridden: "
              f"{clean(args.shared_path)}")
        shared = None
    project_keys = collect_project_keys(path, shared) if shared else set()

    files = collect_files(path, args.files)
    occurrences = {}  # url -> [file, ...] in file order
    parse_warnings = overridden = 0
    for f in files:
        links, parse_error = extract_links(f)
        if parse_error:
            parse_warnings += 1
            msg = f"XML error, links not checked: {clean(parse_error)}"
            print(f"[WARNING] {clean(display(f))}: {msg}")
            annotate("warning", display(f), msg)
            continue
        in_shared = shared is not None and is_under(f, shared)
        for url, keys in links:
            if in_shared and keys and set(keys) <= project_keys:
                overridden += 1
                print(f"[NOTE] {clean(display(f))}: key {clean(' '.join(keys))} "
                      f"is defined again in A, link not checked: {clean(url)}")
                continue
            occurrences.setdefault(url, [])
            if f not in occurrences[url]:
                occurrences[url].append(f)

    results, to_check = {}, []
    for url in occurrences:
        problem = static_problem(url)
        if problem:
            results[url] = (ERROR, f"invalid address: {problem}")
        elif url.lower().startswith("mailto:"):
            results[url] = (OK, "e-mail address well-formed (not requested)")
        else:
            to_check.append(url)

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        for url, result in zip(
            to_check, pool.map(lambda u: safe_check_link(u, args.timeout), to_check)
        ):
            results[url] = result

    errors = warnings = 0
    files_with_findings = set()
    for f in files:
        for url, found_in in occurrences.items():
            if f not in found_in:
                continue
            status, reason = results[url]
            if status == OK:
                continue
            name = display(f)
            files_with_findings.add(name)
            if status == ERROR:
                errors += 1
                print(f"[ERROR] {clean(name)}: {clean(url)} - {reason}")
                annotate("error", name, f"Broken link (blocks the merge): {url} - {reason}")
            else:
                warnings += 1
                print(f"[WARNING] {clean(name)}: {clean(url)} - {reason}")
                annotate("warning", name,
                         f"Link could not be confirmed (does not block): {url} - {reason}")

    if args.summary:
        print()
        print("-- Link check summary ------------------------------")
        print(f"   Files:             {len(files)}")
        print(f"   Links (unique):    {len(occurrences)}")
        print(f"   Errors (block):    {errors}")
        print(f"   Warnings:          {warnings + parse_warnings}")
        print(f"   Overridden by A:   {overridden}")
        if files_with_findings:
            print("   Files with findings:")
            for name in sorted(files_with_findings):
                print(f"     - {clean(name)}")
        print("----------------------------------------------------")

    if errors:
        print(f"[ERROR] Link check: {errors} blocking finding(s). Correct or remove "
              f"the links listed above (in A, a link key of B can be defined again).")
        return 1
    if warnings or parse_warnings:
        print(f"OK Link check: no blocking finding; {warnings + parse_warnings} "
              f"warning(s) do not block the merge.")
    elif occurrences:
        print(f"OK Link check: all {len(occurrences)} links OK.")
    else:
        print("OK Link check: no external links found.")
    return 0


def main(argv=None):
    try:
        return run(parse_args(argv))
    except SystemExit:
        raise
    except Exception as e:
        print(f"::error::check_links.py aborted - unexpected error: {clean(e)}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
