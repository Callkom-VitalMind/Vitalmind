#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
sdk=${ANDROID_SDK_ROOT:-${ANDROID_HOME:-}}
if [[ -z $sdk ]]; then
    echo "Set ANDROID_SDK_ROOT to an SDK with platforms;android-35 and build-tools;35.0.1." >&2
    exit 1
fi
tools="$sdk/build-tools/35.0.1"
platform="$sdk/platforms/android-35/android.jar"
build="$project/build"
keystore="$build/vitalmind-debug.p12"
mkdir -p "$build"
work=$(mktemp -d "$build/work.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work/classes" "$work/generated" "$work/dex"

"$tools/aapt2" compile --dir "$project/res" -o "$work/resources.zip"
"$tools/aapt2" link -I "$platform" --manifest "$project/AndroidManifest.xml" \
    --min-sdk-version 26 --target-sdk-version 35 --java "$work/generated" \
    -o "$work/unsigned.apk" "$work/resources.zip"
mapfile -d "" sources < <(find "$project/src" "$work/generated" -name '*.java' -print0)
javac --release 8 -Xlint:-options -classpath "$platform" -d "$work/classes" "${sources[@]}"
jar cf "$work/classes.jar" -C "$work/classes" .
"$tools/d8" --min-api 26 --lib "$platform" --output "$work/dex" "$work/classes.jar"
(cd "$work/dex" && zip -q "$work/unsigned.apk" classes.dex)
"$tools/zipalign" -f 4 "$work/unsigned.apk" "$work/aligned.apk"

if [[ ! -f $keystore ]]; then
    umask 077
    keytool -genkeypair -noprompt -alias vitalmind-debug -keyalg RSA -keysize 2048 \
        -validity 3650 -storetype PKCS12 -keystore "$keystore" \
        -storepass android -keypass android -dname "CN=VitalMind Development"
fi
"$tools/apksigner" sign --ks "$keystore" --ks-key-alias vitalmind-debug \
    --ks-pass pass:android --key-pass pass:android --out "$work/VitalMindAlerts.apk" "$work/aligned.apk"
"$tools/apksigner" verify "$work/VitalMindAlerts.apk"
mv -- "$work/VitalMindAlerts.apk" "$build/VitalMindAlerts.apk"
echo "$build/VitalMindAlerts.apk"
