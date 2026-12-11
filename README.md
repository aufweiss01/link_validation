# link_validation

Module D of the modular DITA document management (configuration
protocol, section 7 D). Checks external links (`http`, `https`,
`mailto`) in DITA content (`.dita`, `.ditamap`) of A (with B) or of B
alone. Customer-neutral, exists once, mandatory for every product (no
`vars.USE_MODULE_X` needed).

## What this repository is responsible for - and what not

- **Responsible:** finding external links (every `href` starting with
  `http://`, `https://` or `mailto:`, also `keydef` in maps such as
  `sh.links.external.ditamap`), checking them and classifying the result
  as blocking error, warning or OK (see below).
- **Not responsible:** DTD and reference integrity, including `keyref`
  and `conref` (module C), metadata (module E), terminology (module F),
  naming (module Q), PDF/HTML publication (modules G/H).

## Structure

```
link_validation/
├── README.md                            <- this file
├── .gitignore
├── .github/actions/validate/
│   ├── action.yml                       <- composite action, called by A/B
│   └── check_links.py                   <- link search, checks, classification
└── tests/
    ├── test_check_links.py              <- unit tests (no internet access needed)
    └── manual_livetest/
        └── sample_links.dita            <- real links for a one-time manual live test
```

## Call from A or B

```yaml
- uses: <org>/link_validation/.github/actions/validate@v2.0.0
  with:
    path: .
    files: ${{ steps.link-mode.outputs.files }}   # empty = complete check
    shared-path: contents/shared                  # only in A with B included, otherwise empty
    timeout: '10'
```

| Input | Required | Meaning |
|---|---|---|
| `path` | no (default `.`) | Repository folder. Checked completely if `files` is empty. |
| `files` | no | Files or folders to check, separated by spaces (e.g. the files changed in a pull request). A folder is checked recursively. A file that does not exist is a warning. |
| `shared-path` | no | Folder of B as a submodule in A. Links of B are checked as well; a link key of B that A defines again is not checked ("A wins"). Empty in B and in A without B. A folder that does not exist is only a note. |
| `timeout` | no (default `10`) | Timeout in seconds per link. |

The version (`@v2.0.0`) is entered explicitly by the calling pipeline (A
**and** B) and never updated automatically (protocol section 6). The
`validate.yml` of A and B decides which files D gets:

- **Pull request:** the changed `.dita`/`.ditamap` files; in A also
  `contents/shared` if the pull request changes the state of submodule B.
  Nothing to check: D is skipped.
- **Push on `develop`:** empty list, D checks the whole repository (in A
  including B).

## Classification

| Result | Classification |
|---|---|
| HTTP 404, 410 (also at the end of a redirect) | **error - blocks** |
| Domain does not exist (DNS answer "name not known") | **error - blocks** |
| Invalid address, found without network access: domain ending `.invalid`, `.test`, `.example`, `.localhost` or host `localhost`, no host, invalid host name or port | **error - blocks** |
| `mailto:` not of the form `local@domain.tld`, or domain invalid as above | **error - blocks** |
| HTTP 2xx, 401, 403 (server reachable, access restricted) | OK |
| HTTP 429, 5xx, every other status | warning |
| Timeout, connection failure, temporary DNS failure, TLS/SSL problem | warning |

- Every web link is requested with **GET** (not HEAD - some servers
  answer HEAD wrongly); only the status line and headers are read, not
  the page itself. Redirects are followed and judged by their target.
- **Mail links** are never requested over the network; only the form of
  the address and its domain ending are checked.
- The same address in several files is requested only once; up to 8
  links are checked at the same time.
- **Errors and warnings** are listed in the log and shown as annotations
  in the pull request (red or yellow). Warnings do not block the merge -
  look at them anyway.
- **"A wins":** with `shared-path`, a link element in B whose keys are
  all defined in a map of A (outside B) is skipped and named in the log
  as `[NOTE] ... is defined again in A`. A broken link key of B can
  therefore be corrected in A by defining the same key there (e.g. in
  `contents/maps/links.external.ditamap`), without waiting for a change
  in B.
- **Fresh B:** the link keys in `sh.links.external.ditamap` point to
  `example.invalid` and block until real addresses are entered or the
  keys are removed (intended).

## Exit codes

| Code | Meaning |
|---|---|
| 0 | no blocking finding (warnings possible) |
| 1 | at least one blocking finding |
| 2 | usage error (e.g. `path` does not exist) or unexpected crash (additionally `::error::` in the log) - an incomplete run never passes as "all OK" |

## Version history

| Version | Changes |
|---|---|
| `v2.0.0` | Broken links block (exit code 1, see "Classification"); GET instead of HEAD; `mailto:` links checked; links of B checked in A, input `shared-path` ("A wins"); inputs `pfad`/`dateien` renamed to `path`/`files`; all texts in English; inputs passed via `env`; links checked in parallel; crash returns exit code 2; no `OPEN_ISSUES.md` (open points as tickets). |
| `v1.0.0` | First version: HEAD request per link, defects only as warnings, always exit code 0. |

## Running the checks locally

Unit tests (from the folder `link_validation`; no internet access
needed, the tests use mocked answers and a small server on 127.0.0.1):

```
python -m unittest discover -s tests -v
```

Manual live test against real addresses:

```
python .github/actions/validate/check_links.py --path tests/manual_livetest --summary
```

Expected: the lines of `sample_links.dita` marked "Expected ERROR" are
listed as `[ERROR]`, the one marked "Expected WARNING" as `[WARNING]`
(after about 10 seconds), exit code 1. Behind a proxy (company network)
results can differ, e.g. an unknown domain appears as a warning.

Requires Python 3.14 locally.
