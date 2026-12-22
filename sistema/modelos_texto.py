"""Leva os modelos Word ao Hugging Face como texto (lá os .docx iam por LFS e chegavam só como "atalho").

empacotar:   python modelos_texto.py empacotar <pasta modelos> <pasta destino>
restaurar:   python modelos_texto.py restaurar <pasta das partes> <pasta modelos>   (usado no Dockerfile)
"""
import base64, glob, io, os, sys, tarfile, zipfile

PARTE = 6_000_000   # abaixo dos 10 MB por arquivo aceitos sem LFS


def empacotar(modelos, destino):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:xz") as t:
        for f in sorted(glob.glob(os.path.join(modelos, "*.docx"))):
            t.add(f, arcname=os.path.basename(f))
    txt = base64.encodebytes(buf.getvalue()).decode("ascii")
    os.makedirs(destino, exist_ok=True)
    for i in range(0, len(txt), PARTE):
        with open(os.path.join(destino, f"modelos-{i // PARTE:02d}.txt"), "w", encoding="ascii", newline="\n") as f:
            f.write(txt[i:i + PARTE])


def restaurar(partes, modelos):
    arqs = sorted(glob.glob(os.path.join(partes, "modelos-*.txt")))
    if arqs:
        dados = base64.b64decode("".join(open(a, encoding="ascii").read() for a in arqs))
        os.makedirs(modelos, exist_ok=True)
        with tarfile.open(fileobj=io.BytesIO(dados), mode="r:xz") as t:
            t.extractall(modelos, filter="data")
    docs = glob.glob(os.path.join(modelos, "*.docx"))
    ruins = [os.path.basename(d) for d in docs if not zipfile.is_zipfile(d)]
    if ruins or not docs:
        sys.exit(f"Modelos Word inválidos ou ausentes: {ruins}")
    print(len(docs), "modelos Word conferidos")


if __name__ == "__main__":
    {"empacotar": empacotar, "restaurar": restaurar}[sys.argv[1]](sys.argv[2], sys.argv[3])
