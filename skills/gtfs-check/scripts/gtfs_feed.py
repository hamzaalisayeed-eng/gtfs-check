"""Reading GTFS Schedule feeds: safe zip access, tolerant streaming CSV, dates, times, calendars.

Nothing here writes to disk except the temporary buckets used when stop_times.txt or shapes.txt is not
grouped by its id, and those are removed again.
"""
import csv
import io
import itertools
import os
import re
import shutil
import tempfile
import zipfile
from array import array
from datetime import date, datetime, timedelta, timezone

MAX_TOTAL = 8 * 1024 ** 3      # declared uncompressed bytes for the whole feed
MAX_RATIO = 250                # only applied to members above RATIO_FLOOR
RATIO_FLOOR = 200 * 1024 ** 2
MAX_LINE = 1024 * 1024
MAX_ENTRIES = 5000
BLOCK = 512 * 1024
PROBLEM_LINES = 100000         # lines remembered per kind of problem, so that none is counted twice
CORE = ("agency.txt", "stops.txt", "routes.txt", "trips.txt", "stop_times.txt")
# reading problems after which rows may be missing or values wrong
DAMAGE = ("ROW_LENGTH", "NEWLINE_IN_VALUE", "NOT_UTF8", "NUL_BYTE", "LINE_ENDING", "DUPLICATE_COLUMN")
_ODD_SPACE = re.compile(r"[^\S\n ]")

csv.field_size_limit(256 * 1024)


class FeedError(Exception):
    """The feed, or one file of it, cannot be read. The message is meant for the user."""


# ---------------------------------------------------------------- values

class _Times(dict):
    """'HH:MM:SS' -> seconds. -1 for empty, -2 for invalid. Remembers what it has seen."""
    _re = re.compile(r"(\d{1,3}):([0-5]\d):([0-5]\d)\Z", re.ASCII)

    def __missing__(self, text):
        if not text:
            v = -1
        else:
            m = self._re.match(text)
            v = int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) if m else -2
        if len(self) > 400000:
            self.clear()
        self[text] = v
        return v


class _Ints(dict):
    """Non-negative integers. -1 for empty or invalid."""

    def __missing__(self, text):
        v = int(text) if text.isascii() and text.isdigit() and len(text) < 19 else -1
        if len(self) > 400000:
            self.clear()
        self[text] = v
        return v


TIMES = _Times()
INTS = _Ints()


def parse_date(text):
    """YYYYMMDD -> date, or None."""
    if len(text) == 8 and text.isascii() and text.isdigit():
        try:
            return date(int(text[:4]), int(text[4:6]), int(text[6:]))
        except ValueError:
            return None
    return None


def user_date(text):
    d = parse_date(text.replace("-", ""))
    if d is None:
        raise FeedError("'%s' is not a date. Use YYYY-MM-DD or YYYYMMDD." % text)
    return d


def fmt_time(sec):
    return "%02d:%02d:%02d" % (sec // 3600, sec % 3600 // 60, sec % 60)


def number(text):
    """Plain decimal -> float, or None. Rejects nan, inf and underscores, which float() accepts."""
    if not re.match(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d{1,3})?\Z", text, re.ASCII):
        return None
    v = float(text)
    return v if abs(v) != float("inf") else None


# ---------------------------------------------------------------- time zones

def get_zone(name):
    """(zone, problem). problem is None, 'invalid', or 'no-tzdata' when this machine cannot tell."""
    try:
        import zoneinfo
    except ImportError:
        return None, "no-tzdata"
    if not name or name.startswith(("/", ".")) or ".." in name or "\\" in name:
        return None, "invalid"
    try:
        return zoneinfo.ZoneInfo(name), None
    except Exception:       # missing key, or malformed file name for the platform
        pass
    for probe in ("Europe/London", "America/New_York", "UTC"):
        try:
            zoneinfo.ZoneInfo(probe)
            return None, "invalid"
        except Exception:
            continue
    return None, "no-tzdata"


def service_day_start(day, zone):
    """GTFS zero time of a service day, as UTC: local noon minus 12 elapsed hours."""
    noon = datetime(day.year, day.month, day.day, 12, tzinfo=zone)
    return noon.astimezone(timezone.utc) - timedelta(hours=12)


# ---------------------------------------------------------------- one file

class Table:
    """Streams one CSV file as (line number, list of strings).

    Each row has exactly len(header) values plus one trailing '' so that the index of an absent
    column, -1, reads as empty. Problems are tolerated where the meaning is clear, and recorded.
    """

    def __init__(self, feed, name):
        self.feed = feed
        self.name = name
        self.issues = {}
        self.bom = False
        self.complete = False
        self.shifted = set()    # lines of rows with extra values, which may sit in wrong columns
        self._strip = False
        self._lines = 0
        self._blocks = self._read_blocks()
        self._part = io.StringIO()
        reader = csv.reader(self._header_lines())
        self.raw_header = []
        self._end = 0
        try:
            for row in reader:
                self._end = reader.line_num
                if row:
                    self.raw_header = row
                    break
                self.issue("EMPTY_ROW", self._end)
        except csv.Error as e:
            raise FeedError("%s: header cannot be read (%s)" % (name, e))
        self.header = [h.strip().lstrip("\ufeff").strip() for h in self.raw_header]
        self.index = {}
        for i, h in enumerate(self.header):
            self.index.setdefault(h, i)
        self.width = len(self.header)
        self._pairs = None
        if len(self.index) != self.width:
            self._pairs = list(self.index.items())
            for h in sorted({h for i, h in enumerate(self.header) if self.index[h] != i}):
                self.issue("DUPLICATE_COLUMN", 1, h or "(empty name)")
        self._rest = itertools.chain([self._part.read()], self._blocks)

    def _header_lines(self):
        for text in self._blocks:
            self._part = io.StringIO(text, newline="\n")
            yield from self._part

    def issue(self, code, line, detail=None):
        rec = self.issues.setdefault(code, [0, []])
        rec[0] += 1
        if len(rec[1]) < 20:
            rec[1].append((line, detail))

    def col(self, name):
        return self.index.get(name, -1)

    def cols(self, *names):
        return [self.index.get(n, -1) for n in names]

    def named(self, row):
        """The row by column name. Of columns with the same name the first counts, as in col()."""
        return dict(zip(self.header, row)) if self._pairs is None else {h: row[i] for h, i in self._pairs}

    def _read_blocks(self):
        carry = b""
        first = True
        cr_only = False
        line = 1
        with self.feed.open_binary(self.name) as f:
            self.feed.opened.append(f)
            while True:
                try:
                    chunk = f.read(BLOCK)
                except (zipfile.BadZipFile, EOFError, OSError, ValueError, NotImplementedError) as e:
                    raise FeedError("%s: the data is damaged or truncated (%s)" % (self.name, e))
                except Exception as e:      # zlib.error, lzma errors
                    raise FeedError("%s: cannot be decompressed (%s)" % (self.name, e))
                if first:
                    if chunk[:2] in (b"\xff\xfe", b"\xfe\xff"):
                        raise FeedError("%s: is UTF-16. GTFS files must be UTF-8" % self.name)
                    if chunk[:3] == b"\xef\xbb\xbf":
                        chunk = chunk[3:]
                        self.bom = True
                    if b"\r" in chunk and b"\n" not in chunk:
                        cr_only = True
                        self.issue("LINE_ENDING", 1, "old Mac line endings (CR only)")
                    first = False
                if not chunk:
                    data, carry = carry, b""
                    if not data:
                        return
                else:
                    if cr_only:
                        chunk = chunk.replace(b"\r", b"\n")
                    data = carry + chunk
                    cut = data.rfind(b"\n") + 1
                    if len(data) - cut > MAX_LINE:
                        raise FeedError("%s: line %d is longer than %d bytes; not a usable CSV file"
                                        % (self.name, line + data.count(b"\n"), MAX_LINE))
                    data, carry = data[:cut], data[cut:]
                    if not data:
                        continue
                if b"\r" in data:
                    data = data.replace(b"\r\n", b"\n")
                    if b"\r" in data:
                        if data.endswith(b"\r"):
                            data = data[:-1]
                        for i, ln in enumerate(data.split(b"\n")):
                            if b"\r" in ln:
                                self.issue("LINE_ENDING", line + i, "carriage return inside a line")
                        data = data.replace(b"\r", b" ")
                if b"\0" in data:
                    for i, ln in enumerate(data.split(b"\n")):
                        if b"\0" in ln:
                            self.issue("NUL_BYTE", line + i)
                    data = data.replace(b"\0", b"")
                try:
                    text = data.decode("utf-8")
                except UnicodeDecodeError:
                    parts = data.split(b"\n")
                    for i, ln in enumerate(parts):
                        try:
                            parts[i] = ln.decode("utf-8")
                        except UnicodeDecodeError:
                            parts[i] = ln.decode("cp1252", "replace")
                            self.issue("NOT_UTF8", line + i, parts[i][:80])
                    text = "\n".join(parts)
                if not self._strip:
                    self._strip = (" ," in text or ", " in text or " \n" in text or "\n " in text
                                   or ' "' in text or '" ' in text or text[:1] == " " or text[-1:] == " "
                                   or "\t" in text
                                   or (not text.isascii() and _ODD_SPACE.search(text) is not None))
                line += data.count(b"\n")
                yield text

    def __iter__(self):
        for lines, rows in self.batches():
            yield from zip(lines, rows)

    def batches(self):
        """(line numbers, rows) in chunks. Regular text is parsed a block at a time, which is several times faster
        than row by row; from the first irregular block on, _careful takes over."""
        end, width = self._end, self.width
        for text in self._rest:
            if not text:
                continue
            count = text.count("\n") + (not text.endswith("\n"))
            last = text[text.rfind("\n", 0, -1) + 1:]
            try:
                rows = list(csv.reader(io.StringIO(text, newline="\n"))) if last.count('"') % 2 == 0 else []
            except csv.Error:
                rows = []
            if len(rows) != count or width == 1 or set(map(len, rows)) != {width}:
                yield from self._careful(end, itertools.chain([text], self._rest))
                return
            lines = range(end + 1, end + 1 + count)
            end += count
            if self._strip:
                rows = [self._trim(line, row) for line, row in zip(lines, rows)]
            for row in rows:
                row.append("")
            yield lines, rows
        self.complete = True

    def _trim(self, line, row):
        clean = [v.strip() for v in row]
        if clean != row:
            for h, a, b in zip(self.header, row, clean):
                if a != b:
                    self.issue("WHITESPACE", line, "%s = %r" % (h, a[:60]))
                    break
        return clean

    def _careful(self, start, texts):
        n = self.width
        rd = csv.reader(itertools.chain.from_iterable(io.StringIO(t, newline="\n") for t in texts))
        end = start
        lines, rows = [], []
        try:
            for row in rd:
                line = end + 1
                end = start + rd.line_num
                if len(row) != n or n == 1:
                    if not row or n > 1 and row == [""]:
                        self.issue("EMPTY_ROW", line)
                        continue
                    if len(row) != n:
                        self.issue("ROW_LENGTH", line, "%d values, header has %d" % (len(row), n))
                        if any(row[n:]):
                            self.shifted.add(line)
                        row = (row + [""] * n)[:n]
                if any("\n" in v for v in row):
                    if end != line:
                        self.issue("NEWLINE_IN_VALUE", line, "one record spans %d lines" % (end - line + 1))
                    row = [v.replace("\n", " ") for v in row]
                if self._strip:
                    row = self._trim(line, row)
                row.append("")
                lines.append(line)
                rows.append(row)
                if len(rows) >= 5000:
                    yield lines, rows
                    self.shifted.clear()
                    lines, rows = [], []
        except csv.Error as e:
            if rows:
                yield lines, rows
            raise FeedError("%s: cannot be parsed after line %d (%s). Often an unclosed quote on that line"
                            % (self.name, end + 1, e))
        yield lines, rows
        self.complete = True


# ---------------------------------------------------------------- the feed

class Feed:
    """A GTFS zip or folder. Files are read by name in place; nothing is ever extracted."""

    def __init__(self, path, max_total=MAX_TOTAL):
        self.path = path
        self.problems = []       # (code, detail) about the container
        self.issues = {}         # file -> Table.issues from the latest read
        self._reads = {}         # file -> Table.issues of every read; one that stopped early has seen less
        self._unusable = {}      # (code, file) -> {line: detail} of rows whose values could not be used
        self.boms = set()
        self._grouped = {}
        self.opened = []
        self._zip = None
        if os.path.isdir(path):
            names = {n: os.path.getsize(os.path.join(path, n)) for n in os.listdir(path)
                     if os.path.isfile(os.path.join(path, n))}
            self.sizes = names
            self.prefix = ""
            if sum(names.values()) > max_total:
                raise FeedError("The folder holds more than %d MB; raise --max-size-mb if you trust it"
                                % (max_total >> 20))
        elif not os.path.exists(path):
            raise FeedError("No such file or folder: %s" % path)
        else:
            try:
                self._open_zip(path, max_total)
            except FeedError:
                self.close()
                raise
        self.files = sorted(self.sizes)

    def _open_zip(self, path, max_total):
        try:
            self._zip = z = zipfile.ZipFile(path)
        except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError) as e:
            raise FeedError("%s is not a readable zip file (%s)" % (os.path.basename(path), e))
        infos = [i for i in z.infolist() if not i.is_dir()]
        if len(infos) > MAX_ENTRIES:
            raise FeedError("The zip has %d entries; that is not a GTFS feed" % len(infos))
        total = sum(i.file_size for i in infos)
        if total > max_total:
            raise FeedError("The zip expands to %d MB, over the limit of %d MB; raise --max-size-mb if you trust it"
                            % (total >> 20, max_total >> 20))
        for i in infos:
            if i.file_size > RATIO_FLOOR and i.file_size > MAX_RATIO * max(1, i.compress_size):
                raise FeedError("%s compresses %d:1, which looks like a zip bomb; not opened"
                                % (i.filename, i.file_size // max(1, i.compress_size)))
        entries = {}
        for i in infos:
            name = i.filename.replace("\\", "/")
            if name.startswith("__MACOSX/") or name.rsplit("/", 1)[-1].startswith("._"):
                continue
            if name in entries:
                self.problems.append(("DUPLICATE_ENTRY", name))
            if i.flag_bits & 1:
                raise FeedError("The zip is password protected")
            entries[name] = i
        folders = {n.rpartition("/")[0] for n in entries if n.rpartition("/")[2] in CORE}
        self.prefix = ""
        if folders and "" not in folders:
            if len(folders) > 1:
                raise FeedError("The zip holds several feeds in folders (%s). Unpack it and name one"
                                % ", ".join(sorted(folders)[:5]))
            self.prefix = folders.pop() + "/"
            self.problems.append(("SUBFOLDER", self.prefix))
        self._entries = {}
        self.sizes = {}
        for n, i in entries.items():
            if n.startswith(self.prefix) and "/" not in n[len(self.prefix):]:
                self._entries[n[len(self.prefix):]] = i
                self.sizes[n[len(self.prefix):]] = i.file_size

    def close(self):
        for f in self.opened:       # files that were not read to the end
            f.close()
        self.opened.clear()
        if self._zip:
            self._zip.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def has(self, name):
        return name in self.sizes

    def open_binary(self, name):
        try:
            if self._zip:
                return self._zip.open(self._entries[name])
            return open(os.path.join(self.path, name), "rb")
        except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError) as e:
            raise FeedError("%s: cannot be opened (%s)" % (name, e))

    def table(self, name):
        t = Table(self, name)
        self.issues[name] = t.issues
        self._reads.setdefault(name, []).append(t.issues)
        if t.bom:
            self.boms.add(name)
        return t

    def records(self, name):
        """Small files: yield (line, dict). Absent files yield nothing."""
        if not self.has(name):
            return
        t = self.table(name)
        for line, row in t:
            yield line, t.named(row)

    def unique(self, name, key):
        """Like records(), but only the first row of each id. Repeats are reported as unusable."""
        seen = set()
        for line, r in self.records(name):
            v = r.get(key, "")
            if v in seen:
                self.unusable("DUPLICATE_KEY", name, line, "%s %s again; the first row was used" % (key, v))
                continue
            seen.add(v)
            yield line, r

    # -- what went wrong while reading ---------------------------------

    def unusable(self, code, name, line, detail):
        """Remember a row, or a value in it, that was left out of the answer."""
        box = self._unusable.setdefault((code, name), {})
        if len(box) < PROBLEM_LINES:
            box.setdefault(line, detail)

    def trouble(self):
        """Everything met so far that may make an answer wrong: [{code, file, count, samples, affects_answer}].

        affects_answer is False for what was read without loss.
        """
        out = [{"code": c, "file": n, "count": 1, "samples": [], "affects_answer": c != "SUBFOLDER"} for c, n in self.problems]
        for name, reads in sorted(self._reads.items()):
            most = {}
            for issues in reads:
                for code, rec in issues.items():
                    if code in DAMAGE and rec[0] > most.get(code, (0,))[0]:
                        most[code] = rec
            out += [{"code": c, "file": name, "count": n, "affects_answer": True,
                     "samples": [{"line": a, "detail": b} for a, b in some[:5]]} for c, (n, some) in sorted(most.items())]
        for (code, name), box in sorted(self._unusable.items()):
            out.append({"code": code, "file": name, "count": len(box), "affects_answer": True,
                        "samples": [{"line": a, "detail": b} if a > 0 else {"detail": b} for a, b in sorted(box.items())[:5]]})
        return out

    # -- grouping ------------------------------------------------------

    def is_grouped(self, name, key):
        """True when all rows of each id are adjacent. One quick pass, remembered."""
        if name not in self._grouped:
            t = self.table(name)
            k = t.col(key)
            seen, last, ok = set(), None, True
            for _, rows in t.batches():
                for v, _ in itertools.groupby([r[k] for r in rows]):
                    if v != last:
                        if v in seen:
                            ok = False
                            break
                        seen.add(v)
                        last = v
                if not ok:
                    break
            self._grouped[name] = ok
        return self._grouped[name]

    def groups(self, name, key):
        """(table, iterator of (id, line numbers, rows)) in bounded memory, whatever the row order."""
        grouped = self.is_grouped(name, key)
        t = self.table(name)
        k = t.col(key)
        return t, (self._runs(t, k) if grouped else self._buckets(t, k, self.sizes[name]))

    @staticmethod
    def _runs(t, k):
        last, lines, rows = None, [], []
        for some, batch in t.batches():
            at = 0
            for v, run in itertools.groupby([r[k] for r in batch]):
                to = at + sum(1 for _ in run)
                if v == last:                   # a run that continues from the previous batch
                    lines = list(lines) + list(some[at:to])
                    rows = rows + batch[at:to]
                else:
                    if rows:
                        yield last, lines, rows
                    last, lines, rows = v, some[at:to], batch[at:to]
                at = to
        if rows:
            yield last, lines, rows

    @staticmethod
    def _buckets(t, k, size):
        count = min(100, max(1, size // (8 * 1024 * 1024)))
        folder = tempfile.mkdtemp(prefix="gtfs-check-")
        try:
            paths = [os.path.join(folder, "%d.csv" % i) for i in range(count)]
            files = [open(p, "w", encoding="utf-8", newline="") for p in paths]
            try:
                writers = [csv.writer(f) for f in files]
                for line, row in t:
                    writers[hash(row[k]) % count].writerow([line] + row)
            finally:
                for f in files:
                    f.close()
            for p in paths:
                groups = {}
                with open(p, encoding="utf-8", newline="") as f:
                    for row in csv.reader(f):
                        line = int(row.pop(0))
                        box = groups.setdefault(row[k], ([], []))
                        box[0].append(line)
                        box[1].append(row)
                for v, (lines, rows) in groups.items():
                    yield v, lines, rows
        finally:
            shutil.rmtree(folder, ignore_errors=True)


# ---------------------------------------------------------------- calendars

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def bits(mask):
    """Positions of the set bits, ascending."""
    s = bin(mask)[:1:-1]
    i = s.find("1")
    while i >= 0:
        yield i
        i = s.find("1", i + 1)


class Calendar:
    """service_id -> set of dates, held as one integer per service: bit n is the date base + n.

    Rows that cannot be used are reported through feed.unusable().
    """

    def __init__(self, feed):
        weekly = []
        self.weekly = {}            # service_id -> (weekday bits, start, end), for explanations
        name = "calendar.txt"
        for line, r in feed.records(name):
            lost = [f for f in ("service_id", "start_date", "end_date") + WEEKDAYS if f not in r]
            if lost:
                feed.unusable("MISSING_COLUMN", name, 1, "no column " + ", ".join(lost))
            a, b = parse_date(r.get("start_date", "")), parse_date(r.get("end_date", ""))
            sid = r.get("service_id", "")
            days = sum(1 << i for i, w in enumerate(WEEKDAYS) if r.get(w) == "1")
            for f, d in (("start_date", a), ("end_date", b)):
                if f in r and d is None:
                    feed.unusable("BAD_DATE", name, line, "%s '%s' of service %s" % (f, r[f], sid))
            if a and b and b < a:
                feed.unusable("DATE_RANGE_REVERSED", name, line, "service " + sid)
            odd = [w for w in WEEKDAYS if r.get(w, "0") not in ("0", "1")]
            if odd:
                feed.unusable("BAD_ENUM", name, line, "%s '%s' of service %s, taken as 0" % (odd[0], r[odd[0]], sid))
            if not sid:
                feed.unusable("MISSING_VALUE", name, line, "service_id is empty")
            elif sid in self.weekly:
                feed.unusable("DUPLICATE_KEY", name, line, "service %s again; the first row was used" % sid)
            if a and b and sid and sid not in self.weekly:
                weekly.append((sid, days, a.toordinal(), b.toordinal()))
                self.weekly[sid] = (days, a, b)
        sids, index = [], {}
        who, when, kind = array("l"), array("l"), array("b")
        if feed.has("calendar_dates.txt"):
            t = feed.table("calendar_dates.txt")
            i_s, i_d, i_t = t.cols("service_id", "date", "exception_type")
            lost = [f for f in ("service_id", "date", "exception_type") if t.col(f) < 0]
            if lost:
                feed.unusable("MISSING_COLUMN", t.name, 1, "no column " + ", ".join(lost))
            cache = {}
            for line, row in t:
                d = cache.get(row[i_d])
                if d is None:
                    p = parse_date(row[i_d])
                    d = cache[row[i_d]] = p.toordinal() if p else 0
                sid = row[i_s]
                if d and sid and row[i_t] in ("1", "2"):
                    n = index.get(sid)
                    if n is None:
                        n = index[sid] = len(sids)
                        sids.append(sid)
                    who.append(n)
                    when.append(d)
                    kind.append(int(row[i_t]))
                elif not lost:
                    code, what = ("BAD_DATE", "date '%s'" % row[i_d]) if not d else \
                        ("MISSING_VALUE", "service_id is empty") if not sid else \
                        ("BAD_ENUM", "exception_type '%s'" % row[i_t])
                    feed.unusable(code, t.name, line, "%s, service %s" % (what, sid) if sid else what)
        starts = [w[2] for w in weekly] + ([min(when)] if when else [])
        self.base = min(starts) if starts else date.today().toordinal()
        self.masks = {}
        for sid, days, a, b in weekly:
            n = b - a + 1
            m = 0
            if n > 0 and days:
                first = (a - 1) % 7         # ordinal 1 was a Monday
                week = ((days | days << 7) >> first) & 127
                m = week * (((1 << 7 * (n // 7 + 1)) - 1) // 127) & ((1 << n) - 1)
            self.masks[sid] = m << (a - self.base)
        add, drop = {}, {}
        for n, d, k in zip(who, when, kind):
            box = add if k == 1 else drop
            box[n] = box.get(n, 0) | 1 << (d - self.base)
        self.added = {sids[n]: m for n, m in add.items()}
        self.removed = {sids[n]: m for n, m in drop.items()}
        for i, sid in enumerate(sids):
            both = self.added.get(sid, 0) & self.removed.get(sid, 0)
            if both:
                feed.unusable("DUPLICATE_KEY", "calendar_dates.txt", -i, "service %s is both added and removed on %s; taken as "
                              "removed" % (sid, self.day(next(bits(both)))))
            self.masks[sid] = (self.masks.get(sid, 0) | self.added.get(sid, 0)) & ~self.removed.get(sid, 0)

    def day(self, n):
        return date.fromordinal(self.base + n)

    def bit(self, d):
        n = d.toordinal() - self.base
        return 1 << n if n >= 0 else 0

    def active(self, d):
        b = self.bit(d)
        return {s for s, m in self.masks.items() if m & b}

    def span(self, services=None):
        """(first, last) active date over the services given, or None."""
        total = 0
        for s in (self.masks if services is None else services):
            total |= self.masks.get(s, 0)
        if not total:
            return None
        return self.day((total & -total).bit_length() - 1), self.day(total.bit_length() - 1)

    def why(self, sid, d):
        b = self.bit(d)
        if self.masks.get(sid, 0) & b:
            w = self.weekly.get(sid)
            regular = w and w[1] <= d <= w[2] and w[0] >> d.weekday() & 1
            if regular:
                return "weekly pattern"
            return "added by calendar_dates.txt"
        if self.removed.get(sid, 0) & b:
            return "removed by calendar_dates.txt"
        return "not active"


def trips_by_day(cal, trips_per_service):
    """{date: number of trips} for every date with at least one."""
    out = {}
    for sid, n in trips_per_service.items():
        for i in bits(cal.masks.get(sid, 0)):
            out[i] = out.get(i, 0) + n
    return {cal.day(i): out[i] for i in sorted(out)}


def load_frequencies(feed):
    """trip_id -> [(start, end, headway, exact)], sorted. Rows that make no sense are reported and left out."""
    out = {}
    for line, r in feed.records("frequencies.txt"):
        a, b = TIMES[r.get("start_time", "")], TIMES[r.get("end_time", "")]
        h = INTS[r.get("headway_secs", "")]
        if a >= 0 and b > a and h > 0:
            out.setdefault(r.get("trip_id", ""), []).append((a, b, h, r.get("exact_times") == "1"))
        else:
            code = "BAD_TIME" if a < 0 or b < 0 else "FREQUENCY_WINDOW" if b <= a else "BAD_NUMBER"
            feed.unusable(code, "frequencies.txt", line, "trip %s, %s to %s, headway '%s'" % (
                r.get("trip_id", ""), r.get("start_time", ""), r.get("end_time", ""), r.get("headway_secs", "")))
    for v in out.values():
        v.sort()
    return out


def feed_today(feed, given=None):
    """(date, note). Today in the agency's zone, so the answer does not depend on this computer's."""
    if given:
        return user_date(given), None
    zone, name = None, ""
    for _, r in feed.records("agency.txt"):
        name = r.get("agency_timezone", "")
        zone, _ = get_zone(name)
        break
    if zone:
        return datetime.now(zone).date(), None
    return date.today(), "Today was taken from this computer's clock, because the agency's time zone could not be used."
