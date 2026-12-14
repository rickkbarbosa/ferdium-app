#!/usr/bin/env python3
"""Alinha o indice do app.asar com o app.asar.unpacked para o binding nativo do sqlite3
no bundle macOS (arm64).

O sqlite3 resolve o binding via @mapbox/node-pre-gyp com o template
    ./lib/binding/napi-v{napi}-{platform}-{libc}-{arch}
e no Darwin {libc} = "unknown"  ->  napi-v6-darwin-unknown-arm64

O electron-builder, ao empacotar, indexa o diretorio que existia no momento do pack
(historicamente napi-v6-darwin-glibc-arm64). Copiar o prebuilt correto depois do pack
sem atualizar o indice deixa o arquivo INVISIVEL: o shim de asar do Electron so enxerga
o que esta no indice, entao existsSync() da false e o require() do sqlite3 explode,
derrubando o servidor interno (AdonisJS) e a UI mostra
"Could not load services and user information".

Este script:
  1. garante o arquivo fisico em app.asar.unpacked no caminho correto;
  2. reescreve o indice do asar apontando para esse caminho (tamanho + sha256 reais);
  3. remove do indice e do disco os diretorios darwin com nome errado;
  4. reescreve o app.asar preservando o payload byte a byte.

Idempotente: rodar duas vezes nao muda nada.
"""

import hashlib
import json
import os
import struct
import sys

CORRECT_DIR = "napi-v6-darwin-unknown-arm64"
BINDING_PARENT = ["node_modules", "sqlite3", "lib", "binding"]


def parse(path):
    with open(path, "rb") as f:
        f.seek(0)
        first = f.read(16)
        _a, header_pickle, _c, _d = struct.unpack("<IIII", first)
        raw = f.read(_c + 8)
        root, _end = json.JSONDecoder().raw_decode(raw.decode("utf-8", errors="replace"))
        return root, 8 + header_pickle


def serialize(root):
    js = json.dumps(root, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    pad = (-len(js)) % 4
    padded = len(js) + pad
    out = bytearray()
    out += struct.pack("<I", 4)
    out += struct.pack("<I", 8 + padded)
    out += struct.pack("<I", 4 + padded)
    out += struct.pack("<I", len(js))
    out += js
    out += b"\x00" * pad
    return bytes(out)


def binding_dir_node(root):
    node = root
    for part in BINDING_PARENT:
        node = node["files"][part]
    return node


def file_entry(full_path):
    data = open(full_path, "rb").read()
    digest = hashlib.sha256(data).hexdigest()
    return {
        "size": len(data),
        "unpacked": True,
        "integrity": {
            "algorithm": "SHA256",
            "hash": digest,
            "blockSize": 4194304,
            "blocks": [digest],
        },
    }


def resources_dir(app):
    """Aceita bundle macOS (Contents/Resources) ou diretorio linux (resources)."""
    for rel in ("Contents/Resources", "resources"):
        candidate = os.path.join(app, rel)
        if os.path.isdir(candidate):
            return candidate
    sys.exit(f"ABORTADO: nao achei Resources em {app}")


def main():
    if len(sys.argv) < 2:
        sys.exit("uso: mac-sqlite-binding.py <caminho/Ferdium.app> [origem/node_sqlite3.node]")
    app = sys.argv[1].rstrip("/")
    src_binary = sys.argv[2] if len(sys.argv) > 2 else None

    res = resources_dir(app)
    asar_path = os.path.join(res, "app.asar")
    unpacked = os.path.join(res, "app.asar.unpacked")
    root, data_off = parse(asar_path)

    correct_rel = "/" + "/".join(BINDING_PARENT + [CORRECT_DIR, "node_sqlite3.node"])
    correct_abs = unpacked + correct_rel

    # 1. arquivo fisico no caminho correto
    if not os.path.exists(correct_abs):
        if not src_binary:
            sys.exit(f"ABORTADO: {correct_abs} nao existe e nenhuma origem foi informada")
        os.makedirs(os.path.dirname(correct_abs), exist_ok=True)
        with open(src_binary, "rb") as s, open(correct_abs, "wb") as d:
            d.write(s.read())
        print(f"copiado prebuilt -> {correct_rel} ({os.path.getsize(correct_abs)} bytes)")

    # 2/3. ajusta o indice
    bdir = binding_dir_node(root)
    files = bdir.get("files", {})
    changed = False

    stale = [k for k in list(files) if k.startswith("napi-v6-darwin-") and k != CORRECT_DIR]
    for k in stale:
        del files[k]
        changed = True
        print(f"removido do indice: {k}")

    entry = file_entry(correct_abs)
    if files.get(CORRECT_DIR, {}).get("files", {}).get("node_sqlite3.node") != entry:
        files[CORRECT_DIR] = {"files": {"node_sqlite3.node": entry}}
        changed = True
        print(f"indexado: {CORRECT_DIR}/node_sqlite3.node ({entry['size']} bytes, sha256 {entry['integrity']['hash'][:12]}...)")

    # disco: remove diretorios darwin com nome errado (orfaos)
    binding_abs = os.path.join(unpacked, *BINDING_PARENT)
    if os.path.isdir(binding_abs):
        for name in os.listdir(binding_abs):
            if name.startswith("napi-v6-darwin-") and name != CORRECT_DIR:
                target = os.path.join(binding_abs, name)
                for dp, _dn, fn in os.walk(target, topdown=False):
                    for n in fn:
                        os.remove(os.path.join(dp, n))
                    os.rmdir(dp)
                print(f"removido do disco: {name}")

    if not changed:
        print("indice ja estava correto - nada a fazer")
        return

    header = serialize(root)
    new_data_off = len(header)
    tmp = asar_path + ".novo"
    with open(asar_path, "rb") as old, open(tmp, "wb") as out:
        out.write(header)
        old.seek(data_off)
        while True:
            chunk = old.read(8 * 1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
    os.replace(tmp, asar_path)
    print(f"app.asar reescrito: header {new_data_off} bytes, arquivo {os.path.getsize(asar_path)} bytes")


if __name__ == "__main__":
    main()
