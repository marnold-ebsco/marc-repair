"""MARC-8 (ANSEL) handling for marc_repair: diacritic and escape repair, suspect-escape
finders and the MARC-8 to UTF-8 transcoder. Imports marc_repair_lib.common and
marc_repair_lib.qa."""

from __future__ import annotations

import io
import json
import os
import re
import sys
import time
import unicodedata
from contextlib import redirect_stderr

from .common import (
    ParsedRecord,
)
from .qa import (
    _record_lccn,
    _record_oclc,
)


# ---------------------------------------------------------------------------
# MARC-8 (ANSEL) -> UTF-8 transcoding
#
# Leader byte 9 (position [9:10]) declares the character encoding: "a" means
# UCS/Unicode (UTF-8); anything else (usually blank) means legacy MARC-8,
# which is NOT a defect on its own -- it's a real, valid MARC encoding, just
# one most modern systems (including FOLIO) expect converted to UTF-8. This
# is content transcoding, not structural repair, and needs the actual
# character-set mapping tables (including MARC-8's combining diacritics,
# which come *before* the base letter they modify, unlike Unicode combining
# marks which follow it) -- accurately reimplementing that from scratch is
# error-prone, so this delegates to pymarc's marc8_to_unicode(), which
# already carries the full LC-published mapping tables. Only this one
# function needs pymarc installed (see requirements.txt); everything else
# in this tool is pure Python / stdlib.
# ---------------------------------------------------------------------------

UNICODE_ENCODING_BYTE = "a"


#: MARC-8 escape final bytes for genuine non-Latin SCRIPTS (Hebrew,
#: Arabic, Cyrillic, Greek letters, CJK/EACC) -- as opposed to
#: superscript/subscript/Greek-symbols, which are ordinary in Latin
#: bibliographic text (chemical formulas, math notation like "E=mc2")
#: and would false-positive constantly if included here. Maps the
#: final byte to (bytes consumed per resulting character, name).
#: EACC is a 94x94 multi-byte set (3 raw bytes/char); the rest are
#: single-byte sets (1 raw byte/char). See `find_suspect_marc8_escapes`.
_MARC8_SCRIPT_CHARSETS = {
    "1": (3, "CJK/EACC"),
    "2": (1, "Basic Hebrew"),
    "3": (1, "Basic Arabic"),
    "4": (1, "Extended Arabic"),
    "N": (1, "Basic Cyrillic"),
    "Q": (1, "Extended Cyrillic"),
    "S": (1, "Basic Greek"),
}


_MARC8_SCRIPT_ESCAPE = re.compile(
    r"\x1b([($])(" + "|".join(re.escape(k) for k in _MARC8_SCRIPT_CHARSETS) + r")"
)


#: pymarc's marc8_to_unicode() doesn't raise on a truncated multi-byte
#: (CJK/EACC) character -- it writes this warning straight to stderr
#: and silently substitutes a blank space, so the defect would
#: otherwise vanish into the console with no record/field attribution
#: at all. `transcode_marc8_to_utf8` captures stderr around the call
#: and matches this pattern to turn it into a proper, logged failure
#: instead (see `_Marc8MultibyteTruncated`).
_MARC8_MULTIBYTE_TRUNCATED_RE = re.compile(
    r"Multi-byte position (\d+) exceeds length of marc8 string (\d+)"
)


class _Marc8MultibyteTruncated(Exception):
    """Raised by `transcode_marc8_to_utf8.convert` when pymarc reports
    (via stderr, not an exception -- see `_MARC8_MULTIBYTE_TRUNCATED_RE`)
    that a multi-byte MARC-8 character ran off the end of the field.
    `byte_pos` is the offset into the latin-1-encoded field bytes where
    the truncated character starts, for building a context snippet."""

    def __init__(self, message: str, byte_pos: int, partial: str = "") -> None:
        super().__init__(message)
        self.byte_pos = byte_pos
        self.partial = partial


class _Marc8Recovered(RuntimeError):
    """A subfield whose last multi-byte character was cut off: `text` is
    the readable part, with the cut-off character replaced by U+FFFD."""

    def __init__(self, message: str, text: str, hex_damaged: bool = False) -> None:
        super().__init__(message)
        self.text = text
        self.hex_damaged = hex_damaged


#: Stands in for a character whose bytes were cut off (Unicode "unknown character").
CUT_OFF_MARKER = "\ufffd"


#: One escape-sequence byte run, recognized or not: either a
#: `_MARC8_SCRIPT_ESCAPE`-shaped switch all the way through its own
#: closing "\x1b(B" (first alternative -- payload bounded to 6 bytes,
#: well above the longest real payload, 3 bytes for CJK/EACC), or (if
#: that doesn't close within a few bytes) a bare `\x1b` plus up to 3
#: more bytes, which is what real corrupted data's stray/unrecognized
#: escape bytes look like (see docs/MARC8_ESCAPE_ANALYSIS.md and
#: `_marc8_escape_run_clusters`'s docstring below). Purely cosmetic/
#: clustering use -- never used to decide whether something IS a
#: defect, only to find the full extent of escape noise around one
#: already-validated via `_MARC8_SCRIPT_ESCAPE` below.
_MARC8_ANY_ESCAPE_RUN_RE = re.compile(r"\x1b(?:[^\x1b]{1,6}?\x1b\(B|[^\x1b]{0,3})")


_REPEATED_MASK_RE = re.compile(r"(?:\[\?\])+")


def _marc8_escape_run_clusters(text: str) -> list[tuple[int, int]]:
    """Every escape-sequence byte run in `text` -- recognized MARC-8
    script switches and any other `\x1b`-led bytes that don't parse as
    one -- as (start, end) spans, with any immediately-adjacent runs
    merged into one. Real corrupted data mixes stray unrecognized
    escape bytes directly against the one genuine script-switching
    escape (confirmed on real production data -- see
    docs/MARC8_ESCAPE_ANALYSIS.md and HANDOFF.md): e.g. "Haure" +
    `\x1bp+` + `\x1bs` (unrecognized) + `\x1b(QB\x1b(B` (the real,
    recognized Extended-Cyrillic escape) + "au". Treating the whole
    run as one cluster is what lets `find_suspect_marc8_escapes` find
    the real surrounding word ("Haure"/"au") instead of stopping at a
    stray escape byte that happens to look like an ASCII letter
    ("s", from `\x1bs`)."""
    spans = [m.span() for m in _MARC8_ANY_ESCAPE_RUN_RE.finditer(text)]
    clusters: list[tuple[int, int]] = []
    for start, end in spans:
        if clusters and clusters[-1][1] == start:
            clusters[-1] = (clusters[-1][0], end)
        else:
            clusters.append((start, end))
    return clusters


def _cluster_containing(clusters: list[tuple[int, int]], pos: int) -> tuple[int, int]:
    for start, end in clusters:
        if start <= pos < end:
            return start, end
    return pos, pos  # pos is always inside some escape run in practice


def _mask_marc8_escapes(s: str) -> str:
    """Replace every escape-sequence byte run in `s` with a single
    "[?]" marker, collapsing adjacent runs into one -- for a
    human-readable log context window. Used on the text surrounding an
    already-validated finding, so it may also mask *other* escapes
    nearby (a neighboring defect, or genuine multi-character foreign
    content) -- that's intentional: raw `\x1b`/high-bit bytes are
    unreadable in a log line regardless of what they decode to, and
    masking them doesn't create a new finding for them."""
    return _REPEATED_MASK_RE.sub("[?]", _MARC8_ANY_ESCAPE_RUN_RE.sub("[?]", s))


#: Payload byte -> the correct raw ANSEL combining-diacritic byte
#: (0xE0-0xFF range, latin-1-storable -- see the module-level comment
#: on MARC-8/ANSEL above), for the single-raw-byte MARC-8 script-switch
#: escapes (`_MARC8_SCRIPT_CHARSETS` entries with bytes_per_char == 1;
#: the 3-byte CJK/EACC case "1" is excluded on purpose, see below).
#: Derived empirically from `working/GTU_bibs.mrc`: grouping every
#: occurrence of this escape shape by (charset, payload byte) and
#: reading the real word fragments on both sides showed the payload
#: byte reliably predicts one specific diacritic -- not a specific
#: letter -- across thousands of self-consistent examples per payload
#: (e.g. charset "Q" payload "B" -> acute, confirmed by
#: "the\x1bp+\x1bs\x1b(QB\x1b(Bologie" = "theologie" + acute = "théologie",
#: recurring 1,690 times; "sie\x1bp+\x1bs\x1b(QA\x1b(Bcle" = "siecle" +
#: grave = "siècle", recurring 2,360 times -- see conversation notes,
#: not yet written up as a docs/ file). That is a different, better-
#: behaved situation than the 3-byte CJK/EACC case analyzed in
#: docs/MARC8_ESCAPE_ANALYSIS.md: there, the escape swallows 3 raw bytes
#: (the original diacritic byte, its base letter, AND one more plain
#: letter), so the base letter is genuinely destroyed and no payload ->
#: letter table exists. Here, only 1 raw byte (the diacritic itself) is
#: swallowed -- the base letter survives intact immediately before the
#: escape -- so the fix is "reapply this mark to the letter already
#: there," not "guess a replacement letter."
#:
#: Each value is the genuine ANSEL byte for that mark (confirmed
#: against pymarc's own `CHARSET_45` combining-character table, e.g.
#: 0xE2 -> U+0301 combining acute), inserted *before* the base letter
#: per real MARC-8/ANSEL convention (see the module comment above) --
#: not a precomposed Unicode character. That keeps the fixed field
#: entirely within the record's existing MARC-8/latin-1 byte space, so
#: `transcode_marc8_to_utf8` (which runs right after this, unchanged)
#: converts it to UTF-8 the normal way, through pymarc's own mapping
#: tables, exactly as if the cataloger had typed the accent correctly
#: in the first place -- rather than this function inventing its own
#: partial Unicode conversion that the real transcoder downstream
#: wouldn't recognize as already-done MARC-8 content.
#:
#: Deliberately NOT a complete mapping of every payload byte seen in
#: that file: payloads with low occurrence counts, or that resolve to
#: something other than "one diacritic mark on the adjacent letter"
#: (e.g. charset "Q" payload 0x60 -> German sharp s "ß", a standalone
#: letter substitution rather than a mark on the neighbor; charset "3"
#: payload "C" -> the "oe" ligature "œ"; charset "3" payload "E" ->
#: an apostrophe, not a diacritic at all) are left out of this table on
#: purpose -- anything not in here still falls through to the
#: detect-only `find_suspect_marc8_escapes` below, same as before this
#: fixer existed.
#:
#: ("Q", "G") was briefly removed after checking it against a single
#: real example (working/GTU_bibs_sample50.mrc record .b10001888,
#: "Yanbu<G>" / "aya<G>h", Arabic "Yanbū' al-Ḥayāh") that seemed to
#: need MACRON where the payload normally means BREVE (Korean
#: McCune-Reischauer romanization, e.g. "Sŏul", "Yŏn"). Checked against
#: every occurrence of this payload in the full working/GTU_bibs.mrc
#: (2,920 of them) before deciding what to do about it: the Arabic
#: case is the rare exception, not a 50/50 split -- the overwhelming
#: majority are legitimate BREVE, mostly Russian "-iĭ" name endings
#: (Krachkovskii, Georgii Valentinovich) and Korean vowels, which is
#: why it's back in this table. The 8 genuine Arabic occurrences (out
#: of 2,920) all have the literal "al-" article within a few
#: characters -- Korean/Russian words never do -- so that's checked as
#: a narrow, cheap exception in `_marc8_diacritic_replacement` instead
#: of a blanket skip: see `_MARC8_AMBIGUOUS_NEAR_AL_PAYLOADS` below.
_MARC8_DIACRITIC_PAYLOADS: dict[tuple[str, str], str] = {
    ("Q", "A"): "\xe1",  # ANSEL combining grave accent (e.g. e -> è)
    ("Q", "B"): "\xe2",  # ANSEL combining acute accent (e.g. e -> é)
    ("Q", "C"): "\xe3",  # ANSEL combining circumflex accent (e.g. e -> ê)
    ("Q", "D"): "\xe4",  # ANSEL combining tilde (e.g. n -> ñ)
    ("Q", "E"): "\xe5",  # ANSEL combining macron (e.g. e -> ē)
    ("Q", "G"): "\xe6",  # ANSEL combining breve (e.g. o -> ŏ) -- except near "al-", see above
    ("Q", "K"): "\xea",  # ANSEL combining ring above (e.g. a -> å)
    ("Q", "M"): "\xe9",  # ANSEL combining caron/háček (e.g. z -> ž)
    ("3", "L"): "\xf0",  # ANSEL combining cedilla (e.g. c -> ç)
}


#: Payloads that are reliable almost everywhere but have one confirmed
#: language-dependent exception -- currently just ("Q", "G"): BREVE,
#: except within a few characters of the literal Arabic article "al-",
#: where the one confirmed real example needed MACRON instead (see the
#: table comment above). Checked at a 15-character radius, which is
#: generous enough to span this fixer's own stray-junk noise around the
#: escape without reaching into an unrelated neighboring word.
_MARC8_AMBIGUOUS_NEAR_AL_PAYLOADS = {("Q", "G")}


_MARC8_AMBIGUOUS_CONTEXT_RADIUS = 15


#: A second, related corruption found in the same GTU_bibs.mrc sample
#: (confirmed against three records referencing the same Maimonides
#: title, and cross-checked against Sierra's own OPAC display -- see
#: conversation notes): the stray escape-junk run this fixer already
#: swallows (`\x1bp+\x1bs`/`\x1bp(\x1bs`, etc.) sometimes precedes a bare,
#: un-escaped raw byte instead of (or alongside) a real
#: `_MARC8_SCRIPT_ESCAPE` switch -- almost always Arabic transliteration
#: marks: combining dot-below (ḥ/ṣ/ḏ, e.g. "al-h<junk>\xa3ujjah" ->
#: "al-ḥujjah") and the standalone hamza/ayn modifier letters (e.g.
#: "Ihya<junk>\xbc" -> "Ihyā'", "<junk>\xbbulum" -> "'ulum"). Each raw
#: byte here is itself a *valid* ANSEL byte for an unrelated letter
#: (0xA3 is really "Đ", 0xBC a different unrelated letter) -- it's not
#: a bare byte the real MARC-8 spec would ever leave broken on its own;
#: the giveaway that it's corrupted is the ESC bytes immediately before
#: it, which never legitimately precede ordinary text. That's also why
#: fixing this is safe: without that ESC-byte signal directly attached,
#: a bare 0xA3/0xBC/0xBB could be genuine (unrelated) ANSEL content and
#: must NOT be touched -- see `_MARC8_BARE_COMBINING_RE`/
#: `_MARC8_BARE_STANDALONE_RE` below, which both require it.
#:
#: 0xA7 was added after the same methodology turned up more candidate
#: bytes: checked against all occurrences in the full working/GTU_bibs.mrc
#: (6,182 of them), overwhelmingly common French/Occitan words missing a
#: cedilla ("franc<junk>\xa7ais" -> "français", "Pourc<junk>\xa7ain" ->
#: "Pourçain"). 0xA7 is itself a valid standalone ANSEL byte (U+02B9
#: MODIFIER LETTER PRIME, unrelated to cedilla) when *not* preceded by
#: the junk signal -- same safety argument as 0xA3/0xBC/0xBB above.
#:
#: 0xAE, 0xA5, 0xA8, and 0xA4 were added after validating the remaining
#: candidates from that same scan against the full corpus. Unlike the
#: bytes above, each of these turned out to be *overloaded* -- the same
#: byte stands in for more than one mark depending on the word/language
#: it corrupted, so (unlike 0xA3/0xA7 above) they're only safe to fix
#: in the specific before-letter context where the evidence is actually
#: clean; see `_MARC8_BARE_COMBINING_RESTRICTED_BEFORE` below for what
#: each byte is NOT applied to, and why (and
#: `_MARC8_BARE_COMBINING_BEFORE_OVERRIDES` for the one case, 0xA4,
#: where a *different* before-letter needs a genuinely different mark
#: rather than just being excluded):
#: - 0xAE: dot below, but only after "h" (109 of 135 occurrences, 81% --
#:   recounted; unlike 0xA4/0xA5/0xA8 this figure was NOT stale, same 135
#:   both before and after the close-escape fix) -- confirmed-by-volume
#:   Near Eastern/biblical names ("H<junk>\xaeammurabi" -> "Ḥammurabi",
#:   "Yarih<junk>\xae" -> "Yariḥ"). Re-investigated the other 26
#:   before-letters (i/9, a/8, u/4, o/3, s/2) the same way as 0xA4/0xA5/0xA8's
#:   leftovers; none cluster into a second confirmed override. They split
#:   across: (1) Italian "pi<junk>\xae" / "Ges<junk>\xae" (più/Gesù, 4
#:   occurrences) -- the destroyed-base-letter failure mode already
#:   documented for 0xA4 (the whole "ù" is missing, not just its mark, so
#:   there's no letter to attach dot-below to even if that were the right
#:   mark here, which it isn't -- più/Gesù need grave, not dot below); (2)
#:   an Akkadian/Hittite/Sumerian cluster (Hattusa, Harranu/-shubu,
#:   Ninhursag, Asalluhi, Kalhu, Hirbet, Hissar; i/u/a, ~11 occurrences)
#:   where the dot-below mark is real but belongs on the "h" one letter
#:   BEFORE the matched before-letter (e.g. "Ninhu<junk>\xaersag" is
#:   "Ninḥursag" -- the mark is on "h", not "u") -- this before-letter
#:   mechanism only ever attaches to the letter immediately before the
#:   junk, so it structurally can't reach one letter further back, same
#:   shape as 0xA5's Sanskrit "t"/"a" leftovers (mark lands the wrong
#:   distance from where it belongs, just the opposite direction); (3) a
#:   Germanic/Scandinavian cluster ("underst<junk>\xaedd", "Gr<junk>\xaeeres",
#:   "Knau<junk>\xae") needing umlaut/o-with-stroke, not dot below -- a
#:   different mark entirely, same as 0xA4's u-vs-z overload but without
#:   enough volume or a clean split to add as a second override; (4) a
#:   genuinely ambiguous al-Ghazali/"Ihya" cluster (5 occurrences) that
#:   doesn't read as a clean dot-below case at all (common transliteration
#:   of "al-Ghazali" carries no diacritic here; "Ihya" needs the unrelated
#:   hamza byte, see `_MARC8_BARE_STANDALONE_BYTES`); and (5) one "où il"
#:   (French, needs grave not dot below) and one singleton too garbled to
#:   confirm. No override added -- 0xAE stays restricted to "h".
#: - 0xA5: dot below, but only after "r" (251 of 291 occurrences, 86% --
#:   recounted after the close-escape fix removed 27 stale false-positive
#:   matches from the original 318, the same stale-count effect already
#:   seen for 0xA4/0xA8) -- confirmed-by-volume Sanskrit IAST vocalic r
#:   ("R<junk>\xa5gveda" -> "Ṛgveda", "Kr<junk>\xa5s<junk>\xa3n<junk>\xa3a"
#:   -> "Kṛṣṇa", both textbook-unambiguous). "h" (3 occurrences) looked
#:   like a second clean case in isolation -- same dot-below mark
#:   0xA3/0xAE already produce, confirmed-by-volume-of-2
#:   ("Muh<junk>\xa5ammad" -> "Muḥammad") -- but was NOT added: real
#:   record .b18157713 (working/GTU_bibs_0xA5_sample.mrc) has the third
#:   "h" occurrence ("Yah<junk>\xa5 at Elephantine") sitting in the same
#:   subfield as an unrelated, pre-existing escape-designator corruption
#:   earlier in the string (an unrecognized "\x1bp+\x1b\xe4..." sequence)
#:   that leaves pymarc's marc8_to_unicode decoder stuck in a bad G1
#:   charset state for the rest of the field. Confirmed by diffing
#:   transcoded output with the override enabled vs. disabled on that
#:   exact subfield: leaving the bare \xa5 byte untouched happens to let
#:   the decoder resync and recover the ~100 characters of legible text
#:   after it ("Bob Becking -- The Judeans/Arameans..."); replacing it
#:   with the correct \xf2 (dot below) + "h" keeps the decoder in the
#:   broken state and that whole tail renders as placeholder glyphs
#:   instead -- i.e. the semantically-correct fix makes this specific
#:   real record's output *more* garbled, not less. Not generalizable by
#:   checking the "h" occurrence in isolation; would need per-occurrence
#:   verification against the surrounding field, which this before-letter
#:   mechanism has no way to do. Left unfixed pending either a fix to the
#:   upstream escape-designator decoder bug or a narrower guard; see
#:   HANDOFF.md for the full writeup. Other before-letters (t/10, n/10,
#:   s/7, a/6, g/1, d/1, b/1, m/1 occurrences) were also investigated and
#:   don't cluster into another confirmed mark: the "t"/"a" groups are
#:   Sanskrit words where the vocalic r mark lands after an entire
#:   following consonant-vowel run instead of right after the "r" it
#:   belongs to (e.g. "Smrt<junk>\xa5i" is "smṛti", not "smrṭi" -- the dot
#:   below belongs 2 letters before the junk, which this before-letter
#:   mechanism structurally can't reach); the "n"/"s" groups are Greek
#:   words with a destroyed vowel before the junk, not a missing mark on
#:   the letter immediately before it (e.g. "Orthodoxn<junk>\xa5" is
#:   "Orthodoxōn", missing the whole "ō", not a mark on "n" -- same
#:   destroyed-base-letter failure mode already documented for 0xA4); and
#:   the last 4 (g/d/b/m, one occurrence each) are singletons too
#:   ambiguous to confirm on their own.
#: - 0xA8: ogonek, but only after "a", "e", or "u" (248 of 260
#:   occurrences, 95% -- recounted after the close-escape fix removed
#:   64 stale false-positive matches from the original 324, the same
#:   stale-count effect already seen for 0xA4) -- confirmed-by-volume
#:   Polish a/e ogonek ("Ksia<junk>\xa8zka" -> "Książka",
#:   "We<junk>\xa8gierski" -> "Węgierski") and Lithuanian u ogonek
#:   ("Kataliku<junk>\xa8" -> "Katalikų"). Unlike 0xA4's "z", the
#:   remaining 12 occurrences (re-investigated via the same methodology)
#:   do NOT cluster into one new confirmed mark -- they split across
#:   four small, unrelated groups, none large or clean enough to add as
#:   an override: 4 "c" occurrences need cedilla, not ogonek (e.g.
#:   "Franc<junk>\xa8ais" -> "français") but that's already produced by
#:   the unrestricted 0xA7 row, so an 0xA8 override here would be
#:   redundant, not new; 3 occurrences ("o", "o", "i" -- "Muo<junk>\xa8z"
#:   -> "Muñoz", "Qui<junk>\xa8ones" -> "Quiñones") are the
#:   destroyed-base-letter failure mode already documented for 0xA4 (the
#:   missing "ñ" sits two letters before the junk, not attachable to the
#:   "o"/"i" immediately before it); 1 "o" occurrence ("nieuwe series
#:   o<junk>\xa8f" -> "...of Verhandelingen") needs no diacritic at all;
#:   and the last 4 ("s"/"S"/"r"/"d"/"h", one pair of words) are a mix of
#:   a confirmed-but-singleton cedilla ("Karakas<junk>\xa8oglu" ->
#:   "Karakaşoğlu"), a confirmed-but-singleton dot below
#:   ("S<junk>\xa8uhbat" -> "Ṣuḥbat"), and three occurrences in one
#:   heavily-garbled title ("Ar<junk>\xa8hd<junk>\xa8zerh<junk>\xa8n
#:   bar<junk>\xa8haran") too corrupted to confirm at all. No override
#:   added for 0xA8; left restricted to a/e/u as before.
#: - 0xA4: diaeresis, but only after "u" (10 of 79 occurrences, 13% --
#:   recounted after the close-escape fix below removed 14 false-positive
#:   matches from the original 93) -- confirmed-by-volume German ü
#:   ("U<junk>\xa4bersetzung" -> "Übersetzung", "Beschlu<junk>\xa4sse" ->
#:   "Beschlüsse", "Seegru<junk>\xa4n" -> "Seegrün"); dot below after "z"
#:   instead (21 occurrences, confirmed-by-volume Persian/Arabic
#:   transliteration -- see `_MARC8_BARE_COMBINING_BEFORE_OVERRIDES`
#:   for the full word list). The remaining ~48 occurrences were
#:   investigated and left unfixed, for two different reasons, NOT just
#:   "needs a different mark" the way the overload above does:
#:   - A large share (Spanish/Hungarian/Icelandic/Portuguese/Polish/
#:     Catalan names and terms: "Cat<junk>\xa4lica" -> "Católica",
#:     "Gastn<junk>\xa4 Espinosa" -> "Gastón Espinosa", "T<junk>\xa4th"
#:     -> "Tóth", "L<junk>\xa4pez" -> "López", "Jernimos" ->
#:     "Jerónimos") turned out NOT to be a simple wrong-mark case at
#:     all on closer reading: the escape destroyed an entire base
#:     vowel (almost always "ó"), not just a mark -- the same failure
#:     mode already documented for the 3-byte CJK/EACC escape, just
#:     never previously confirmed coming through this bare-byte path.
#:     This mechanism (attach one mark to the letter immediately
#:     before the junk) has no safe way to handle that; attaching a
#:     mark to "t" or "n" or "L" here would be wrong on every level.
#:   - A smaller, genuinely mixed share uses the SAME before-letter for
#:     BOTH the dot-below case above AND this destroyed-vowel case
#:     depending on the specific word ("l"/"L": Tamil "Tamil<junk>\xa4akam"
#:     -> "Tamiḻakam" needs dot-below, but "Theol<junk>\xa4gicos" ->
#:     "Theológicos" is destroyed-vowel; "t": Arabic "Khut<junk>\xa4ba"
#:     -> "Khuṭba" needs dot-below, but "Cat<junk>\xa4lica" is
#:     destroyed-vowel) -- can't be generalized by before-letter alone
#:     the way the confirmed overrides above can.
#: - 0xA6: cedilla (the SAME mark 0xA7 above already produces, not a new
#:   one), but only after "c" (57 of the 97 changed-subfield diffs found
#:   when confirming this, ~59% -- occurrence counts for this byte are
#:   not directly comparable to the others above since "s"/"t" below
#:   were trialed and rejected rather than left uncounted) --
#:   confirmed-by-volume French/Occitan/Portuguese/Turkish words
#:   ("franc<junk>\xa6ais" -> "français", "revelac<junk>\xa6a<junk>\xa8o"
#:   -> "revelação", "Kac<junk>\xa6ar" -> "Kaçar") -- the full-field diff
#:   (fix on vs. off, every record in working/GTU_bibs_0xA6_sample.mrc)
#:   found zero regressions for "c" specifically. Unlike every other
#:   overloaded byte above, this one's dominant before-letters were
#:   actually "s" and "t" (Romanian "ş"/"ţ" comma-below/cedilla, e.g.
#:   "Bucures<junk>\xa6ti" -> "Bucureşti", "Colect<junk>\xa6ia" ->
#:   "Colecţia" -- the same ANSEL cedilla byte 0xF0 Romanian conventionally
#:   reuses for ş/ţ) -- a much larger, cleaner-*looking* cluster than "c"
#:   itself, but NOT added: the same full-field diff found real
#:   regressions the "c" cluster didn't. Record .b11564295 ("Serviciul
#:   Relati<junk>\xa6i Externe Bisericest<junk>\xa6i") has the junk
#:   landing one letter later than the letter that actually needs the
#:   mark in both of its two occurrences (correct target is "Bisericeşti"
#:   -- mark on "s", but the captured before-letter is "t", one position
#:   later) -- the same off-by-one shape already documented for 0xAE's
#:   Akkadian cluster, just discovered via "t" here instead of "h".
#:   Record .b13281069 ("Bucurest<junk>\xa6i :") has the identical
#:   off-by-one on the SAME word ("Bucureşti") that fixes correctly
#:   everywhere else in the corpus -- i.e. the underlying corruption
#:   itself places the junk inconsistently for this cluster, not just
#:   this fixer's regex, so no before-letter refinement can make "t"
#:   safe here. Record .b12911008 is worse: applying the trial override
#:   there doesn't just mis-place one mark, it leaves pymarc's
#:   marc8_to_unicode decoder stuck, turning a long stretch of the
#:   subfield after the first mark into unreadable combining-mark debris
#:   -- the same decoder-interaction regression already documented for
#:   0xA5's rejected "h" case, just via "s"/"t" instead. "s"/"t" stay
#:   unfixed; see HANDOFF.md for the full diff output this is based on.
#:
#: Combining (modifies the letter immediately before the junk run, same
#: mark-before-letter ANSEL order as `_MARC8_DIACRITIC_PAYLOADS`):
_MARC8_BARE_COMBINING_BYTES: dict[str, str] = {
    "\xa3": "\xf2",  # -> ANSEL combining dot below (e.g. h -> ḥ, s -> ṣ)
    "\xa7": "\xf0",  # -> ANSEL combining cedilla (e.g. c -> ç)
    "\xae": "\xf2",  # -> ANSEL combining dot below, restricted (e.g. H -> Ḥ)
    "\xa5": "\xf2",  # -> ANSEL combining dot below, restricted (e.g. r -> ṛ)
    "\xa8": "\xf1",  # -> ANSEL combining ogonek, restricted (e.g. a -> ą)
    "\xa4": "\xe8",  # -> ANSEL combining diaeresis, restricted (e.g. u -> ü)
    "\xa6": "\xf0",  # -> ANSEL combining cedilla, restricted (e.g. c -> ç)
}


#: Byte -> the lowercase before-letters it's safe to fire on, for the
#: overloaded bytes documented in the table comment above. A byte not
#: listed here (0xA3, 0xA7) fires on any letter, same as before this
#: restriction existed. Checked case-insensitively against the matched
#: before-letter; anything outside the listed set is left untouched for
#: `find_suspect_marc8_escapes` to flag instead of risking the wrong mark.
_MARC8_BARE_COMBINING_RESTRICTED_BEFORE: dict[str, str] = {
    "\xae": "h",
    "\xa5": "r",
    "\xa8": "aeu",
    "\xa4": "u",
    "\xa6": "c",
}


#: Byte -> {before-letter (lowercase): the DIFFERENT mark that specific
#: before-letter needs instead of the byte's default mark above.
#: 0xA4 is overloaded with more than one *confirmed* mark depending on
#: the before-letter, not just "default mark or leave alone": after "z"
#: it's combining dot below, not diaeresis (confirmed against all 21
#: occurrences in the full working/GTU_bibs.mrc -- consistently Persian/
#: Arabic transliteration, e.g. "qaz<junk>\xa4iyya" -> "qaẕiyya",
#: "Riz<junk>\xa4a" -> "Riẕa", "Ramaz<junk>\xa4a<junk>\xa4n" ->
#: "Ramaẕān", "Afz<junk>\xa4al" -> "Afẕal", "al-Faz<junk>\xa4l" ->
#: "al-Faẕl", "Rawz<junk>\xa4at" -> "Rawẕat", "Murtaz<junk>\xa4a" ->
#: "Murtaẕa"). An entry here is checked before
#: `_MARC8_BARE_COMBINING_RESTRICTED_BEFORE` and, when it matches,
#: overrides the byte's default mark/restriction entirely for that
#: before-letter.
#:
#: The other ~48 non-u/z occurrences of 0xA4 in the same corpus were
#: investigated and deliberately NOT added here -- see
#: docs/MARC8_DIACRITIC_HANDLING.md's "Investigated, not implemented"
#: section for why (mostly a different, harder corruption shape this
#: mechanism can't safely handle at all: the escape destroyed an entire
#: base vowel, not just its mark).
_MARC8_BARE_COMBINING_BEFORE_OVERRIDES: dict[str, dict[str, str]] = {
    "\xa4": {"z": "\xf2"},  # -> ANSEL combining dot below (e.g. z -> ẕ)
}


#: Standalone (a modifier letter in its own right, not combining with
#: any neighbor -- inserted as-is wherever the junk run sat, letter or
#: word-boundary on either side):
#:
#: 0xB9 was added via the same full-corpus check (2,948 occurrences):
#: Russian "soft sign" romanizations, both word-medial ("Il<junk>\xb9ich"
#: -> "Il'ich") and word-final before punctuation
#: ("nravstvennost<junk>\xb9." -> "nravstvennost'."). 0xB9 is itself a
#: valid, unrelated ANSEL byte (£, the pound sign) when not preceded by
#: the junk signal -- same safety argument as the other bytes above.
_MARC8_BARE_STANDALONE_BYTES: dict[str, str] = {
    "\xbc": "\xae",  # -> ANSEL hamza (modifier letter apostrophe, e.g. Ihya' )
    "\xbb": "\xb0",  # -> ANSEL ayn (modifier letter turned comma, e.g. 'ulum)
    "\xb9": "\xa7",  # -> ANSEL modifier letter prime (soft sign, e.g. Il'ich)
}


#: Zero or more unrecognized, stray escape-byte runs (see
#: `_marc8_escape_run_clusters`'s docstring) directly preceding the
#: real, recognized script-switch escape this fixer targets -- real
#: corrupted data mixes the two, e.g. "Haure" + `\x1bp+\x1bs` (stray,
#: unrecognized) + `\x1b(QB\x1b(B` (the real escape this table resolves).
#: Lazy (`*?`) so the following literal anchor is matched as soon as
#: possible rather than this swallowing part of it.
#:
#: Excludes the bare corruption bytes (`_MARC8_BARE_COMBINING_BYTES`/
#: `_MARC8_BARE_STANDALONE_BYTES`) from what a junk fragment can
#: swallow -- without that exclusion, a single fragment could span
#: right across one of those bytes (and real letters alongside it,
#: e.g. "\x1bs\xa3ya" as ONE fragment), hiding it from
#: `_MARC8_BARE_COMBINING_RE`/`_MARC8_BARE_STANDALONE_RE` entirely and
#: silently dropping it instead of fixing it -- confirmed against
#: record .b10001463's "Ihya" case while building this.
#:
#: Also excludes a fragment whose first byte is "(" -- every real
#: recognized escape piece this fixer cares about, open or close,
#: starts with "(" right after the ESC ("\x1b(QG" opens a switch,
#: "\x1b(B" closes one back to ASCII); every real stray-junk fragment
#: actually seen starts with "p" or "s" instead ("\x1bp+", "\x1bs",
#: "\x1bp("). Without this, a fragment could still swallow a whole
#: recognized escape -- its open ("\x1b(QG" is ESC + 3 non-ESC bytes,
#: beyond a naive length cap alone) or, just as easily, its close
#: ("\x1b(B" is only ESC + 2) -- as "junk", hiding an escape this
#: fixer deliberately left alone (e.g. the Q/G payload's "al-"
#: exception, see `_MARC8_AMBIGUOUS_NEAR_AL_PAYLOADS`) from the
#: bare-byte passes that run after it, letting them erase it even
#: though the escape regex just chose not to -- found and fixed while
#: testing that exact case.
_MARC8_BARE_TRIGGER_BYTES = "".join(
    set(_MARC8_BARE_COMBINING_BYTES) | set(_MARC8_BARE_STANDALONE_BYTES)
)


_MARC8_STRAY_ESCAPE_JUNK = (
    r"(?:\x1b(?!\()[^\x1b" + re.escape(_MARC8_BARE_TRIGGER_BYTES) + r"]{1,2})*?"
)


#: Excludes a "before letter" that's actually the trailing byte of a
#: `\x1b(X` escape sequence (most commonly the "B" of a `\x1b(B` close,
#: but any single-byte charset designator works the same way) rather
#: than real text. Without this, back-to-back script-switches with no
#: real letter between them (e.g. "...\x1b(B\x1b(3L\x1b(B..." -- a close,
#: immediately followed by a *different*, confirmed-payload escape) let
#: the designator byte itself ("B" in that example) get mistaken for the
#: letter that lost its mark, attaching a real mark to a byte that was
#: never text at all -- confirmed against a real production example
#: (working/WTS_bibs_2026-10-01.out record .b11749192, an "Imperfect:"
#: note listing damaged signatures, no diacritic anywhere near it) where
#: this silently spliced a cedilla mark onto the escape machinery itself.
_MARC8_NOT_ESCAPE_DESIGNATOR_LOOKBEHIND = r"(?<!\x1b\()"


_MARC8_DIACRITIC_ESCAPE_RE = re.compile(
    _MARC8_NOT_ESCAPE_DESIGNATOR_LOOKBEHIND + r"([A-Za-z])" + _MARC8_STRAY_ESCAPE_JUNK
    + r"\x1b\(([" + "".join(re.escape(c) for c, _ in _MARC8_DIACRITIC_PAYLOADS) + r"])(.)"
    # The payload byte is sometimes followed by extra plain-ASCII
    # punctuation/whitespace *before* the closing \x1b(B, instead of
    # after it -- e.g. "Facolta" + grave + " " (trapped here) + close +
    # "di lettere", which should read "Facoltà di lettere" (a common
    # Italian phrase). Checked against the full working/GTU_bibs.mrc:
    # ~81,000 occurrences, the trapped content almost always exactly
    # this -- a space, comma, period, dash, quote, or a short run of
    # them (max 10 chars seen) -- consistent with the closing escape
    # and whatever ordinary punctuation was meant to follow it getting
    # swapped, not with genuine foreign-script text (which would often
    # run longer and isn't restricted to the plain-ASCII-punctuation
    # range this capture is). Restricting the class to printable ASCII
    # only (0x20-0x7E) is what keeps this from ever misfiring on actual
    # multi-character Cyrillic/Arabic content under the same charset
    # switch -- real foreign-script bytes live outside that range.
    + r"([\x20-\x7e]{0,15})\x1b\(B"
    # "after" is normally the next plain letter -- but real examples
    # (working/GTU_bibs_sample50.mrc record .b10001463, "Ihya" + this
    # escape + more stray junk leading straight into a bare hamza byte,
    # see _MARC8_BARE_STANDALONE_BYTES) show this escape sometimes
    # butts directly against a *second*, different corruption instead
    # of a letter. A zero-width lookahead for the next corruption's own
    # leading ESC byte covers that without consuming it, so the
    # following regex pass (bare-combining/bare-standalone) still gets
    # to handle it normally.
    + r"(?:([A-Za-z])|(?=\x1b))"
)


def _marc8_diacritic_replacement(match: "re.Match[str]") -> str:
    before, charset, payload, trapped, after = match.groups()
    mark = _MARC8_DIACRITIC_PAYLOADS.get((charset, payload))
    if mark is None:
        return match.group()  # not one of the confirmed payloads -- leave untouched
    if (charset, payload) in _MARC8_AMBIGUOUS_NEAR_AL_PAYLOADS:
        text = match.string
        radius = _MARC8_AMBIGUOUS_CONTEXT_RADIUS
        window = text[max(0, match.start() - radius):match.end() + radius]
        if "al-" in window:
            return match.group()  # Arabic context -- leave for human review, see table comment
    # ANSEL order: combining byte precedes its base letter; the
    # trapped punctuation belongs right after that letter, same as it
    # would in correctly-encoded text, then whatever plain letter (or
    # nothing, see the lookahead above) follows the escape itself.
    return mark + before + trapped + (after or "")


#: One or more stray escape-byte fragments (same shape and same
#: excluded-byte class as `_MARC8_STRAY_ESCAPE_JUNK`, but non-empty:
#: `+?` not `*?`) directly preceding one of the bare corrupted bytes
#: below -- that ESC-byte run is what makes touching the byte after it
#: safe (see the table's own comment above): an ESC byte never
#: legitimately precedes ordinary text, so its presence is the signal
#: this is the same corruption, not genuine unrelated ANSEL content.
_MARC8_STRAY_ESCAPE_JUNK_NONEMPTY = (
    r"(?:\x1b(?!\()[^\x1b" + re.escape(_MARC8_BARE_TRIGGER_BYTES) + r"]{1,2})+?"
)


_MARC8_BARE_COMBINING_RE = re.compile(
    _MARC8_NOT_ESCAPE_DESIGNATOR_LOOKBEHIND + r"([A-Za-z])" + _MARC8_STRAY_ESCAPE_JUNK_NONEMPTY
    + r"([" + "".join(re.escape(b) for b in _MARC8_BARE_COMBINING_BYTES) + r"])"
)


def _marc8_bare_combining_replacement(match: "re.Match[str]") -> str:
    before, byte = match.group(1), match.group(2)
    override_mark = _MARC8_BARE_COMBINING_BEFORE_OVERRIDES.get(byte, {}).get(before.lower())
    if override_mark is not None:
        return override_mark + before  # ANSEL order: combining byte precedes its base letter
    mark = _MARC8_BARE_COMBINING_BYTES.get(byte)
    if mark is None:
        return match.group()
    allowed_before = _MARC8_BARE_COMBINING_RESTRICTED_BEFORE.get(byte)
    if allowed_before is not None and before.lower() not in allowed_before:
        return match.group()  # overloaded byte outside its confirmed context -- see table comment
    return mark + before  # ANSEL order: combining byte precedes its base letter


_MARC8_BARE_STANDALONE_RE = re.compile(
    _MARC8_STRAY_ESCAPE_JUNK_NONEMPTY
    + r"([" + "".join(re.escape(b) for b in _MARC8_BARE_STANDALONE_BYTES) + r"])"
)


def _marc8_bare_standalone_replacement(match: "re.Match[str]") -> str:
    byte = match.group(1)
    return _MARC8_BARE_STANDALONE_BYTES.get(byte, match.group())


_MARC8_SIGNATURES_NOTE_PREFIXES = ("signatures:", "signature:")


def _fix_marc8_diacritics_in_text(text: str) -> str:
    # Early-printed-book "Signatures: A-C⁴ D²." collation notes
    # (ESTC-style) reuse this same escape machinery for a lost
    # superscript leaf-count digit, not a lost diacritic -- the escape
    # fix can't tell the two apart, so skip it entirely for any
    # subfield/control-field text that is itself such a note. Confirmed
    # empirically: excludes all 8 confirmed false positives in
    # working/WTS_bibs_2026-10-01.out and 0 genuine fixes in
    # working/GTU_bibs.mrc's 310,036 (its lone "Signatures:" match is
    # the identical false positive, not a loss). See
    # docs/MARC8_DIACRITIC_HANDLING.md.
    if text.lstrip().lower().startswith(_MARC8_SIGNATURES_NOTE_PREFIXES):
        return text
    text = _MARC8_DIACRITIC_ESCAPE_RE.sub(_marc8_diacritic_replacement, text)
    text = _MARC8_BARE_COMBINING_RE.sub(_marc8_bare_combining_replacement, text)
    text = _MARC8_BARE_STANDALONE_RE.sub(_marc8_bare_standalone_replacement, text)
    return text


def fix_marc8_diacritic_escapes(parsed: ParsedRecord) -> list[str]:
    """Recover a MARC-8 diacritic mark lost to the same escape-wrapping
    corruption `find_suspect_marc8_escapes` flags, for the specific
    subset of that corruption where the mark alone was swallowed (see
    `_MARC8_DIACRITIC_PAYLOADS`) -- a genuine, verified fix, not a
    guess, because the base letter it restores is the one already
    sitting in the record: "Haure" + <escape> + "au" becomes "Haur" +
    <genuine ANSEL combining-acute byte> + "eau" (the "e" and "au" were
    never touched, only the acute mark between them was). That's still
    raw MARC-8, not the final "Hauréau" -- this function only repairs
    the escape; `transcode_marc8_to_utf8` (which runs immediately after
    this in the real pipeline) turns it into actual UTF-8, through the
    normal MARC-8 transcoding path, same as any other correctly-encoded
    ANSEL diacritic in the file. Only the confirmed high-volume payloads
    in `_MARC8_DIACRITIC_PAYLOADS` are handled; anything else (the
    3-byte CJK/EACC case, or a single-byte payload not in the table) is
    left alone and still reaches `find_suspect_marc8_escapes` for a
    human to review, same as before this function existed.

    Also recovers several related, bare-byte (no recognized escape at
    all) corruptions found in the same way, each preceded by the same
    stray ESC-byte junk this function already strips: Arabic combining
    dot-below (from three different corrupted bytes), French/Occitan
    combining cedilla, Polish/Lithuanian combining ogonek, German
    combining diaeresis, the standalone hamza/ayn modifier letters, and
    the standalone modifier-letter prime (Russian "soft sign"
    romanizations) -- see `_MARC8_BARE_COMBINING_BYTES`/
    `_MARC8_BARE_STANDALONE_BYTES`. Several of these bare bytes are
    overloaded (the same byte stands in for more than one mark
    depending on language/context) and are only fixed within the
    specific before-letter context the full corpus confirmed is safe;
    see `_MARC8_BARE_COMBINING_RESTRICTED_BEFORE`.

    Also recovers a third, much more common variant of the escape
    corruption itself (~81,000 occurrences checked against the full
    working/GTU_bibs.mrc, vs. a few hundred of the plain case above):
    ordinary ASCII punctuation/whitespace that should follow the
    closing escape instead got trapped inside it, before the close --
    "Facolta" + grave + " " (trapped) + close + "di lettere" is really
    "Facoltà di lettere". See `_MARC8_DIACRITIC_ESCAPE_RE`'s own
    comment for why this is restricted to the plain-ASCII-punctuation
    byte range rather than accepting any byte there.

    Skipped entirely for a record already declaring UTF-8 (leader byte
    9 == "a") -- same reasoning as `find_suspect_marc8_escapes`: no raw
    MARC-8 escapes should exist there, and "fixing" one would risk
    corrupting genuine content that happens to look similar.
    """
    if parsed.leader[9:10] == UNICODE_ENCODING_BYTE:
        return []
    details = []
    for f in parsed.fields:
        if f.is_control():
            if f.content and "\x1b" in f.content:
                fixed = _fix_marc8_diacritics_in_text(f.content)
                if fixed != f.content:
                    details.append(
                        f"recovered lost MARC-8 diacritic in ={f.tag}: "
                        f"{f.content!r} -> {fixed!r}"
                    )
                    f.content = fixed
        else:
            new_subfields = []
            changed_codes = []
            for code, data in f.subfields:
                if data and "\x1b" in data:
                    fixed = _fix_marc8_diacritics_in_text(data)
                else:
                    fixed = data
                if fixed != data:
                    changed_codes.append(code)
                    new_subfields.append((code, fixed))
                else:
                    new_subfields.append((code, data))
            if changed_codes:
                f.subfields = new_subfields
                codes = ",".join(f"${c}" for c in changed_codes)
                details.append(f"recovered lost MARC-8 diacritic in ={f.tag} {codes}")
    return details


# --- 0xB2 (destroyed umlaut vowel), lexicon-gated ---------------------
#
# Unlike every other bare byte above, 0xB2 doesn't stand for a combining
# mark: the whole German a/o/u-umlaut letter was destroyed, escape junk
# + 0xB2 sit where it was ("G" + junk + "cke" is "Göcke"). Which vowel
# it was can't be told from the byte or the letter before it, so it is
# only filled when a word list (`--b2-lexicon`, built by
# tools/context_probe/lang_lexicon_probe.py `trim`) agrees: the gap is
# filled with each of a/o/u, and the word is rewritten only when the
# winning vowel has enough lexicon support, a clear majority, and the
# word is long enough (short fragments such as "gr_" were the bad fills).
# The record must also show German evidence (008/041). The fill is a
# lexicon-backed guess, not a verified fix -- it is logged per word as
# `fixed_marc8_b2_umlaut`. On by default when a lexicon file exists at
# DEFAULT_B2_LEXICON_PATH (working/b2_lexicon.json next to this script);
# --b2-lexicon PATH points at a different file, --no-b2-lexicon disables it.
# Measured on the 396 GTU records holding 0xB2: see HANDOFF.md.
_B2_MARKER = r"(?:\x1b(?!\()[^\x1b\xb2]{1,2})+\xb2"


_B2_MARKER_RE = re.compile(_B2_MARKER)


_B2_WORD_RE = re.compile(r"(?:[A-Za-z]|" + _B2_MARKER + r")+")


_B2_GAP = "\x00"


_B2_VOWELS = "aou"


_B2_ANSEL_DIAERESIS = "\xe8"


_B2_MIN_LENGTH = 4


_B2_MIN_SUPPORT = 2


_B2_MIN_CONFIDENCE = 0.8


_B2_MAX_GAPS = 2


# Default location the 0xB2 lexicon is expected at when --b2-lexicon isn't
# given explicitly (same place tools/context_probe/build_b2_lexicon.py writes
# it by default). Resolved relative to this script, not the cwd, so it's
# found the same way no matter where marc_repair.py is invoked from.
DEFAULT_B2_LEXICON_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "working", "b2_lexicon.json"
)


def load_b2_lexicon(path: str) -> dict[str, dict[str, int]]:
    """Load the JSON file written by `lang_lexicon_probe.py trim`:
    {flattened lowercase key: {NFD variant: count}}."""
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _b2_record_is_german(parsed: ParsedRecord) -> bool:
    for f in parsed.fields:
        if f.tag == "008" and f.is_control() and (f.content or "")[35:38] == "ger":
            return True
        if f.tag == "041" and not f.is_control():
            if any(code == "a" and data and "ger" in data for code, data in f.subfields):
                return True
    return False


def _b2_resolve_word(word: str, lexicon: dict[str, dict[str, int]]) -> tuple[str, ...] | None:
    """-> the winning vowel per gap in `word` (lowercase, GAP chars), or
    None if the lexicon doesn't back one with enough support/confidence."""
    gaps = [i for i, c in enumerate(word) if c == _B2_GAP]
    if not gaps or len(gaps) > _B2_MAX_GAPS or len(word) < _B2_MIN_LENGTH:
        return None
    fills = [([], word)]
    for _ in gaps:
        fills = [(vs + [v], w.replace(_B2_GAP, v, 1)) for vs, w in fills for v in _B2_VOWELS]
    votes: dict[tuple[str, ...], int] = {}
    for vowels, filled in fills:
        for variant, count in lexicon.get(filled, {}).items():
            marked = set()
            base = -1
            for c in unicodedata.normalize("NFD", variant):
                if unicodedata.category(c) == "Mn":
                    if c == "̈":
                        marked.add(base)
                else:
                    base += 1
            if all(g in marked for g in gaps):
                votes[tuple(vowels)] = votes.get(tuple(vowels), 0) + count
    total = sum(votes.values())
    if total < _B2_MIN_SUPPORT:
        return None
    pick, top = max(votes.items(), key=lambda kv: kv[1])
    if top / total < _B2_MIN_CONFIDENCE:
        return None
    return pick


def _b2_fill_text(text: str, lexicon: dict[str, dict[str, int]]) -> tuple[str, list[str]]:
    """Fill every lexicon-confirmed 0xB2 gap in `text`; -> (new text,
    "before -> after" per word)."""
    out: list[str] = []
    changes: list[str] = []
    pos = 0
    for wm in _B2_WORD_RE.finditer(text):
        word = wm.group()
        if "\xb2" not in word:
            continue
        marked = _B2_MARKER_RE.sub(_B2_GAP, word)
        vowels = _b2_resolve_word(marked.lower(), lexicon)
        if vowels is None:
            continue
        others = [c for c in marked if c != _B2_GAP]
        all_caps = len(others) > 0 and all(c.isupper() for c in others)
        preceding = text[:wm.start()].rstrip(" ")
        sentence_start = (text[wm.start() - 1:wm.start()] != "-" and (
            not preceding or not preceding[-1].isalpha()
            or preceding.split(" ")[-1][:1].isupper()))
        it = iter(vowels)
        pieces = []
        idx = 0
        for piece in re.split("(" + _B2_MARKER + ")", word):
            if piece.endswith("\xb2") and piece.startswith("\x1b"):
                v = next(it)
                upper = all_caps or (idx == 0 and sentence_start)
                pieces.append(_B2_ANSEL_DIAERESIS + (v.upper() if upper else v))
                idx += 1
            else:
                pieces.append(piece)
                idx += len(piece)
        new_word = "".join(pieces)
        out.append(text[pos:wm.start()])
        out.append(new_word)
        pos = wm.end()
        changes.append(f"{marked.replace(_B2_GAP, '_')} -> {new_word.replace(_B2_ANSEL_DIAERESIS, '')}")
    out.append(text[pos:])
    result = "".join(out)
    return result, changes


def fix_marc8_b2_umlaut(parsed: ParsedRecord, lexicon: dict[str, dict[str, int]]) -> list[str]:
    """Fill a destroyed German umlaut vowel (bare 0xB2 behind escape
    junk) with the ANSEL diaeresis + the vowel the lexicon backs. Only
    for records with German evidence, only for confirmed words; raw
    MARC-8 out, `transcode_marc8_to_utf8` makes it UTF-8 afterwards.
    Skipped for UTF-8-declared records. See the block comment above."""
    if parsed.leader[9:10] == UNICODE_ENCODING_BYTE or not _b2_record_is_german(parsed):
        return []
    details = []
    for f in parsed.fields:
        if f.is_control():
            continue
        new_subfields = []
        changed = []
        for code, data in f.subfields:
            if data and "\xb2" in data:
                fixed, changes = _b2_fill_text(data, lexicon)
                if changes:
                    changed.append(f"${code}: " + "; ".join(changes))
                    data = fixed
            new_subfields.append((code, data))
        if changed:
            f.subfields = new_subfields
            details.append(f"filled lost umlaut vowel in ={f.tag} " + " | ".join(changed))
    return details


def find_suspect_marc8_escapes(
    parsed: ParsedRecord,
    corpus_index: "_Marc8CorpusIndex | None" = None,
) -> list[tuple[str, str]]:
    """Flag a MARC-8 script-switching escape (Hebrew/Arabic/Cyrillic/
    Greek/CJK) that produces only a single character, immediately
    embedded between two plain ASCII letters with no word boundary --
    e.g. real production data found via this exact pattern: "Schr" +
    <switch to CJK/EACC> + one CJK character + <switch back> + "inger",
    which decodes correctly per the MARC-8 spec but is almost certainly
    a cataloger-decades-ago mistake for an accented "o" (intending
    "Schrödinger"), not real embedded Chinese.

    This is a strong, narrow heuristic, not a general "any foreign
    script is suspicious" check: genuine embedded non-Latin content
    (a parallel 880 title, a whole Hebrew/CJK phrase) is normally
    several characters long and doesn't sit welded to Latin letters on
    both sides with zero characters of separation. Never auto-fixed --
    there's no safe way to guess what the original character should
    have been; category "suspect_marc8_escape" is for a human to
    review and correct the source cataloging record. Each finding
    includes a suggestion -- a hypothesis, not a correction: "...'s"
    at a word boundary reads as a miskeyed apostrophe (e.g. "who's");
    anything else is framed as a likely lost accented letter in the
    surrounding word (e.g. "Schrodinger", "Leonidas"), with a prompt
    to check an authoritative source rather than an invented
    replacement -- unless `corpus_index` (see
    `build_marc8_corpus_index`) resolves the surrounding fragment to
    exactly one word already spelled correctly elsewhere in this same
    file, in which case the suggestion names that word specifically.

    Measured against a real 404,957-record file: same-file corpus
    matching only resolves ~2% of findings this way (see HANDOFF.md);
    the rest need an external authority source this tool doesn't
    attempt to reach, so `_record_lccn`/`_record_oclc` surface
    whatever identifier the record already carries instead.

    One finding per damaged subfield (several defects in one subfield
    are combined), named by `field_label` (tag, subfield, $6 link,
    record title) -- the same shape as `find_suspect_hex_encoded_marc8`.
    Each shows an excerpt with every lost character as "[?]", a count
    of the places, the hint(s) above, and the same "compare against an
    authoritative source (e.g. LoC)" advice; the record's LCCN/OCLC,
    if any, end the line.
    """
    if parsed.leader[9:10] == UNICODE_ENCODING_BYTE:
        return []  # already UTF-8 -- no raw MARC-8 escapes to find
    _CONTEXT_CHARS = 25
    identifier_parts = []
    lccn = _record_lccn(parsed)
    if lccn:
        identifier_parts.append(f"LCCN: {lccn}")
    oclc = _record_oclc(parsed)
    if oclc:
        identifier_parts.append(f"OCLC: {oclc}")
    identifiers = ". ".join(identifier_parts)

    findings: list[tuple[str, str]] = []
    title_cache: list = []
    for f in parsed.fields:
        texts = [("", f.content)] if f.is_control() else list(f.subfields)
        for code, text in texts:
            if not text or "\x1b" not in text:
                continue
            clusters = _marc8_escape_run_clusters(text)
            windows: list[tuple[int, int]] = []
            hints: list[str] = []
            n_defects = 0
            for match in _MARC8_SCRIPT_ESCAPE.finditer(text):
                bytes_per_char, charset_name = _MARC8_SCRIPT_CHARSETS[match.group(2)]
                span_start = match.end()
                close = text.find("\x1b", span_start)
                if close == -1:
                    continue  # never switches back -- can't locate "after"
                span = text[span_start:close]
                if len(span) != bytes_per_char:
                    continue  # more than one character -- likely genuine
                # standard return-to-ASCII is "\x1b(B" (3 chars); be
                # conservative and skip anything else rather than
                # guess at where the closing escape actually ends
                if text[close:close + 3] != "\x1b(B":
                    continue
                region_start, region_end = _cluster_containing(clusters, match.start())
                before = text[region_start - 1:region_start]
                after = text[region_end:region_end + 1]
                if not (
                    before.isalpha() and before.isascii()
                    and after.isalpha() and after.isascii()
                ):
                    continue
                word_before_match = re.search(r"[A-Za-z]+$", text[:region_start])
                word_after_match = re.match(r"[A-Za-z]+", text[region_end:])
                word_before = word_before_match.group() if word_before_match else before
                word_after = word_after_match.group() if word_after_match else after
                next_char = text[region_end + len(word_after):region_end + len(word_after) + 1]
                # "...s" ending a word, itself at a word boundary (not
                # followed by another letter) reads as a contraction/
                # possessive far more often than an accented letter
                # would -- e.g. "who's", "it's". Anything else is more
                # likely an accented vowel lost from a proper noun
                # (Schrodinger, Leonidas).
                resolved_word = None
                if word_after == "s" and not next_char.isalpha():
                    hint = f"likely \"{word_before}'s\" (a miskeyed apostrophe)"
                else:
                    if corpus_index is not None:
                        resolved_word = lookup_marc8_corpus_word(
                            corpus_index, charset_name, word_before, word_after,
                        )
                    if resolved_word is not None:
                        hint = (
                            f"likely {resolved_word!r} (found spelled "
                            "correctly elsewhere in this file)"
                        )
                    elif charset_name == "CJK/EACC":
                        hint = (
                            "an accented letter (e.g. ö, é, ñ) and the letter "
                            "right after it were lost"
                        )
                    else:
                        hint = "an accented letter (e.g. ö, é, ñ) was lost"
                n_defects += 1
                if hint not in hints:
                    hints.append(hint)
                window_start = max(0, region_start - _CONTEXT_CHARS)
                window_end = min(len(text), region_end + _CONTEXT_CHARS)
                # a fixed-width window can cut a *neighboring* escape
                # run in half, leaving a leading-\x1b-less fragment
                # that _mask_marc8_escapes can no longer recognize as
                # noise -- snap each boundary out to that cluster's
                # own edge so it's always included whole (and masked
                # whole) rather than left as a raw partial leftover.
                cluster_start, _ = _cluster_containing(clusters, window_start)
                window_start = min(window_start, cluster_start)
                if window_end > 0:
                    _, cluster_end = _cluster_containing(clusters, window_end - 1)
                    window_end = max(window_end, cluster_end)
                windows.append((window_start, window_end))
            if not n_defects:
                continue

            # Overlapping windows (several defects close together, e.g.
            # one romanized title full of them) become one excerpt;
            # separate stretches are joined with " ... ", as the hex
            # findings do. Every lost character -- the defects and any
            # other escape noise nearby -- shows as the same "[?]".
            windows.sort()
            merged_windows = [windows[0]]
            for start, end in windows[1:]:
                last_start, last_end = merged_windows[-1]
                if start <= last_end:
                    merged_windows[-1] = (last_start, max(last_end, end))
                else:
                    merged_windows.append((start, end))
            excerpt = " ... ".join(
                _mask_marc8_escapes(text[start:end]) for start, end in merged_windows
            )
            label = field_label(parsed, f, code, title_cache=title_cache)
            places = "1 place" if n_defects == 1 else f"{n_defects} places"
            body = (
                f"{label}: text was lost at {places} (shown as [?]): {excerpt!r}; "
                f"{'; '.join(hints)}; {CHECK_AUTHORITATIVE_SOURCE}"
            )
            if identifiers:
                body += f". {identifiers}"
            findings.append(("suspect_marc8_escape", body))
    return findings


#: (ascii_before, ascii_after) -> set of resolved words, where
#: ascii_before/ascii_after are the plain-ASCII letter runs immediately
#: surrounding one correctly-encoded ANSEL diacritic+base-letter pair
#: found anywhere in this input file. Built once by
#: `build_marc8_corpus_index` and consulted by
#: `find_suspect_marc8_escapes` to upgrade its generic "could be ö, é,
#: ñ, ü" suggestion into a specific word when the surrounding
#: fragment resolves unambiguously. A second index
#: (`minus_one_letter`) is keyed the same way but with the leading
#: letter of `ascii_after` dropped, since the validated CJK/EACC
#: mechanism (see docs/MARC8_ESCAPE_ANALYSIS.md) swallows the
#: diacritic byte, its base letter, AND one more plain ASCII letter --
#: so a CJK/EACC finding's own `word_after` is always missing that
#: extra leading letter relative to the real, correctly-encoded word.
_Marc8CorpusIndex = tuple[dict[tuple[str, str], set[str]], dict[tuple[str, str], set[str]]]


#: Combined length of a finding's word_before + word_after below which
#: a corpus lookup is skipped entirely (falls back to the generic
#: hint) -- a 1-2 letter fragment matches too many unrelated words to
#: trust an "unambiguous" hit.
_MIN_CORPUS_MATCH_FRAGMENT_LEN = 3


#: Any MARC-8/ANSEL single-byte combining diacritic (grave, acute,
#: circumflex, tilde, macron, umlaut, etc.) sits in this range and is
#: always followed immediately by the plain ASCII base letter it
#: modifies -- see the real example in docs/MARC8_ESCAPE_ANALYSIS.md
#: ("T" + 0xE8 (diaeresis) + "u" + "bingen" == "Tübingen").
_MARC8_DIACRITIC_BYTE_RE = re.compile("[\xe0-\xfe][A-Za-z]")


#: Bytes read per chunk by `_iter_record_chunks` (tests shrink this).
_SCAN_CHUNK_BYTES = 16 * 1024 * 1024

#: A whole-file scan shows a progress bar only once it has run this long.
_SCAN_PROGRESS_AFTER_SECS = 15.0


def _iter_record_chunks(input_path: str, encoding: str, errors: str = "strict"):
    """Yield the file as decoded text, a chunk at a time, each cut just after
    a record terminator (0x1D, which never occurs inside a record), so the
    whole-file scans below keep flat memory on huge files. No word or
    field spans a record, so scanning chunk by chunk finds the same things
    as scanning the whole text."""
    carry = b""
    total = os.path.getsize(input_path)
    is_tty = sys.stderr.isatty()
    interval = 0.5 if is_tty else 10.0
    started = last_shown = time.perf_counter()
    shown = False
    done = 0
    with open(input_path, "rb") as fh:
        while True:
            block = fh.read(_SCAN_CHUNK_BYTES)
            if not block:
                break
            done += len(block)
            now = time.perf_counter()
            # silent until the scan has run for 15 seconds
            if total and now - started >= _SCAN_PROGRESS_AFTER_SECS and now - last_shown >= interval:
                last_shown = now
                pct = 100 * done / total
                fill = int(pct / 5)
                print(
                    f"  [{'#' * fill}{'.' * (20 - fill)}] {pct:3.0f}% "
                    f"({done / 1_000_000:,.0f} of {total / 1_000_000:,.0f} MB)",
                    end="\r" if is_tty else "\n", file=sys.stderr, flush=True,
                )
                shown = True
            block = carry + block
            cut = block.rfind(b"\x1d")
            if cut < 0:
                carry = block
                continue
            carry = block[cut + 1:]
            yield block[:cut + 1].decode(encoding, errors)
    if shown and is_tty:
        print(file=sys.stderr)  # move off the in-place progress line
    if carry:
        yield carry.decode(encoding, errors)


def build_marc8_corpus_index(input_path: str, encoding_used: str) -> _Marc8CorpusIndex:
    """Scan the raw bytes of `input_path` once, up front, for every
    correctly-encoded ANSEL diacritic+letter pair (plain MARC-8, no
    escape needed) anywhere in the file, and index each one by the
    plain-ASCII letter runs immediately before/after it. This is the
    "opportunistic same-file corpus lookup" `find_suspect_marc8_escapes`
    uses to turn a generic "could be ö, é, ñ, ü" suggestion into a
    specific word (e.g. "Tübingen") when this same batch already spells
    that word correctly somewhere else -- common in institutional
    cataloging data (place names, publisher cities, repeated subject
    vocabulary), per docs/MARC8_ESCAPE_ANALYSIS.md.

    Degrades gracefully to two empty indexes -- callers then just get
    `None` back from every `lookup_marc8_corpus_word` call, identical
    to not having an index at all -- when `encoding_used` isn't
    "latin-1" (a file already read as UTF-8 has no raw MARC-8 bytes to
    scan) or when pymarc isn't installed (no new hard dependency).
    """
    index_exact: dict[tuple[str, str], set[str]] = {}
    index_minus_one: dict[tuple[str, str], set[str]] = {}
    if encoding_used != "latin-1":
        return index_exact, index_minus_one
    try:
        from pymarc.marc8 import marc8_to_unicode
    except ImportError:
        return index_exact, index_minus_one

    # Bound the before/after slices to a short window -- a real word
    # fragment is never more than a few dozen letters long, but
    # `text[:pos]`/`text[pos + 2:]` would otherwise copy an ever-growing
    # chunk of the *whole file* on every single match. On a real
    # 421MB/149k-match file this turned a one-pass scan into O(n^2)
    # copying (hundreds of MB copied per match, ~150k times over) and
    # the process never finished -- see HANDOFF.md.
    _MAX_WORD_FRAGMENT_WINDOW = 100

    captured_stderr = io.StringIO()
    for text in _iter_record_chunks(input_path, "latin-1"):
        for match in _MARC8_DIACRITIC_BYTE_RE.finditer(text):
            pos = match.start()
            before_match = re.search(
                r"[A-Za-z]+$", text[max(0, pos - _MAX_WORD_FRAGMENT_WINDOW):pos]
            )
            after_match = re.match(
                r"[A-Za-z]+", text[pos + 2:pos + 2 + _MAX_WORD_FRAGMENT_WINDOW]
            )
            before = before_match.group() if before_match else ""
            after = after_match.group() if after_match else ""
            try:
                with redirect_stderr(captured_stderr):
                    accented = marc8_to_unicode(
                        text[pos:pos + 2].encode("latin-1"), hide_utf8_warnings=True,
                    )
            except Exception:
                continue
            if len(accented) != 1:
                continue  # not a clean single accented character -- skip
            word = before + accented + after
            index_exact.setdefault((before, after), set()).add(word)
            index_minus_one.setdefault((before, after[1:]), set()).add(word)
    return index_exact, index_minus_one


def lookup_marc8_corpus_word(
    corpus_index: _Marc8CorpusIndex, charset_name: str, word_before: str, word_after: str,
) -> str | None:
    """Resolve a `find_suspect_marc8_escapes` finding's surrounding
    fragment against `corpus_index` (see `build_marc8_corpus_index`).
    Returns the resolved word only when exactly one word, correctly
    encoded elsewhere in this file, matches -- `None` (never a guess)
    on no match, an ambiguous match (more than one distinct resolved
    word for the same fragment), or too short a fragment to trust.

    CJK/EACC findings are looked up against `index_minus_one` instead
    of the direct fragment: the validated 3-byte mechanism (see
    docs/MARC8_ESCAPE_ANALYSIS.md) swallows one extra plain-ASCII
    letter beyond the diacritic+base-letter pair, so a CJK/EACC
    finding's own `word_after` is always short that one leading letter
    relative to how the word is correctly spelled elsewhere.
    """
    if len(word_before) + len(word_after) < _MIN_CORPUS_MATCH_FRAGMENT_LEN:
        return None
    index_exact, index_minus_one = corpus_index
    key_index = index_minus_one if charset_name == "CJK/EACC" else index_exact
    candidates = key_index.get((word_before, word_after))
    if candidates and len(candidates) == 1:
        return next(iter(candidates))
    return None


# --- lost accent after "ESC p + ESC s" (superscript plus), corpus-gated ---
#
# A legacy conversion replaced many accented letters with the letter followed
# by the MARC-8 superscript escape wrapped around a plus sign, so
# "Abendlandische" arrives as "Abendla" + ESC p + "+" + ESC s + "ndische" and
# the transcode shows it as "Abendla" + U+207A + "ndische". The accent is gone
# and which one it was cannot be told from the marker, so it is only restored
# when THIS file already spells the same word correctly with an ANSEL accent
# and every correct spelling agrees (`build_marker_accent_index` builds that
# evidence once, up front; `fix_marc8_marker_accents` applies it after the
# transcode). Short words need more correct spellings than long ones.
_MARKER_SEQ_RE = r"\x1bp\+\x1bs"
_MARKER_SPOT_RE = re.compile(r"[\xe0-\xfe][A-Za-z]|" + _MARKER_SEQ_RE)
_MARKER_RUN_RE = re.compile(r"(?:[A-Za-z](?:" + _MARKER_SEQ_RE + r")?|[\xe0-\xfe][A-Za-z])+")
_MARKER_LEFT_RE = re.compile(_MARKER_RUN_RE.pattern + "$")
_MARKER_ELEM_RE = re.compile(r"([A-Za-z])(" + _MARKER_SEQ_RE + r")?|([\xe0-\xfe])([A-Za-z])")
_MARKER_SUP = "\u207a"
_MARKER_WORD_RE = re.compile("(?:[^\\W\\d_]" + _MARKER_SUP + "?)+")
_MARKER_MIN_LETTERS = 3
#: correct spellings needed, by word length in letters: 3 -> 10, 4 -> 3, longer -> 2
_MARKER_SUPPORT_BY_LENGTH = {3: 10, 4: 3}
_MARKER_SUPPORT = 2

#: skeleton ("abendla\x01ndische", an accent shown as \x01 after its letter)
#: -> {tuple of the accented characters: number of correct spellings}
_MarkerAccentIndex = dict[str, dict[tuple[str, ...], int]]


def build_marker_accent_index(input_path: str, encoding_used: str) -> _MarkerAccentIndex:
    """One pass over the raw file for every word spelled correctly with ANSEL
    accents (no marker in the word), indexed by `skeleton -> accents`.
    Empty unless the file was read as Latin-1 (raw MARC-8 bytes) and pymarc
    is installed."""
    index: _MarkerAccentIndex = {}
    if encoding_used != "latin-1":
        return index
    try:
        from pymarc.marc8 import marc8_to_unicode
    except ImportError:
        return index
    pair_cache: dict[str, str | None] = {}

    def accented(pair: str) -> str | None:
        if pair not in pair_cache:
            try:
                with redirect_stderr(io.StringIO()):
                    out = marc8_to_unicode(pair.encode("latin-1"), hide_utf8_warnings=True)
            except Exception:
                out = None
            pair_cache[pair] = out if out is not None and len(out) == 1 else None
        return pair_cache[pair]

    for text in _iter_record_chunks(input_path, "latin-1"):
        covered = 0
        for spot in _MARKER_SPOT_RE.finditer(text):
            start = spot.start() if text[spot.start()] != "\x1b" else spot.start() - 1
            if start < covered:
                continue
            left = _MARKER_LEFT_RE.search(text[max(0, start - 60):start])
            run = _MARKER_RUN_RE.match(text, start)
            if run is None:
                continue
            covered = run.end()
            token = (left.group() if left else "") + run.group()
            token_start = start - len(left.group()) if left else start
            if token_start > 0 and text[token_start - 1] == "\x1f":
                token = token[1:]  # the first letter is the subfield code, not the word
            skeleton = []
            accents = []
            usable = True
            for m in _MARKER_ELEM_RE.finditer(token):
                if m.group(2):  # a marker in the word: not clean evidence
                    usable = False
                    break
                if m.group(3):
                    ch = accented(m.group(3) + m.group(4))
                    if ch is None:
                        usable = False
                        break
                    accents.append(ch.lower())
                    skeleton.append(m.group(4).lower() + "\x01")
                else:
                    skeleton.append(m.group(1).lower())
            if not usable or not accents or len(skeleton) < _MARKER_MIN_LETTERS:
                continue
            counts = index.setdefault("".join(skeleton), {})
            key = tuple(accents)
            counts[key] = counts.get(key, 0) + 1
    return index


def fix_marc8_marker_accents(parsed: ParsedRecord, index: _MarkerAccentIndex) -> list[str]:
    """Replace "letter + U+207A" (what the transcode makes of the superscript
    plus marker) with the accented letter the index backs: only when this
    file has correct spellings of the word, they all agree, and there are
    enough of them. Call AFTER `transcode_marc8_to_utf8`. Returns one detail
    per changed subfield."""
    if not index or parsed.leader[9:10] != UNICODE_ENCODING_BYTE:
        return []
    details = []
    for f in parsed.fields:
        if f.is_control():
            continue
        new_subfields = []
        changed = []
        for code, data in f.subfields:
            if _MARKER_SUP in data:
                shown = []

                def fill(m: re.Match) -> str:
                    word = m.group()
                    if _MARKER_SUP not in word:
                        return word
                    elems = re.findall("([^\\W\\d_])(" + _MARKER_SUP + ")?", word)
                    if not all(letter.isascii() for letter, _s in elems):
                        return word
                    if len(elems) < _MARKER_MIN_LETTERS:
                        return word
                    skeleton = "".join(
                        letter.lower() + ("\x01" if sup else "") for letter, sup in elems
                    )
                    evidence = index.get(skeleton)
                    if not evidence or len(evidence) != 1:
                        return word
                    accents, support = next(iter(evidence.items()))
                    need = _MARKER_SUPPORT_BY_LENGTH.get(len(elems), _MARKER_SUPPORT)
                    if support < need or len(accents) != sum(1 for _l, s in elems if s):
                        return word
                    accent_iter = iter(accents)
                    out = []
                    for letter, sup in elems:
                        if sup:
                            ch = next(accent_iter)
                            out.append(ch.upper() if letter.isupper() else ch)
                        else:
                            out.append(letter)
                    new_word = "".join(out)
                    shown.append(f"{word.replace(_MARKER_SUP, '+')} -> {new_word}")
                    return new_word

                data = _MARKER_WORD_RE.sub(fill, data)
                if shown:
                    changed.append(f"${code}: " + "; ".join(shown))
            new_subfields.append((code, data))
        if changed:
            f.subfields = new_subfields
            details.append(f"restored lost accent in ={f.tag} " + " | ".join(changed))
    return details


# --- MARC-8 accent bytes read as Latin-1 letters, corpus-gated -----------
#
# Some exports read the MARC-8 accent byte (which sits BEFORE its letter) as a
# Latin-1 letter: "Jose" + acute arrives as "Jos" + a-circumflex + "e", and
# "Francois" as "Fran" + eth + "cois" (cedilla). Reading the word back as
# MARC-8 recovers the real letter, but the same characters are also ordinary
# accents in other words ("Montreal" read that way becomes nonsense), so a
# word is only rewritten when this file itself spells the CONVERTED word
# correctly at least once. UTF-8 files only. (Two bars were tried and
# dropped: "more often than the damaged form", because in a file where the
# damage is systematic the damaged spelling is often the commoner one, and
# "at least twice", which left ~186 UBahamas records whose one correct
# spelling was enough; 24 of 24 sampled single-spelling fixes were right.)
_MISREAD_MIN_CODE = 0xE0
_MISREAD_MAX_CODE = 0xFE
_MISREAD_WORD_RE = re.compile(r"[^\W\d_]+")
_MISREAD_MIN_SUPPORT = 1


def build_misread_accent_index(input_path: str, encoding_used: str) -> dict[str, int]:
    """Count (lower-cased) every word of the file that contains a non-ASCII
    letter. Empty unless the file was read as UTF-8."""
    if encoding_used != "utf-8":
        return {}
    counts: dict[str, int] = {}

    for chunk in _iter_record_chunks(input_path, "utf-8", "replace"):
        text = re.sub("\x1f.", " ", unicodedata.normalize("NFC", chunk))
        for m in _MISREAD_WORD_RE.finditer(text):
            word = m.group()
            if not word.isascii():
                key = word.lower()
                counts[key] = counts.get(key, 0) + 1
    return counts


def _misread_candidate(word: str) -> str | None:
    """The word read back as MARC-8, or None when it cannot be a misread
    accent (a non-ASCII character outside the accent range, or one not
    followed by an ASCII letter)."""
    try:
        from pymarc.marc8 import marc8_to_unicode
    except ImportError:
        return None
    for pos, ch in enumerate(word):
        if ch.isascii():
            continue
        if not _MISREAD_MIN_CODE <= ord(ch) <= _MISREAD_MAX_CODE:
            return None
        if pos + 1 >= len(word) or not word[pos + 1].isascii():
            return None
    with redirect_stderr(io.StringIO()):
        try:
            out = marc8_to_unicode(word.encode("latin-1"), hide_utf8_warnings=True)
        except Exception:
            return None
    out = unicodedata.normalize("NFC", out)
    if "\ufffd" in out or any(unicodedata.combining(c) for c in out) or len(out) >= len(word):
        return None
    return out


def fix_misread_marc8_accents(parsed: ParsedRecord, counts: dict[str, int]) -> list[str]:
    """Rewrite words in a UTF-8 record whose accent is a MARC-8 byte read as
    a Latin-1 letter, but only when the file spells the converted word
    correctly at least once. A subfield is only normalised to NFC when a
    word in it is rewritten."""
    if not counts or parsed.leader[9:10] != UNICODE_ENCODING_BYTE:
        return []
    details = []
    for f in parsed.fields:
        if f.is_control():
            continue
        new_subfields = []
        changed = []
        for code, data in f.subfields:
            if not data.isascii():
                nfc = unicodedata.normalize("NFC", data)
                shown = []

                def fill(m: re.Match) -> str:
                    word = m.group()
                    if word.isascii():
                        return word
                    fixed = _misread_candidate(word)
                    if fixed is None:
                        return word
                    if counts.get(fixed.lower(), 0) < _MISREAD_MIN_SUPPORT:
                        return word
                    shown.append(f"{word} -> {fixed}")
                    return fixed

                new = _MISREAD_WORD_RE.sub(fill, nfc)
                if shown:
                    data = new
                    changed.append(f"${code}: " + "; ".join(shown))
            new_subfields.append((code, data))
        if changed:
            f.subfields = new_subfields
            details.append(f"read MARC-8 accent back in ={f.tag} " + " | ".join(changed))
    return details


#: Detects a different, much rarer MARC-8 corruption than
#: `find_suspect_marc8_escapes`: a run of one or more "{xxxxxx}" groups
#: -- 6 ASCII hex-digit characters wrapped in a literal pair of curly
#: braces, e.g. "{7b6138}{316232}{387d7b}..." -- found in real
#: production data inside 880 (Alternate Graphic Representation)
#: fields. Confirmed against 5 real examples (the only 5 records out
#: of 263,595 in one real export that had this at all): the record's
#: own real MARC-8/EACC bytes got hex-encoded (each byte -> 2 ASCII
#: hex chars) and wrapped in braces every 3 bytes, and in some cases
#: that SAME hex+brace transform was applied a second time to the
#: already-encoded text. Reversing it (strip the braces, concatenate
#: the hex digits, `bytes.fromhex()`, then repeat once more if the
#: result is still plain ASCII and still matches the same brace
#: pattern) recovered either well-formed MARC-8 escape sequences or,
#: in two of the five real cases, literal readable English text (e.g.
#: "= J. Gresham Machen", "(Ian M. Duguid)" -- a romanized name in a
#: linking field).
#:
#: Never auto-fixed: decoding is boundary-sensitive (a stray byte or
#: an incomplete trailing hex digit commonly survives at a chunk's
#: edge in the real examples), so an automatic rewrite risks silently
#: replacing one corruption with a different, equally-wrong one.
#: Category "suspect_hex_encoded_marc8" is for a human to review --
#: see `_decode_hex_brace_run`'s docstring for how the decoded preview
#: in each finding is produced, and how its own DATA LOSS/NO DATA LOSS
#: call is made.
_HEX_BRACE_GROUP_RE = re.compile(r"\{([0-9a-f]{6})\}")


_HEX_BRACE_RUN_RE = re.compile(r"(?:\{[0-9a-f]{6}\}){1,}")


def _decode_hex_brace_run(run: str) -> tuple[bytes, int, bool]:
    """Decode one contiguous run of "{xxxxxx}" groups (as matched by
    `_HEX_BRACE_RUN_RE`) back to raw bytes. Strips the braces,
    concatenates the hex digits, and hex-decodes; if that result is
    itself a plain-ASCII string that still matches the same brace
    pattern, decodes it a second time (see
    `find_suspect_hex_encoded_marc8`'s docstring for why the real
    examples that produced this needed anywhere from one to two
    passes). Never raises: an odd number of leftover hex digits (half
    a byte with nowhere to go) is simply dropped and reported back via
    the `clean` flag, since that itself is evidence of boundary damage
    rather than a reason to give up on the rest.

    Returns (decoded_bytes, layers_decoded, clean) -- `layers_decoded`
    is 1 or 2, and `clean` is False if any layer had to drop a
    leftover odd hex digit to decode at all.
    """
    groups = _HEX_BRACE_GROUP_RE.findall(run)
    hexstr = "".join(groups)
    clean = len(hexstr) % 2 == 0
    if not clean:
        hexstr = hexstr[:-1]
    layer1 = bytes.fromhex(hexstr)
    try:
        layer1_text = layer1.decode("ascii")
    except UnicodeDecodeError:
        return layer1, 1, clean
    if not _HEX_BRACE_RUN_RE.search(layer1_text):
        return layer1, 1, clean
    groups2 = _HEX_BRACE_GROUP_RE.findall(layer1_text)
    hexstr2 = "".join(groups2)
    if len(hexstr2) % 2:
        hexstr2 = hexstr2[:-1]
        clean = False
    return bytes.fromhex(hexstr2), 2, clean


def _hex_brace_decode_looks_recoverable(decoded: bytes, clean: bool) -> bool:
    """True if `decoded` (from `_decode_hex_brace_run`) looks like
    genuine MARC-8/plain-text content rather than noise -- i.e. this
    finding's "NO DATA LOSS" vs. "POSSIBLE DATA LOSS" call. A dropped
    leftover hex digit (`clean` False) is itself proof at least one
    byte couldn't be reconstructed, so that alone forces "POSSIBLE
    DATA LOSS" regardless of how the rest decodes.

    A literal "{" or "}" surviving in the decoded text is also treated
    as unrecoverable, even if the rest of the heuristic below would
    pass -- real production example (WTS_bibs_2026-10-01 record
    .b11188236, 880 $b): a boundary-shifted decode left a SECOND,
    differently-shaped brace run behind ("{uD574}{uC11D}{uC790}",
    5 characters per group, not `_HEX_BRACE_GROUP_RE`'s 6 hex digits)
    mixed into otherwise-readable text ("...oP_)· ... = Introduction
    to biblical hermeneutics /c..."), which the printable-ratio check
    alone was happy to call "recoverable" even though it plainly isn't
    -- ordinary MARC-8/plain-text content essentially never contains a
    literal curly brace, so its presence here is itself the signal.
    """
    if not clean or not decoded:
        return False
    text = decoded.decode("latin-1")
    if "{" in text or "}" in text:
        return False
    try:
        preview = _marc8_preview_strict(decoded)
    except ImportError:
        # No converter to check against: judge the raw bytes the old way.
        if "\x1b" in text:
            return True
        printable = sum(1 for c in text if c.isprintable() or c in "\t\n")
        return printable / len(text) >= 0.9
    # Recovered means the bytes really convert to clean text: the converter
    # raised no warning and no escape, control byte or brace survived.
    if preview is None or not preview.strip():
        return False
    if "{" in preview or "}" in preview:
        return False
    if any(ord(c) < 32 and c not in "\t\n" for c in preview):
        return False
    printable = sum(1 for c in preview if c.isprintable() or c in "\t\n")
    return printable / len(preview) >= 0.9


#: A stray 0xA8 byte leads every decoded hex run seen in real data
#: (WTS_bibs_2026-12-15: .b11165406, .b11227394, .b11077347, .b11188236,
#: .b11257982) -- it belongs to the hex wrapper, not to the text, and
#: showed up as a "·" before every recovered preview.
_STRAY_LEAD_BYTE = 0xA8

_ACTIVE_ESCAPE_RE = re.compile(r"\x1b(?:\$1|\([BS2NQ]|[pgs])")


def _clean_decoded_run(decoded: bytes, field_text: str, run_start: int) -> bytes:
    """Tidy the bytes decoded from one hex run before previewing them:
    drop the stray leading 0xA8, trailing NULs and a trailing escape that
    opens nothing; and, when the run starts inside text that was already in
    the 3-byte CJK (EACC) character set, put that set's escape back in
    front so the run's first characters convert instead of printing as
    ASCII punctuation."""
    if decoded[:1] == bytes([_STRAY_LEAD_BYTE]):
        decoded = decoded[1:]
    decoded = decoded.rstrip(b"\x00")
    for dangling in (b"\x1b$1", b"\x1b(B"):
        if decoded.endswith(dangling):
            decoded = decoded[:-len(dangling)]
    if decoded and not decoded.startswith(b"\x1b"):
        active = _ACTIVE_ESCAPE_RE.findall(field_text[:run_start])
        if active and active[-1] == "\x1b$1":
            decoded = b"\x1b$1" + decoded
    return decoded


def _marc8_preview_strict(decoded: bytes) -> str | None:
    """Like `_marc8_bytes_to_readable_preview` but None instead of a
    fallback when the converter objects. ImportError if pymarc is missing."""
    from pymarc.marc8 import marc8_to_unicode
    try:
        captured_stderr = io.StringIO()
        with redirect_stderr(captured_stderr):
            result = marc8_to_unicode(decoded, hide_utf8_warnings=True)
        if captured_stderr.getvalue():
            return None
        return str(result)
    except Exception:
        return None


def _marc8_bytes_to_readable_preview(decoded: bytes) -> str:
    """Render `decoded` (raw MARC-8 bytes, from `_decode_hex_brace_run`)
    as human-readable Unicode text for a log preview, the same way
    `transcode_marc8_to_utf8` converts real record content -- without
    this, a genuinely-recovered MARC-8 escape sequence or high-bit
    EACC/CJK byte shows up `repr()`'d as raw `\\x1b`/`\\xNN` control
    bytes, unreadable to a cataloger even though the decode succeeded.
    Falls back to the raw latin-1 string (the previous behavior) if
    pymarc isn't installed or the bytes don't actually transcode
    cleanly -- this is a best-effort preview, not a correctness check,
    so any failure here is swallowed rather than raised.
    """
    try:
        from pymarc.marc8 import marc8_to_unicode
    except ImportError:
        return decoded.decode("latin-1")
    try:
        captured_stderr = io.StringIO()
        with redirect_stderr(captured_stderr):
            result = marc8_to_unicode(decoded, hide_utf8_warnings=True)
        if captured_stderr.getvalue():
            return decoded.decode("latin-1")
        return str(result)
    except Exception:
        return decoded.decode("latin-1")


#: What a cataloger is told to do about a recovered or damaged field.
CHECK_AUTHORITATIVE_SOURCE = "compare against an authoritative source (e.g. LoC)"

#: Note appended to a hex finding when the same subfield also ended in a
#: cut-off multi-byte character (see `transcode_marc8_to_utf8`).
HEX_DAMAGED_CUT_OFF = "hex-damaged field, text kept as received (see suspect_hex_encoded_marc8)"

HEX_CUT_OFF_NOTE = (
    "; this subfield also ends in a cut-off character -- left as received, "
    "no replacement marker added"
)

_TITLE_MAX_CHARS = 50


def cut_off_label(detail: str) -> str:
    """The field label at the front of a cut-off detail line (everything
    before " (MARC-8 encoding expected"), for matching it to a finding."""
    return detail.split(" (MARC-8 encoding expected", 1)[0]


def _record_title(parsed: ParsedRecord) -> str:
    """The record's 245 $a as readable text (trimmed of trailing ISBD
    punctuation and shortened), or "" if there isn't one -- context for a
    log line so a cataloger can tell which item it is. MARC-8 records are
    run through the same preview conversion the hex findings use."""
    for f in parsed.fields:
        if f.tag != "245" or f.is_control():
            continue
        for code, text in f.subfields:
            if code != "a" or not text:
                continue
            if parsed.leader[9:10] != UNICODE_ENCODING_BYTE:
                try:
                    text = _marc8_bytes_to_readable_preview(text.encode("latin-1"))
                except UnicodeEncodeError:
                    pass
            text = text.strip().rstrip(" /:;,=").strip()
            if len(text) > _TITLE_MAX_CHARS:
                text = text[:_TITLE_MAX_CHARS].rstrip() + "..."
            return text
        return ""
    return ""


def field_label(parsed: ParsedRecord, f, code: str = "", *, title_cache: list | None = None) -> str:
    """How a log line names a field: "=880 $a (paired with 246-02) in
    "Title"". The $6 link says which field an 880 stands in for; the
    title says which item it is. `title_cache` (a one-item list) lets a
    caller compute the title at most once per record."""
    label = f"={f.tag}" + (f" ${code}" if code else "")
    if not f.is_control():
        for c, v in f.subfields:
            if c == "6" and v:
                label += f" (paired with {v.split('/', 1)[0]})"
                break
    if title_cache is None:
        title = _record_title(parsed)
    else:
        if not title_cache:
            title_cache.append(_record_title(parsed))
        title = title_cache[0]
    if title:
        label += f' in "{title}"'
    return label


def _word_bounded_context(text: str, start: int, end: int, width: int) -> tuple[str, str]:
    """Up to `width` characters of `text` before `start` and after `end`, with the
    OUTER edge of each side trimmed back to a whole word (the edge next to the
    damaged run is left alone: the word continues across the damage). A side with
    no space in it keeps its raw slice, so it is never empty just because of this."""
    lo = max(0, start - width)
    before = text[lo:start]
    if lo > 0 and not text[lo - 1].isspace() and before[:1] and not before[0].isspace():
        cut = before.find(" ")
        if cut != -1:
            before = before[cut + 1:]
    hi = min(len(text), end + width)
    after = text[end:hi]
    if hi < len(text) and not text[hi].isspace() and after[-1:] and not after[-1].isspace():
        cut = after.rfind(" ")
        if cut != -1:
            after = after[:cut]
    return before.lstrip(), after.rstrip()


def find_suspect_hex_encoded_marc8(
    parsed: ParsedRecord, verbose: bool = False,
) -> list[tuple[str, str]]:
    """Flag a run of "{xxxxxx}" (6 hex-digit characters in literal
    curly braces) in any field's content -- see the module-level
    comment above `_HEX_BRACE_GROUP_RE` for what actually produces
    this and how it's confirmed to decode.

    One finding per damaged subfield (several runs in one subfield are
    combined), named by `field_label` (tag, subfield, $6 link, record
    title). Each shows the decoded preview -- rendered as readable
    Unicode via `_marc8_bytes_to_readable_preview` when every run looks
    recoverable (see `_hex_brace_decode_looks_recoverable`), or the raw
    latin-1 bytes plus up to 20 characters of surrounding context (trimmed to whole words) when
    not -- and tells the reader to check an authoritative source.
    The group/layer counts are developer detail, shown only when
    `verbose`. Detect-only -- never auto-fixed.
    """
    findings: list[tuple[str, str]] = []
    context_chars = 20
    title_cache: list = []
    for f in parsed.fields:
        texts = [("", f.content)] if f.is_control() else list(f.subfields)
        for code, text in texts:
            if not text or "{" not in text:
                continue
            previews: list[str] = []
            contexts: list[str] = []
            all_recoverable = True
            n_groups = 0
            max_layers = 0
            for match in _HEX_BRACE_RUN_RE.finditer(text):
                run = match.group()
                n_groups += len(_HEX_BRACE_GROUP_RE.findall(run))
                decoded, layers, clean = _decode_hex_brace_run(run)
                decoded = _clean_decoded_run(decoded, text, match.start())
                max_layers = max(max_layers, layers)
                recoverable = _hex_brace_decode_looks_recoverable(decoded, clean)
                if recoverable:
                    previews.append(_marc8_bytes_to_readable_preview(decoded).strip())
                else:
                    all_recoverable = False
                    previews.append(decoded.decode("latin-1"))
                    before, after = _word_bounded_context(
                        text, match.start(), match.end(), context_chars)
                    contexts.append(f"between {before!r} and {after!r}")
            if not previews:
                continue
            label = field_label(parsed, f, code, title_cache=title_cache)
            preview = " ... ".join(previews)
            if all_recoverable:
                body = (
                    "the text was stored in a garbled form; "
                    f"recovered {preview!r}; {CHECK_AUTHORITATIVE_SOURCE}"
                )
            else:
                body = (
                    "the text was stored in a garbled form and could not be "
                    f"fully read back; decoded bytes (not readable as text): {preview!r}; "
                    f"sits {'; '.join(contexts)}; {CHECK_AUTHORITATIVE_SOURCE}"
                )
            if verbose:
                body += (
                    f" [{n_groups} group{'s' if n_groups != 1 else ''}, "
                    f"{max_layers} layer{'s' if max_layers != 1 else ''}]"
                )
            findings.append(("suspect_hex_encoded_marc8", f"{label}: {body}"))
    return findings


def _utf8_from_latin1_text(text: str) -> str | None:
    """`text` holds one character per original byte (a file read as Latin-1).
    Return what those bytes spell as UTF-8, or None if they are not valid
    UTF-8 (or the text is not byte-per-character at all)."""
    try:
        return text.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return None


def reinterpret_utf8_record(parsed: ParsedRecord, file_encoding: str) -> str | None:
    """Decide ONE record's encoding from its own bytes when the file as a
    whole was read as Latin-1 (because some other record was not valid UTF-8).

    Only the Latin-1 reading is touched: there every character is one original
    byte. If every non-ASCII field of the record is valid UTF-8, the record
    really is UTF-8 and its fields are decoded as such. Returns:
      "relabelled" -- the leader said MARC-8 (blank) but the bytes are valid
                      UTF-8; text decoded and leader/09 set to "a" (logged);
      "widened"    -- the leader already said "a"; text was only mis-widened by
                      the file-level Latin-1 read and is now correct (silent);
      None         -- nothing changed (ASCII only, not valid UTF-8, or a real
                      MARC-8 record: any ESC means MARC-8 character-set escapes).
    """
    if file_encoding != "latin-1":
        return None
    lead = parsed.leader[9:10]
    if lead not in (" ", UNICODE_ENCODING_BYTE):
        return None
    if lead == " " and any(
        "\x1b" in (f.content or "") if f.is_control()
        else any("\x1b" in d for _c, d in f.subfields)
        for f in parsed.fields
    ):
        # An ESC ANYWHERE means the record uses MARC-8 character-set escapes, so it
        # is MARC-8 (possibly mixed): relabelling it would leave those escapes in
        # the text as garbage. Leave it to the MARC-8 transcode.
        return None
    texts = []  # (setter, decoded)
    for f in parsed.fields:
        if f.is_control():
            if f.content and not f.content.isascii():
                texts.append((f, None, None, f.content))
        else:
            for n, (code, data) in enumerate(f.subfields):
                if not data.isascii():
                    texts.append((f, n, code, data))
    if not texts:
        return None
    decoded = []
    for f, n, code, data in texts:
        if lead == " " and "\x1b" in data:
            return None
        new = _utf8_from_latin1_text(data)
        if new is None:
            return None
        decoded.append(new)
    for (f, n, code, _), new in zip(texts, decoded):
        if n is None:
            f.content = new
        else:
            f.subfields[n] = (code, new)
    if lead == " ":
        parsed.leader = parsed.leader[:9] + UNICODE_ENCODING_BYTE + parsed.leader[10:]
        return "relabelled"
    return "widened"


#: ANSEL non-spacing marks (0xE0-0xFE) sit BEFORE the letter they modify, so
#: one ending a subfield has nothing to attach to and the converter drops it.
_DANGLING_ACCENT_RE = re.compile(r"[\xe0-\xfe]\Z")


def find_dangling_marc8_accents(parsed: ParsedRecord) -> list[str]:
    """Report each subfield of a MARC-8 record that ends in an accent byte
    with no letter after it -- the transcoder silently drops it. If the record
    is really Latin-1 (a plain e-acute is the same byte) a real letter is lost.
    Escapes (ESC) mean multi-byte sets where these bytes are legitimate, so
    those subfields are skipped. Detect-only; call BEFORE the transcode."""
    if parsed.leader[9:10] == UNICODE_ENCODING_BYTE:
        return []
    details = []
    title_cache: list = []
    for f in parsed.fields:
        if f.is_control():
            continue
        for code, data in f.subfields:
            if "\x1b" in data or not _DANGLING_ACCENT_RE.search(data):
                continue
            byte = ord(data[-1])
            details.append(
                f"{field_label(parsed, f, code, title_cache=title_cache)} ends with the byte "
                f"{byte:02X} ({data[-1]!r} if the record is really Latin-1) and nothing after "
                "it; MARC-8 reads it as an accent for a letter that is not there, so it was "
                "dropped; compare against an authoritative source (e.g. LoC)"
            )
    return details


def transcode_marc8_to_utf8(
    parsed: ParsedRecord,
    utf8_per_field: bool = False,
    utf8_fields: list[str] | None = None,
) -> tuple[bool, list[str]]:
    """Convert every field's text from MARC-8 to Unicode in place and flip
    the leader's encoding byte to "a". Returns (False, []) (no-op) if the
    record already declares Unicode encoding.

    `utf8_per_field` (the file was read as Latin-1, one character per byte):
    in a blank-leader record that has an ESC anywhere (real MARC-8 escapes
    in some fields) a subfield with no ESC whose bytes are valid UTF-8 is
    read as UTF-8 instead of MARC-8. MARC-8 accent bytes (0xE0-0xFE) sit
    before an ASCII letter, which is never valid UTF-8, so a real MARC-8
    subfield is not mistaken for UTF-8. Each such subfield's label is
    appended to `utf8_fields` when a list is given.

    A data field's subfield whose MARC-8 content fails to transcode
    (genuinely malformed bytes, e.g. a truncated escape sequence or a
    multi-byte CJK/EACC character cut off at the end of a field) is
    isolated to just that subfield: it's dropped (and the whole field
    along with it, if the dropped subfield was $a or nothing usable is
    left in the field afterward), logged in the returned `removed_details`
    list (category "removed_untranscodable_subfield" -- see `main`), and
    every other field still converts and the leader still flips to UTF-8
    normally. This is deliberate: the alternative (aborting the whole
    record over one already-corrupted field) would leave the rest of a
    large, otherwise-clean record stuck in MARC-8 for no reason, and the
    unrecoverable bytes are being discarded outright here, not guessed
    at, so isolating the damage is safe.

    Raises RuntimeError if pymarc isn't installed -- run `pip install -r
    requirements.txt` first -- or if a *control* field's content fails to
    transcode. Control fields are fixed-format and essentially never
    carry MARC-8 escape/high-bit content, so this rare case isn't given
    the same per-subfield isolation as data fields; it still aborts the
    whole record (nothing in `parsed` is changed), the same as every
    field used to behave before this per-subfield isolation existed. The
    raised message names the specific tag and shows ~10 characters of
    context before and ~20 after the actual error position (raw `\x1b`
    escape bytes replaced with a readable `<escape>` marker, same
    convention as `find_suspect_marc8_escapes`), so a human reviewing
    the log has enough to actually find and judge the defect, not just
    a bare byte offset. For a truncated multi-byte character
    specifically, the error position is always past the field's own
    end (that's what "truncated" means), so the context necessarily
    stops at the field's last byte -- marked explicitly with a trailing
    "<-- field ends here", with the message itself stating how many
    more bytes the encoding expected but didn't get.
    """
    if parsed.leader[9:10] == UNICODE_ENCODING_BYTE:
        return False, []
    try:
        from pymarc.marc8 import marc8_to_unicode
    except ImportError as exc:
        raise RuntimeError(
            "--transcode-marc8 requires pymarc (pip install -r requirements.txt)"
        ) from exc

    def convert(text: str) -> str:
        # Fast path: MARC-8 only diverges from plain ASCII via either a
        # charset-switching escape (always starts with the ESC control
        # character, U+001B) or a high-bit byte (>= 0x80, used by
        # ANSEL/Hebrew/Cyrillic/Greek/Arabic single-byte letters). If
        # neither is present, the text is identical whether read as
        # MARC-8 or already-UTF-8, so there's nothing to convert --
        # skipping this pure-Python per-character state machine for
        # those fields is a real, measured win: on a real 91MB/48k
        # record file, 99.4% of field values qualified for this
        # fast path, and it cut a 3.4x slowdown down to roughly 1.1x.
        if "\x1b" not in text and text.isascii():
            return text
        # pymarc's marc8_to_unicode expects raw MARC-8 BYTES -- it
        # detects charset-switching escape sequences by comparing
        # slices against byte literals (e.g. `marc8_string[pos:pos+1]
        # == b"\x1b"`), which is always False when given a str, so
        # escape recognition silently never fires. This was a real
        # bug: any content needing an escape (Hebrew, Arabic,
        # Cyrillic, Greek, CJK/EACC, super/subscripts) came out as
        # garbled Latin-looking text instead of raising an error --
        # e.g. a real Hebrew 880 field decoded as "(2kzlgbd(B" instead
        # of "כתלחגה". Plain ANSEL diacritics (no escape needed) still
        # worked, which is why this wasn't caught earlier. `text` is
        # latin-1-decoded 1:1 from the original bytes when
        # `_read_text_with_encoding` used latin-1 for the whole file, so
        # re-encoding with latin-1 recovers those exact original bytes
        # losslessly -- but when the whole file was instead decoded as
        # UTF-8 (the common case for a file that's mostly already UTF-8
        # with a handful of leftover un-transcoded MARC-8 records), any
        # byte that wasn't valid UTF-8 was preserved not as a literal
        # latin-1 code point but as a surrogate-escaped character
        # (U+DC80-U+DCFF, see `errors="surrogateescape"` in
        # `_read_text_with_encoding`) -- plain `.encode("latin-1")`
        # can't represent those at all and raises UnicodeEncodeError.
        # `errors="surrogateescape"` on the encode reverses that escaping
        # exactly (recovering the original byte) when it was applied,
        # and is a no-op otherwise, so it's correct for both cases.
        #
        # pymarc doesn't raise for a truncated multi-byte (CJK/EACC)
        # character -- it writes a warning to stderr and substitutes a
        # blank space, which would otherwise discard this defect
        # silently (see `_MARC8_MULTIBYTE_TRUNCATED_RE`). Capture
        # stderr around the call so that warning can be turned into a
        # proper logged failure instead.
        captured_stderr = io.StringIO()
        with redirect_stderr(captured_stderr):
            result = marc8_to_unicode(
                text.encode("latin-1", errors="surrogateescape"), hide_utf8_warnings=True
            )
        warning = captured_stderr.getvalue()
        if warning:
            match = _MARC8_MULTIBYTE_TRUNCATED_RE.search(warning)
            if match:
                raise _Marc8MultibyteTruncated(warning.strip(), int(match.group(1)), result)
            raise RuntimeError(warning.strip())
        return result

    def convert_labeled(text: str, label) -> str:
        # Wraps `convert` to re-raise with `label` (e.g. "=500 $a")
        # and ~10 characters of context before / ~20 after the actual
        # error position -- a bare UnicodeDecodeError only names a byte
        # offset, giving a human nothing to go on to find the field
        # that actually failed or judge whether the surrounding text
        # gives away what was intended.
        try:
            return convert(text)
        except UnicodeDecodeError as exc:
            label = label() if callable(label) else label
            before = text[max(0, exc.start - 10):exc.start]
            bad = text[exc.start:exc.end]
            after = text[exc.end:exc.end + 20]
            raise RuntimeError(
                f"{label} ({exc.reason}); context: {before!r} >>> {bad!r} <<< {after!r}"
            ) from exc
        except _Marc8MultibyteTruncated as exc:
            label = label() if callable(label) else label
            raw = text.encode("latin-1")
            start = max(0, exc.byte_pos - 10)
            # `end` is always exactly `len(raw)` here -- `exc.byte_pos`
            # (the position pymarc expected the character to extend to)
            # is by definition past the actual end of the field, which
            # is the whole reason this is "truncated" -- so there is
            # never anything to show past the field's own last byte,
            # no matter how far `end` reaches.
            end = min(len(raw), exc.byte_pos + 20)
            # decode defensively -- this is a byte-offset window into
            # raw MARC-8, which may not land on a clean latin-1
            # boundary around a multi-byte escape, but latin-1 maps
            # every byte value so this never actually raises.
            context = raw[start:end].decode("latin-1")
            # replace the raw escape byte with a short readable marker --
            # repr()'ing \x1b as-is is unreadable to a non-technical
            # reader, same convention as find_suspect_marc8_escapes.
            context_display = context.replace("\x1b", "<escape>")
            missing = exc.byte_pos - len(raw)
            message = (
                f"{label} (MARC-8 encoding expected {missing} more byte(s) "
                "than the field provided -- character cut off); "
                f"context: {context_display!r} <-- field ends here"
            )
            # The character is cut off at the field's end, so pymarc's
            # stand-in blank is the last character: keep the readable text
            # and mark the gap.
            partial = exc.partial
            if partial.endswith(" "):
                partial = partial[:-1]
            if _HEX_BRACE_RUN_RE.search(text):
                # The cut-off character is part of text that was already
                # hex-garbled upstream (suspect_hex_encoded_marc8 owns the
                # finding): keep what converted, add no marker.
                raise _Marc8Recovered(message, partial, hex_damaged=True) from exc
            raise _Marc8Recovered(message, partial + CUT_OFF_MARKER) from exc

    # Compute every field's converted value BEFORE mutating `parsed` at
    # all. A *control* field that fails to convert still aborts
    # everything (see docstring) -- computing into plain dicts first
    # means that failure leaves `parsed` completely untouched, same as
    # before this function could isolate a data-field failure. A *data*
    # field subfield that fails is instead recorded in `removed_details`/
    # `drop_field` below and never raises past this point.
    title_cache: list = []
    new_control_content = {}
    new_subfields = {}
    drop_field = set()
    removed_details = []
    mixed = utf8_per_field and parsed.leader[9:10] == " " and any(
        "\x1b" in (f.content or "") if f.is_control()
        else any("\x1b" in d for _c, d in f.subfields)
        for f in parsed.fields
    )
    found_utf8 = []
    for idx, f in enumerate(parsed.fields):
        if f.is_control():
            if f.content:
                new_control_content[idx] = convert_labeled(f.content, f"={f.tag}")
            continue
        kept_subfields = []
        whole_field_broken = False
        for code, data in f.subfields:
            if mixed and not data.isascii() and "\x1b" not in data:
                as_utf8 = _utf8_from_latin1_text(data)
                if as_utf8 is not None:
                    kept_subfields.append((code, as_utf8))
                    found_utf8.append(f"={f.tag} ${code}")
                    continue
            try:
                converted = convert_labeled(
                    data,
                    lambda f=f, code=code: field_label(parsed, f, code, title_cache=title_cache),
                )
            except _Marc8Recovered as exc:
                if exc.hex_damaged:
                    removed_details.append(f"{exc}; {HEX_DAMAGED_CUT_OFF}")
                else:
                    tail = exc.text[-30:]
                    removed_details.append(
                        f"{exc}; kept the readable text (now ending {tail!r}), cut-off "
                        f"character replaced with U+FFFD; {CHECK_AUTHORITATIVE_SOURCE}"
                    )
                kept_subfields.append((code, exc.text))
                continue
            except RuntimeError as exc:
                if code == "a":
                    removed_details.append(
                        f"{exc}; dropped $a and the rest of ={f.tag} with it "
                        "(nothing usable without it)"
                    )
                    whole_field_broken = True
                    break
                removed_details.append(
                    f"{exc}; dropped just ${code}, rest of ={f.tag} kept"
                )
                continue
            kept_subfields.append((code, converted))
        if whole_field_broken or (f.subfields and not kept_subfields):
            drop_field.add(idx)
        else:
            new_subfields[idx] = kept_subfields

    new_fields = []
    for idx, f in enumerate(parsed.fields):
        if idx in drop_field:
            continue
        if idx in new_control_content:
            f.content = new_control_content[idx]
        if idx in new_subfields:
            f.subfields = new_subfields[idx]
        new_fields.append(f)
    parsed.fields = new_fields

    parsed.leader = parsed.leader[:9] + UNICODE_ENCODING_BYTE + parsed.leader[10:]
    if utf8_fields is not None:
        utf8_fields.extend(found_utf8)
    return True, removed_details
