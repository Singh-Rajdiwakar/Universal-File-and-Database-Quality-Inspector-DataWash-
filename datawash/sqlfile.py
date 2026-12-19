"""Text dump reader. No SQL execution, query evaluation, restoration or shell commands."""

from __future__ import annotations

import re

from .files import validate_names
from .records import rows_frame
from .resources import check_table_size

WORD = r'(?:[\w$#]+|"(?:""|[^"])*"|\x60(?:\x60\x60|[^\x60])*\x60|\[(?:\]\]|[^\]])*\])'
TARGET = rf"{WORD}(?:\s*\.\s*{WORD}){{0,2}}"
START = re.compile(r"(?im)[ \t]*(?:\\(?:un)?restrict\b[^\n]*|GO[ \t]*\r?$)")
SKIP = re.compile(r"(?:\s+|--[^\n]*|\#[^\n]*|/\*.*?\*/)+", re.DOTALL)
NUM = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?\Z")
MARKERS = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "b": "\b",
    "f": "\f",
    "v": "\v",
    "\\": "\\",
    "'": "'",
    '"': '"',
    "Z": "\x1a",
}
BACKTICK = chr(96)


def _decode(data, enc):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        enc = "utf-16"
    text = data.decode(enc).replace("\r\n", "\n")
    if "\x00" in text:
        raise ValueError("Binary backup detected. Restore it in its database engine first.")
    return text


def _name(token):
    t = token.strip()
    if re.fullmatch(r"'(?:''|[^'])*'", t):
        return t[1:-1].replace("''", "'")
    if not re.fullmatch(WORD, t):
        raise ValueError("Expected a SQL identifier.")
    if t[0] in ('"', BACKTICK, "["):
        return t[1:-1].replace(t[-1] * 2, t[-1])
    return t


def _ident(token):
    parts = [_name(t) for t in re.findall(WORD, token)]
    return ".".join(v.replace("\\", "\\\\").replace(".", "\\.") for v in parts)


def _unescape(s, pg=False):
    def convert(match):
        value = match.group(1)
        if pg and value.startswith("x") and len(value) > 1:
            return chr(int(value[1:], 16))
        if pg and value.isdigit():
            return chr(int(value, 8))
        if value == "0":
            raise ValueError("NUL data cannot be represented as text.")
        return MARKERS.get(value, value)

    return re.sub(r"\\(x[0-9a-fA-F]{1,2}|[0-7]{1,3}|.)" if pg else r"\\(.)", convert, s)


class Reader:
    def __init__(self, data, dialect, encoding):
        self.text = _decode(data, encoding)
        self.pos = 0
        self.mysql = dialect == "MySQL" or (
            dialect == "Auto"
            and (
                "MySQL dump" in self.text[:2000]
                or self.text.startswith("-- DataWash | MySQL |")
                or re.search(r"(?i)(?:TABLE|INTO|INSERT)\s+\x60", self.text[:32768])
            )
        )
        self.length = len(self.text)
        self.defs = {}
        self.pattern = re.compile(
            r"""(?:[Ee]'(?:\\.|''|[^'\\])*'|"""
            + (r"""'(?:\\.|''|[^'\\])*'""" if self.mysql else r"""'(?:''|[^'])*'""")
            + r"""|"(?:""|[^"])*"|\[(?:\]\]|[^\]])*\]|\x60(?:\x60\x60|[^\x60])*\x60|--[^\n]*|/\*.*?\*/|[(),;]|['"\x60\[])""",
            re.DOTALL,
        )

    def skip(self):
        while self.pos < self.length:
            m = START.match(self.text, self.pos) or SKIP.match(self.text, self.pos)
            if not m:
                return
            self.pos = m.end()

    def take(self, regex):
        self.skip()
        m = re.compile(regex, re.IGNORECASE).match(self.text, self.pos)
        if m:
            self.pos = m.end()
            return m.group()
        return ""

    def group(self):
        """Split a parenthesized list, without splitting quoted commas or nested types."""
        if not self.take(r"\("):
            raise ValueError("Expected a parenthesized SQL value list.")
        depth = 1
        start = self.pos
        parts = []
        chunks = []
        for match in self.pattern.finditer(self.text, start):
            t = match.group()
            if t in ("'", '"', BACKTICK, "["):
                raise ValueError("Unclosed SQL literal or identifier. Check the selected dialect.")
            if t.startswith(("--", "/*")):
                chunks.append(self.text[start : match.start()])
                start = match.end()
                continue
            if t == "(":
                depth += 1
            if t == ")":
                depth -= 1
            if (t == "," and depth == 1) or not depth:
                parts.append(" ".join([*chunks, self.text[start : match.start()]]).strip())
                chunks.clear()
                start = match.end()
            if not depth:
                self.pos = start
                return parts
        raise ValueError("Unterminated SQL value list.")

    def literal(self, t):
        if t.upper() == "NULL":
            return None
        if t.upper() in ("TRUE", "FALSE") or NUM.fullmatch(t):
            return t
        cast = re.fullmatch(
            r"CAST\s*\(\s*(.+)\s+AS\s+(?:DATE|DATETIME2?|TIME|DECIMAL|NUMERIC|INT)(?:\s*\([\d, ]+\))?\s*\)",
            t,
            re.IGNORECASE | re.DOTALL,
        )
        if cast:
            t = cast[1].strip()
        if NUM.fullmatch(t):
            return t
        t = re.sub(r"(?i)^(?:DATE|TIMESTAMP|TIME)\s+(?=')", "", t)
        prefix = t[:1].upper()
        if prefix in ("E", "N") and t[1:2] == "'":
            t = t[1:]
        if t.startswith("'") and t.endswith("'") and self.pattern.fullmatch(t):
            value = t[1:-1].replace("''", "'")
            return _unescape(value, prefix == "E") if prefix == "E" or self.mysql else value
        raise ValueError("Unsupported SQL value expression. Export literal INSERT rows or CSV.")

    def fields(self, table):
        self.skip()
        if self.text.startswith("(", self.pos):
            names = [_name(item) for item in self.group()]
        else:
            names = self.defs.get(table)
            if names is None:
                matches = [v for k, v in self.defs.items() if k.casefold() == table.casefold()]
                if len(matches) == 1:
                    names = matches[0]
        if names is None:
            return None
        validate_names(names)
        return names

    def copy(self):
        if not self.take(r"FROM\s+stdin\s*;[ \t]*\n"):
            raise ValueError("Only PostgreSQL text COPY FROM stdin blocks are supported.")
        while self.pos < self.length:
            end = self.text.find("\n", self.pos)
            if end < 0:
                end = self.length
            line = self.text[self.pos : end]
            self.pos = end + 1
            if line == r"\.":
                return
            yield [None if t == r"\N" else _unescape(t, True) for t in line.split("\t")]
        raise ValueError("Missing PostgreSQL COPY terminator.")

    def parse(self):
        while True:
            self.skip()
            if self.pos >= self.length:
                break
            if self.take(";"):
                continue
            op = self.take(
                r"(?:CREATE\s+(?:UNLOGGED\s+)?TABLE(?:\s+IF\s+NOT\s+EXISTS)?|INSERT(?:\s+(?:IGNORE|OR\s+IGNORE))?(?:\s+INTO)?|COPY)\b"
            ).upper()
            if not op:
                if self.take(r"SELECT\s+pg_catalog\.(?:set_config|setval)\s*\("):
                    end = self.text.find(";", self.pos)
                    if end < 0:
                        raise ValueError("Incomplete PostgreSQL settings statement.")
                    self.pos = end + 1
                    continue
                if self.take(r"CREATE\s+SEQUENCE\b"):
                    end = self.text.find(";", self.pos)
                    if end < 0 or re.search(r"(?i)\b(?:INSERT|COPY)\b", self.text[self.pos : end]):
                        raise ValueError("Incomplete SQL sequence definition.")
                    self.pos = end + 1
                    continue
                if self.take(r"ADD\s+CONSTRAINT\b"):
                    end = self.text.find(";", self.pos)
                    if end < 0:
                        raise ValueError("Incomplete SQL constraint.")
                    self.pos = end + 1
                    continue
                if self.take(
                    r"(?:UPDATE|DELETE|MERGE|REPLACE|LOAD|BULK|EXEC(?:UTE)?|DELIMITER|TRUNCATE|WITH|SELECT|CREATE\s+(?:FUNCTION|PROCEDURE|TRIGGER))\b"
                ):
                    raise ValueError(
                        "Use a data-only export. Queries, routines and change scripts are unsupported."
                    )
                if not self.take(
                    r"(?:SET|USE|ALTER|DROP|BEGIN|COMMIT|END|GRANT|REVOKE|COMMENT|LOCK|UNLOCK|PRAGMA|START|CREATE|IF)\b"
                ):
                    raise ValueError("Unexpected SQL statement. Use a plain data-only SQL dump.")
                # Skip DDL and dump settings. Never evaluate them.
                lineend = self.text.find("\n", self.pos)
                if lineend < 0:
                    lineend = self.length
                end = self.text.find(";", self.pos, lineend)
                self.pos = (end if end >= 0 else lineend) + 1
                continue
            raw = self.take(TARGET)
            if not raw:
                raise ValueError("SQL table name missing.")
            table = _ident(raw)
            if op.startswith("CREATE"):
                fields = []
                definitions = self.group()
                for index, elem in enumerate(definitions):
                    # A comment following a comma is part of the next field's
                    # slice. Only strip leading trivia, never quoted names.
                    prefix = SKIP.match(elem)
                    if prefix:
                        elem = elem[prefix.end() :]
                    if not elem and fields and index == len(definitions) - 1:
                        continue  # Optional trailing comma in a schema list.
                    if re.match(
                        r"(?i)^(?:(?:PRIMARY|FOREIGN)\s+KEY\b|(?:UNIQUE|CHECK|FULLTEXT|SPATIAL|CONSTRAINT|EXCLUDE)\b|(?:KEY|INDEX)\b.*\(\s*(?![0-9 ]))",
                        elem,
                    ):
                        continue
                    m = re.match(WORD, elem) or re.match(r"'(?:''|[^'])*'", elem)
                    if not m:
                        raise ValueError("Unsupported column definition in SQL dump.")
                    fields.append(_name(m.group()))
                validate_names(fields)
                self.defs[table] = fields
                self.take(r"(?:ENGINE|DEFAULT|WITHOUT|ON\b|CHARSET|COLLATE|STRICT)[^;\n]*")
                continue
            fields = self.fields(table)
            if op == "COPY":
                for vals in self.copy():
                    yield table, fields, vals
                continue
            if not self.take(r"VALUES?\b"):
                raise ValueError("Only literal INSERT VALUES statements are supported.")
            while True:
                yield table, fields, [self.literal(s) for s in self.group()]
                if not self.take(","):
                    break


def _scan(data, dialect, encoding, selected=None):
    names = {}
    out = []
    for table, fields, values in Reader(data, dialect, encoding).parse():
        if fields is None:
            fields = names.get(table) or [f"column_{i + 1}" for i in range(len(values))]
            validate_names(fields)
        if len(fields) != len(values):
            raise ValueError("SQL column count differs from row width.")
        if table not in names:
            names[table] = fields
        expected = names[table]
        if fields != expected:
            if set(fields) != set(expected):
                raise ValueError("Inconsistent SQL column sets. Export complete rows.")
            row = dict(zip(fields, values))
            values = [row[f] for f in expected]
        if table == selected or (selected is None and len(names) == 1):
            check_table_size(len(out) + 1, len(fields))
            out.append(values)
    if not names:
        raise ValueError("No INSERT or text COPY records were found.")
    return names, out


def dump_tables(data, dialect="Auto", encoding="utf-8-sig"):
    return list(_scan(data, dialect, encoding, selected="")[0])


def read_dump(data, selection=None, dialect="Auto", encoding="utf-8-sig"):
    names, rows = _scan(data, dialect, encoding, selection)
    if selection is None and len(names) == 1:
        selection = next(iter(names))
    if selection not in names:
        raise ValueError("Select one of the tables in this dump.")
    return rows_frame(names[selection], rows)
