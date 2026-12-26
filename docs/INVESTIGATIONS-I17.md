# I17 evidence note: portable archive container (software)

Investigation I17, **software part**, run 2026-12-26 for milestone V4.1 (ADR 0031). Class: software. Environment: Debian 13 devcontainer, aarch64, Python 3.13.5 (standard library only), overlay filesystem, unprivileged user. Nothing was installed. Prototype: `tests/prototypes/i17_archive.py`; reproducible assertions: `tests/test_investigations_v4.py`; the large-file measurement: `python3 -m tests.prototypes.i17_archive`. The recommendation became [ADR 0037](adr/0037-portable-directory-archive.md), **Accepted by the owner on 2026-12-26** (architecture only; the exact manifest schema is a V4.3 detail); **nothing writes a real archive yet** (V4.3).

**Not covered, still NOT RUN:** real FAT32, exFAT, NTFS and ext4 media, USB removal during export, a clean-instance restore and Windows or macOS accessibility on real systems (A42, A46). `TargetRules` simulates FAT32's file-size, name and entry limits; a simulation is not removable-media evidence. The 4.5 GiB measurement used a sparse file (zeros) on the devcontainer filesystem, so its timing says nothing about a USB stick.

## Question

Which portable archive container and serialization support multi-gigabyte assets, FAT32/exFAT/NTFS/ext4 limits, integrity checks, interrupted-write detection, version compatibility and export without a large local temporary copy?

## Candidates

| Candidate | Verdict |
|---|---|
| **Directory with `manifest.json`, content-addressed chunk files and a completion marker (the working direction)** | **recommended (ADR 0037, Accepted 2026-12-26)** |
| One tar or zip file | rejected: FAT32 cannot hold a file of 4 GiB or more, whole-file passes for verification, an interrupted streaming write looks like a backup, one song cannot be checked alone |
| Split volumes | rejected: no per-asset verification or deduplication; a lost volume invalidates the rest |
| SQLite or another binary container with audio inside | rejected: file-size limit, binary format, not inspectable |
| Disk image | rejected: privileged mount |
| Plain recursive copy | rejected (ADR 0031): no integrity, closure or receipts |

## Evidence

| Concern | Result (prototype, simulated target) |
|---|---|
| Multi-gigabyte asset on FAT32 limits | a 4,831,838,208-byte (4.5 GiB) asset was written as five chunks of at most 1 GiB under `max_file = 2^32 - 1`; export plus read-back verification took 10.8 s; **memory growth 0.1 MB** (streamed in 1 MiB blocks); verification clean. The same asset as one file was refused with `EFBIG` and only `<name>.partial` remained |
| No large local temporary copy | the export reads each source once and writes only to the target; a test compares the local file sets before and after |
| Interruption (every export boundary), target full, target removed | final name never exists; the visibly incomplete `.partial` remains; sources are byte-identical afterwards |
| Read-back verification | every chunk and whole asset is re-read from the target before the completion marker exists |
| Corrupt local source | refused with `SOURCE_CORRUPT` before completion |
| Adversarial corpus | truncated chunk (`CHUNK_SIZE`), flipped bit (`CHUNK_DIGEST`), missing chunk (`CHUNK_MISSING`), missing marker (`INCOMPLETE`), tampered manifest (`MARKER_MISMATCH`), symbolic link and FIFO (`UNSAFE_ENTRY`), extra file (`UNEXPECTED_ENTRY`), traversal, absolute, uppercase and `..` digests in the manifest (`MANIFEST_INVALID`), newer version (`UNSUPPORTED_VERSION`), malformed and oversized manifest, a symbolic-link root |
| Restore | refuses a damaged archive before writing anything; deduplicates by digest; never overwrites a newer local revision (restored as a copy); leaves no staging |
| Preserved semantics | a synthetic structure round-trips: cue order, Bus A and Bus B, offsets, loop region, release and stop behaviour, pinned gain, and, for the full profile, the instrument identity and version and the session relationship |
| Cross-platform names | names are lowercase hexadecimal plus a five-digit index, so there are no case collisions, reserved Windows names or trailing dots; the path is about 80 characters; 256 fan-out directories keep each far below the FAT32 limit of 65,534 entries |

## Findings by topic

- **FAT32 file size:** the only hard limit that forces a design choice; chunking at 1 GiB satisfies it everywhere and keeps verification and retry units small. exFAT, NTFS and ext4 impose no constraint at that size.
- **Streaming and temporary space:** a directory archive can be written chunk by chunk from the source; a tar or zip is also streamable but cannot be verified piecewise.
- **Interrupted exports:** the `.partial` name plus a marker written last, plus the rename, give three independent signals; a receipt is recorded only after the rename (ADR 0031).
- **Dependency closure and version compatibility:** the manifest lists every asset; restore checks the closure before staging; the integer format and the "newer is refused, older is restored" rule are the same as ADR 0031 and ADR 0036.
- **Untrusted paths and metadata:** the strongest property of the design is that no name from the archive is ever used as a path.

## Recommendation

The directory archive of ADR 0037 (Accepted). The 1 GiB chunk size is recorded in the manifest, so it is changeable without a format change; resumable export and the final manifest schema are V4.3 details.

## Limits of this evidence

Sparse zero data, devcontainer filesystem, page-cached read-back (a real stick may serve different bytes than were written; the read-back here would catch that on real media but was not exercised on any), no exFAT or NTFS or ext4 semantics beyond the simulated rules, and no Windows or macOS.
