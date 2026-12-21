#!/bin/sh
# Build and test the Cue display application. Development only: nothing here runs on the appliance.
#   android/build.sh toolchain   download and verify the pinned inputs into android/.toolchain/
#   android/build.sh test        compile the logic and run the JVM tests (needs the repository root for fixtures)
#   android/build.sh apk         build android/build/cue-display.apk (debug-signed with a local, untracked key)
#   android/build.sh reproduce   build twice and require byte-identical APKs
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/.." && pwd)
TC="$HERE/.toolchain"
OUT=${CUE_ANDROID_OUT:-$HERE/build}
SRC="$HERE/app/src/main"
JAR="$TC/android-5.0.1/android.jar"
D8="$TC/r8-8.13.25.jar"
KEYSTORE="$HERE/.keystore/cue-display-dev.p12"

need() { command -v "$1" >/dev/null 2>&1 || { echo "missing tool: $1 (apt install $2)" >&2; exit 1; }; }

toolchain() {
    mkdir -p "$TC"
    grep -v '^#' "$HERE/toolchain.lock" | while read -r name url sha; do
        [ -n "$name" ] || continue
        if [ ! -f "$TC/$name" ] || [ "$(sha256sum "$TC/$name" | cut -d' ' -f1)" != "$sha" ]; then
            echo "downloading $name"
            curl -fsSL -o "$TC/$name.part" "$url"
            [ "$(sha256sum "$TC/$name.part" | cut -d' ' -f1)" = "$sha" ] || { rm -f "$TC/$name.part"; echo "SHA-256 mismatch for $name" >&2; exit 1; }
            mv "$TC/$name.part" "$TC/$name"
        fi
    done
    [ -f "$JAR" ] || unzip -oq "$TC/android-21_r02.zip" 'android-5.0.1/android.jar' -d "$TC"
    echo "toolchain ready in $TC"
}

check() {
    [ -f "$JAR" ] && [ -f "$D8" ] || { echo "run: android/build.sh toolchain" >&2; exit 1; }
    need javac default-jdk-headless
    need java default-jdk-headless
    need aapt aapt
    need zipalign zipalign
    need apksigner apksigner
    need keytool default-jdk-headless
}

compile() {
    rm -rf "$OUT/classes" "$OUT/dex"
    mkdir -p "$OUT/classes" "$OUT/dex"
    # Java 8 source and class level: D8 desugars to API 21. -Xlint:-options silences the "obsolete release" note.
    javac -Xlint:-options --release 8 -encoding UTF-8 -classpath "$JAR" -d "$OUT/classes" $(find "$SRC/java" -name '*.java' | sort)
}

run_tests() {
    need javac default-jdk-headless
    rm -rf "$OUT/test-classes"
    mkdir -p "$OUT/test-classes"
    # The logic classes do not use Android APIs, so they run on the JVM; MainActivity is excluded (it needs the framework).
    # Classes that need the framework (activities, the device-admin receiver and everything that wraps DevicePolicyManager or SharedPreferences).
    LOGIC=$(find "$SRC/java" -name '*.java' ! -name MainActivity.java ! -name MaintenanceActivity.java ! -name DeviceAdmin.java ! -name AndroidPolicy.java ! -name PrefsStore.java ! -name DedicatedController.java ! -name Home.java ! -name RecoveryReceiver.java | sort)
    javac -Xlint:-options -encoding UTF-8 -d "$OUT/test-classes" $LOGIC $(find "$HERE/app/src/test/java" -name '*.java' | sort)
    java -cp "$OUT/test-classes" local.cue.display.TestMain "$ROOT"
}

apk() {
    check
    compile
    java -cp "$D8" com.android.tools.r8.D8 --release --min-api 21 --lib "$JAR" --output "$OUT/dex" \
        $(find "$OUT/classes" -name '*.class' | sort)
    rm -f "$OUT/base.apk" "$OUT/normalized.apk" "$OUT/aligned.apk"
    aapt package -f -M "$SRC/AndroidManifest.xml" -S "$SRC/res" -A "$SRC/assets" -I "$JAR" -F "$OUT/base.apk" --min-sdk-version 21 --target-sdk-version 21
    ( cd "$OUT/dex" && aapt add -f "$OUT/base.apk" classes.dex >/dev/null )
    python3 "$HERE/tools/normalize_zip.py" "$OUT/base.apk" "$OUT/normalized.apk"
    zipalign -f -p 4 "$OUT/normalized.apk" "$OUT/aligned.apk"
    if [ ! -f "$KEYSTORE" ]; then
        mkdir -p "$(dirname "$KEYSTORE")"
        keytool -genkeypair -keystore "$KEYSTORE" -storetype PKCS12 -storepass cue-display -keypass cue-display -alias cue-display \
            -keyalg RSA -keysize 2048 -validity 9125 -dname "CN=Cue Display (local development key)" >/dev/null 2>&1
        echo "created a local development signing key $KEYSTORE (untracked; installing an APK signed with another key needs an uninstall first)"
    fi
    apksigner sign --ks "$KEYSTORE" --ks-pass pass:cue-display --key-pass pass:cue-display --min-sdk-version 21 \
        --v1-signing-enabled true --v2-signing-enabled false --v3-signing-enabled false --out "$OUT/cue-display.apk" "$OUT/aligned.apk"
    apksigner verify --min-sdk-version 21 "$OUT/cue-display.apk"
    echo "built $OUT/cue-display.apk"
    sha256sum "$OUT/cue-display.apk"
}

case "${1:-}" in
    toolchain) toolchain ;;
    test) run_tests ;;
    apk) apk ;;
    reproduce)
        CUE_ANDROID_OUT="$HERE/build/a" "$0" apk >/dev/null
        CUE_ANDROID_OUT="$HERE/build/b" "$0" apk >/dev/null
        A=$(sha256sum "$HERE/build/a/cue-display.apk" | cut -d' ' -f1)
        B=$(sha256sum "$HERE/build/b/cue-display.apk" | cut -d' ' -f1)
        echo "$A  a"; echo "$B  b"
        [ "$A" = "$B" ] && echo "reproducible: identical" || { echo "NOT reproducible" >&2; exit 1; }
        ;;
    *) sed -n '2,7p' "$0"; exit 2 ;;
esac
