"""Uso (somente para o desenvolvedor): py redefinir_senha.py
Apaga a senha de acesso do sistema instalado neste computador.
No próximo acesso o sistema pedirá para o cliente criar uma nova senha.
Os dados (clientes, vendas, parcelas) NÃO são alterados."""
import os
import sqlite3
from pathlib import Path

db = Path(os.environ.get("LOCALAPPDATA", ".")) / "CrediarioJS" / "crediario.db"
if not db.exists():
    raise SystemExit(f"Banco não encontrado em {db}")
conn = sqlite3.connect(str(db))
conn.execute("UPDATE config_loja SET senha_hash = NULL, senha_salt = NULL WHERE id = 1")
conn.commit()
conn.close()
print("Senha removida. Abra o sistema e crie uma nova senha.")
