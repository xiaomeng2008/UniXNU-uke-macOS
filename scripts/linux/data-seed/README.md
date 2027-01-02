# Linux macOS APFS Data Seed builder

`uke-data-seed` creates the macOS 27.3 Data seed APFS container on Linux from a
decrypted IPSW OS raw image, with no `hdiutil`/`diskutil`/`ditto` dependency.

It reads `/System/Library/Templates/Data` from the OS image and applies the same
transform as UniXNU's `make-macos-data-seed.py`:

- keep real files under `private/`, `Users/`, `Library/Preferences/` and
  `Library/Keychains/` (including compressed `decmpfs` files and xattrs);
- turn every other regular file and the four `READONLY` directories into
  symlinks to `/System/Library/Templates/Data/...`;
- preserve owners, modes, BSD flags, `com.apple.rootless` xattrs and symlink
  targets as the macOS seed does, and drop empty rootless xattrs and symlink
  flags like macOS `ditto`;
- create a case-insensitive APFS volume named `Data` with the requested volume
  UUID and size (`--gib`).

## Dependencies

- `apfs-writer` pinned at `coleleavitt/apfs-writer`
  `ff803b86ad5971e9f25350ed42149a46e2ed7b4c`;
  `apfs-writer.patch` adds arbitrary embedded xattrs, BSD flags and the
  case-insensitive volume flag/name hash.
- Rust (tested with 1.98.0).

The workflow builds it as a sibling checkout `../apfs-writer` next to this crate.
