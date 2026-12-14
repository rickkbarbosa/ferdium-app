#!/usr/bin/env python3
"""Verifica a integridade do bundle macOS: indice do app.asar x app.asar.unpacked,
binding do sqlite3 resolvivel e assinatura dos Mach-O.

Sai com codigo != 0 se qualquer checagem falhar. Use antes de publicar um DMG.

uso: verify-mac-bundle.py <caminho/Ferdium.app>
"""

import json
import os
import struct
import sys

CPU = {
    0x0100000C: "arm64",
    0x01000007: "x86_64",
    0x00000007: "i386",
    0x0000000C: "arm",
    0x01000012: "arm64_32",
}

# caminho exato que o @mapbox/node-pre-gyp monta no Darwin ({libc} = unknown)
REQUIRED = "/node_modules/sqlite3/lib/binding/napi-v6-darwin-unknown-arm64/node_sqlite3.node"


def parse_asar(path):
    with open(path, "rb") as f:
        f.seek(0)
        _a, header_pickle, _c, _d = struct.unpack("<IIII", f.read(16))
        raw = f.read(_c + 8)
        root, _end = json.JSONDecoder().raw_decode(raw.decode("utf-8", errors="replace"))
        return root, 8 + header_pickle


def macho_info(path):
    """Retorna (arch, assinado) para Mach-O thin, None para outros arquivos."""
    try:
        with open(path, "rb") as f:
            head = f.read(32)
    except OSError:
        return None
    if len(head) < 28:
        return None
    m_le = struct.unpack("<I", head[:4])[0]
    m_be = struct.unpack(">I", head[:4])[0]
    if m_le in (0xFEEDFACF, 0xFEEDFACE):
        endian, is64 = "<", m_le == 0xFEEDFACF
    elif m_be in (0xFEEDFACF, 0xFEEDFACE):
        endian, is64 = ">", m_be == 0xFEEDFACF
    elif m_le in (0xCAFEBABE, 0xCAFEBABF) or m_be in (0xCAFEBABE, 0xCAFEBABF):
        return ("fat", True)
    else:
        return None
    hdr = 32 if is64 else 28
    with open(path, "rb") as f:
        f.seek(0)
        data = f.read(hdr)
        if is64:
            _m, cputype, _cs, _ft, ncmds, sizeofcmds, _fl, _rs = struct.unpack(
                endian + "IIIIIIII", data
            )
        else:
            _m, cputype, _cs, _ft, ncmds, sizeofcmds, _fl = struct.unpack(
                endian + "IIIIIII", data
            )
        # sizeofcmds = tamanho total das load commands (nao confundir com 32/72 fixos)
        cmds = f.read(sizeofcmds)
    signed = False
    off = 0
    while off + 8 <= len(cmds):
        cmd, size = struct.unpack(endian + "II", cmds[off : off + 8])
        if cmd == 0x1D:  # LC_CODE_SIGNATURE
            signed = True
        if size <= 0:
            break
        off += size
    return (CPU.get(cputype, hex(cputype)), signed)


def main():
    if len(sys.argv) < 2:
        sys.exit("uso: verify-mac-bundle.py <caminho/Ferdium.app>")
    app = sys.argv[1].rstrip("/")
    res = os.path.join(app, "Contents/Resources")
    asar_path = os.path.join(res, "app.asar")
    unpacked = os.path.join(res, "app.asar.unpacked")

    fails = []
    root, data_off = parse_asar(asar_path)
    print(f"app.asar: {os.path.getsize(asar_path)} bytes (data offset {data_off})")

    indexed = {}
    total = 0

    def walk(node, prefix=""):
        nonlocal total
        for name, v in node.get("files", {}).items():
            path = prefix + "/" + name
            if "files" in v:
                walk(v, path)
                continue
            total += 1
            if v.get("unpacked"):
                indexed[path] = v

    walk(root)
    print(f"arquivos no indice: {total} | marcados unpacked: {len(indexed)}")

    missing = [p for p in indexed if not os.path.exists(unpacked + p)]
    if missing:
        fails.append(f"{len(missing)} arquivo(s) unpacked no indice mas ausentes no disco: {missing[:5]}")

    orphans = []
    for dp, _dn, fn in os.walk(unpacked):
        for n in fn:
            rel = os.path.join(dp, n)[len(unpacked) :]
            if rel not in indexed:
                orphans.append(rel)
    if orphans:
        fails.append(f"{len(orphans)} arquivo(s) no disco fora do indice (invisivel ao app): {orphans[:5]}")

    # 1. o caminho que o node-pre-gyp realmente procura precisa existir no indice E no disco
    node = root
    for part in REQUIRED.strip("/").split("/"):
        node = node["files"].get(part) if isinstance(node, dict) and "files" in node else None
        if node is None:
            break
    if node is None:
        fails.append(f"CRITICO: {REQUIRED} nao esta no indice do app.asar (sqlite3 nao carrega)")
    elif not os.path.exists(unpacked + REQUIRED):
        fails.append(f"CRITICO: {REQUIRED} indexado mas ausente no disco")
    else:
        real = os.path.getsize(unpacked + REQUIRED)
        idx_size = node.get("size")
        if real < idx_size:
            fails.append(f"arquivo truncado: indice {idx_size} bytes, disco {real} bytes")
        elif real != idx_size:
            # assinatura de codigo ad-hoc anexa bytes ao Mach-O: legitimo, so registra
            print(f"nota: {real - idx_size} bytes de assinatura a mais no binding (indice {idx_size})")
        print(f"binding sqlite3 OK: {REQUIRED} ({real} bytes, indexado)")

    # 2. nenhum diretorio darwin com nome errado remanescente
    stale = [p for p in list(indexed) if "napi-v6-darwin-" in p and "napi-v6-darwin-unknown-arm64" not in p]
    stale += [p for p in orphans if "napi-v6-darwin-" in p and "napi-v6-darwin-unknown-arm64" not in p]
    if stale:
        fails.append(f"diretorio darwin com nome errado remanescente: {stale[:5]}")

    # 3. nenhum Darwin nao assinado
    unsigned = []
    checked = 0
    for dp, _dn, fn in os.walk(app):
        for n in fn:
            p = os.path.join(dp, n)
            if os.path.islink(p):
                continue
            info = macho_info(p)
            if info is None or info[0] == "fat":
                continue
            checked += 1
            if not info[1]:
                unsigned.append((info[0], p[len(app) :]))
    print(f"Mach-O verificados: {checked} | sem LC_CODE_SIGNATURE: {len(unsigned)}")
    if unsigned:
        fails.append(f"Mach-O sem assinatura: {unsigned}")

    # 4. binding tem que ser arm64
    info = macho_info(unpacked + REQUIRED)
    if info and info[0] != "arm64":
        fails.append(f"binding com arquitetura errada: {info[0]} (esperado arm64)")

    print()
    if fails:
        for f in fails:
            print("FALHA:", f)
        sys.exit(1)
    print("BUNDLE OK - indice consistente, sqlite3 resolvivel, assinaturas presentes")


if __name__ == "__main__":
    main()
