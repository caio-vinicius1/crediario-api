import threading
import time
import webbrowser
import uvicorn
from main import app


def abrir_navegador():
    time.sleep(1.5)
    try:
        webbrowser.open("http://127.0.0.1:8000")
    except Exception:
        pass


if __name__ == "__main__":
    print("Iniciando servidor Crediario JS Araujo LTDA em http://127.0.0.1:8000 ...")
    print("Mantenha esta janela aberta enquanto usar o sistema.")
    threading.Thread(target=abrir_navegador, daemon=True).start()
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=8000,
        log_level="warning",
        log_config=None,
    )