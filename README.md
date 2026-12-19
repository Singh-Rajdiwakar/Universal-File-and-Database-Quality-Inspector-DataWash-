# DataWash 4.0

A local, single-user quality inspector for tabular files and database snapshots. The app starts empty. It reads one source into memory, applies quality rules, previews corrections on a copy and exports an audit trail. It never issues write commands against the source server. Use a read-only database account.

**Windows** · Extract to a new writable directory. Run `Start_DataWash.bat`. The launcher creates a private environment, installs the pinned application dependencies and starts a loopback Streamlit server. See [START_HERE.md](START_HERE.md) for the Hinglish guide and [VERIFICATION.md](VERIFICATION.md) for test coverage.

**Linux or macOS** · Run `python3 launch.py` from the project root with 64-bit CPython 3.12–3.14. For a manual setup, create a virtual environment, install `requirements.txt` and run `python -m streamlit run app.py`. SQL Server needs a system ODBC driver and driver manager. Linux installations may require unixODBC. No database connection is required to inspect files.

## Getting started

Use **Upload file** or **Connect database** to select a source. **Import options** contains the reference upload and parsing settings. **Quick guide** covers file selection and review. The workspace starts empty and contains no sample dataset. Use **Clear data** to reset the session. Save any report you need before replacing it.

The bundled Inter and [DM Serif Display](datawash/assets/DM-Serif-Display-LICENSE.txt) fonts are licensed under the SIL Open Font License. See [Inter-LICENSE.txt](datawash/assets/Inter-LICENSE.txt). The web interface uses local CSS and SVG assets with the pinned Streamlit version. Check the upload, tab and dialog controls after Streamlit upgrades.

## Input coverage

| Source | Accepted input | Behavior |
| --- | --- | --- |
| Documents | Plain TXT | Auto keeps every line, including blank lines, when a table cannot be inferred. Choose Plain text explicitly for punctuation-heavy prose. |
| Delimited text | CSV, TSV, TXT | Comma, tab, semicolon or pipe. UTF-8/UTF-16 auto detection with BOM, Windows-1252 and Latin-1 selectable. Preserve leading zeros and literal NA. |
| Excel | XLSX, XLSM, XLS | Select a sheet. Read saved cell values. Recalculate formula results first. Macros do not run. |
| JSON | JSON array, object, JSONL, NDJSON | One object per record. Nested objects become dotted fields. Literal dots and backslashes in field names are escaped. Arrays stay in a cell. |
| MongoDB | BSON collections and common Extended JSON wrappers | Object IDs, dates, decimal and long values. A missing field becomes blank. Export a single collection per BSON file. |
| Local databases | SQLite .db, .db3, .sqlite, .sqlite3 and DuckDB .duckdb | Choose a base table from a read-only copy. Close the database and export a consistent snapshot. SQLite WAL-format snapshots need a standalone export first. |
| SQL text | .sql, .psql, .mysql, .mssql, .pgsql and plain-text .dump | Literal INSERT VALUES including multi-row batches, names from CREATE TABLE including leading line and block comments before columns, SQL Server bracket identifiers and N-prefixed strings, PostgreSQL text COPY FROM stdin. Select one table. |
| Columnar | Parquet, Feather V2, Arrow IPC file or stream | Reads batches and preserves scalar values as text. |
| ZIP | .zip | Select one data file, including a supported .gz member, then a table or sheet. The selected member expands in memory. No nested ZIPs. |
| Gzip | A supported filename followed by .gz | Decompresses in chunks with free-memory checks. Multiple nested archives are excluded. |

**SQL dump scope** · DataWash extracts data rows without executing SQL. It ignores supported setup statements and indexes. This is a partial dump grammar. Routines, arbitrary SQL expressions, queries, binary COPY, change scripts, proprietary backups, encrypted files and native database storage directories require a clean table export or an authorized restore in a separate instance. A dump needs complete rows. For unnamed INSERT values without a preceding CREATE TABLE, numbered headers such as column_1 are assigned in order. Supply explicit column names for human-readable fields. When in doubt, compare imported row counts with the source. Use UTF-16 for applicable SSMS scripts and choose the dialect manually for ambiguous text.

### Large files and plain text

Both upload fields transfer 4 MiB chunks into private temporary files on the computer running DataWash. A complete transfer is required before inspection. Remove, replace, cancel or finish the inspection to release the temporary upload. Use **Clear data** to discard the results. The uploader does not set a fixed quota on total bytes. The readers do not cut off input at a fixed row, column or cell count.

CSV, TSV and TXT can be read directly from the temporary file. Other readers may also need the raw file in memory. Compressed input may expand substantially. Analysis runs on the whole selected table in memory. A reference, full findings, a second corrected table and exports may use several times the original file size. Memory and temporary disk checks are estimates. A machine can still run out of resources. Use trusted files on a 64-bit system. For data larger than available memory, run on a larger machine or inspect independent partitions. Duplicate and anomaly checks in separate scans only cover each partition.

For TXT, **Auto** looks for a consistent multi-column header and sample. **Plain text** forces one record per physical line in the Text field. This keeps the first line, spaces and blank lines, with blanks reported as missing. **Delimited table** uses a header, including for single-column input. Set the delimiter in **Import options** if needed. A manual delimiter requests table parsing in Auto. The reference TXT has its own layout selector. **Export → Download TXT** writes plain records as UTF-8 with LF line endings, preserving a final newline when present. Original encodings and CRLF bytes can change. The inspector checks records and fields, not spelling or grammar.

## Database connections

| Engine | Connection path |
| --- | --- |
| PostgreSQL | psycopg 3, read-only transaction, statement timeout, named cursor |
| MySQL and MariaDB | PyMySQL, read-only transaction, streaming cursor and disabled local file loading |
| SQL Server | pyodbc with Microsoft ODBC Driver 18 or 17, SQL or Windows authentication. FreeTDS covers local SQL authentication on Linux. |
| MongoDB | PyMongo, one collection, direct host or Atlas DNS SRV. Use the correct authentication database. |

Catalog listing and scans use separate connections. The app rechecks allowed objects before selecting the requested one. It quotes identifiers, exposes no free-form SQL input and closes connections after reading. Grant metadata visibility and SELECT or MongoDB read access only. Network endpoints outside loopback require verified TLS. For PostgreSQL configure libpq's trusted CA certificate. For other servers configure each driver's certificate trust. Do not publish this local UI directly to the internet.

SQL Server on Windows needs the [Microsoft ODBC driver](https://learn.microsoft.com/en-us/sql/connect/odbc/download-odbc-driver-for-sql-server). In the dashboard choose **This PC** for a local Windows SQL Server instance using Shared Memory and the current Windows login. Use only the instance name after the backslash, or MSSQLSERVER for a default instance. This option uses the local certificate trust setting and never falls back to TCP. For **TCP/IP** or CLI access, supply the host and TCP port separately. Retrieve the actual TCP port for named instances. SQL Server uses encryption. With the local certificate verification box cleared, the local server certificate is trusted for that connection. Remote certificate verification cannot be disabled through the UI.

## Inspection lifecycle

1. Choose a file or a live object. Optionally supply a previous export or approved JSON schema as the reference. Review inferred types if no contract exists.
2. Review **Overview** and **Findings**. Filters affect the visible list and the filtered CSV only. Row numbers start at 1 after the header and stay tied to this snapshot. Live databases do not guarantee a fixed row order between scans.
3. In **Schema & rules**, set types, expected headers, optional composite business keys, missing tokens, local date order and anomaly settings. Applying rules clears the previous preview.
4. Queue verified edits and choose cleanup options. The order is manual edits, whitespace trimming, date normalization, exact duplicate removal, optional filling and confirmed renames. Nothing is written back to the source. Integer median filling uses the lower middle value for even counts. Filling can create new duplicates, so inspect the rescan.
5. Preview and export. The ZIP contains an HTML summary, reference schema, before/after JSON metrics, profiles, findings, schema changes, cleaned CSV, source-record mapping, comparison and change log. Outputs related to corrections require a completed preview. Header actions use record 0. XLSX is a separate download.
6. Use **Clear data** to reset the current dashboard. Download outputs before closing. Reports may contain original values. Keep them in approved storage.

### Browse all records

Open **Overview → Records** for the source or **Clean & compare → Corrected records** for the preview. Search works across the selected table. All, Clean and Flagged filter the result. A source number identifies the original record, even after filtering, sorting or removing duplicates. Status shows the first finding. **Findings** lists the rest.

- Small tables scroll continuously. Click a header to sort and a row to expand the values. Use **First**, **Last** or enter a position and press **Go**.
- Large tables stay on the server. Choose **Sort by** and **Order** to sort the whole result as text. Each view shows up to 50 records, with **First**, **Previous**, **Next** and **Last**. Enter a position in **Go to position** and press Enter. Wide tables have a **Columns** selector for groups of 80 fields. Select a row, then **Read full value** and, if needed, **Character range** to inspect long values.
- Audit logs above 100,000 entries offer blocks of 50,000. Page and filter choices do not shorten full-table downloads. The separate filtered findings export respects the filter.

### Checks and score

- Empty and whitespace-only values always count as missing. Optional extra missing tokens are case-insensitive. Missing and empty strings share a representation.
- DuckDB groups exact full-row copies and keeps the first. Composite key conflicts exclude blank keys and exact repeats. Key conflicts are reviewed separately. MongoDB's unique _id field can prevent whole-document matches. Use business keys to find conflicting records.
- Pandera validates nonblank values against text, integer, number, date, datetime, boolean or email rules. Inference samples up to 3,000 nonblank values per column. The resulting checks cover all rows. Define an explicit schema for business-critical fields, mixed data, codes and dates.
- Without a reference, historical drift is unknown. With one, added and missing names count separately. A type shift requires a different inferred type and at least 20% validation failures among nonblank cells. JSON schemas store names and types only. Reapply other settings when reusing a schema.
- Dates accept year-first or the chosen local day/month convention. ISO timestamps support fractional seconds and offsets. Currency symbols and thousands separators may need upstream normalization.
- Outliers use per-column interquartile range fences with a default multiplier of 1.5. Hybrid mode confirms candidates with a seeded Isolation Forest. Identifiers, fewer than eight valid observations and zero-IQR distributions are excluded. Thresholds are recomputed after corrections. Outliers and suggested renames need human review.
- **Score** = 100 × (1 − distinct flagged records / records) × (1 − 0.20 × schema changes / distinct names in the union of both schemas). The final factor is 1 without a reference. This project-specific score tracks rule compliance. It does not establish business accuracy. Column health excludes row-level duplicate and business-key checks.

### Output semantics

The inspector converts input values to strings for uniform checks. Databases and file types can differ in precision, formatting and null semantics. The export is a flat table. Database indexes, keys, constraints, original formulas, workbook layouts and macros are outside this export. Excel writes literal strings. CSV prefixes potential spreadsheet formulas with an apostrophe, except numeric literals. Inspect cleaned exports before using them downstream.

### Downloads

In **Export**, select Original or Corrected, then choose a file format. These downloads cover the full table regardless of filters. The report ZIP is separate. Corrected becomes available after a successful preview.

| Download | What the file contains |
| --- | --- |
| Plain TXT | Plain-text inputs only. One UTF-8 line per selected record, including blank lines. |
| CSV and Excel | Spreadsheet-safe CSV or an XLSX with literal cells. Use Excel for leading zeros and literal formula-like strings. |
| MySQL, PostgreSQL and SQL Server | UTF-8 SQL scripts with a new datawash_export table and batches of up to 250 rows. Every column is text. SQL Server uses Unicode literals. MySQL uses utf8mb4 and sets the session SQL mode. PostgreSQL assumes standard-conforming strings. Review before importing into a new, isolated database. |
| JSON, MongoDB JSON Lines and BSON | Flat documents with text values, including any original _id. Nested paths are exported as visible column names. Array contents remain text. Check field names, duplicate keys and IDs before importing into another system. |
| SQLite | A new standalone database with one table, datawash_export. |
| Parquet | A compressed table with text columns and no extra index field. |

Output formats still have native constraints. Excel cells cannot hold more than 32,767 characters, and a worksheet including its header has at most 1,048,576 rows and 16,384 columns. Choose TXT, CSV or Parquet for longer values where appropriate. Database exports are data transfers. A restore of native types, indexes, permissions or a full database backup requires the original database tools.

## CLI

The commands below use the project interpreter. On Windows replace `python` with `.\.venv\Scripts\python.exe` in normal PowerShell. Use your own paths, table names and schema. No data files are bundled.

```powershell
python -m datawash --help
python -m datawash notes.txt --txt-mode lines --out reports/lines.zip
python -m datawash exports.zip --list
python -m datawash exports.zip --member folder/orders.sql --list
python -m datawash incoming.xlsx --list
python -m datawash incoming.xlsx --sheet Orders --reference schema.json --basic-clean --out reports/orders.zip
python -m datawash export.sql --list
python -m datawash export.sql --table public.orders --dialect PostgreSQL --out reports/sql.zip
python -m datawash incoming.csv --key order_id --outliers hybrid --min-score 95 --out reports/check.zip
```

For a live database configure the current process through a trusted secret manager. Set `DG_ENGINE` to the exact engine name, `DG_HOST`, optional `DG_PORT`, `DG_DATABASE`, `DG_USER` and `DG_PASSWORD`. Use `DG_INTEGRATED=1` for Windows authentication, or `DG_SRV=1` and `DG_AUTH_SOURCE` for MongoDB as applicable. The CLI defaults to verified TLS. `DG_TLS=0` is allowed only for a local loopback host. Never store real passwords in source files or shell history.

```powershell
python -m datawash --database --list
python -m datawash --database --namespace public --table orders --out reports/live.zip
```

Each run requires a fresh ZIP output path. Exit 0 means the original score met the threshold. Exit 2 indicates a failed score threshold with a report, or invalid CLI syntax without a report. Exit 1 indicates an input or processing problem. `--basic-clean` only trims, standardizes valid dates and removes exact repeats. Manual edits, renames and filling require a dashboard preview.

## Maintenance

Run `python -m pip install -r requirements-dev.txt` followed by `python -m pytest -q` from the project root. The local suite creates disposable fixtures. It does not connect to your servers. Verify your specific server version and policies in a non-production environment before organizational rollout.

The local app binds to 127.0.0.1. Use trusted exports. Embedded database and document parsers run in the local application process. The project does not provide multi-user authentication, centralized authorization, a malware sandbox, high availability or a hosted service. Public or shared deployments require separate design and testing.

Built by **Singh Rajdiwakar** · [Portfolio](https://rajdiwakar.tech/) · [LinkedIn](https://www.linkedin.com/in/Singh-Rajdiwakar) · [GitHub](https://github.com/Singh-Rajdiwakar) · [Email](mailto:rajdiwakar5982@gmail.com)
