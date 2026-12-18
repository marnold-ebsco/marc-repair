# New tests, first loads (2026-12-18)

Files 6-9 and the 44-record file 1 were added after the first run (see `records/` and the README). Job logs are in
`runs/2026-12-18_{sunflower,trillium}_run2/raw/` (not committed). Job times in the tenants are UTC.

## What was loaded

File numbers are those used at load time. Afterwards 6, 8 and 9 were folded back into file 1 (now 66
records) and file 7 became `6_encoding.mrc`; the results below still hold.

| file | sunflower | trillium |
|---|---|---|
| 1 core (44) | job 32485: **log lost** (1 of 44 entries), not usable, needs a reload | job 13916: complete |
| 6 001/008 edge cases (10) | job 32473: complete | job 13904: complete |
| 7 encoding (7) | job 32476: **log lost** (2 of 7) | jobs 13907 and 13919: **log lost** (2 and 4 of 7) |
| 8 subfield structure (5) | job 32479: complete | job 13910: complete |
| 9 identifier content (7) | job 32482: complete | job 13913: complete |
| `malformed.mrc` (28) | job 32466: **whole file rejected** (`FILE_PROCESSING_ERROR`, 0 records, no log) | same, no visible log |

Files 2-5 were not reloaded (unchanged). `results.tsv` for run2 was NOT built: Sunflower file 1 and file 7 on both
tenants have no usable log. Only the results below were read.

## Results (identical on both tenants unless noted)

- **008 over 40 characters** (`lt-long008-41`, `lt-long008-60`): loaded on Trillium (Sunflower file 1 not usable).
- **008 and 001 edge cases**: all 10 loaded on both: empty 008, 40 spaces, 39 characters, non-ASCII 008; empty,
  blank, space-containing and 500-character 001; two records sharing one 001 (both loaded).
- **Subfield structure**: a 245 with no subfields fails (`Mapped Instance is invalid`, no title). A 650 with no
  subfields, numeric (`$1`) and uppercase (`$A`) subfield codes and a 245 with 300 subfields all load.
- **Identifier content**: invalid ISBN/ISSN text, a 2000-character 020, 3000-character 035, 1000-character 010 and a
  non-ASCII 024 all load. A 020 with two `$a`, the second blank, fails (`must not be null`).
- **Symbol subfield code** (`lt-struct-650-code-sym`, `$!`): makes the importer's parser throw "Invalid code: !" and
  damages the job log for the other records of the same load. Moved into `malformed.mrc`.

## Damaged records and the job log

Some damaged records make Data Import lose its place. Two behaviours were seen: the whole file rejected with no log
(`malformed.mrc`), and a finished job whose log lacks entries for undamaged records (file 7, and file 1 while it
contained the `$!` record). The same file loaded twice gave different logs. Not traced (no time or budget).

File 7 (encoding), records missing from the log in each of three loads:

| record | trillium 1 | sunflower | trillium 2 |
|---|---|---|---|
| NUL (0x00) in the title | missing | missing | missing |
| ESC (0x1b) in the title | missing | missing | |
| invalid UTF-8 bytes (ff fe c3 28) | | missing | missing |
| leader/09 blank, UTF-8 bytes | missing | missing | |
| leader/09 blank, Latin-1 byte | missing | | missing |
| combining accent (valid UTF-8) | missing | | |
| 4-byte emoji (valid UTF-8) | | missing | |

Only the NUL record is missing every time, so it is the strongest suspect. ESC, invalid UTF-8 bytes and a
leader/09 that disagrees with the bytes are also suspect. Valid UTF-8 (emoji, combining accent) went missing in one
load each and are probably bystanders.

## marc_repair on these records (run on 7_encoding.mrc, malformed.mrc)

- **NUL and ESC in a field are not detected or removed** (records pass through unchanged).
- **Blank leader/09 with real UTF-8 bytes is corrupted**: the record is "transcoded from MARC-8" and `e-acute`
  (c3 a9) becomes "(c)" plus a flat sign. It should be recognised as UTF-8 and only the leader fixed.
- **A blank leader/09 with a Latin-1 e-acute (e9) silently loses the character** while the log says NO DATA LOSS.
- **A valid 4-byte emoji is double-encoded** (the "fixed_mojibake" check fires on valid UTF-8).
- Invalid UTF-8 bytes (ff fe c3 28) are turned into mojibake text (loadable, but a guess).
- `malformed.mrc`: 7 of 30 records are diverted to the `_error` file (no usable directory, or no 907 $a); the
  other damaged records are repaired.
