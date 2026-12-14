#!/usr/bin/env bash
# Build do app macOS arm64 + DMG a partir do Linux, com o binding nativo do sqlite3
# no caminho exato que o @mapbox/node-pre-gyp procura no Darwin ({libc} = unknown)
# E indexado no app.asar.
#
# Por que isso importa: o shim de asar do Electron so enxerga o que esta no indice
# do app.asar. Copiar o prebuilt para app.asar.unpacked depois do pack deixa o
# arquivo invisivel -> require('sqlite3') falha -> AdonisJS nao sobe -> a UI mostra
# "Could not load services and user information" / "Could not load your workspaces".
#
# uso (dentro do container ferdium-build-image, /work = pasta do projeto ferdium):
#   bash ferdium-app/build-helpers/build-mac-arm64.sh
set -euo pipefail

REPO=${REPO:-/work/ferdium-app}
CACHE=${CACHE:-/work/.cache/mac-deps}
OUTDIR=${OUTDIR:-out-mac}
STAGE=${STAGE:-/work/stage-mac}
BIN_NAME=napi-v6-darwin-unknown-arm64
APP="$REPO/$OUTDIR/mac-arm64/Ferdium.app"

export npm_config_engine_strict=false
export ELECTRON_CACHE=/work/.cache/electron
export CSC_IDENTITY_AUTO_DISCOVERY=false
export npm_config_arch=arm64
export npm_config_platform=darwin

VERSION=$(node -p "require('$REPO/package.json').version")
echo "=== versao: $VERSION"

mkdir -p "$CACHE"
if [ ! -f "$CACHE/$BIN_NAME/node_sqlite3.node" ]; then
  echo "=== baixando prebuilt oficial $BIN_NAME (sqlite3 5.1.6)"
  curl -fsSL -o "$CACHE/sq.tgz" \
    "https://github.com/TryGhost/node-sqlite3/releases/download/v5.1.6/$BIN_NAME.tar.gz"
  tar -xzf "$CACHE/sq.tgz" -C "$CACHE"
fi
file "$CACHE/$BIN_NAME/node_sqlite3.node"

cd "$REPO"
echo "=== pre-pousa o binding no node_modules (smartUnpack indexa o diretorio certo)"
DEST="node_modules/sqlite3/lib/binding/$BIN_NAME"
mkdir -p "$DEST"
cp "$CACHE/$BIN_NAME/node_sqlite3.node" "$DEST/node_sqlite3.node"

rm -rf "$REPO/$OUTDIR"
echo "=== build do app (mac dir arm64)"
pnpm build --mac dir --arm64 -c.directories.output="$OUTDIR"

echo "=== corrige/garante o indice do app.asar (ANTES de assinar)"
python3 build-helpers/mac-sqlite-binding.py "$APP" "$CACHE/$BIN_NAME/node_sqlite3.node"
echo "=== verifica bundle (pre-assinatura)"
python3 build-helpers/verify-mac-bundle.py "$APP"

echo "=== assinatura ad-hoc"
rcodesign sign "$APP"

# Daqui para frente NADA pode escrever dentro de Ferdium.app, sob pena de quebrar o selo
# em _CodeSignature/CodeResources (macOS recusa o app como "damaged").
echo "=== confere o selo da assinatura"
python3 build-helpers/check-macos-seal.py "$APP"
echo "=== verifica bundle (pos-assinatura)"
python3 build-helpers/verify-mac-bundle.py "$APP"

echo "=== DMG"
rm -rf "$STAGE"
mkdir -p "$STAGE"
cp -a "$APP" "$STAGE/"
ln -sfn /Applications "$STAGE/Applications"
rm -f "$REPO/$OUTDIR/base.iso" "$REPO/$OUTDIR/Ferdium-mac-$VERSION-arm64.dmg"
genisoimage -quiet -R -D -V Ferdium -o "$REPO/$OUTDIR/base.iso" "$STAGE"
dmg "$REPO/$OUTDIR/base.iso" "$REPO/$OUTDIR/Ferdium-mac-$VERSION-arm64.dmg"
rm -f "$REPO/$OUTDIR/base.iso"

echo "=== confere o DMG final (extrai e valida de novo)"
FINAL=/tmp/final-check  # dentro do container: nao usar o bind mount, que fica lento
rm -rf "$FINAL"; mkdir -p "$FINAL"
cd "$FINAL" && 7z x "$REPO/$OUTDIR/Ferdium-mac-$VERSION-arm64.dmg" >/dev/null
python3 "$REPO/build-helpers/check-macos-seal.py" "$FINAL/Ferdium.app"
python3 "$REPO/build-helpers/verify-mac-bundle.py" "$FINAL/Ferdium.app"

echo "=== resultado"
ls -lh "$REPO/$OUTDIR/Ferdium-mac-$VERSION-arm64.dmg"
