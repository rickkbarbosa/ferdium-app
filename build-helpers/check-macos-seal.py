#!/usr/bin/env python3
"""Confere o selo de assinatura de codigo de um bundle .app.

Cada arquivo listado em Contents/_CodeSignature/CodeResources precisa bater com o hash
do arquivo no disco. Se algo divergir, o macOS recusa o app com
"<App> is damaged and can't be opened" — selo invalido, nao apenas falta de notarizacao.

Consequencia pratica: NUNCA escrever no app.asar (nem reindexar) depois de assinar.
Ordem correta: corrigir indice -> assinar -> conferir selo -> empacotar DMG.

uso: check-macos-seal.py <caminho/Ferdium.app>
"""
import base64
import hashlib
import os
import plistlib
import sys


def main():
    app = sys.argv[1].rstrip("/")
    res = os.path.join(app, "Contents", "_CodeSignature", "CodeResources")
    if not os.path.exists(res):
        sys.exit("sem _CodeSignature/CodeResources (bundle nao assinado)")
    with open(res, "rb") as f:
        data = plistlib.load(f)
    files2 = data.get("files2") or {}
    checked = ok = 0
    bad = []
    for rel, spec in files2.items():
        if not isinstance(spec, dict):
            continue
        path = os.path.join(app, "Contents", rel)
        if os.path.isdir(path):
            continue  # bundles aninhados entram como regra, nao como hash
        if not os.path.exists(path):
            bad.append((rel, "listado no selo mas ausente no disco"))
            continue
        with open(path, "rb") as f:
            blob = f.read()
        checked += 1
        h256 = base64.b64encode(hashlib.sha256(blob).digest()).decode()
        h1 = base64.b64encode(hashlib.sha1(blob).digest()).decode()
        exp256 = spec.get("hash2") or spec.get("hash2-sha256")
        exp1 = spec.get("hash")
        # plist binario entrega <data> como bytes; normalizar para base64 str
        if isinstance(exp256, bytes):
            exp256 = base64.b64encode(exp256).decode()
        if isinstance(exp1, bytes):
            exp1 = base64.b64encode(exp1).decode()
        if exp256 is not None:
            if h256 == exp256:
                ok += 1
            else:
                bad.append((rel, "sha256 do selo NAO bate com o arquivo"))
        elif exp1 is not None:
            if h1 == exp1:
                ok += 1
            else:
                bad.append((rel, "sha1 do selo NAO bate com o arquivo"))
        else:
            ok += 1

    asar = os.path.join(app, "Contents", "Resources", "app.asar")
    if os.path.exists(asar):
        with open(asar, "rb") as f:
            blob = f.read()
        print(
            f"app.asar: {hashlib.sha256(blob).hexdigest()[:16]}… ({len(blob)} bytes)"
        )

    print(f"arquivos com hash no selo: {checked} | batendo: {ok} | divergentes: {len(bad)}")
    for rel, why in bad:
        print(f"  SELO INVALIDO: {rel} -> {why}")
    if bad:
        sys.exit(1)
    print("SELO OK")


if __name__ == "__main__":
    main()
