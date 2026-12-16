#!/usr/bin/env python3
"""Fetch download statistics for the packages listed in _data/packages.yml.

Input : _data/packages.yml — a `purls:` list of Package URLs (pkg:npm/...,
        pkg:pypi/... or pkg:docker/...?repository_url=ghcr.io).
Output: _data/package_stats.yml — JSON (a valid subset of YAML), so Jekyll
        parses it as a data file. This is a build-time artifact: it is
        regenerated on every deploy and is NOT committed to the repo (it is
        gitignored).

There is no committed seed — the daily figures would drift and mislead. On a total failure we write
nothing and the /packages/ page falls back to its empty state; a single package
that errors is recorded with an `error` field rather than aborting the run. Only
the stdlib is used (no PyYAML / requests), so it runs anywhere Python 3 does.

Two package registries, one record shape. Everything downstream — the combined
chart, the sparklines, the movers board, the release heatmap, the catalogue
table — reads the same fields regardless of where a package came from, so
`collect` normalises both registries into one dict and nothing after it
branches on `registry` except for display.

Container images are the exception, and are kept apart on purpose. GHCR
publishes an all-time pull count and only the last 30 days of daily pulls, so
an image has no 12-month series to put in the combined chart, the sparklines
or the movers; and its tags are the same releases its npm package already
counts, so they stay out of the heatmap. `collect_image` fills the same record
shape (with `dl_total` and no `dl_year`), the catalogue gives every image a row
of its own, and the totals count images and pulls separately from packages and
downloads.

Data sources (no auth required):
  npm
  - https://api.npmjs.org/downloads/range/<start>:<end>/<pkg>  daily series —
        the day/week/month/year totals are all summed from this one response,
        so we make a single download request per package (see `_get_json`).
  - https://registry.npmjs.org/<pkg>                           metadata
  PyPI
  - https://pypistats.org/api/packages/<pkg>/overall           daily series.
        PyPI itself publishes no download counts; pypistats.org is the public
        front end for the BigQuery dataset that carries them. Mirror traffic is
        excluded — it is bandersnatch cloning the index, not installs, and it
        outnumbers the real figure several times over.
  - https://pypi.org/pypi/<pkg>/json                           metadata
  - the latest wheel's `entry_points.txt`                      console scripts
  GHCR (ghcr.io)
  - https://ghcr.io/token, then /v2/<image>/tags/list, the `latest` manifest
        and its config blob                                    tags, platforms,
        size and the image's OCI labels (anonymous pull token)
  - https://github.com/orgs/<owner>/packages/container/package/<image>
        GitHub's public package page — the only place pull counts are
        published (the REST API needs a token and has no counts). Its "Total
        downloads" figure and its 30-day bar chart are read out of the HTML;
        if GitHub changes that markup the figures read as unavailable and the
        build warns, as for a failed download request.

The metadata document is far richer than the download counts, and nearly every
extra field below comes out of that *same* response. The /packages/ page is a
catalogue of command-line tools, not a download leaderboard, so we keep what
makes each package recognisable (the command it installs, its keywords, real
example invocations lifted from its README) and the full publish history the
release heatmap is drawn from.

The one request neither registry document covers is the PyPI console-script
name: npm puts `bin` in the registry JSON, but PyPI exposes entry points
nowhere in its API — they live inside the wheel. Hence `wheel_console_scripts`,
which reads that one member out of the archive. A hand-maintained name in the
config would go stale silently, which is worse than one extra request.
"""
import configparser
import io
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections import Counter
from datetime import date, timedelta

CONFIG = "_data/packages.yml"
OUT = "_data/package_stats.yml"
UA = {"User-Agent": "sebs.github.io build (package stats)"}
TIMEOUT = 30
# api.npmjs.org answers bursts of requests with HTTP 429 and keeps doing so for
# longer than a 31s backoff (1+2+4+8+16) — the scheduled builds lost a package's
# numbers that way. Eight attempts with the 30s cap wait 91s in all.
RETRIES = 8
MAX_BACKOFF = 30

# Minimum gap between two api.npmjs.org download requests. Back to back, the
# ~20th package in a run trips the rate limit; spaced out, none does.
NPM_DOWNLOADS_INTERVAL = 1.0
_last_request = {}

# Registries we know how to resolve. `label` is what the page prints; `runtime`
# labels the interpreter constraint each ecosystem records (npm `engines.node`,
# PyPI `requires_python`).
REGISTRIES = {
    "npm": {"label": "npm", "runtime": "Node"},
    "pypi": {"label": "PyPI", "runtime": "Python"},
    "docker": {"label": "Docker", "runtime": "Platforms"},
}

# The one container registry resolved: the only one these images are on, and
# the only one whose pull counts are public. A `pkg:docker` PURL names it with
# the `repository_url` qualifier; without one a docker PURL means Docker Hub.
GHCR = "ghcr.io"

# Minimum gap between two github.com package-page requests: they are HTML
# pages, not an API, and a burst of ~70 of them invites a 429.
GITHUB_PAGE_INTERVAL = 1.0

# Manifest types asked for on `latest`: a multi-platform index, or a single
# image manifest when only one platform was pushed.
OCI_ACCEPT = ", ".join((
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
))

# A tag that names a release (0.10.0, v1.2, 1.0.0-rc.1), as opposed to
# `latest`, a branch or a commit tag.
VERSION_TAG = re.compile(r"v?\d+(\.\d+)+([-+][\w.]+)?$")

# Ceiling on the wheel we download for its entry points. A pure-Python CLI wheel
# is tens of kilobytes; anything past this is shipping compiled artefacts and is
# not worth pulling into a page build for one filename.
MAX_WHEEL_BYTES = 8 * 1024 * 1024

# Aggregate-chart geometry (inline SVG viewBox is "0 0 100 40" in the template).
CHART_W, CHART_H, CHART_WEEKS = 100, 40, 52

# Per-package sparkline geometry (viewBox "0 0 100 24"), drawn in the table.
SPARK_W, SPARK_H, SPARK_WEEKS = 100, 24, 26

# A package needs this many downloads in the *preceding* 30 days before we are
# willing to call a change in its numbers a trend. Below it, a handful of CI
# runs swings the percentage into the hundreds and the movers board becomes
# noise.
MOVER_FLOOR = 40

# A change smaller than this (in percent) is not a move, however steady.
MOVER_MIN_PCT = 10

# Cap on example commands kept per package (see `readme_examples`), and the
# longest one we keep: a longer line wraps awkwardly on a phone.
MAX_EXAMPLES = 4
MAX_EXAMPLE_LEN = 80

# Fenced-code languages treated as shell. An unlabelled fence counts too.
SHELL_LANGS = {"", "bash", "sh", "shell", "console", "zsh", "shell-session"}

# Commands that run a package without installing it, per registry — a README
# line starting with one of these is an example of *this* package when the
# package (or one of its commands) is the next word along. `pipx run foo` and
# `uv run foo` put a subcommand in between; `_runner_target` skips it.
RUNNERS = {"npm": {"npx"}, "pypi": {"uvx", "pipx", "uv"}}
RUNNER_SUBCOMMANDS = {"run", "tool"}

# Keywords (almost) every package carries. They describe the family, not the
# package, so they are left out of each package's keyword list.
FAMILY_KEYWORDS = {"cli", "api-client", "germany"}
MAX_KEYWORDS = 6

# Release-heatmap intensity: a cell with at least HEAT_STEPS[i] releases is
# level i+1. Fixed, roughly logarithmic steps rather than a linear scale — a
# single release is the common case and has to stay visible next to the days
# the whole CLI family was published at once. Months range from one release to
# a few hundred, so the top steps reach that far; the page reads the steps
# from the heatmap data for its legend and copy, and _packages.scss styles one
# shade per level (1-5).
HEAT_STEPS = (1, 3, 10, 30, 100)
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
          "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _pace(key, interval):
    """Sleep until `interval` seconds have passed since the last `key` request."""
    wait = _last_request.get(key, 0.0) + interval - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    _last_request[key] = time.monotonic()


def _get_json(url, headers=None):
    """GET + parse JSON; see `_fetch`."""
    return json.loads(_fetch(url, headers)[1])


def _fetch(url, headers=None):
    """GET, retrying on 429/5xx with backoff (honours Retry-After). Returns the
    URL the response came from (after redirects) and the body.

    api.npmjs.org rate-limits bursty traffic with HTTP 429. With one download
    request per package this is rarely hit, but a retry keeps a transient 429
    from zeroing out a package's numbers for the whole build.
    """
    for attempt in range(RETRIES):
        req = urllib.request.Request(url, headers={**UA, **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return resp.geturl(), resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == RETRIES - 1:
                raise
            # Never wait less than the exponential step: api.npmjs.org sends
            # `Retry-After: 0` with its 429s, and honouring that literally
            # burns every retry in a fraction of a second.
            retry_after = (exc.headers.get("Retry-After") or "").strip()
            delay = max(int(retry_after) if retry_after.isdigit() else 0, 2 ** attempt)
            time.sleep(min(delay, MAX_BACKOFF))
        except OSError:
            # Timeouts and dropped connections (URLError, TimeoutError,
            # ConnectionResetError). From the CI runners a single download
            # request occasionally hangs until TIMEOUT; without a retry that
            # package's series comes back empty and the table shows 0/yr.
            if attempt == RETRIES - 1:
                raise
            time.sleep(min(2 ** attempt, MAX_BACKOFF))
    raise RuntimeError(f"exhausted retries for {url}")   # unreachable


def _get_bytes(url, cap):
    """GET raw bytes, refusing a body over `cap`. None on any failure.

    Reads one byte past the cap so an oversized body is recognised without
    pulling the whole thing into memory.
    """
    req = urllib.request.Request(url, headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            body = resp.read(cap + 1)
    except Exception:  # noqa: BLE001
        return None
    return None if len(body) > cap else body


def parse_purl(purl):
    """`pkg:<type>/[@scope/]name[@version][?quals][#subpath]` -> (type, name).

    Returns None for anything that is not a PURL of a registry in REGISTRIES.
    PyPI names are normalised per PEP 503 (lowercase, runs of `-_.` collapsed to
    a single `-`), which is the form both pypi.org and pypistats.org index under.
    A docker PURL resolves only with `repository_url=ghcr.io`
    (`pkg:docker/owner/image?repository_url=ghcr.io`), to the image reference
    `ghcr.io/owner/image`.
    """
    purl = purl.strip()
    if not purl.startswith("pkg:"):
        return None
    rest = purl[len("pkg:"):]
    kind, _, rest = rest.partition("/")
    kind = kind.lower()
    if kind not in REGISTRIES or not rest:
        return None
    rest = rest.split("#", 1)[0]                    # drop the subpath
    rest, _, quals = rest.partition("?")
    rest = urllib.parse.unquote(rest)               # %40 -> @, %2f -> /
    if kind == "docker":
        registry = (urllib.parse.parse_qs(quals).get("repository_url") or [""])[0]
        if re.sub(r"^https?://", "", registry).strip("/").lower() != GHCR:
            return None
        rest = rest.split("@", 1)[0].lower()        # drop @version / @digest
        return (kind, f"{GHCR}/{rest}") if rest.count("/") == 1 else None
    if kind == "npm":
        if rest.startswith("@"):                    # scoped: keep the first @
            at = rest.find("@", 1)
            if at != -1:
                rest = rest[:at]
        else:
            rest = rest.split("@", 1)[0]            # drop @version
    else:
        rest = rest.split("@", 1)[0]
        rest = re.sub(r"[-_.]+", "-", rest).lower()
    return (kind, rest) if rest else None


def read_purls(path):
    """Pull purls from the config's YAML list items, without a PyYAML dependency.

    Matches `  - pkg:...` lines only, so the `pkg:...` examples in the file's
    `#` comments are ignored. Surrounding quotes are stripped.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.readlines()
    except OSError as exc:
        print(f"cannot read {path}: {exc}", file=sys.stderr)
        return []
    purls = []
    for line in lines:
        m = re.match(r"\s*-\s*['\"]?(pkg:[^\s'\"]+)", line)
        if m:
            purls.append(m.group(1))
    return purls


def _api_name(pkg):
    """Path segment for the npm APIs (scope slash must be percent-encoded)."""
    return pkg.replace("/", "%2f") if pkg.startswith("@") else pkg


def _tail_sum(daily, days):
    """Sum the last `days` *calendar* days of a {date: count} series, ending on
    its newest day. None if the series is empty.

    Replaces the per-period api.npmjs.org `point` calls: the last-year daily
    series (already fetched for the chart) contains every period, so one request
    per package covers day/week/month/year and keeps us under the rate cap.

    Counting calendar days rather than the last `days` entries matters because
    pypistats omits days with no downloads entirely. Slicing the key list would
    silently reach back weeks for a quiet package and report it as a week's
    worth. npm returns explicit zeros, so for npm the two agree.
    """
    if not daily:
        return None
    end = max(daily)
    start = (date.fromisoformat(end) - timedelta(days=days - 1)).isoformat()
    return sum(c for d, c in daily.items() if start <= d <= end)


def npm_daily_series(pkg):
    """Last year of downloads as a {date: count} dict (empty on failure).

    Uses an *explicit* `<start>:<end>` range rather than the `last-year`
    relative window on purpose: npm's relative-period endpoints
    (last-week/last-year) lag several days behind the explicit range. A package
    published in the last few days therefore reports an all-zero series under
    `last-year` even though its downloads are already visible via an explicit
    range (and on npmjs.com), zeroing out every dl_* figure for that package.
    """
    end = date.today()
    start = end - timedelta(days=365)
    _pace("npm-downloads", NPM_DOWNLOADS_INTERVAL)
    try:
        data = _get_json(f"https://api.npmjs.org/downloads/range/{start}:{end}/{_api_name(pkg)}")
        days = data.get("downloads") or []
    except Exception as exc:  # noqa: BLE001
        print(f"  downloads unavailable: {exc}", file=sys.stderr)
        return {}
    return {d["day"]: int(d.get("downloads") or 0) for d in days if d.get("day")}


def pypi_daily_series(pkg):
    """Last year of downloads as a {date: count} dict (empty on failure).

    `overall` returns the package's whole history in one response, so it is
    clipped to the same 365-day window npm is fetched over — otherwise a
    long-lived package would out-scale the chart against its own past rather
    than against the other packages. Days with no downloads are absent from the
    response rather than zero; every consumer here reads the series through
    `.get(day, 0)` against a shared calendar, so the gaps read as zeroes.
    """
    try:
        data = _get_json(f"https://pypistats.org/api/packages/{pkg}/overall?mirrors=false")
        rows = data.get("data") or []
    except Exception as exc:  # noqa: BLE001
        print(f"  downloads unavailable: {exc}", file=sys.stderr)
        return {}
    cutoff = (date.today() - timedelta(days=365)).isoformat()
    return {r["date"]: int(r.get("downloads") or 0)
            for r in rows if r.get("date") and r["date"] >= cutoff}


def _trim_incomplete_tail(dates, daily):
    """Drop trailing days the registries haven't finished aggregating yet.

    Both registries' counts for the most recent day or two are partial — the
    data lags — so the final days sit far below normal volume (today is usually
    0). Left in, they drag the last weekly bucket toward zero and the chart
    looks like it falls off a cliff. Compare each trailing day to the typical
    recent daily volume and drop it while it looks partial, so the series ends
    on the last day that has complete data.
    """
    if len(dates) < 30:
        return dates
    window = sorted(daily[d] for d in dates[-30:-3])   # exclude the maybe-partial tail
    baseline = window[len(window) // 2]                # median daily volume
    cutoff = baseline * 0.4
    end = len(dates)
    while end and daily[dates[end - 1]] < cutoff:
        end -= 1
    return dates[:end]


def weekly_totals(daily, days):
    """7-day totals over the sorted `days`, as (week_start_dates, totals),
    oldest -> newest. Days missing from `daily` count as zero.

    Buckets are anchored at the *newest* day so the final one is always a
    complete week; the short remainder falls at the old end and is dropped.
    (Bucketing from the oldest day instead leaves a 1-6 day final bucket that
    dips to near-zero.)
    """
    starts, totals = [], []
    for stop in range(len(days), 6, -7):
        starts.append(days[stop - 7])
        totals.append(sum(daily.get(d, 0) for d in days[stop - 7:stop]))
    return starts[::-1], totals[::-1]


def aggregate_chart(daily_by_date, days):
    """Bucket a {date: total} series into ~52 weekly totals and pre-render the
    SVG geometry for one combined area chart. Returns a dict the template drops
    straight into an inline <svg viewBox="0 0 100 40">; `values` and `starts`
    feed the chart's hover readout."""
    if len(days) < 14:
        return None
    starts, weeks = weekly_totals(daily_by_date, days)
    starts, weeks = starts[-CHART_WEEKS:], weeks[-CHART_WEEKS:]
    if len(weeks) < 2:
        return None

    peak = max(weeks) or 1
    n = len(weeks)
    pts = []
    for i, w in enumerate(weeks):
        x = round(i / (n - 1) * CHART_W, 2)
        y = round(CHART_H - (w / peak) * CHART_H, 2)
        pts.append(f"{x},{y}")
    line = " ".join(pts)
    area = f"0,{CHART_H} {line} {CHART_W},{CHART_H}"   # closed polygon for the fill
    return {
        "line_points": line,
        "area_points": area,
        "peak_week": peak,
        "weeks": n,
        "start": starts[0],                            # first day of the first plotted week
        "end": days[-1],
        "values": weeks,
        "starts": starts,
    }


def sparkline(daily, days):
    """The last SPARK_WEEKS weekly totals as a polyline for an inline
    <svg viewBox="0 0 100 24">, plus the end point (drawn as a dot) and the
    figures the row's aria-label reads out. None without two weeks of data."""
    _, weeks = weekly_totals(daily, days)
    weeks = weeks[-SPARK_WEEKS:]
    if len(weeks) < 2:
        return None
    peak = max(weeks)
    n = len(weeks)
    pad = 2                                   # keeps the stroke and dot inside the box
    span = SPARK_H - 2 * pad
    pts = []
    for i, w in enumerate(weeks):
        x = round(i / (n - 1) * SPARK_W, 2)
        y = round(SPARK_H - pad - (w / peak * span if peak else 0), 2)
        pts.append((x, y))
    return {
        "points": " ".join(f"{x},{y}" for x, y in pts),
        "end_x": pts[-1][0],
        "end_y": pts[-1][1],
        "peak": peak,
        "last": weeks[-1],
        "weeks": n,
    }


def trend(daily, days):
    """The last 30 complete days against the 30 before them.

    None when there is not enough history, or when the earlier window sits
    below MOVER_FLOOR (see there for why)."""
    if len(days) < 60:
        return None
    now = sum(daily.get(d, 0) for d in days[-30:])
    before = sum(daily.get(d, 0) for d in days[-60:-30])
    if before < MOVER_FLOOR:
        return None
    return {"pct": round((now - before) / before * 100), "now": now, "before": before}


def movers(packages, n=3):
    """The biggest risers and fallers by `trend`, at most `n` each way."""
    rated = [p for p in packages if p.get("trend") and abs(p["trend"]["pct"]) >= MOVER_MIN_PCT]
    up = sorted((p for p in rated if p["trend"]["pct"] > 0), key=lambda p: -p["trend"]["pct"])
    down = sorted((p for p in rated if p["trend"]["pct"] < 0), key=lambda p: p["trend"]["pct"])

    def slim(p):
        return {"name": p["name"], "command": p.get("command") or "", **p["trend"]}

    if not up and not down:
        return None
    return {"up": [slim(p) for p in up[:n]], "down": [slim(p) for p in down[:n]]}


# An API's MCP server is published as `<api>-mcp`, beside its `<api>-cli`.
SERVER_SUFFIX = "-mcp"


def is_server(p):
    """An MCP server package (an image of one is not a package; see `is_image`)."""
    return p["name"].endswith(SERVER_SUFFIX) and bool(p.get("bin")) and not is_image(p)


def is_image(p):
    return p["registry"] == "docker"


def mcp_add_command(p):
    """The line that registers an MCP server with Claude Code, or "".

    The server's name in Claude is the API's: `dwd-mcp` registers as `dwd`.
    """
    if is_server(p):
        return f"claude mcp add {p['command'].removesuffix(SERVER_SUFFIX)} -- {p['command']}"
    if is_image(p) and p["name"].endswith(SERVER_SUFFIX):
        api = short_name(p["name"]).removesuffix(SERVER_SUFFIX)
        return f"claude mcp add {api} -- docker run -i --rm {p['name']}:latest"
    return ""


def short_name(pkg):
    """`@scope/name` -> `name`; the scope is the same for most of the family."""
    return pkg.rsplit("/", 1)[-1]


def release_heatmap(packages, today):
    """Year-by-month grid of every release.

    One row per calendar year from the first release to this one — including
    years without a release, whose empty rows are part of the story — and 12
    month columns. Each cell carries its count `n`, intensity level `l` (see
    HEAT_STEPS) and, when it has releases, its month-start date `d` and a label
    `p` naming them; `f` marks months still in the future.
    """
    events = sorted(
        (day, p.get("command") or short_name(p["name"]), ver)
        for p in packages
        for day, ver in p.get("_releases") or []
    )
    if not events:
        return None

    cells_by_key = {}
    for day, who, ver in events:
        d = date.fromisoformat(day)
        cells_by_key.setdefault((d.year, d.month), []).append(f"{who} {ver}")

    # Through this year, or the last release if one is somehow dated ahead of
    # it — an empty `years` would leave the section claiming releases it does
    # not draw.
    last_year = max(today.year, int(events[-1][0][:4]))
    years = []
    for year in range(int(events[0][0][:4]), last_year + 1):
        cells = []
        for month in range(1, 13):
            start = date(year, month, 1)
            hits = cells_by_key.get((year, month), [])
            n = len(hits)
            cell = {"n": n, "l": sum(n >= step for step in HEAT_STEPS)}
            if n:
                cell["d"] = start.isoformat()
                cell["p"] = ", ".join(hits[:6]) + (f" and {n - 6} more" if n > 6 else "")
            if start > today:
                cell["f"] = 1
            cells.append(cell)
        years.append({"year": year, "count": sum(c["n"] for c in cells), "cells": cells})

    per_day = Counter(day for day, _, _ in events)
    return {
        "total": len(events),
        "first": events[0][0],
        "years": years,
        "quiet": [y["year"] for y in years if not y["count"]],
        "busiest": [{"date": d, "n": n} for d, n in per_day.most_common(3)],
        # Column axis labels, one per month column.
        "months": list(MONTHS),
        # Lower bound of each intensity level, for the legend and its copy.
        "steps": list(HEAT_STEPS),
    }


def safe_url(value):
    """An `http(s)://` URL, or "" — anything else is dropped.

    `homepage` and `repository.url` are free-form strings written by whoever
    published the package. They end up in `href`s, so a `javascript:` (or
    `data:`) URL would run on click; only the two schemes a link needs survive.
    """
    url = (value or "").strip()
    return url if re.match(r"https?://[^\s\"'<>]+$", url) else ""


def iso_day(value):
    """The `YYYY-MM-DD` head of a registry timestamp, or "" if it is not one.

    Registry `time` values are server-generated, so a malformed one is only
    theoretical — but parsing it later, outside the per-package `try`, would
    take down the whole run and leave the page with no data at all.
    """
    if not isinstance(value, str):
        return ""
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return ""


def bin_names(pkg, bin_field):
    """Command names a package installs. npm allows `bin` to be a bare path,
    which installs one command named after the unscoped package."""
    if isinstance(bin_field, str):
        return [short_name(pkg)]
    if isinstance(bin_field, dict):
        return [name for name in bin_field if isinstance(name, str) and name]
    return []


def _fenced_blocks(markdown):
    """Yield (language, lines) for each fenced code block in a markdown string.

    A closing fence must use the opening fence's character, be at least as
    long and carry no info string — so a ``` inside a ```` block is content.
    """
    fence, lang, buf = None, "", []
    for line in markdown.splitlines():
        m = re.match(r"\s{0,3}(`{3,}|~{3,})\s*([\w+-]*)", line)
        if fence is None:
            if m:
                fence, lang, buf = m.group(1), m.group(2).lower(), []
        elif m and m.group(1).startswith(fence) and not m.group(2):
            yield lang, buf
            fence = None
        else:
            buf.append(line)


def _strip_comment(line):
    r"""Drop a trailing shell `# comment` — one that follows whitespace and sits
    outside quotes, so `jq '.[] | "#\(.id)"'` survives intact."""
    single = double = False
    for i, ch in enumerate(line):
        if ch == "'" and not double:
            single = not single
        elif ch == '"' and not single:
            double = not double
        elif ch == "#" and not single and not double and i and line[i - 1].isspace():
            return line[:i]
    return line


def _runner_target(words, names):
    """For a line led by a no-install runner (`npx`, `uvx`, `pipx run`, …),
    the arguments after the package it runs — or None if it runs something else.

    Flags and the runner's own subcommand (`pipx run`, `uv tool`) are stepped
    over to find the package name.
    """
    for i, word in enumerate(words[1:], 1):
        if word.startswith("-") or word in RUNNER_SUBCOMMANDS:
            continue
        return words[i + 1:] if word in names else None
    return None


def readme_examples(readme, pkg, bins, registry):
    """Up to MAX_EXAMPLES commands from the README's shell blocks that run this
    package — the catalogue's expanded rows show them verbatim.

    A line qualifies when its first word is one of the package's command names,
    or it runs the package through that registry's no-install runner (`npx …`,
    `uvx …`, `pipx run …`); a leading `$ ` prompt is tolerated. That skips
    install lines, set-up (`cd`, `export`) and anything outside a shell block.
    Also skipped: bare `--help`/`--version` calls (every CLI has them, so they
    say nothing about this one), continued lines, `<placeholder>` arguments
    (copying them runs nothing), and lines over MAX_EXAMPLE_LEN once a trailing
    `# comment` is stripped. Invocations with arguments are preferred over bare
    ones.
    """
    if not bins:
        return []
    names = set(bins) | {pkg}
    runners = RUNNERS.get(registry, set())
    with_args, bare, seen = [], [], set()
    for lang, lines in _fenced_blocks(readme):
        if lang not in SHELL_LANGS:
            continue
        for line in lines:
            cmd = _strip_comment(re.sub(r"^\s*\$\s+", "", line)).strip()
            words = cmd.split()
            if not words or cmd in seen:
                continue
            if words[0] in runners:
                args = _runner_target(words, names)
                if args is None:
                    continue
            elif words[0] in names:
                args = words[1:]
            else:
                continue
            help_only = args and set(args) <= {"--help", "-h", "help", "--version", "-v", "-V"}
            if (help_only or cmd.endswith("\\") or len(cmd) > MAX_EXAMPLE_LEN
                    or re.search(r"<[A-Za-z][\w-]*>", cmd)):
                continue
            seen.add(cmd)
            (with_args if args else bare).append(cmd)
    return (with_args + bare)[:MAX_EXAMPLES]


def image_runs(readme):
    """Single-line `docker run` commands from the README's shell blocks.

    An image has no README of its own on the registry; the npm package it is
    built from documents how to run it. Each image takes the lines that name it
    (see `main`), under the same rules as `readme_examples`: no continued
    lines, no `<placeholder>`s, nothing over MAX_EXAMPLE_LEN.
    """
    runs = []
    for lang, lines in _fenced_blocks(readme):
        if lang not in SHELL_LANGS:
            continue
        for line in lines:
            cmd = _strip_comment(re.sub(r"^\s*\$\s+", "", line)).strip()
            if (cmd.startswith("docker run ") and not cmd.endswith("\\")
                    and len(cmd) <= MAX_EXAMPLE_LEN and not re.search(r"<[A-Za-z][\w-]*>", cmd)):
                runs.append(cmd)
    return runs


def _blank_metadata():
    """The metadata fields every record carries, whatever its registry.

    `runtime` holds the interpreter constraint the ecosystem records (npm's
    `engines.node`, PyPI's `requires_python`); REGISTRIES says what to call it.
    `_releases` — every (date, version) publish event — feeds the release
    heatmap and `_image_runs` the examples of the package's container image;
    both are dropped before the file is written.
    """
    return {
        "description": "", "version": "", "license": "",
        "first_publish": "", "last_publish": "", "versions": 0,
        "repo_url": "", "homepage": "",
        "bin": [], "keywords": [], "examples": [],
        "size_kb": None, "runtime": "", "deps": 0,
        "_releases": [], "_image_runs": [],
    }


def npm_metadata(pkg):
    """Everything the page shows that comes from the npm registry document."""
    out = _blank_metadata()
    try:
        doc = _get_json(f"https://registry.npmjs.org/{_api_name(pkg)}")
    except Exception:  # noqa: BLE001
        return out

    latest = (doc.get("dist-tags") or {}).get("latest", "")
    manifest = (doc.get("versions") or {}).get(latest) or {}
    out["version"] = latest
    out["description"] = (doc.get("description") or "").strip()
    out["versions"] = len(doc.get("versions") or {})
    out["homepage"] = safe_url(doc.get("homepage"))

    out["bin"] = bin_names(pkg, manifest.get("bin"))
    keywords = [k.strip() for k in manifest.get("keywords") or doc.get("keywords") or []
                if isinstance(k, str) and k.strip()]
    skip = FAMILY_KEYWORDS | {b.lower() for b in out["bin"]}
    out["keywords"] = [k for k in keywords if k.lower() not in skip][:MAX_KEYWORDS]
    readme = doc.get("readme") or manifest.get("readme") or ""
    out["examples"] = readme_examples(readme, pkg, out["bin"], "npm")
    out["_image_runs"] = image_runs(readme)

    size = (manifest.get("dist") or {}).get("unpackedSize")
    if isinstance(size, (int, float)) and size > 0:
        out["size_kb"] = round(size / 1024)
    engines = manifest.get("engines")
    if isinstance(engines, dict) and isinstance(engines.get("node"), str):
        out["runtime"] = engines["node"].strip()
    deps = manifest.get("dependencies")
    out["deps"] = len(deps) if isinstance(deps, dict) else 0

    repo = doc.get("repository")
    if isinstance(repo, dict):
        url = (repo.get("url") or "").strip()
        out["repo_url"] = safe_url(
            re.sub(r"^git\+|\.git$", "", url).replace("git://", "https://")
        )

    lic = doc.get("license")
    if isinstance(lic, dict):
        lic = lic.get("type", "")
    out["license"] = lic or ""

    times = doc.get("time") or {}
    out["first_publish"] = iso_day(times.get("created"))
    out["last_publish"] = iso_day(times.get(latest) or times.get("modified"))
    # `time` keeps an entry for every version ever published, unpublished ones
    # included; count only the versions still in the document, so the heatmap
    # and the "Releases" figure (len of `versions`) are the same set.
    published = doc.get("versions") or {}
    out["_releases"] = sorted(
        (day, ver) for ver, day in (
            (ver, iso_day(ts)) for ver, ts in times.items()
            if ver in published and isinstance(ts, str)
        ) if day
    )
    return out


def wheel_console_scripts(files):
    """Command names the latest wheel installs, read from its `entry_points.txt`.

    PyPI's API is silent on entry points — they exist only inside the built
    distribution — so this is the one place we fetch a package file. Failures
    (no wheel, oversized, unreadable archive, no entry points) all mean "no
    commands", which is also the honest answer for a library.
    """
    wheel = next((f for f in files if f.get("packagetype") == "bdist_wheel"), None)
    url = safe_url((wheel or {}).get("url"))
    if not url:
        return []
    body = _get_bytes(url, MAX_WHEEL_BYTES)
    if not body:
        return []
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as zf:
            member = next((n for n in zf.namelist()
                           if n.endswith(".dist-info/entry_points.txt")), None)
            if not member:
                return []
            text = zf.read(member).decode("utf-8", "replace")
        parser = configparser.ConfigParser()
        parser.optionxform = str            # command names are case-sensitive
        parser.read_string(text)
    except Exception:  # noqa: BLE001
        return []
    return list(parser["console_scripts"]) if parser.has_section("console_scripts") else []


def _pypi_license(info):
    """A short licence name: the SPDX expression, else a `License ::` classifier.

    The legacy `license` field is free text and often holds the entire licence,
    so it is only trusted when it is short enough to be a name.
    """
    expr = (info.get("license_expression") or "").strip()
    if expr:
        return expr
    for classifier in info.get("classifiers") or []:
        if isinstance(classifier, str) and classifier.startswith("License :: "):
            name = classifier.rsplit(" :: ", 1)[-1].strip()
            if name and name != "OSI Approved":
                return re.sub(r"\s+License$", "", name)
    legacy = (info.get("license") or "").strip()
    return legacy if 0 < len(legacy) <= 40 and "\n" not in legacy else ""


def _pypi_runtime_deps(requires_dist):
    """Count install-time dependencies, skipping the ones behind an extra.

    `requires_dist` entries carry PEP 508 markers; `extra == "dev"` pins a
    dependency to an optional group nobody installing the tool receives, so
    counting them would overstate what the package actually pulls in.
    """
    total = 0
    for spec in requires_dist or []:
        if not isinstance(spec, str):
            continue
        marker = spec.partition(";")[2]
        if "extra" not in marker:
            total += 1
    return total


def pypi_metadata(pkg):
    """Everything the page shows that comes from the PyPI JSON document."""
    out = _blank_metadata()
    try:
        doc = _get_json(f"https://pypi.org/pypi/{pkg}/json")
    except Exception:  # noqa: BLE001
        return out
    info = doc.get("info") or {}

    out["version"] = (info.get("version") or "").strip()
    out["description"] = (info.get("summary") or "").strip()
    out["license"] = _pypi_license(info)
    out["runtime"] = (info.get("requires_python") or "").strip()
    out["deps"] = _pypi_runtime_deps(info.get("requires_dist"))

    urls = doc.get("urls") or []
    out["bin"] = wheel_console_scripts(urls)
    # `keywords` is one free-text field, comma-separated by convention but
    # sometimes spaces.
    raw = (info.get("keywords") or "").strip()
    parts = raw.split(",") if "," in raw else raw.split()
    keywords = [k.strip() for k in parts if k.strip()]
    skip = FAMILY_KEYWORDS | {b.lower() for b in out["bin"]}
    out["keywords"] = [k for k in keywords if k.lower() not in skip][:MAX_KEYWORDS]
    out["examples"] = readme_examples(info.get("description") or "", pkg, out["bin"], "pypi")
    out["_image_runs"] = image_runs(info.get("description") or "")

    # The wheel is what almost everyone installs; fall back to the sdist so a
    # wheel-less package still reports a size.
    dist = (next((f for f in urls if f.get("packagetype") == "bdist_wheel"), None)
            or next((f for f in urls if f.get("packagetype") == "sdist"), None) or {})
    size = dist.get("size")
    if isinstance(size, (int, float)) and size > 0:
        out["size_kb"] = round(size / 1024)

    project_urls = info.get("project_urls") or {}
    by_key = {k.strip().lower(): v for k, v in project_urls.items() if isinstance(k, str)}
    for key in ("repository", "source", "source code", "code"):
        out["repo_url"] = safe_url(by_key.get(key))
        if out["repo_url"]:
            break
    out["homepage"] = safe_url(by_key.get("homepage") or info.get("home_page"))

    # Every version's first file upload is that version's release date. A
    # version with no files left (all yanked or deleted) never shipped, so it is
    # neither counted nor plotted.
    releases = []
    for version, files in (doc.get("releases") or {}).items():
        days = sorted(d for d in (iso_day(f.get("upload_time_iso_8601") or f.get("upload_time"))
                                  for f in files or []) if d)
        if days:
            releases.append((days[0], version))
    out["_releases"] = sorted(releases)
    out["versions"] = len(releases)
    if releases:
        out["first_publish"] = releases[0][0]
        out["last_publish"] = next(
            (day for day, version in releases if version == out["version"]), releases[-1][0])
    return out


def _version_key(tag):
    return tuple(int(n) for n in re.findall(r"\d+", tag))


def _platform(desc):
    """`linux/arm64/v8` from a manifest's or config's os/architecture/variant."""
    parts = [desc.get("os"), desc.get("architecture"), desc.get("variant")]
    return "/".join(x for x in parts if x)


def ghcr_metadata(image):
    """What the registry itself says about an image: its release tags, the
    platforms `latest` is built for, its compressed size and its OCI labels
    (description, licence, source, version, creation time).

    Each step that fails leaves its fields blank rather than discarding the
    ones already read; an image that answers nothing is caught in
    `collect_image`.
    """
    out = _blank_metadata()
    repo = image.split("/", 1)[1]
    base = f"https://{GHCR}/v2/{repo}"
    try:
        token = _get_json(f"https://{GHCR}/token?scope=repository:{repo}:pull").get("token") or ""
        auth = {"Authorization": f"Bearer {token}"}
        tags = _get_json(f"{base}/tags/list", auth).get("tags") or []
    except Exception:  # noqa: BLE001
        return out
    releases = sorted((t for t in tags if VERSION_TAG.match(t)), key=_version_key)
    out["versions"] = len(releases)
    out["version"] = releases[-1].lstrip("v") if releases else ""

    try:
        manifest = _get_json(f"{base}/manifests/latest", {**auth, "Accept": OCI_ACCEPT})
        # A multi-platform index lists one manifest per platform, plus
        # attestation manifests whose platform is unknown/unknown.
        builds = [m for m in manifest.get("manifests") or []
                  if (m.get("platform") or {}).get("os") not in (None, "unknown")]
        if builds:
            out["runtime"] = ", ".join(_platform(m["platform"]) for m in builds)
            manifest = _get_json(f"{base}/manifests/{builds[0]['digest']}",
                                 {**auth, "Accept": builds[0].get("mediaType") or OCI_ACCEPT})
        size = sum(layer.get("size") or 0 for layer in manifest.get("layers") or [])
        if size:
            out["size_kb"] = round(size / 1024)
        config = _get_json(f"{base}/blobs/{manifest['config']['digest']}", auth)
    except Exception:  # noqa: BLE001
        return out

    out["runtime"] = out["runtime"] or _platform(config)
    labels = (config.get("config") or {}).get("Labels") or {}
    out["description"] = (labels.get("org.opencontainers.image.description") or "").strip()
    out["license"] = (labels.get("org.opencontainers.image.licenses") or "").strip()
    out["repo_url"] = safe_url(labels.get("org.opencontainers.image.source"))
    out["homepage"] = safe_url(labels.get("org.opencontainers.image.url"))
    out["version"] = (labels.get("org.opencontainers.image.version") or "").strip() or out["version"]
    out["last_publish"] = iso_day(labels.get("org.opencontainers.image.created") or config.get("created"))
    return out


def ghcr_page_url(image):
    """GitHub's package page for an image. The `orgs/` form redirects to the
    canonical page for a user's package too, so one form covers both."""
    _, owner, name = image.split("/")
    return f"https://github.com/orgs/{owner}/packages/container/package/{name}"


def ghcr_pulls(image):
    """Pull counts from GitHub's package page, or None if it does not give them.

    Returns the page's canonical URL, the "Total downloads" figure, and the
    30-day bar chart beside it as a {date: count} series. Each bar is a
    `<rect data-date=… data-merge-count=…>`; the date is the day, the merge
    count that day's pulls.
    """
    _pace("github-page", GITHUB_PAGE_INTERVAL)
    try:
        url, body = _fetch(ghcr_page_url(image))
    except Exception as exc:  # noqa: BLE001
        print(f"  pulls unavailable: {exc}", file=sys.stderr)
        return None
    page = body.decode("utf-8", "replace")
    total = re.search(r'Total downloads\s*</span>\s*<h3 title="(\d+)"', page)
    if not total:
        print("  pulls unavailable: no total on the package page", file=sys.stderr)
        return None
    daily = {}
    chart = page.find("Downloads for the last 30 days")
    if chart != -1:
        for rect in re.findall(r"<rect\b[^>]*>", page[chart:page.find("</svg>", chart)]):
            day = re.search(r'data-date="(\d{4}-\d{2}-\d{2})"', rect)
            count = re.search(r'data-merge-count="(\d+)"', rect)
            if day and count:
                daily[day.group(1)] = int(count.group(1))
    published = re.search(r'Last published\s*</span>\s*<h3 title="([^"]+)"', page)
    return {
        "url": safe_url(url) or ghcr_page_url(image),
        "total": int(total.group(1)),
        "daily": daily,
        "last_publish": iso_day(published.group(1) if published else ""),
    }


def collect_image(image):
    """One container image, in the record shape `collect` builds for a package.

    `dl_total` is the image's all-time pull count and `dl_month` its last 30
    days; there is no `dl_year` and no `_daily`, so an image stays out of the
    12-month chart, the sparklines and the movers (see the module docstring).
    """
    meta = ghcr_metadata(image)
    pulls = ghcr_pulls(image)
    daily = pulls["daily"] if pulls else {}
    rec = {
        "name": image,
        "registry": "docker",
        "registry_label": REGISTRIES["docker"]["label"],
        "runtime_label": REGISTRIES["docker"]["runtime"],
        "url": pulls["url"] if pulls else ghcr_page_url(image),
        "dl_day": _tail_sum(daily, 1),
        "dl_week": _tail_sum(daily, 7),
        "dl_month": _tail_sum(daily, 30) if daily else None,
        "dl_year": None,
        "dl_total": pulls["total"] if pulls else None,
        "downloads_unavailable": pulls is None,
        "error": None,
        **meta,
    }
    if not rec["last_publish"] and pulls:
        rec["last_publish"] = pulls["last_publish"]
    rec["command"] = ""
    rec["install"] = install_command("docker", image, [])
    if pulls is None and not rec["versions"]:
        rec["error"] = f"not found on {GHCR}"
    return rec


FETCHERS = {
    "npm": (npm_metadata, npm_daily_series,
            lambda pkg: f"https://www.npmjs.com/package/{pkg}"),
    "pypi": (pypi_metadata, pypi_daily_series,
             lambda pkg: f"https://pypi.org/project/{pkg}/"),
}


def package_url(registry, pkg):
    return ghcr_page_url(pkg) if registry == "docker" else FETCHERS[registry][2](pkg)


def install_command(registry, pkg, bins):
    """The line to paste to get this package.

    A package that installs commands is a tool, and wants the tool installer of
    its ecosystem — one that puts the command on `PATH` in its own environment
    (`npm i -g`, `pipx install`). A package without commands is a library and
    gets the plain installer, which is what you would add to a project. An
    image is pulled.
    """
    if registry == "docker":
        return f"docker pull {pkg}:latest"
    if registry == "pypi":
        return f"pipx install {pkg}" if bins else f"pip install {pkg}"
    return f"npm i -g {pkg}" if bins else f"npm i {pkg}"


def collect(registry, pkg):
    fetch_metadata, fetch_daily, _ = FETCHERS[registry]
    meta = fetch_metadata(pkg)
    daily = fetch_daily(pkg)
    rec = {
        "name": pkg,
        "registry": registry,
        "registry_label": REGISTRIES[registry]["label"],
        "runtime_label": REGISTRIES[registry]["runtime"],
        "url": package_url(registry, pkg),
        "dl_day": _tail_sum(daily, 1),
        "dl_week": _tail_sum(daily, 7),
        "dl_month": _tail_sum(daily, 30),
        "dl_year": sum(daily.values()) if daily else None,
        # The download fetch failed (npm sends explicit zero days, so a quiet
        # package still has a series). The page shows a dash, not a fake 0.
        "downloads_unavailable": not daily,
        "error": None,
        # `_daily` is consumed to build the aggregate chart, sparklines and
        # trends, then dropped before the file is written (it would bloat the
        # output file otherwise).
        "_daily": daily,
        **meta,
    }
    rec["command"] = rec["bin"][0] if rec["bin"] else ""
    rec["install"] = install_command(registry, pkg, rec["bin"])
    if rec["dl_month"] is None and not rec["version"]:
        rec["error"] = f"not found on {REGISTRIES[registry]['label']}"
    return rec


def main():
    purls = read_purls(CONFIG)
    targets = [t for t in (parse_purl(x) for x in purls) if t]
    if not targets:
        print(f"no supported purls in {CONFIG}, writing nothing", file=sys.stderr)
        return 0

    packages, ok = [], 0
    for registry, pkg in targets:
        print(f"fetching {registry}:{pkg} ...", file=sys.stderr)
        try:
            rec = collect_image(pkg) if registry == "docker" else collect(registry, pkg)
        except Exception as exc:  # noqa: BLE001
            print(f"  failed: {exc}", file=sys.stderr)
            rec = {"name": pkg, "registry": registry,
                   "registry_label": REGISTRIES[registry]["label"],
                   "runtime_label": REGISTRIES[registry]["runtime"],
                   "url": package_url(registry, pkg),
                   "error": str(exc), "bin": [], "command": "",
                   "install": install_command(registry, pkg, [])}
        if not rec.get("error"):
            ok += 1
        packages.append(rec)

    if ok == 0:
        print("every package fetch failed, writing nothing "
              "(the /packages/ page will show its empty state)", file=sys.stderr)
        return 0

    # Packages and images are counted apart: an image's pulls are a different
    # measure from a package's downloads, over a different window.
    pkgs = [p for p in packages if not is_image(p)]
    images = [p for p in packages if is_image(p)]

    def s(key, records=pkgs):
        return sum(p.get(key) or 0 for p in records)

    # One calendar for every series, across both registries: the union of all
    # packages' days, with the partial tail cut off once — so the combined
    # chart, the sparklines and the movers all end on the same complete day.
    # (Trimming each package on its own would eat the genuine zero days of a
    # quiet package.) It also fills in the days pypistats omits: a PyPI package
    # is read through this calendar, so its gaps become the zeroes they are.
    agg = {}
    for p in pkgs:
        for day, count in (p.get("_daily") or {}).items():
            agg[day] = agg.get(day, 0) + count
    days = _trim_incomplete_tail(sorted(agg), agg)
    chart = aggregate_chart(agg, days)
    for p in packages:
        daily = p.get("_daily") or {}
        p["spark"] = sparkline(daily, days) if daily else None
        p["trend"] = trend(daily, days)
        p["mcp_add"] = mcp_add_command(p)
        # The figure the row shows and sorts by: a package's 12 months, an
        # image's pulls to date.
        p["rank"] = p.get("dl_total") if is_image(p) else p.get("dl_year")

    # An image and the package it is built from link to each other. The image
    # borrows what its labels leave out (rewelo's carry no description), and
    # takes its examples from the `docker run` lines in the package's README.
    by_short = {short_name(p["name"]): p for p in pkgs if not p.get("error")}
    runs = list(dict.fromkeys(r for p in pkgs for r in p.get("_image_runs") or []))
    for image in images:
        package = by_short.get(short_name(image["name"]))
        if package:
            for key in ("description", "license", "repo_url", "homepage", "keywords"):
                image[key] = image.get(key) or package.get(key)
            image["package"] = {"name": package["name"], "url": package["url"],
                                "registry_label": package["registry_label"]}
            package["image"] = {"name": image["name"], "url": image["url"]}
        named = re.compile(re.escape(image["name"]) + r"(?=[:@\s]|$)")
        image["examples"] = [r for r in runs if named.search(r)][:MAX_EXAMPLES]

    # One flat catalogue, busiest first — the same figure the table shows, so
    # its resting order matches the column it is sorted under. Every package
    # and every image is a row of its own.
    packages.sort(key=lambda p: (-(p.get("rank") or 0), p["name"]))

    first_years = [int(p["first_publish"][:4]) for p in pkgs if p.get("first_publish")]
    live = [p for p in packages if not p.get("error")]
    live_images = [p for p in live if is_image(p)]
    per_registry = Counter(p["registry"] for p in live)
    totals = {
        "packages": len(live) - len(live_images),
        "clis": len([p for p in live if p.get("bin") and not is_server(p)]),
        "servers": len([p for p in live if is_server(p)]),
        "images": len(live_images),
        "rows": len(packages),
        # Ordered as REGISTRIES declares them, so the page's "n on npm, m on
        # PyPI" line does not reshuffle when a package is added.
        "registries": [{"registry": r, "label": REGISTRIES[r]["label"], "packages": per_registry[r]}
                       for r in REGISTRIES if per_registry[r]],
        "dl_day": s("dl_day"),
        "dl_week": s("dl_week"),
        "dl_month": s("dl_month"),
        "dl_year": s("dl_year"),
        "pulls_month": s("dl_month", images),
        "pulls_total": s("dl_total", images),
        # An image's tags are its package's releases again; counting them
        # would double the figure.
        "releases": s("versions"),
        "since": min(first_years) if first_years else None,
        # Both are page copy ("Last 26 weeks", "at least 40 downloads"), so the
        # template reads them from here rather than repeating the constants.
        "spark_weeks": SPARK_WEEKS,
        "mover_floor": MOVER_FLOOR,
    }
    heatmap = release_heatmap(pkgs, date.today())
    board = movers(pkgs)

    for p in packages:
        p.pop("_daily", None)      # keep the output file small
        p.pop("_releases", None)
        p.pop("_image_runs", None)

    payload = {
        "generated": date.today().isoformat(),
        "totals": totals,
        "chart": chart,
        "movers": board,
        "heatmap": heatmap,
        "packages": packages,
    }
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    print(f"wrote {len(packages)} packages ({ok} ok) to {OUT}")
    # A GitHub Actions annotation, so a gap in the numbers shows on the run
    # summary instead of only deep in the log of a green build.
    for p in packages:
        if p.get("downloads_unavailable"):
            print(f"::warning::download figures unavailable for {p['name']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
