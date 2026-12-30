"""The on/off switch registry: one toggle per repair/check, and the groups of them.

Every repair or check that can sensibly be turned off is one `Switch`: ONE
setting (one argparse dest, one profile key) with two spellings,
`--NAME` and `--NO-NAME`, and a default. Old opt-out spellings stay as
aliases, so existing command lines and profiles keep working.

Naming grammar -- `--<verb>-<what-it-touches>`; verbs: fix, remove, add,
merge, move, recode, normalize, split, check (detect and report only).

A `--group-NAME` / `--no-group-NAME` switch sets every member of a group at
once. Precedence: built-in default < profile < group < an individually
given switch, whatever order they appear on the command line.

Deliberately NOT switchable (turning them off yields unreadable or
unimportable output): the Mode 1/2 structural repair, leader entry-map
correction, invalid-subfield-code removal, `unfixable` diversion and its
fallbacks, and the categories owned by --ensure-field / --guarantee-importable
/ --source-system.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass

#: Namespace attribute holding the dests given individually on the command line.
EXPLICIT_ATTR = "_explicit_toggles"
GROUPS_USED_ATTR = "_groups_used"


@dataclass(frozen=True)
class Switch:
    dest: str
    name: str           # positive spelling, without the leading dashes
    default: bool
    scope: str          # "bib", "holdings" or "both"
    categories: tuple[str, ...] = ()   # log categories this switch produces
    aliases: tuple[str, ...] = ()      # legacy option strings, still accepted
    help: str = ""      # only used when the parser has no older definition


def _s(dest, name, default, scope, cats="", aliases="", help=""):
    return Switch(dest, name, default, scope, tuple(cats.split()), tuple(aliases.split()), help)


SWITCHES: tuple[Switch, ...] = (
    # ---- both pipelines -------------------------------------------------
    _s("fix_bad_indicators", "fix-bad-indicators", True, "both", "padded_indicators"),
    _s("fix_mojibake", "fix-mojibake", True, "both", "fixed_mojibake"),
    _s("fix_invalid_leader_bytes", "fix-invalid-leader-bytes", True, "both",
       "leader_byte_defaulted holdings_leader_byte_defaulted"),
    _s("fix_record_encoding", "fix-record-encoding", True, "bib", "relabelled_utf8_record"),
    _s("check_dangling_marc8_accent", "check-dangling-marc8-accent", True, "bib",
       "dropped_dangling_marc8_accent"),
    _s("check_authority_records", "check-authority-records", True, "bib", "authority_record_not_repaired"),
    _s("strip_control_chars", "remove-control-chars", True, "both", "stripped_control_chars",
       "--strip-control-chars --no-strip-control-chars"),
    _s("normalize_subfield_9", "normalize-subfield-9", False, "both", "normalized_subfield_9_to_0",
       help="DEPRECATED, off by default -- replaced by --remove-subfield-9-authority-id. Rewrite every "
       "$9 to $0 (a legacy cleanup convention). Tested against FOLIO bugfest: it turns local "
       "keys into meaningless $0 values (and would turn a FOLIO authority-link UUID in $9 into "
       "a $0), and $9 loads fine as written in every field FOLIO does not map to an authority "
       "id. Kept only so an old command line keeps working. Header + count in the log, never "
       "listed per record"),
    _s("remove_subfield_9_authority_id", "remove-subfield-9-authority-id", True, "bib",
       "removed_subfield_9_authority_id",
       help="remove every $9 from a field FOLIO maps $9 to an authority id (1XX, 240, 246, 247, "
       "6XX, 7XX, 8XX). FOLIO needs a UUID there and writes its own when a heading is linked, so "
       "an incoming $9 is either local data (a non-UUID rejects the whole record in e.g. a 246) "
       "or a stale UUID pointing at nothing. $9 in any other field is not touched by this "
       "check. Turn it OFF if your own ETL deliberately writes FOLIO authority UUIDs into $9 "
       "and runs this tool as a step. Counted per tag in the log, with every removed value in a "
       "side file"),
    _s("normalize_smart_characters", "normalize-smart-characters", True, "both",
       "normalized_smart_characters"),
    _s("fix_misplaced_subfield_codes", "fix-misplaced-subfield-codes", True, "both",
       "fixed_misplaced_subfield_code"),
    _s("strip_empty_fields", "remove-empty-fields", True, "both", "",
       "--no-strip-empty-fields"),
    _s("remove_null_identifiers", "remove-null-identifiers", True, "both",
       "removed_null_identifier",
       help="remove a subfield that has no data at all (e.g. a bare $8, or an empty $a), "
       "in any position in the field"),
    _s("strip_missing_required_a", "remove-fields-missing-required-a", True, "both",
       "field_removed_because_missing_a removed_7xx_missing_a "
       "missing_required_a_flagged removed_unusable_1xx_a",
       "--no-strip-missing-required-a"),
    _s("remove_1xx_without_name", "remove-1xx-without-name", True, "bib",
       "removed_1xx_without_name",
       help="remove a 100/110/111 with no usable name text (no $a, or a blank/punctuation-only "
       "one, and no name-bearing subfield). FOLIO Trillium rejects the whole record over it; "
       "Sunflower quietly drops the field"),
    _s("fix_invalid_tags", "fix-invalid-tags", True, "both", "invalid_tag"),
    _s("fix_misaligned_008", "fix-misaligned-008", True, "bib",
       "fixed_misaligned_008"),
    _s("fix_008_length", "fix-008-length", True, "both",
       "fixed_008_length truncated_008"),
    _s("add_default_008", "add-default-008", True, "both",
       "added_default_008",
       help="add a blank placeholder 008 to a record that has none"),
    _s("add_008_date_from_773", "add-008-date-from-773", False, "bib",
       "added_default_008",
       help="for a record with no 008, build one with the date taken from 773 $d (only when "
       "it gives exactly one year); other bytes stay the placeholder. Off: such a record gets "
       "the plain placeholder 008"),
    _s("collapse_oversized_field_escapes", "collapse-oversized-field-escapes", True, "both",
       "collapsed_oversized_field_escapes",
       help="shrink a field over 9999 bytes by merging redundant MARC-8 escapes. Off: the "
       "field is truncated instead (if --truncate-oversized-field is on)"),
    _s("truncate_oversized_field", "truncate-oversized-field", True, "both",
       "truncated_oversized_field",
       help="truncate a field still over 9999 bytes at a subfield boundary. Off: such a "
       "record cannot be written and is diverted to the _error file"),
    _s("trim_oversized_record", "trim-oversized-record", True, "both", "trimmed_oversized_record"),
    _s("check_duplicate_identifiers", "check-duplicate-identifiers", True, "both",
       "duplicate_identifier item_carrier_records",
       help="flag records that share an identifier within the file"),
    # ---- bib only -------------------------------------------------------
    _s("normalize_sierra_bib_number", "normalize-sierra-bib-number", True, "bib",
       help="display only: on a --source-system sierra run, show each bib's 907 $a in reports "
       "as .b + 7 digits + check digit (adds a missing .b and a missing check digit; the "
       "record itself is never changed)"),
    _s("transcode_marc8", "transcode-marc8", True, "bib",
       "transcoded_marc8 transcode_marc8_failed removed_untranscodable_subfield "
       "recovered_untranscodable_subfield"),
    _s("fix_marc8_diacritic_escapes", "fix-marc8-diacritic-escapes", True, "bib",
       "fixed_marc8_diacritic"),
    _s("marc8_corpus_lookup", "marc8-corpus-lookup", True, "bib"),
    _s("fix_misread_marc8_accents", "fix-misread-marc8-accents", True, "bib",
       "fixed_misread_marc8_accent",
       help="UTF-8 files: read a MARC-8 accent byte that was mistaken for a Latin-1 letter "
       "('Jos' + a-circumflex + 'e' for Jose) back as the accent, only when this same file spells "
       "the converted word correctly at least once; costs one extra read of the input"),
    _s("fix_marc8_marker_accents", "fix-marc8-marker-accents", True, "bib",
       "restored_marc8_marker_accent",
       help="restore an accent lost behind the superscript-plus marker (ESC p + ESC s) only when "
       "this same file spells the word correctly elsewhere; costs one extra read of the input"),
    _s("remap_999_to_945", "remap-999-to-945", False, "bib", "remapped_999_to_945"),
    _s("move_999_to_949", "move-999-to-949", True, "bib", "moved_999_to_949"),
    _s("add_002_from_001", "add-002-from-001", True, "bib",
       "added_002_from_001 removed_existing_002",
       help="--source-system sirsi only: give every record a 002 copied from its 001 (the "
       "letter dropped from a b/c/i/o/v + 8 digit id); any existing 002 is removed"),
    _s("merge_duplicate_040", "merge-duplicate-040", True, "bib",
       "merged_duplicate_040 merged_duplicate_040_dropped_data"),
    _s("move_duplicate_100_to_700", "move-duplicate-100-to-700", True, "bib",
       "moved_duplicate_to_added_entry moved_duplicate_dropped_subfield"),
    _s("move_duplicate_240_to_730", "move-duplicate-240-to-730", True, "bib",
       "moved_duplicate_to_added_entry moved_duplicate_dropped_subfield"),
    _s("move_duplicate_245_to_246", "move-duplicate-245-to-246", True, "bib",
       "moved_duplicate_to_added_entry moved_duplicate_dropped_subfield"),
    _s("recode_misfiled_duplicate_245", "recode-misfiled-duplicate-245", True, "bib",
       "moved_duplicate_to_added_entry moved_duplicate_dropped_subfield"),
    _s("recode_title_only_7xx", "recode-title-only-7xx", True, "bib",
       "recoded_title_only_7xx_to_730"),
    _s("recode_6xx_b_to_a", "recode-6xx-b-to-a", True, "bib", "recoded_6xx_b_to_a"),
    _s("recode_miscoded_subfields", "recode-miscoded-subfields", True, "bib",
       "recovered_miscoded_subfield",
       help="recover a subfield with an invalid or missing code (uppercase code, doubled $, "
       "lost code, 999 volume) or a 130/240/650/651/655 with no $a by guessing the "
       "intended code, instead of removing the content. Off: such content is removed"),
    _s("strip_duplicate_non_repeatable_fields", "remove-duplicate-non-repeatable-fields", True,
       "bib", "removed_non_repeatable_duplicate", "--no-strip-duplicate-non-repeatable-fields"),
    _s("remove_010_whitespace_a", "remove-010-whitespace-a", True, "bib",
       "removed_010_whitespace_a",
       help="remove an 010 $a made up entirely of whitespace"),
    _s("remove_identifier_whitespace_a", "remove-identifier-whitespace-a", True, "bib",
       "removed_identifier_whitespace_a removed_035_whitespace_a",
       help="remove a $a made up entirely of whitespace from an 019, 020, 022, 024, 028, 035 "
       "or 074 (FOLIO rejects the whole record over it for all but 035, which loads)"),
    _s("remove_whitespace_only_subfields", "remove-whitespace-only-subfields", True, "bib",
       "removed_whitespace_only_subfield punctuation_only_subfield",
       help="remove any subfield made up entirely of whitespace, on any field, and report "
       "(without changing) any made up only of punctuation"),
    _s("merge_duplicate_010", "merge-duplicate-010", True, "bib", "deduped_010_lccn",
       help="merge a record's several 010s (or several $a in one 010) into exactly one"),
    _s("check_880_missing_6", "check-880-missing-6", True, "bib", "flagged_880_missing_6",
       help="flag (do not remove) an 880 with no $6 (its only required subfield)"),
    _s("add_default_245", "add-default-245", True, "bib",
       "added_default_245 added_245_a_to_existing_245"),
    _s("fix_856_missing_u", "fix-856-missing-u", True, "bib", "bib_856_missing_u",
       help="recode an unambiguous 856 $a/$z URL to $u, and flag the rest (an 856 with no $u)"),
    _s("reattach_orphaned_fields", "reattach-orphaned-fields", True, "bib",
       "reattached_orphaned_field"),
    _s("fix_invalid_bibliographic_level", "fix-invalid-bibliographic-level", True, "bib",
       "invalid_bibliographic_level",
       help="default an invalid bibliographic level (leader byte 07) to 'm'"),
    _s("check_008_language", "check-008-language", True, "bib", "invalid_008_language_code"),
    _s("split_041_language_codes", "split-041-language-codes", True, "bib",
       "split_041_language_codes"),
    _s("fix_language_code_case", "fix-language-code-case", True, "bib", "fixed_language_code_case"),
    _s("check_041_area_code", "check-041-area-code", True, "bib", "area_code_in_041"),
    _s("check_041_language", "check-041-language", True, "bib", "invalid_041_language_code"),
    _s("check_isbn_issn_checksum", "check-isbn-issn-checksum", False, "bib",
       "invalid_isbn_issn_checksum"),
    _s("check_dangling_880_links", "check-dangling-880-links", False, "bib", "dangling_880_link"),
    _s("check_non_standard_fields", "check-non-standard-fields", True, "bib",
       "non_standard_marc_fields"),
    _s("check_unmapped_fields", "check-unmapped-fields", True, "bib", "unmapped_marc_fields",
       help="list the field tags FOLIO's default MARC-to-instance mapping does not map "
       "(information only)"),
    _s("check_suspect_marc8_escape", "check-suspect-marc8-escape", True, "bib",
       "suspect_marc8_escape",
       help="flag a suspect (probably miskeyed) MARC-8 escape sequence"),
    _s("check_deleted_records", "check-deleted-records", True, "both", "deleted_record",
       help="count records whose leader byte 05 is 'd' (deleted); information only"),
    _s("remove_deleted_records", "remove-deleted-records", False, "both", "deleted_record",
       help="remove records whose leader byte 05 is 'd' from the repaired file, copying each "
       "unchanged to a separate _deleted file first (asked interactively when not given)"),
    _s("check_doubled_proxy_url", "check-doubled-proxy-url", True, "bib", "doubled_proxy_url",
       help="flag a URL with a doubled proxy prefix"),
    _s("check_suspect_hex_encoded_marc8", "check-suspect-hex-encoded-marc8", True, "bib",
       "suspect_hex_encoded_marc8",
       help="flag runs of {xxxxxx} hex-encoded MARC-8 text"),
    _s("check_invalid_indicator_values", "check-invalid-indicator-values", True, "bib",
       "invalid_indicator_value",
       help="flag an indicator that is present but is not a digit or blank"),
    _s("allow_oversized_sentinel", "allow-oversized-sentinel", False, "bib"),
    # ---- holdings only --------------------------------------------------
    _s("recode_852_b_to_i", "recode-852-b-to-i", True, "holdings", "recoded_852_b_to_i",
       help="recode the second 852 $b (after $h, no $i yet) as $i"),
    _s("remove_extra_852_b", "remove-extra-852-b", True, "holdings", "removed_extra_852_b",
       help="remove the extra 852 $b when an 852 has more than one"),
    _s("remove_duplicate_852_nr_subfields", "remove-duplicate-852-nr-subfields", True,
       "holdings", "holdings_852_duplicate_nr_subfield",
       help="remove repeats of an 852 subfield the MARC spec defines as Not Repeatable"),
    _s("move_extra_852_c_to_z", "move-extra-852-c-to-z", True, "holdings",
       "moved_extra_852_c_to_z",
       help="move every 852 $c after the first to a $z public note (only one $c is read "
       "as the location)"),
    _s("fix_852_b_suspect_content", "fix-852-b-suspect-content", True, "holdings",
       "holdings_852_b_suspect_content",
       help="replace a purely numeric (or '#'-flattened) 852 $b with a placeholder"),
    _s("remove_bad_call_number", "remove-bad-call-number", True, "holdings",
       "removed_bad_call_number",
       help="remove an 852 $h that is empty or punctuation-only"),
    _s("check_missing_call_number", "check-missing-call-number", True, "holdings",
       "missing_call_number", help="flag an 852 with no $h"),
    _s("add_missing_852_location", "add-missing-852-location", True, "holdings",
       "added_missing_852_location",
       help="add a placeholder location (Migration) to an 852 with no usable $a, $b or $c; "
       "add a whole 852 to a record with none, or one location 852 to a record whose "
       "several 852s have none"),
    _s("fix_missing_852c", "add-missing-852c", True, "holdings", "added_missing_852c",
       "--no-fix-missing-852c"),
    _s("remove_empty_852_subfields", "remove-empty-852-subfields", True, "holdings",
       "removed_empty_852_subfield",
       help="remove an 852 subfield with no data at all"),
    _s("split_multiple_852", "split-multiple-852", True, "holdings",
       "split_holdings_multiple_852 incomplete_852 merged_note_only_852",
       help="split a record with several 852s into one record per usable 852 (a note-only "
       "852 is merged into a location 852, logged as merged_note_only_852; any other 852 "
       "with no $b/$c is dropped, logged as incomplete_852)"),
    _s("split_multiple_004", "split-multiple-004", True, "holdings", "holdings_multiple_004",
       help="write each additional 004 as its own record in the _additional004s file"),
    _s("check_853_missing_8", "check-853-missing-8", True, "holdings", "holdings_853_missing_8",
       help="flag an 853 with no $8"),
    _s("fix_holdings_856_missing_u", "fix-holdings-856-missing-u", True, "holdings",
       "holdings_856_missing_u", "--check-holdings-856-missing-u --no-check-holdings-856-missing-u",
       help="recode an unambiguous 856 URL (in any subfield) to $u, and flag the rest (an 856 "
       "with no $u)"),
    _s("check_merged_checkin_records", "check-merged-checkin-records", True, "holdings",
       "merged_bib_holdings_record",
       help="flag a holdings record that also holds a bib description (245) and several 008s "
       "(a bib and a check-in record merged into one), and offer to run split_merged_checkins"),
    _s("remove_non_holdings_008", "remove-non-holdings-008", True, "holdings",
       "removed_non_holdings_008",
       help="when a holdings record has several 008s and exactly one has a holdings layout, "
       "remove the others (a bib 008 copied in)"),
    _s("transcode_holdings_marc8", "transcode-holdings-marc8", True, "holdings",
       "transcoded_marc8 transcode_marc8_failed removed_untranscodable_subfield",
       help="convert MARC-8 to UTF-8 in a holdings record that contains an ESC (0x1B) byte"),
    _s("check_holdings_escape_sequences", "check-holdings-escape-sequences", True, "holdings",
       "holdings_escape_sequence", help="flag a record containing an ESC (0x1B) byte"),
    _s("check_holdings_missing_004", "check-holdings-missing-004", True, "holdings",
       "holdings_missing_004", help="flag a holdings record with no 004"),
)

BY_DEST = {sw.dest: sw for sw in SWITCHES}

_CHECKS = tuple(sw.dest for sw in SWITCHES if sw.name.startswith("check-"))

#: group name -> member dests
GROUPS: dict[str, tuple[str, ...]] = {
    "duplicate-fields": (
        "merge_duplicate_040", "move_duplicate_100_to_700", "move_duplicate_240_to_730",
        "move_duplicate_245_to_246", "recode_misfiled_duplicate_245",
        "strip_duplicate_non_repeatable_fields", "merge_duplicate_010",
        "remove_non_holdings_008",
    ),
    "marc8-encoding": (
        "transcode_marc8", "fix_marc8_diacritic_escapes", "marc8_corpus_lookup", "fix_mojibake",
        "fix_record_encoding", "check_dangling_marc8_accent", "fix_marc8_marker_accents",
        "fix_misread_marc8_accents", "transcode_holdings_marc8",
    ),
    "normalization": (
        "normalize_smart_characters", "strip_control_chars",
        "fix_bad_indicators",
        "fix_008_length", "fix_invalid_leader_bytes", "fix_misaligned_008",
        "fix_language_code_case", "split_041_language_codes",
    ),
    "structural-salvage": (
        "reattach_orphaned_fields", "fix_invalid_tags", "fix_misplaced_subfield_codes",
        "strip_empty_fields", "remove_null_identifiers",
        "remove_whitespace_only_subfields",
    ),
    "placeholders": (
        "add_default_245", "add_default_008", "add_missing_852_location", "fix_missing_852c",
    ),
    "heading-cleanup": (
        "recode_title_only_7xx", "recode_6xx_b_to_a", "recode_miscoded_subfields",
        "strip_missing_required_a", "remove_1xx_without_name",
        "remove_subfield_9_authority_id", "check_880_missing_6",
    ),
    "oversized": (
        "collapse_oversized_field_escapes", "truncate_oversized_field", "trim_oversized_record",
    ),
    "holdings-852": (
        "recode_852_b_to_i", "remove_extra_852_b", "remove_duplicate_852_nr_subfields",
        "fix_852_b_suspect_content", "remove_bad_call_number", "remove_empty_852_subfields",
        "move_extra_852_c_to_z",
    ),
    "holdings-record-splitting": ("split_multiple_852", "split_multiple_004"),
    "detect-only": _CHECKS,
}


def group_dest(name: str) -> str:
    return "group_" + name.replace("-", "_")


GROUP_DESTS = frozenset(group_dest(g) for g in GROUPS)


def option_strings(sw: Switch) -> list[str]:
    return [f"--{sw.name}", f"--no-{sw.name}", *sw.aliases]


def _mark_explicit(namespace: argparse.Namespace, dest: str) -> None:
    explicit = getattr(namespace, EXPLICIT_ATTR, None)
    if explicit is None:
        explicit = set()
        setattr(namespace, EXPLICIT_ATTR, explicit)
    explicit.add(dest)


class ToggleAction(argparse.Action):
    """`--X` sets True, any `--no-X` spelling (including legacy aliases) sets False."""

    def __init__(self, option_strings, dest, default=None, required=False, help=None):
        super().__init__(option_strings, dest, nargs=0, default=default,
                         required=required, help=help)

    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, self.dest, not option_string.startswith("--no-"))
        _mark_explicit(namespace, self.dest)


class GroupAction(argparse.Action):
    """`--group-X` / `--no-group-X`: set every member that wasn't given individually."""

    def __init__(self, option_strings, dest, members=(), default=argparse.SUPPRESS, help=None):
        super().__init__(option_strings, dest, nargs=0, default=default, help=help)
        self.members = tuple(members)

    def __call__(self, parser, namespace, values, option_string=None):
        value = not option_string.startswith("--no-")
        explicit = getattr(namespace, EXPLICIT_ATTR, None) or set()
        for dest in self.members:
            if dest not in explicit:
                setattr(namespace, dest, value)
        used = getattr(namespace, GROUPS_USED_ATTR, None)
        if used is None:
            used = []
            setattr(namespace, GROUPS_USED_ATTR, used)
        used.append((option_string, self.members))


def add_switch_arguments(parser: argparse.ArgumentParser) -> None:
    """Make every registered switch a ToggleAction (converting an older store_true /
    store_false / BooleanOptionalAction definition in place, keeping its help text and
    position), and add the group switches."""
    existing = {a.dest: a for a in parser._actions if a.option_strings}
    for sw in SWITCHES:
        strings = option_strings(sw)
        action = existing.get(sw.dest)
        if action is None:
            parser.add_argument(
                *strings, dest=sw.dest, action=ToggleAction, default=sw.default,
                help=f"({sw.scope}; default {'on' if sw.default else 'off'}) {sw.help}".strip(),
            )
            continue
        for old in action.option_strings:
            parser._option_string_actions.pop(old, None)
        action.__class__ = ToggleAction
        action.option_strings = strings
        action.nargs = 0
        action.default = sw.default
        for s in strings:
            parser._option_string_actions[s] = action
    for name, members in GROUPS.items():
        names = ", ".join(BY_DEST[d].name for d in members)
        parser.add_argument(
            f"--group-{name}", f"--no-group-{name}", dest=group_dest(name),
            action=GroupAction, members=members,
            help=f"turn on / off every one of: {names} (a switch given individually wins)",
        )


def switch_values(args: argparse.Namespace) -> dict[str, bool]:
    """dest -> bool for every registered switch, from the final parsed arguments."""
    return {sw.dest: bool(getattr(args, sw.dest, sw.default)) for sw in SWITCHES}


def inactive_categories(values: dict[str, bool], pipeline: str) -> set[str]:
    """Log categories whose every producing switch (in this pipeline) is off -- these get
    no log header, since the check never ran."""
    produced: dict[str, list[bool]] = {}
    for sw in SWITCHES:
        if sw.scope in ("both", pipeline):
            for cat in sw.categories:
                produced.setdefault(cat, []).append(values.get(sw.dest, sw.default))
    return {cat for cat, states in produced.items() if not any(states)}


def describe_switches(parser: argparse.ArgumentParser, args: argparse.Namespace,
                      pipeline: str) -> list[str]:
    """Run-header lines saying which checks were switched away from their defaults, and by
    what (command line, group, or profile), plus the log sections that therefore have no
    header because their check never ran."""
    explicit = getattr(args, EXPLICIT_ATTR, None) or set()
    groups = getattr(args, GROUPS_USED_ATTR, None) or []
    in_group = {d for _, members in groups for d in members}
    values = switch_values(args)
    parts = [opt for opt, _ in groups]
    for sw in SWITCHES:
        if sw.scope not in ("both", pipeline) or values[sw.dest] == sw.default:
            continue
        flag = f"--{sw.name}" if values[sw.dest] else f"--no-{sw.name}"
        if sw.dest in explicit:
            parts.append(flag)
        elif sw.dest not in in_group:
            parts.append(f"{flag} (profile)")
    lines = [
        "Source system: " + (getattr(args, "source_system", None) or "NOT SET"),
        "Switches: " + (", ".join(parts) if parts else "all defaults"),
    ]
    off = sorted(inactive_categories(values, pipeline))
    if off:
        lines.append("Checks switched off (no section in this log): " + ", ".join(off))
    return lines
