#!/usr/bin/env bash
# Build do app macOS arm64 + DMG a partir do Linux, com o binding nativo do sqlite3
# no caminho exato que o @mapbox/node-pre-gyp procura no Darwin ({libc} = unknown)
# E indexado pelo proprio electron-builder.
#
# Armadilhas que este script resolve:
#   1. O shim de asar do Electron so enxerga o que esta no INDICE do app.asar: copiar o
#      prebuilt para app.asar.unpacked depois do pack nao serve.
#   2. NAO reescrever o header do app.asar depois do pack. O header do electron-builder
#      e canonico (pickle proprio + eventual asar integrity do fuse). Reescrever a mao
#      quebra esse formato e o Electron aborta no bootstrap (SIGTRAP, "crash" no mac).
#      Por isso este script faz o electron-builder indexar o diretorio certo direto.
#   3. NAO escrever dentro do .app depois de assinar (invalida o selo CodeResources
#      e o macOS recusa como "damaged").
#
# Ordem obrigatoria: pre-pousar binding -> build (npmRebuild off, electron-builder
# indexa o diretorio certo) -> verificar -> assinar -> conferir selo -> DMG -> re-checar.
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
echo "=== pre-pousa o binding no node_modules (electron-builder indexa o diretorio certo)"
DEST="node_modules/sqlite3/lib/binding/$BIN_NAME"
mkdir -p "$DEST"
cp "$CACHE/$BIN_NAME/node_sqlite3.node" "$DEST/node_sqlite3.node"
# remove diretorios darwin com nome errado remanescentes de builds anteriores
for d in node_modules/sqlite3/lib/binding/napi-v6-darwin-*; do
  [ -e "$d" ] || continue
  [ "$(basename "$d")" = "$BIN_NAME" ] && continue
  rm -rf "$d"
  echo "removido do node_modules: $(basename "$d")"
done

# @electron/rebuild roda node-pre-gyp com platform=darwin + libc detectado no host
# (glibc no Linux) e recria o diretorio errado napi-v6-darwin-glibc-arm64, apagando o
# nosso. Desligamos o rebuild: o prebuilt oficial ja esta no lugar certo e nao precisa
# de recompilacao.
rm -rf "$REPO/$OUTDIR"
echo "=== build do app (mac dir arm64, npmRebuild off)"
pnpm build --mac dir --arm64 -c.directories.output="$OUTDIR" -c.npmRebuild=false

# Nada de reescrever o header: so verificar que o electron-builder indexou o caminho
# certo. Se nao indexou, o build FALHA aqui (em vez de tentar remendar o header).
echo "=== verifica indice/binding (portao)"
python3 build-helpers/verify-mac-bundle.py "$APP"

echo "=== assinatura ad-hoc"
rcodesign sign "$APP"

# Nada pode escrever dentro de Ferdium.app a partir daqui.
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
FINAL=/tmp/final-check
rm -rf "$FINAL"; mkdir -p "$FINAL"
cd "$FINAL" && 7z x "$REPO/$OUTDIR/Ferdium-mac-$VERSION-arm64.dmg" >/dev/null
python3 "$REPO/build-helpers/check-macos-seal.py" "$FINAL/Ferdium.app"
python3 "$REPO/build-helpers/verify-mac-bundle.py" "$FINAL/Ferdium.app"

echo "=== resultado"
ls -lh "$REPO/$OUTDIR/Ferdium-mac-$VERSION-arm64.dmg"
