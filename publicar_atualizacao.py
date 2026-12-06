"""Publica uma nova versão no GitHub. Os sistemas instalados (com internet) passam a mostrar "Atualização disponível".

Antes de rodar:  1) aumente APP_VERSION em main.py   2) rode o gerar_instalador.bat   3) (opcional) escreva o que mudou em NOTAS_VERSAO.txt
Na primeira vez: instale o GitHub CLI (winget install GitHub.cli) e faça login (gh auth login).
"""
import hashlib
import re
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
INSTALADOR = RAIZ / "output_instalador" / "Instalador_Crediario_JS.exe"
# Se o repositório do código for PRIVADO, crie um repositório PÚBLICO só para as atualizações e escreva aqui, por exemplo:
# REPO_PUBLICACAO = "caio-vinicius1/crediario-atualizacoes"  (e use o MESMO nome em REPO_ATUALIZACOES no main.py)
REPO_PUBLICACAO = ""
ALVO = ["--repo", REPO_PUBLICACAO] if REPO_PUBLICACAO else []


def sair(msg, codigo=1):
    print("\n*** " + msg)
    input("\nPressione Enter para fechar...")
    sys.exit(codigo)


def rodar(cmd):
    try:
        return subprocess.run(cmd, cwd=RAIZ, text=True, capture_output=True)
    except FileNotFoundError:
        return None


def perguntar(txt):
    return input(txt + " (s/N): ").strip().lower() in ("s", "sim", "y")


def main():
    achou = re.search(r'APP_VERSION\s*=\s*"(\d+\.\d+\.\d+)"', (RAIZ / "main.py").read_text(encoding="utf-8"))
    if not achou:
        sair("Não encontrei APP_VERSION no main.py.")
    versao = achou.group(1)
    tag = f"v{versao}"
    print(f"Versão a publicar: {versao}")

    if not INSTALADOR.exists():
        sair("Instalador não encontrado em output_instalador. Rode o gerar_instalador.bat primeiro.")
    if INSTALADOR.stat().st_mtime < (RAIZ / "main.py").stat().st_mtime and not perguntar("O instalador parece MAIS ANTIGO que o main.py (esqueceu de gerar de novo?). Continuar mesmo assim?"):
        sair("Cancelado. Rode o gerar_instalador.bat e tente de novo.", 0)

    r = rodar(["gh", "--version"])
    if r is None or r.returncode != 0:
        sair("GitHub CLI (gh) não encontrado. Instale com:  winget install GitHub.cli   e depois faça login com:  gh auth login")
    if rodar(["gh", "auth", "status"]).returncode != 0:
        sair("Você ainda não fez login no GitHub CLI. Rode:  gh auth login")
    if (rodar(["gh", "release", "view", tag] + ALVO) or r).returncode == 0:
        sair(f"A versão {versao} já foi publicada. Aumente o APP_VERSION no main.py, gere o instalador de novo e tente outra vez.")
    st = rodar(["git", "status", "--porcelain"])
    if st and st.stdout.strip() and not perguntar("Há alterações sem commit no projeto. Publicar assim mesmo? (o instalador vai do mesmo jeito)"):
        sair("Cancelado. Faça o commit e o push antes de publicar.", 0)

    notas_arq = RAIZ / "NOTAS_VERSAO.txt"
    notas = notas_arq.read_text(encoding="utf-8").strip() if notas_arq.exists() else ""
    if not notas:
        notas = input("O que mudou nesta versão? (uma linha): ").strip() or f"Versão {versao}"
    sha = hashlib.sha256(INSTALADOR.read_bytes()).hexdigest()
    print(f"\nInstalador: {INSTALADOR.name} ({INSTALADOR.stat().st_size / 1024 / 1024:.1f} MB)\nsha256: {sha}\nNotas: {notas}")
    if not perguntar(f"\nPublicar a versão {versao} agora?"):
        sair("Cancelado.", 0)

    res = subprocess.run(["gh", "release", "create", tag, str(INSTALADOR), "--title", f"Versão {versao}",
                          "--notes", f"{notas}\n\nsha256: {sha}"] + (ALVO if ALVO else ["--target", "main"]), cwd=RAIZ)
    if res.returncode != 0:
        sair("O GitHub recusou a publicação. Leia a mensagem acima.")
    print(f"\nPRONTO! Versão {versao} publicada.\nOs sistemas instalados vão mostrar 'Atualização disponível' em até 6 horas, ou na hora em Configurações > Verificar atualizações.")
    input("\nPressione Enter para fechar...")


if __name__ == "__main__":
    main()
