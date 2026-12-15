# ADR 0002: The setlist is the root directory's audio files, ordered by filename

Status: Accepted (M1)

## Context

A setlist must need nothing but copying files to a USB stick, and the same ordering must apply to a local directory (M1), the USB source and the later local cache.

## Decision

One implementation (`cue/setlist.py`) is used for every source.

- Non-recursive; ignore directories, hidden files, symbolic links, non-regular files and unsupported extensions (matched case-insensitively). Never write to or modify the source.
- Order key: files with a prefix of one or more ASCII digits followed by `_` come first, by integer value (any width/padding); then unnumbered files. Ties and unnumbered files sort by `str.casefold()` then the original filename. Code-point comparison, so independent of locale, timestamps and enumeration order.
- Duplicate prefixes are accepted with a warning. The cue position is the index in the resulting order, not the prefix.
- Supported formats are a parameter (`wav`, `flac`, `mp3`); validation (ffprobe + full ffmpeg decode) must pass for every file before a candidate may be activated.

## Alternatives

Alphabetical only with mandatory zero padding (previous requirement text): fragile for `2_` vs `10_`. A manifest/playlist file: violates the copy-files-only goal. Locale collation: not deterministic across machines.

## Consequences

Unicode normalisation differences (NFC/NFD) are not folded; names that differ only that way are separate, deterministically ordered cues. Overrides the earlier "sorted alphabetically" wording in REQUIREMENTS.md.

## Validation

`tests/test_setlist.py`, `tests/test_validate.py`, `features/cue.feature`.
