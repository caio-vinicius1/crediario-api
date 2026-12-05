import os
import sys
import threading
import time
import subprocess
import traceback
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path

# Sem janela preta (console=False) o Python não tem stdout/stderr: manda tudo para um arquivo de log.
_LOG_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path(__file__).resolve().parent))) / "CrediarioJS"
try:
    _LOG_DIR.mkdir(parents=True, exist_ok=True)
except Exception:
    pass
if sys.stdout is None or sys.stderr is None:
    try:
        _log = open(_LOG_DIR / "log.txt", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or _log
        sys.stderr = sys.stderr or _log
    except Exception:
        pass

import socket  # noqa: E402

# Janela (Edge WebView2): desliga a aceleração de vídeo por padrão. Em notebooks com vídeo integrado ela
# costuma travar a janela ao mover/redimensionar. Para comparar, crie o arquivo usar_gpu.txt na pasta
# %LOCALAPPDATA%\\CrediarioJS (então a aceleração fica ligada).
if not (_LOG_DIR / "usar_gpu.txt").exists():
    os.environ.setdefault(
        "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
        "--disable-gpu --disable-gpu-compositing --disable-features=CalculateNativeWinOcclusion",
    )

_T0 = time.time()


def marcar(evento: str):
    """Grava quanto tempo cada etapa da abertura levou (arquivo inicio.txt)."""
    try:
        with open(_LOG_DIR / "inicio.txt", "a", encoding="utf-8") as f:
            f.write(f"{time.time() - _T0:6.2f}s  {evento}\n")
    except Exception:
        pass


try:
    (_LOG_DIR / "inicio.txt").write_text("", encoding="utf-8")
except Exception:
    pass
marcar("processo iniciado")

PORTAS = range(8000, 8011)
# Para testar no navegador em vez da janela do programa: CrediarioJS.exe --navegador
MODO_NAVEGADOR = "--navegador" in sys.argv or os.environ.get("CREDIARIO_NAVEGADOR") == "1"
_encerrando = threading.Lock()
_estado = {"backup": None, "servidor": False}
_lock_backend = threading.Lock()

SPLASH = """<!DOCTYPE html><html><head><meta charset="utf-8"><style>
body{margin:0;height:100vh;display:flex;flex-direction:column;align-items:center;justify-content:center;
background:#0f172a;color:#fff;font-family:'Segoe UI',Arial,sans-serif}
h1{font-size:24px;margin:0 0 10px}p{opacity:.7;margin:0}
.b{width:160px;height:4px;background:#1e293b;border-radius:4px;margin-top:22px;overflow:hidden}
.b i{display:block;width:40%;height:100%;background:#3b82f6;animation:m 1.1s infinite ease-in-out}
@keyframes m{0%{margin-left:-40%}100%{margin-left:100%}}
</style></head><body><h1>Crediário JS Araújo</h1><p>Abrindo o sistema...</p><div class="b"><i></i></div></body></html>"""


def mensagem(texto: str, icone: int = 0x40):
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, texto, "Crediário JS", icone)
    except Exception:
        print(texto)


def instancia_rodando(porta: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{porta}/ping", timeout=1.0) as r:
            return b"crediario-js" in r.read()
    except Exception:
        return False


def porta_livre(porta: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
        try:
            s.bind(("127.0.0.1", porta))
            return True
        except OSError:
            return False


_PORTA_TRAVA = 47653
_trava = None


def adquirir_trava() -> bool:
    """Só uma cópia do programa por vez (inclusive enquanto ela ainda está abrindo)."""
    global _trava
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", _PORTA_TRAVA))
        _trava = s  # mantém aberto até o processo terminar
        return True
    except OSError:
        s.close()
        return False


def achar_edge():
    forcado = os.environ.get("CREDIARIO_EDGE")  # usado em testes
    if forcado:
        return forcado
    for var in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(var)
        if base:
            caminho = os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe")
            if os.path.exists(caminho):
                return caminho
    return None


def _comando_edge(edge: str, url: str):
    return [edge, f"--app={url}", f"--user-data-dir={_LOG_DIR / 'edge_perfil'}", "--window-size=1280,800",
            "--no-first-run", "--no-default-browser-check", "--disable-sync", "--disable-save-password-bubble",
            "--disable-features=Translate,msEdgeShopping,msEdgeSidebarV2"]


def _pasta_app() -> Path:
    return Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent


APP_ID = "JSAraujo.CrediarioJS"


def definir_propriedades_janela(hwnd, exe: str, ico: str, nome: str) -> bool:
    """Define na janela do Edge o AppUserModelID, o comando e o ícone de relançamento (usados ao fixar na barra de tarefas)."""
    import ctypes
    from ctypes import wintypes, byref, POINTER
    import uuid

    class GUID(ctypes.Structure):
        _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_ushort), ("c", ctypes.c_ushort), ("d", ctypes.c_ubyte * 8)]

    class PKEY(ctypes.Structure):
        _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]

    class PVAR(ctypes.Structure):
        _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort), ("r3", ctypes.c_ushort), ("val", ctypes.c_void_p * 2)]

    def guid(s):
        u = uuid.UUID(s)
        return GUID(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))

    shell, propsys, ole = ctypes.windll.shell32, ctypes.windll.propsys, ctypes.windll.ole32
    ppv = ctypes.c_void_p()
    iid = guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")  # IPropertyStore
    if shell.SHGetPropertyStoreForWindow(hwnd, byref(iid), byref(ppv)) != 0 or not ppv.value:
        return False
    vtbl = ctypes.cast(ctypes.cast(ppv.value, POINTER(ctypes.c_void_p))[0], POINTER(ctypes.c_void_p))
    set_value = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, POINTER(PKEY), POINTER(PVAR))(vtbl[6])
    commit = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(vtbl[7])
    release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])
    fmt = guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3")  # System.AppUserModel
    ok = True
    for pid, texto in [(5, APP_ID), (2, f'"{exe}"'), (3, f"{ico},0"), (4, nome)]:  # ID, RelaunchCommand, RelaunchIconResource, RelaunchDisplayName
        pv = PVAR()
        if propsys.InitPropVariantFromString(texto, byref(pv)) != 0:
            ok = False; continue
        ok = set_value(ppv, byref(PKEY(fmt, pid)), byref(pv)) == 0 and ok
        ole.PropVariantClear(byref(pv))
    commit(ppv); release(ppv)
    return ok


def aplicar_icone_janela(proc, ico: Path):
    """Aplica à janela do Edge o ícone .ico de alta qualidade (a barra de tarefas usa um ícone pequeno e borrado)."""
    if os.name != "nt" or not ico.exists():
        return
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        u.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        u.LoadImageW.restype = wintypes.HANDLE
        u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        carregar = lambda tam: u.LoadImageW(None, str(ico), 1, tam, tam, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
        pequeno = carregar(u.GetSystemMetrics(49) or 16)   # SM_CXSMICON (ícone da barra de título)
        grande = carregar(64)                              # ícone da barra de tarefas (o Windows reduz com qualidade)
        if not pequeno or not grande:
            return
        enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def aplicar(hwnd, _):
            pid = wintypes.DWORD(0)
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == proc.pid and u.IsWindowVisible(hwnd):
                nome = ctypes.create_unicode_buffer(64)
                u.GetClassNameW(hwnd, nome, 64)
                if nome.value.startswith("Chrome_WidgetWin"):
                    u.SendMessageW(hwnd, 0x80, 0, pequeno)  # WM_SETICON / ICON_SMALL
                    u.SendMessageW(hwnd, 0x80, 1, grande)   # WM_SETICON / ICON_BIG
                    if hwnd not in com_propriedades:  # ao fixar na barra de tarefas, usa o nosso .exe e o nosso ícone (e não os do Edge)
                        try:
                            definir_propriedades_janela(hwnd, sys.executable if getattr(sys, "frozen", False) else str(Path(__file__).resolve()), str(ico), "JS ARAÚJO LTDA – Sistema de Gestão")
                        except Exception:
                            (_LOG_DIR / "icone_erro.txt").write_text(traceback.format_exc(), encoding="utf-8")
                        com_propriedades.add(hwnd)
            return True

        com_propriedades = set()
        cb = enum_proc(aplicar)
        inicio = time.time()
        while proc.poll() is None:
            u.EnumWindows(cb, 0)
            time.sleep(1.0 if time.time() - inicio < 40 else 10.0)  # o Edge pode trocar o ícone; reaplica
    except Exception:
        try:
            (_LOG_DIR / "icone_erro.txt").write_text(traceback.format_exc(), encoding="utf-8")
        except Exception:
            pass


def abrir_edge_app(porta: int, esperar: bool = True) -> bool:
    """Abre o sistema numa janela do Edge sem barra de endereço (inicia muito mais rápido que o pywebview)."""
    edge = achar_edge()
    if not edge:
        return False
    try:
        inicio = time.time()
        proc = subprocess.Popen(_comando_edge(edge, f"http://127.0.0.1:{porta}"))
        marcar("janela do Edge aberta")
        threading.Thread(target=aplicar_icone_janela, args=(proc, _pasta_app() / "icones" / "icone.ico"), daemon=True).start()
        if not esperar:
            return True
        proc.wait()  # fica aqui até a janela ser fechada
        if time.time() - inicio < 3:
            # o Edge repassou a janela a outro processo e terminou: não dá para saber quando fecha
            marcar("Edge repassou a janela; aguardando 'Sair do programa'")
            while True:
                time.sleep(3600)
        sair()
        return True
    except SystemExit:
        raise
    except Exception:
        try:
            (_LOG_DIR / "janela_erro.txt").write_text(traceback.format_exc(), encoding="utf-8")
        except Exception:
            pass
        return False


def carregar_backend(porta: int):
    """Importa o sistema e sobe o servidor interno (roda em segundo plano enquanto a janela já aparece)."""
    with _lock_backend:
        _carregar_backend_sem_trava(porta)


def _carregar_backend_sem_trava(porta: int):
    if _estado["servidor"]:
        return
    import uvicorn
    marcar("carregando o sistema")
    from main import app, backup_automatico
    marcar("sistema carregado")

    _estado["backup"] = backup_automatico
    config = uvicorn.Config(app, host="127.0.0.1", port=porta, log_level="warning", log_config=None,
                            http="h11", loop="asyncio", ws="none", lifespan="on")
    threading.Thread(target=uvicorn.Server(config).run, daemon=True).start()
    for _ in range(300):  # espera até 15 s
        if instancia_rodando(porta):
            _estado["servidor"] = True
            marcar("servidor pronto")
            return
        time.sleep(0.05)
    raise RuntimeError("O servidor interno não respondeu.")


class Api:
    """Funções que a página chama pela janela do programa (window.pywebview.api)."""

    def __init__(self):
        self.janela = None

    def salvar_backup(self):
        import webview
        import main
        nome = f"backup_crediario_{datetime.now():%Y-%m-%d_%H%M}.db"
        tipo = webview.FileDialog.SAVE if hasattr(webview, "FileDialog") else webview.SAVE_DIALOG
        destino = self.janela.create_file_dialog(
            tipo, save_filename=nome, file_types=("Backup do sistema (*.db)",)
        )
        if not destino:
            return {"ok": False, "cancelado": True}
        caminho = destino if isinstance(destino, str) else destino[0]
        if not str(caminho).lower().endswith(".db"):
            caminho = f"{caminho}.db"
        main.copiar_banco(Path(caminho))
        return {"ok": True, "caminho": str(caminho)}

    def abrir_externo(self, url: str):
        # só abre os serviços usados pelo sistema (WhatsApp e Gmail)
        if isinstance(url, str) and url.startswith(("https://wa.me/", "https://mail.google.com/")):
            webbrowser.open(url)
            return True
        return False


def _tentar(func, *args):
    try:
        func(*args)
    except Exception:
        pass  # o erro real é tratado (e mostrado) quando a janela chamar de novo


def sair():
    if not _encerrando.acquire(blocking=False):
        return
    try:
        if _estado["backup"]:
            _estado["backup"]()
    except Exception:
        pass
    os._exit(0)


def abrir_janela(porta: int) -> bool:
    """Abre a janela na hora (com tela de carregamento) e carrega o sistema em segundo plano."""
    try:
        import webview
        api = Api()
        url = f"http://127.0.0.1:{porta}"
        janela = webview.create_window(
            "Crediário JS Araújo", html=SPLASH, width=1280, height=800, min_size=(1000, 650), js_api=api
        )
        api.janela = janela
        marcar("janela criada")

        def ao_iniciar():
            try:
                carregar_backend(porta)
                janela.load_url(url)
                marcar("página carregada na janela")
            except Exception:
                erro = traceback.format_exc()
                try:
                    (_LOG_DIR / "erro.txt").write_text(erro, encoding="utf-8")
                except Exception:
                    pass
                mensagem("O sistema não conseguiu iniciar.\nDetalhes em:\n" + str(_LOG_DIR / "erro.txt"), 0x10)
                os._exit(1)

        janela.events.closed += sair
        webview.start(
            ao_iniciar, gui="edgechromium", private_mode=False, storage_path=str(_LOG_DIR / "webview")
        )  # nunca cai no motor antigo (Internet Explorer)
        sair()
        return True
    except SystemExit:
        raise
    except Exception:
        try:
            (_LOG_DIR / "janela_erro.txt").write_text(traceback.format_exc(), encoding="utf-8")
        except Exception:
            pass
        return False


if __name__ == "__main__":
    try:
        for p in PORTAS:
            if instancia_rodando(p):
                if MODO_NAVEGADOR:
                    webbrowser.open(f"http://127.0.0.1:{p}")
                elif not abrir_edge_app(p, esperar=False):
                    mensagem("O sistema já está aberto. Procure a janela do Crediário JS na barra de tarefas.")
                sys.exit(0)

        if not adquirir_trava():
            mensagem("O sistema já está abrindo. Aguarde alguns segundos, a janela vai aparecer.")
            sys.exit(0)

        porta = next((p for p in PORTAS if porta_livre(p)), None)
        if porta is None:
            mensagem("Não foi possível iniciar o sistema: as portas 8000 a 8010 estão ocupadas.\nFeche outros programas e tente novamente.", 0x10)
            sys.exit(1)

        # Padrão: janela do Edge em modo aplicativo. Alternativas: --janela (pywebview) e --navegador.
        if not MODO_NAVEGADOR and "--janela" not in sys.argv:
            carregar_backend(porta)
            if abrir_edge_app(porta):
                sys.exit(0)

        if not MODO_NAVEGADOR:
            # carrega o sistema em paralelo com a abertura da janela (economiza ~1-2 s)
            threading.Thread(target=lambda: _tentar(carregar_backend, porta), daemon=True).start()

        if not MODO_NAVEGADOR and abrir_janela(porta):
            sys.exit(0)

        # Modo navegador (opção --navegador ou se a janela do programa não puder abrir)
        carregar_backend(porta)
        if not MODO_NAVEGADOR:
            mensagem("Não foi possível abrir a janela do programa (falta o componente Microsoft Edge WebView2).\nO sistema será aberto no navegador. Use o botão \"Sair do programa\" para fechar.")
        webbrowser.open(f"http://127.0.0.1:{porta}")
        while True:
            time.sleep(3600)
    except SystemExit:
        raise
    except Exception:
        erro = traceback.format_exc()
        try:
            (_LOG_DIR / "erro.txt").write_text(erro, encoding="utf-8")
        except Exception:
            pass
        mensagem("O sistema não conseguiu iniciar.\nDetalhes gravados em:\n" + str(_LOG_DIR / "erro.txt"), 0x10)
        sys.exit(1)
