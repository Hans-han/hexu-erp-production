#!/bin/zsh
set -eu
umask 077
cd "${0:A:h}/.."
folder="$PWD/data/jky-private/bin"
[[ -d "$folder" && ! -L data && ! -L data/jky-private && ! -L "$folder" ]] || exit 1
stage=$(/usr/bin/mktemp -d "$folder/.build.XXXXXX")
trap '/bin/rm -rf "$stage"' EXIT
mkdir -p "$stage/JackyunLink.app/Contents/MacOS"
cat > "$stage/JackyunLink.app/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>CFBundleDisplayName</key><string>禾序 ERP · 吉客云连接</string>
<key>CFBundleIdentifier</key><string>com.hexu.erp.jackyun.readonly</string>
<key>CFBundleExecutable</key><string>JackyunLink</string>
<key>CFBundleName</key><string>JackyunLink</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleVersion</key><string>1</string>
<key>LSUIElement</key><true/>
</dict></plist>
PLIST
/usr/bin/swiftc -module-cache-path "$stage/cache" qa/JackyunLink.swift -o "$stage/JackyunLink.app/Contents/MacOS/JackyunLink"
/usr/bin/codesign --force --sign - "$stage/JackyunLink.app"
/usr/bin/codesign --verify --strict "$stage/JackyunLink.app"
if [[ "${1:-}" == "--check" ]]; then exit 0; fi
if [[ -e "$folder/JackyunLink.app" ]]; then
  [[ ! -L "$folder/JackyunLink.app" && -d "$folder/JackyunLink.app" ]] || exit 1
  mv "$folder/JackyunLink.app" "$stage/old.app"
fi
mv "$stage/JackyunLink.app" "$folder/JackyunLink.app"
