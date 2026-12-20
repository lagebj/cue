"""Rewrite a zip so that the same content always gives the same bytes: entries sorted by name, fixed timestamp,
no extra fields, no platform attributes. Used by android/build.sh so the unsigned APK is reproducible."""
import sys
import zipfile

FIXED = (1980, 1, 1, 0, 0, 0)


def main(src: str, dst: str) -> None:
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, 'w') as zout:
        for name in sorted(zin.namelist()):
            if name.endswith('/'):
                continue
            info = zipfile.ZipInfo(name, FIXED)
            info.compress_type = zipfile.ZIP_STORED if name == 'resources.arsc' else zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            info.create_system = 3
            zout.writestr(info, zin.read(name))


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
