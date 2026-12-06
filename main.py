from contextlib import asynccontextmanager
from datetime import date, datetime
from dateutil.relativedelta import relativedelta  # pip install python-dateutil
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from typing import Literal, Optional
from urllib.parse import urlparse
import unicodedata

from fastapi import Body, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, field_validator

segno = None  # importado sob demanda em qrcode_data_uri()

APP_VERSION = "1.6.8"

if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
    DATA_DIR = Path(os.environ.get("LOCALAPPDATA", str(APP_DIR))) / "CrediarioJS"
else:
    APP_DIR = Path(__file__).resolve().parent
    DATA_DIR = Path(os.environ.get("CREDIARIO_DATA_DIR", str(APP_DIR)))

DATA_DIR.mkdir(parents=True, exist_ok=True)
BACKUP_DIR = DATA_DIR / "backups"
BACKUP_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = str(DATA_DIR / "crediario.db")
BASE_DIR = APP_DIR

_seed_db = APP_DIR / "crediario.db"
if not Path(DB_PATH).exists() and _seed_db.exists() and _seed_db.resolve() != Path(DB_PATH).resolve():
    try:
        shutil.copy2(_seed_db, DB_PATH)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Banco de dados
# ---------------------------------------------------------------------------

def get_conn():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def _colunas(conn, tabela):
    return [r["name"] for r in conn.execute(f"PRAGMA table_info({tabela})").fetchall()]


def _preencher_pagamentos(conn):
    """Cria o histórico de pagamentos para parcelas antigas que só tinham o total pago."""
    conn.execute(
        """
        INSERT INTO pagamentos (parcela_id, valor, juros_multa, data_pagamento)
        SELECT id, valor_pago, COALESCE(juros_multa, 0), data_pagamento
        FROM parcelas
        WHERE COALESCE(valor_pago, 0) > 0
          AND data_pagamento IS NOT NULL
          AND id NOT IN (SELECT parcela_id FROM pagamentos)
        """
    )


def init_db():
    with get_conn() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS clientes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT NOT NULL,
            cpf TEXT UNIQUE,
            telefone TEXT NOT NULL,
            email TEXT,
            observacao TEXT,
            criado_em DATETIME DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS vendas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cliente_id INTEGER NOT NULL,
            produto TEXT NOT NULL,
            tipo_compra TEXT NOT NULL DEFAULT 'Crediário Próprio',
            valor_total REAL NOT NULL,
            qtd_parcelas INTEGER NOT NULL,
            criado_em DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (cliente_id) REFERENCES clientes(id) ON DELETE RESTRICT
        );

        CREATE TABLE IF NOT EXISTS parcelas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venda_id INTEGER NOT NULL,
            numero_parcela INTEGER NOT NULL,
            total_parcelas INTEGER NOT NULL,
            vencimento DATE NOT NULL,
            valor_original REAL NOT NULL,
            valor_pago REAL DEFAULT 0,
            juros_multa REAL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'PENDENTE',
            data_pagamento DATE,
            avisado_em DATETIME,
            canal_aviso TEXT,
            FOREIGN KEY (venda_id) REFERENCES vendas(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS pagamentos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            parcela_id INTEGER NOT NULL,
            valor REAL NOT NULL,
            juros_multa REAL NOT NULL DEFAULT 0,
            data_pagamento DATE NOT NULL,
            criado_em DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (parcela_id) REFERENCES parcelas(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS agendamentos_galpao (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tipo TEXT NOT NULL CHECK (tipo IN ('chegada', 'entrega')),
            item TEXT NOT NULL,
            quantidade INTEGER NOT NULL CHECK (quantidade > 0),
            data_prevista DATE NOT NULL,
            referencia TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pendente' CHECK (status IN ('pendente', 'concluido', 'cancelado')),
            observacao TEXT DEFAULT '',
            criado_em DATETIME DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS config_loja (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            nome_loja TEXT NOT NULL DEFAULT 'JS ARAÚJO LTDA',
            logo_base64 TEXT DEFAULT '',
            qrcode_base64 TEXT DEFAULT '',
            chave_pix TEXT DEFAULT '50925272000170',
            recebedor_pix TEXT DEFAULT 'JS ARAUJO LTDA',
            cidade_pix TEXT DEFAULT 'COARI',
            atualizado_em DATETIME DEFAULT CURRENT_TIMESTAMP
        );

        INSERT OR IGNORE INTO config_loja (
            id, nome_loja, logo_base64, qrcode_base64, chave_pix, recebedor_pix, cidade_pix
        )
        VALUES (
            1, 'JS ARAÚJO LTDA', '', '', '50925272000170', 'JS ARAUJO LTDA', 'COARI'
        );
        """)

        cols = _colunas(conn, "config_loja")
        novas = {
            "qrcode_base64": "TEXT DEFAULT ''",
            "senha_hash": "TEXT",
            "senha_salt": "TEXT",
            "multa_percentual": "REAL DEFAULT 2.0",
            "juros_mensal_percentual": "REAL DEFAULT 1.0",
            "pasta_backup": "TEXT DEFAULT ''",
            "endereco_loja": "TEXT",
            "telefone_loja": "TEXT",
            "cnpj_loja": "TEXT",
        }
        for nome, tipo in novas.items():
            if nome not in cols:
                conn.execute(f"ALTER TABLE config_loja ADD COLUMN {nome} {tipo}")

        conn.execute("""
            UPDATE config_loja
            SET chave_pix = CASE WHEN COALESCE(chave_pix, '') = '' THEN '50925272000170' ELSE chave_pix END,
                nome_loja = CASE WHEN COALESCE(nome_loja, '') = '' THEN 'JS ARAÚJO LTDA' ELSE nome_loja END,
                multa_percentual = COALESCE(multa_percentual, 2.0),
                juros_mensal_percentual = COALESCE(juros_mensal_percentual, 1.0),
                pasta_backup = COALESCE(pasta_backup, '')
            WHERE id = 1
        """)
        conn.execute("""UPDATE config_loja SET
            endereco_loja = COALESCE(endereco_loja, 'RUA LINO DE SOUZA, Nº 13 - Bairro: UNIÃO - CEP: 69460-000 - COARI/AM'),
            telefone_loja = COALESCE(telefone_loja, '92982756997'),
            cnpj_loja = COALESCE(cnpj_loja, '50925272000170') WHERE id = 1""")
        _preencher_pagamentos(conn)
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS mensagens_modelos (
            tipo TEXT PRIMARY KEY,
            corpo TEXT NOT NULL,
            atualizado_em DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS mensagens_historico (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            criado_em DATETIME DEFAULT (datetime('now', 'localtime')),
            parcela_id INTEGER,
            cliente_id INTEGER,
            cliente_nome TEXT,
            telefone TEXT,
            tipo TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'PREPARADA',
            mensagem TEXT,
            erro TEXT
        );
        """)


# ---------------------------------------------------------------------------
# Backup automático e utilitários de arquivo
# ---------------------------------------------------------------------------

def copiar_banco(destino: Path):
    """Copia o banco de forma consistente (API de backup do SQLite) para `destino`."""
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(".tmp")
    if tmp.exists():
        tmp.unlink()
    src = sqlite3.connect(DB_PATH, timeout=15)
    dst = sqlite3.connect(str(tmp))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    os.replace(tmp, destino)


def _pasta_backup_extra() -> str:
    try:
        with get_conn() as conn:
            row = conn.execute("SELECT pasta_backup FROM config_loja WHERE id = 1").fetchone()
            return (row["pasta_backup"] or "").strip() if row else ""
    except Exception:
        return ""


ULTIMO_BACKUP = {"local": None, "extra": None, "erro_extra": ""}


def backup_automatico():
    nome = f"crediario_{date.today().isoformat()}.db"
    alvo = BACKUP_DIR / nome
    copiar_banco(alvo)
    ULTIMO_BACKUP["local"] = datetime.now().isoformat(timespec="seconds")

    # mantém apenas os 30 backups diários mais recentes
    diarios = sorted(BACKUP_DIR.glob("crediario_*.db"))
    for velho in diarios[:-30]:
        try:
            velho.unlink()
        except Exception:
            pass

    extra = _pasta_backup_extra()
    if extra:
        try:
            pasta = Path(extra)
            if pasta.is_dir():
                copiar_banco(pasta / nome)
                ULTIMO_BACKUP["extra"] = datetime.now().isoformat(timespec="seconds")
                ULTIMO_BACKUP["erro_extra"] = ""
            else:
                ULTIMO_BACKUP["erro_extra"] = "Pasta não encontrada (pendrive conectado?)."
        except Exception as exc:
            ULTIMO_BACKUP["erro_extra"] = f"Falha ao copiar: {exc}"


def _loop_backup():
    time.sleep(90)  # não disputa recursos com a abertura do sistema
    while True:
        try:
            backup_automatico()
        except Exception:
            pass
        time.sleep(3600)


@asynccontextmanager
async def lifespan(_app):
    init_db()
    threading.Thread(target=_loop_backup, daemon=True).start()
    yield


app = FastAPI(title="API Crediário", version=APP_VERSION, lifespan=lifespan)


# ---------------------------------------------------------------------------
# Segurança: senha de acesso, sessão e proteção contra acesso de outros sites
# ---------------------------------------------------------------------------

COOKIE_SESSAO = "crediario_sessao"
SESSAO_HORAS = 12
HOSTS_PERMITIDOS = {"127.0.0.1", "localhost"}
ROTAS_PUBLICAS = {"/", "/ping", "/marca", "/favicon.png", "/auth/status", "/auth/login", "/auth/definir-senha", "/favicon.ico"}
SESSOES: dict = {}
TENTATIVAS = {"falhas": 0, "bloqueado_ate": 0.0}


def _hash_senha(senha: str, salt_hex: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"), bytes.fromhex(salt_hex), 200_000).hex()


def _senha_definida() -> bool:
    with get_conn() as conn:
        row = conn.execute("SELECT senha_hash FROM config_loja WHERE id = 1").fetchone()
        return bool(row and row["senha_hash"])


def _sessao_valida(token: Optional[str]) -> bool:
    if not token:
        return False
    exp = SESSOES.get(token)
    if not exp:
        return False
    if exp < time.time():
        SESSOES.pop(token, None)
        return False
    return True


def _abrir_sessao(response: Response):
    token = secrets.token_urlsafe(32)
    SESSOES[token] = time.time() + SESSAO_HORAS * 3600
    response.set_cookie(
        COOKIE_SESSAO, token, max_age=SESSAO_HORAS * 3600,
        httponly=True, samesite="strict", path="/",
    )


@app.middleware("http")
async def protecao(request: Request, call_next):
    host = (request.headers.get("host") or "").split(":")[0].lower()
    if host not in HOSTS_PERMITIDOS:
        return JSONResponse({"detail": "Acesso negado."}, status_code=403)

    origin = request.headers.get("origin")
    if origin and request.method not in ("GET", "HEAD", "OPTIONS"):
        if urlparse(origin).netloc.lower() != (request.headers.get("host") or "").lower():
            return JSONResponse({"detail": "Origem não permitida."}, status_code=403)

    if request.url.path in ROTAS_PUBLICAS or request.url.path.startswith("/icones/"):
        return await call_next(request)

    if not _sessao_valida(request.cookies.get(COOKIE_SESSAO)):
        return JSONResponse({"detail": "Faça login para continuar."}, status_code=401)
    return await call_next(request)


class SenhaIn(BaseModel):
    senha: str = Field(..., min_length=4, max_length=100)


class AlterarSenhaIn(BaseModel):
    atual: str
    nova: str = Field(..., min_length=4, max_length=100)


@app.get("/ping")
def ping():
    return {"app": "crediario-js", "versao": APP_VERSION}


@app.get("/marca")
def marca():
    """Nome e logo da loja para a tela de login (não expõe dados de clientes)."""
    with get_conn() as conn:
        row = conn.execute("SELECT nome_loja, logo_base64 FROM config_loja WHERE id = 1").fetchone()
        return {"nome_loja": row["nome_loja"], "logo_base64": row["logo_base64"] or ""} if row else {}


@app.get("/icones/icone_{tam}.png")
def icone_app(tam: int):
    """Ícones quadrados (janela e barra de tarefas)."""
    if tam in (32, 48, 64, 128, 256):
        for pasta in (BASE_DIR, Path(__file__).resolve().parent):
            arq = pasta / "icones" / f"icone_{tam}.png"
            if arq.exists():
                return FileResponse(arq, media_type="image/png", headers={"Cache-Control": "max-age=86400"})
    return Response(status_code=404)


@app.get("/favicon.png")
def favicon():
    import base64
    with get_conn() as conn:
        row = conn.execute("SELECT logo_base64 FROM config_loja WHERE id = 1").fetchone()
    logo = (row["logo_base64"] if row else "") or ""
    if "," in logo:
        try:
            return Response(content=base64.b64decode(logo.split(",", 1)[1]), media_type="image/png",
                            headers={"Cache-Control": "max-age=3600"})
        except Exception:
            pass
    return Response(status_code=404)


@app.get("/auth/status")
def auth_status(request: Request):
    return {
        "senha_definida": _senha_definida(),
        "autenticado": _sessao_valida(request.cookies.get(COOKIE_SESSAO)),
    }


@app.post("/auth/definir-senha")
def auth_definir_senha(dados: SenhaIn, response: Response):
    if _senha_definida():
        raise HTTPException(status_code=409, detail="A senha já foi definida.")
    salt = secrets.token_hex(16)
    with get_conn() as conn:
        conn.execute(
            "UPDATE config_loja SET senha_hash = ?, senha_salt = ? WHERE id = 1",
            (_hash_senha(dados.senha, salt), salt),
        )
    _abrir_sessao(response)
    return {"mensagem": "Senha definida."}


@app.post("/auth/login")
def auth_login(dados: SenhaIn, response: Response):
    agora = time.time()
    if TENTATIVAS["bloqueado_ate"] > agora:
        espera = int(TENTATIVAS["bloqueado_ate"] - agora) + 1
        raise HTTPException(status_code=429, detail=f"Muitas tentativas. Aguarde {espera}s.")
    with get_conn() as conn:
        row = conn.execute("SELECT senha_hash, senha_salt FROM config_loja WHERE id = 1").fetchone()
    if not row or not row["senha_hash"]:
        raise HTTPException(status_code=409, detail="Defina uma senha primeiro.")
    if not hmac.compare_digest(_hash_senha(dados.senha, row["senha_salt"]), row["senha_hash"]):
        TENTATIVAS["falhas"] += 1
        if TENTATIVAS["falhas"] >= 5:
            TENTATIVAS["falhas"] = 0
            TENTATIVAS["bloqueado_ate"] = agora + 30
        raise HTTPException(status_code=401, detail="Senha incorreta.")
    TENTATIVAS["falhas"] = 0
    _abrir_sessao(response)
    return {"mensagem": "ok"}


@app.post("/auth/sair")
def auth_sair(request: Request, response: Response):
    SESSOES.pop(request.cookies.get(COOKIE_SESSAO, ""), None)
    response.delete_cookie(COOKIE_SESSAO, path="/")
    return {"mensagem": "ok"}


@app.post("/auth/alterar-senha")
def auth_alterar_senha(dados: AlterarSenhaIn):
    with get_conn() as conn:
        row = conn.execute("SELECT senha_hash, senha_salt FROM config_loja WHERE id = 1").fetchone()
        if not row or not row["senha_hash"] or not hmac.compare_digest(
            _hash_senha(dados.atual, row["senha_salt"]), row["senha_hash"]
        ):
            raise HTTPException(status_code=401, detail="Senha atual incorreta.")
        salt = secrets.token_hex(16)
        conn.execute(
            "UPDATE config_loja SET senha_hash = ?, senha_salt = ? WHERE id = 1",
            (_hash_senha(dados.nova, salt), salt),
        )
    return {"mensagem": "Senha alterada."}


@app.post("/sistema/encerrar")
def encerrar_sistema():
    try:
        backup_automatico()
    except Exception:
        pass
    threading.Timer(0.6, lambda: os._exit(0)).start()
    return {"mensagem": "Sistema encerrando."}


@app.get("/")
def abrir_sistema():
    index_path = BASE_DIR / "index.html"
    if index_path.exists():
        return FileResponse(index_path, headers={"Cache-Control": "no-store"})
    return {"mensagem": "API Crediário ativa"}


# ---------------------------------------------------------------------------
# Funções auxiliares Pix (EMV / BRCode / CRC16)
# ---------------------------------------------------------------------------

def _tlv(tag: str, value: str) -> str:
    return f"{tag}{len(value):02d}{value}"


def _normalizar_ascii_emv(texto: str, max_len: int) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode("ascii")
    limpo = re.sub(r"[^A-Za-z0-9 .\-]", "", sem_acento.strip()).upper()
    return limpo[:max_len] or "JS ARAUJO LTDA"


def _crc16_ccitt_false(payload: str) -> str:
    crc = 0xFFFF
    for b in payload.encode("utf-8"):
        crc ^= b << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return f"{crc:04X}"


def gerar_brcode_pix(
    chave_pix: str,
    recebedor: str,
    cidade: str,
    valor: Optional[float] = None,
    txid: str = "PARCELA",
) -> str:
    chave = (chave_pix or "").strip()
    if not chave:
        raise HTTPException(status_code=400, detail="Chave Pix não configurada na loja.")

    gui = _tlv("00", "br.gov.bcb.pix")
    key_tlv = _tlv("01", chave)
    merchant_account_info = _tlv("26", f"{gui}{key_tlv}")

    nome_emv = _normalizar_ascii_emv(recebedor, 25)
    cidade_emv = _normalizar_ascii_emv(cidade, 15)
    txid_emv = re.sub(r"[^A-Za-z0-9]", "", txid or "PARCELA")[:25] or "PARCELA"

    partes = [
        _tlv("00", "01"),
        merchant_account_info,
        _tlv("52", "0000"),
        _tlv("53", "986"),
    ]

    if valor is not None and float(valor) > 0:
        partes.append(_tlv("54", f"{float(valor):.2f}"))

    partes.append(_tlv("58", "BR"))
    partes.append(_tlv("59", nome_emv))
    partes.append(_tlv("60", cidade_emv))
    partes.append(_tlv("62", _tlv("05", txid_emv)))

    sem_crc = "".join(partes) + "6304"
    crc = _crc16_ccitt_false(sem_crc)
    return f"{sem_crc}{crc}"


def qrcode_data_uri(texto: str) -> str:
    """QR Code real (PNG em data URI) do código Pix Copia e Cola."""
    global segno
    if segno is None:
        try:
            import segno as _segno  # carrega só quando precisa (abertura mais rápida)
            segno = _segno
        except Exception:
            return ""
    try:
        return segno.make(texto, error="m").png_data_uri(scale=6, border=2)
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

class ClienteIn(BaseModel):
    nome: str = Field(..., min_length=2)
    cpf: Optional[str] = None
    telefone: str = Field(..., min_length=8)
    email: Optional[str] = None
    observacao: Optional[str] = None

    @field_validator("cpf", "email", "observacao", mode="before")
    @classmethod
    def _vazio_vira_none(cls, v):
        if isinstance(v, str):
            v = v.strip()
            return v or None
        return v

    @field_validator("nome", "telefone", mode="before")
    @classmethod
    def _strip(cls, v):
        return v.strip() if isinstance(v, str) else v


class VendaIn(BaseModel):
    cliente_id: int
    produto: str = Field(..., min_length=1)
    tipo_compra: str = "Crediário Próprio"
    valor_total: float = Field(..., gt=0)
    qtd_parcelas: int = Field(..., ge=1, le=60)
    primeiro_vencimento: date


class PagamentoIn(BaseModel):
    valor_pago: float = Field(..., gt=0)
    juros_multa: float = Field(0, ge=0)
    data_pagamento: date = Field(default_factory=date.today)


class AgendamentoGalpaoCreate(BaseModel):
    tipo: Literal["chegada", "entrega"]
    item: str = Field(..., min_length=1)
    quantidade: int = Field(..., gt=0)
    data_prevista: date
    referencia: Optional[str] = ""
    observacao: Optional[str] = ""


class AgendamentoGalpaoStatus(BaseModel):
    status: Literal["pendente", "concluido", "cancelado"]


class ConfigLojaIn(BaseModel):
    nome_loja: str = Field(..., min_length=1)
    logo_base64: Optional[str] = ""
    qrcode_base64: Optional[str] = ""
    chave_pix: Optional[str] = "50925272000170"
    recebedor_pix: Optional[str] = "JS ARAUJO LTDA"
    cidade_pix: Optional[str] = "COARI"
    multa_percentual: Optional[float] = Field(None, ge=0, le=100)
    juros_mensal_percentual: Optional[float] = Field(None, ge=0, le=100)
    pasta_backup: Optional[str] = None
    endereco_loja: Optional[str] = None
    telefone_loja: Optional[str] = None
    cnpj_loja: Optional[str] = None


CAMPOS_CONFIG_PUBLICOS = (
    "id, nome_loja, logo_base64, qrcode_base64, chave_pix, recebedor_pix, cidade_pix, "
    "multa_percentual, juros_mensal_percentual, pasta_backup, endereco_loja, telefone_loja, cnpj_loja, atualizado_em"
)


# ---------------------------------------------------------------------------
# Configuração da loja e Pix
# ---------------------------------------------------------------------------

@app.get("/config/loja")
def obter_config_loja():
    with get_conn() as conn:
        row = conn.execute(f"SELECT {CAMPOS_CONFIG_PUBLICOS} FROM config_loja WHERE id = 1").fetchone()
        return dict(row) if row else {}


@app.put("/config/loja")
def salvar_config_loja(dados: ConfigLojaIn):
    with get_conn() as conn:
        atual = conn.execute(
            "SELECT multa_percentual, juros_mensal_percentual, pasta_backup, endereco_loja, telefone_loja, cnpj_loja FROM config_loja WHERE id = 1"
        ).fetchone()
        multa = dados.multa_percentual if dados.multa_percentual is not None else atual["multa_percentual"]
        juros = dados.juros_mensal_percentual if dados.juros_mensal_percentual is not None else atual["juros_mensal_percentual"]
        pasta = dados.pasta_backup.strip() if dados.pasta_backup is not None else (atual["pasta_backup"] or "")
        ender = dados.endereco_loja.strip() if dados.endereco_loja is not None else (atual["endereco_loja"] or "")
        fone = dados.telefone_loja.strip() if dados.telefone_loja is not None else (atual["telefone_loja"] or "")
        cnpj = dados.cnpj_loja.strip() if dados.cnpj_loja is not None else (atual["cnpj_loja"] or "")
        conn.execute(
            """
            UPDATE config_loja
            SET nome_loja = ?,
                logo_base64 = ?,
                qrcode_base64 = ?,
                chave_pix = ?,
                recebedor_pix = ?,
                cidade_pix = ?,
                multa_percentual = ?,
                juros_mensal_percentual = ?,
                pasta_backup = ?,
                endereco_loja = ?,
                telefone_loja = ?,
                cnpj_loja = ?,
                atualizado_em = CURRENT_TIMESTAMP
            WHERE id = 1
            """,
            (
                dados.nome_loja.strip(),
                (dados.logo_base64 or "").strip(),
                (dados.qrcode_base64 or "").strip(),
                (dados.chave_pix or "").strip(),
                (dados.recebedor_pix or "JS ARAUJO LTDA").strip().upper(),
                (dados.cidade_pix or "COARI").strip().upper(),
                multa,
                juros,
                pasta,
                ender,
                fone,
                cnpj,
            ),
        )
        row = conn.execute(f"SELECT {CAMPOS_CONFIG_PUBLICOS} FROM config_loja WHERE id = 1").fetchone()
        return dict(row)


@app.get("/pix/payload")
def obter_payload_pix(valor: Optional[float] = None, txid: str = "PARCELA"):
    with get_conn() as conn:
        cfg = conn.execute("SELECT * FROM config_loja WHERE id = 1").fetchone()
        if not cfg:
            raise HTTPException(status_code=404, detail="Configuração da loja não encontrada.")

        brcode = gerar_brcode_pix(
            chave_pix=cfg["chave_pix"] or "",
            recebedor=cfg["recebedor_pix"] or cfg["nome_loja"] or "JS ARAUJO LTDA",
            cidade=cfg["cidade_pix"] or "COARI",
            valor=valor,
            txid=txid,
        )
        return {
            "chave_pix": cfg["chave_pix"],
            "recebedor_pix": cfg["recebedor_pix"],
            "cidade_pix": cfg["cidade_pix"],
            "qrcode_base64": cfg["qrcode_base64"] or "",
            "qrcode_gerado": qrcode_data_uri(brcode),
            "valor": round(float(valor), 2) if valor is not None else None,
            "brcode": brcode,
        }


# ---------------------------------------------------------------------------
# Clientes
# ---------------------------------------------------------------------------

@app.get("/clientes")
def listar_clientes(busca: Optional[str] = None):
    with get_conn() as conn:
        if busca:
            termo = f"%{busca.strip()}%"
            rows = conn.execute(
                "SELECT * FROM clientes WHERE nome LIKE ? OR cpf LIKE ? ORDER BY nome",
                (termo, termo),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM clientes ORDER BY nome").fetchall()
        return [dict(r) for r in rows]


@app.post("/clientes", status_code=201)
def criar_cliente(dados: ClienteIn):
    with get_conn() as conn:
        try:
            cur = conn.execute(
                """INSERT INTO clientes (nome, cpf, telefone, email, observacao)
                   VALUES (?, ?, ?, ?, ?)""",
                (dados.nome, dados.cpf, dados.telefone, dados.email, dados.observacao),
            )
            return {"id": cur.lastrowid, **dados.model_dump()}
        except sqlite3.IntegrityError:
            raise HTTPException(status_code=400, detail="CPF já cadastrado.")


@app.put("/clientes/{cliente_id}")
def atualizar_cliente(cliente_id: int, dados: ClienteIn):
    with get_conn() as conn:
        try:
            cur = conn.execute(
                """UPDATE clientes
                   SET nome = ?, cpf = ?, telefone = ?, email = ?, observacao = ?
                   WHERE id = ?""",
                (dados.nome, dados.cpf, dados.telefone, dados.email, dados.observacao, cliente_id),
            )
        except sqlite3.IntegrityError:
            raise HTTPException(status_code=400, detail="CPF já cadastrado em outro cliente.")
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Cliente não encontrado.")
        return {"id": cliente_id, **dados.model_dump()}


@app.delete("/clientes/{cliente_id}")
def excluir_cliente(cliente_id: int, forcar: bool = False):
    """Exclui o cliente. Se ele tiver vendas, só exclui com forcar=true (apaga também vendas e parcelas)."""
    with get_conn() as conn:
        cli = conn.execute("SELECT id, nome FROM clientes WHERE id = ?", (cliente_id,)).fetchone()
        if not cli:
            raise HTTPException(status_code=404, detail="Cliente não encontrado.")

        info = conn.execute(
            """
            SELECT COUNT(DISTINCT v.id) AS vendas,
                   COALESCE(SUM(CASE WHEN p.status != 'PAGA'
                       THEN p.valor_original + COALESCE(p.juros_multa, 0) - COALESCE(p.valor_pago, 0) ELSE 0 END), 0) AS saldo
            FROM vendas v LEFT JOIN parcelas p ON p.venda_id = v.id
            WHERE v.cliente_id = ?
            """,
            (cliente_id,),
        ).fetchone()

        if info["vendas"] > 0:
            if not forcar:
                raise HTTPException(
                    status_code=409,
                    detail=(f"Este cliente possui {info['vendas']} venda(s) e R$ {info['saldo']:.2f} em aberto. "
                            "Excluir apagará também as vendas e parcelas dele (envie ?forcar=true para confirmar)."),
                )
            # cópia de segurança antes de apagar dados financeiros
            copiar_banco(BACKUP_DIR / f"antes_excluir_cliente_{datetime.now().strftime('%Y-%m-%d_%H%M%S')}.db")
            conn.execute("DELETE FROM vendas WHERE cliente_id = ?", (cliente_id,))

        conn.execute("DELETE FROM clientes WHERE id = ?", (cliente_id,))
        return {"mensagem": "Cliente excluído."}


# ---------------------------------------------------------------------------
# Vendas e parcelas
# ---------------------------------------------------------------------------

@app.post("/vendas", status_code=201)
def criar_venda(dados: VendaIn):
    with get_conn() as conn:
        cliente = conn.execute("SELECT id FROM clientes WHERE id = ?", (dados.cliente_id,)).fetchone()
        if not cliente:
            raise HTTPException(status_code=404, detail="Cliente não encontrado.")

        cur = conn.execute(
            """INSERT INTO vendas (cliente_id, produto, tipo_compra, valor_total, qtd_parcelas)
               VALUES (?, ?, ?, ?, ?)""",
            (dados.cliente_id, dados.produto.strip(), dados.tipo_compra, dados.valor_total, dados.qtd_parcelas),
        )
        venda_id = cur.lastrowid

        valor_base = round(dados.valor_total / dados.qtd_parcelas, 2)
        for i in range(dados.qtd_parcelas):
            venc = dados.primeiro_vencimento + relativedelta(months=i)
            valor = (
                round(dados.valor_total - valor_base * (dados.qtd_parcelas - 1), 2)
                if i == dados.qtd_parcelas - 1
                else valor_base
            )
            conn.execute(
                """INSERT INTO parcelas
                   (venda_id, numero_parcela, total_parcelas, vencimento, valor_original)
                   VALUES (?, ?, ?, ?, ?)""",
                (venda_id, i + 1, dados.qtd_parcelas, venc.isoformat(), valor),
            )

        return {"id": venda_id, "mensagem": "Venda e parcelas criadas com sucesso."}


@app.get("/vendas/{venda_id}/carne")
def dados_carne(venda_id: int, apenas_abertas: bool = False):
    """Dados para imprimir o carnê de pagamento de uma venda (somente leitura)."""
    with get_conn() as conn:
        v = conn.execute(
            """SELECT v.id, v.produto, v.valor_total, v.qtd_parcelas, datetime(v.criado_em, 'localtime') AS emitido_em,
                      c.nome AS cliente_nome, c.cpf AS cliente_cpf, c.telefone AS cliente_telefone, c.observacao AS cliente_endereco
               FROM vendas v JOIN clientes c ON c.id = v.cliente_id WHERE v.id = ?""", (venda_id,)).fetchone()
        if not v:
            raise HTTPException(status_code=404, detail="Venda não encontrada.")
        cfg = conn.execute("SELECT nome_loja, endereco_loja, telefone_loja, cnpj_loja FROM config_loja WHERE id = 1").fetchone()
        sql = "SELECT numero_parcela, total_parcelas, vencimento, valor_original, status FROM parcelas WHERE venda_id = ?"
        if apenas_abertas:
            sql += " AND status != 'PAGA'"
        ps = conn.execute(sql + " ORDER BY numero_parcela", (venda_id,)).fetchall()
        return {"empresa": dict(cfg), "venda": dict(v), "parcelas": [dict(p) for p in ps]}


@app.delete("/vendas/{venda_id}")
def excluir_venda(venda_id: int, forcar: bool = False):
    with get_conn() as conn:
        pagas = conn.execute(
            "SELECT COUNT(*) AS total FROM parcelas WHERE venda_id = ? AND COALESCE(valor_pago, 0) > 0",
            (venda_id,),
        ).fetchone()["total"]

        if pagas > 0 and not forcar:
            raise HTTPException(
                status_code=409,
                detail="Esta venda possui pagamentos registrados. Envie ?forcar=true para confirmar a exclusão.",
            )

        cur = conn.execute("DELETE FROM vendas WHERE id = ?", (venda_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Venda não encontrada.")
        return {"mensagem": "Venda excluída."}


@app.get("/parcelas")
def listar_parcelas(status: Optional[str] = None, busca: Optional[str] = None):
    query = """
        SELECT p.*, v.produto, v.tipo_compra, v.cliente_id, v.valor_total AS venda_valor_total,
               c.nome AS cliente_nome, c.cpf AS cliente_cpf,
               c.telefone AS cliente_telefone, c.email AS cliente_email,
               c.observacao AS cliente_observacao,
               ROUND(p.valor_original + COALESCE(p.juros_multa, 0) - COALESCE(p.valor_pago, 0), 2) AS saldo_total
        FROM parcelas p
        JOIN vendas v ON v.id = p.venda_id
        JOIN clientes c ON c.id = v.cliente_id
        WHERE 1=1
    """
    params = []
    if status:
        query += " AND p.status = ?"
        params.append(status.upper())
    if busca:
        query += " AND (c.nome LIKE ? OR v.produto LIKE ? OR c.observacao LIKE ?)"
        termo = f"%{busca.strip()}%"
        params.extend([termo, termo, termo])

    query += " ORDER BY p.vencimento ASC, p.numero_parcela ASC"

    with get_conn() as conn:
        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]


def calcular_encargos(base: float, vencimento: date, data_ref: date, multa_pct: float, juros_mes_pct: float) -> dict:
    """Multa única + juros simples pró-rata por dia (mês de 30 dias) sobre o saldo em atraso."""
    dias = (data_ref - vencimento).days
    if dias <= 0 or base <= 0:
        return {"dias_atraso": max(dias, 0), "multa": 0.0, "juros": 0.0, "total": 0.0}
    multa = round(base * multa_pct / 100.0, 2)
    juros = round(base * (juros_mes_pct / 100.0) / 30.0 * dias, 2)
    return {"dias_atraso": dias, "multa": multa, "juros": juros, "total": round(multa + juros, 2)}


@app.get("/parcelas/{parcela_id}/encargos")
def encargos_parcela(parcela_id: int, data: Optional[date] = None):
    data_ref = data or date.today()
    with get_conn() as conn:
        p = conn.execute("SELECT * FROM parcelas WHERE id = ?", (parcela_id,)).fetchone()
        cfg = conn.execute(
            "SELECT multa_percentual, juros_mensal_percentual FROM config_loja WHERE id = 1"
        ).fetchone()
    if not p:
        raise HTTPException(status_code=404, detail="Parcela não encontrada.")

    ja_cobrado = round(float(p["juros_multa"] or 0), 2)
    pago = round(float(p["valor_pago"] or 0), 2)
    saldo_principal = max(0.0, round(float(p["valor_original"]) - pago, 2))
    multa_pct = float(cfg["multa_percentual"] if cfg["multa_percentual"] is not None else 2.0)
    juros_pct = float(cfg["juros_mensal_percentual"] if cfg["juros_mensal_percentual"] is not None else 1.0)
    venc = date.fromisoformat(p["vencimento"])

    if ja_cobrado > 0:
        # encargos já foram lançados em um pagamento parcial anterior: não cobra de novo
        calc = {"dias_atraso": max((data_ref - venc).days, 0), "multa": 0.0, "juros": 0.0, "total": 0.0}
    else:
        calc = calcular_encargos(saldo_principal, venc, data_ref, multa_pct, juros_pct)

    saldo_atual = round(float(p["valor_original"]) + ja_cobrado - pago, 2)
    return {
        **calc,
        "multa_percentual": multa_pct,
        "juros_mensal_percentual": juros_pct,
        "ja_cobrado": ja_cobrado,
        "saldo_atual": saldo_atual,
        "saldo_com_encargos": round(max(0.0, saldo_atual) + calc["total"], 2),
    }


@app.patch("/parcelas/{parcela_id}/pagar")
def registrar_pagamento(parcela_id: int, dados: PagamentoIn):
    with get_conn() as conn:
        parcela = conn.execute("SELECT * FROM parcelas WHERE id = ?", (parcela_id,)).fetchone()
        if not parcela:
            raise HTTPException(status_code=404, detail="Parcela não encontrada.")
        if parcela["status"] == "PAGA":
            raise HTTPException(status_code=409, detail="Esta parcela já está paga.")

        juros_acum = round(float(parcela["juros_multa"] or 0) + dados.juros_multa, 2)
        novo_pago = round(float(parcela["valor_pago"] or 0) + dados.valor_pago, 2)
        total_devido = round(float(parcela["valor_original"]) + juros_acum, 2)

        if novo_pago > total_devido + 0.009:
            saldo = total_devido - float(parcela["valor_pago"] or 0)
            raise HTTPException(
                status_code=400,
                detail=f"O valor pago passa do saldo da parcela (saldo: R$ {saldo:.2f}).",
            )
        novo_status = "PAGA" if novo_pago >= total_devido - 0.009 else "PARCIAL"

        conn.execute(
            """UPDATE parcelas
               SET valor_pago = ?, juros_multa = ?, status = ?, data_pagamento = ?
               WHERE id = ?""",
            (novo_pago, juros_acum, novo_status, dados.data_pagamento.isoformat(), parcela_id),
        )
        conn.execute(
            "INSERT INTO pagamentos (parcela_id, valor, juros_multa, data_pagamento) VALUES (?, ?, ?, ?)",
            (parcela_id, dados.valor_pago, dados.juros_multa, dados.data_pagamento.isoformat()),
        )
        return {"id": parcela_id, "status": novo_status, "valor_pago": novo_pago}


@app.patch("/parcelas/{parcela_id}/avisar")
def registrar_aviso(parcela_id: int, canal: str = "WHATSAPP"):
    with get_conn() as conn:
        agora = datetime.now().isoformat(timespec="seconds")
        cur = conn.execute(
            "UPDATE parcelas SET avisado_em = ?, canal_aviso = ? WHERE id = ?",
            (agora, canal.upper(), parcela_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Parcela não encontrada.")
        return {"id": parcela_id, "avisado_em": agora, "canal": canal.upper()}


# ---------------------------------------------------------------------------
# Agendamento de estoque / galpão
# ---------------------------------------------------------------------------

@app.get("/galpao/agendamentos")
def listar_agendamentos_galpao(
    tipo: Optional[str] = None,
    status: Optional[str] = None,
    data_prevista: Optional[date] = None,
):
    query = "SELECT * FROM agendamentos_galpao WHERE 1=1"
    params = []

    if tipo in ("chegada", "entrega"):
        query += " AND tipo = ?"
        params.append(tipo)

    if status in ("pendente", "concluido", "cancelado"):
        query += " AND status = ?"
        params.append(status)

    if data_prevista:
        query += " AND data_prevista = ?"
        params.append(data_prevista.isoformat())

    query += """
        ORDER BY
            CASE status WHEN 'pendente' THEN 0 WHEN 'concluido' THEN 1 ELSE 2 END,
            data_prevista ASC,
            id DESC
    """

    with get_conn() as conn:
        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]


@app.post("/galpao/agendamentos", status_code=201)
def criar_agendamento_galpao(dados: AgendamentoGalpaoCreate):
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO agendamentos_galpao
               (tipo, item, quantidade, data_prevista, referencia, status, observacao)
               VALUES (?, ?, ?, ?, ?, 'pendente', ?)""",
            (
                dados.tipo,
                dados.item.strip(),
                dados.quantidade,
                dados.data_prevista.isoformat(),
                (dados.referencia or "").strip(),
                (dados.observacao or "").strip(),
            ),
        )
        novo_id = cur.lastrowid
        row = conn.execute(
            "SELECT * FROM agendamentos_galpao WHERE id = ?", (novo_id,)
        ).fetchone()
        return dict(row)


@app.patch("/galpao/agendamentos/{agendamento_id}/status")
def atualizar_status_agendamento_galpao(agendamento_id: int, payload: AgendamentoGalpaoStatus):
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE agendamentos_galpao SET status = ? WHERE id = ?",
            (payload.status, agendamento_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Agendamento não encontrado.")
        row = conn.execute(
            "SELECT * FROM agendamentos_galpao WHERE id = ?", (agendamento_id,)
        ).fetchone()
        return dict(row)


@app.delete("/galpao/agendamentos/{agendamento_id}")
def excluir_agendamento_galpao(agendamento_id: int):
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM agendamentos_galpao WHERE id = ?", (agendamento_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Agendamento não encontrado.")
        return {"mensagem": "Agendamento excluído com sucesso."}


# ---------------------------------------------------------------------------
# Relatórios e extrato
# ---------------------------------------------------------------------------

@app.get("/relatorios/mensal")
def relatorio_mensal(ano_mes: str):
    """Ex.: ano_mes = '2026-11'"""
    if not re.fullmatch(r"\d{4}-\d{2}", ano_mes or ""):
        raise HTTPException(status_code=400, detail="Mês inválido. Use o formato AAAA-MM.")
    with get_conn() as conn:
        recebido = conn.execute(
            """
            SELECT COALESCE(SUM(valor), 0) AS total_recebido,
                   COALESCE(SUM(juros_multa), 0) AS total_juros
            FROM pagamentos
            WHERE strftime('%Y-%m', data_pagamento) = ?
            """,
            (ano_mes,),
        ).fetchone()

        por_cliente = conn.execute(
            """
            SELECT c.id AS cliente_id,
                   c.nome AS cliente_nome,
                   c.telefone,
                   COALESCE(SUM(CASE WHEN p.status != 'PAGA'
                       THEN p.valor_original + COALESCE(p.juros_multa, 0) - COALESCE(p.valor_pago, 0) ELSE 0 END), 0) AS saldo_aberto,
                   COALESCE(SUM(CASE WHEN p.status != 'PAGA' AND date(p.vencimento) < date('now', 'localtime')
                       THEN p.valor_original + COALESCE(p.juros_multa, 0) - COALESCE(p.valor_pago, 0) ELSE 0 END), 0) AS valor_atrasado
            FROM clientes c
            LEFT JOIN vendas v ON v.cliente_id = c.id
            LEFT JOIN parcelas p ON p.venda_id = v.id
            GROUP BY c.id, c.nome, c.telefone
            HAVING saldo_aberto > 0 OR valor_atrasado > 0
            ORDER BY valor_atrasado DESC, c.nome ASC
            """,
        ).fetchall()

        return {
            "ano_mes": ano_mes,
            "total_recebido": round(recebido["total_recebido"], 2),
            "total_juros": round(recebido["total_juros"], 2),
            "clientes_devedores": [dict(r) for r in por_cliente],
        }


@app.get("/clientes/{cliente_id}/extrato")
def extrato_cliente(cliente_id: int):
    with get_conn() as conn:
        cliente = conn.execute("SELECT * FROM clientes WHERE id = ?", (cliente_id,)).fetchone()
        if not cliente:
            raise HTTPException(status_code=404, detail="Cliente não encontrado.")

        parcelas_cli = conn.execute(
            """
            SELECT p.*, v.produto, v.tipo_compra, v.valor_total AS venda_valor_total,
                   ROUND(p.valor_original + COALESCE(p.juros_multa, 0) - COALESCE(p.valor_pago, 0), 2) AS saldo_total
            FROM parcelas p
            JOIN vendas v ON v.id = p.venda_id
            WHERE v.cliente_id = ?
            ORDER BY p.vencimento ASC, p.numero_parcela ASC
            """,
            (cliente_id,),
        ).fetchall()

        return {
            "cliente": dict(cliente),
            "parcelas": [dict(r) for r in parcelas_cli],
        }


# ---------------------------------------------------------------------------
# Backup
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Mensagens de WhatsApp (modelos, prévia e histórico)
# ---------------------------------------------------------------------------

SEP = "━━━━━━━━━━━━━━━━━━"
_RODAPE = "Atenciosamente,\n*{{empresa}}*"
_PIX = "@@\n*PAGAMENTO VIA PIX*\nChave Pix: *{{chave_pix}}*\nPix Copia e Cola:\n{{pix_copia_cola}}\n@@\n"
MODELOS_PADRAO = {
    "lembrete": ("Lembrete de vencimento",
        "*{{empresa}}*\n@@\n*LEMBRETE DE VENCIMENTO*\n\nPrezado(a) *{{cliente}}*,\n\nInformamos que a parcela *{{parcela}}/{{total_parcelas}}* "
        "vencerá em breve.\n\nValor: *{{valor}}*\nVencimento: *{{vencimento}}*\n" + _PIX +
        "Caso o pagamento já tenha sido efetuado, desconsidere esta mensagem.\n\n" + _RODAPE),
    "vencimento_hoje": ("Aviso de vencimento no dia",
        "*{{empresa}}*\n@@\n*VENCIMENTO HOJE*\n\nPrezado(a) *{{cliente}}*,\n\nA parcela *{{parcela}}/{{total_parcelas}}* "
        "vence *hoje*.\n\nValor: *{{valor}}*\nVencimento: *{{vencimento}}*\n" + _PIX +
        "Agradecemos a sua atenção.\n\n" + _RODAPE),
    "atraso": ("Aviso de parcela em atraso",
        "*{{empresa}}*\n@@\n*PARCELA EM ATRASO*\n\nPrezado(a) *{{cliente}}*,\n\nConstatamos que a parcela *{{parcela}}/{{total_parcelas}}*, "
        "com vencimento em *{{vencimento}}*, encontra-se em atraso há *{{dias_atraso}} dia(s)*.\n\nValor atualizado: *{{valor}}*\n"
        "Saldo devedor total: *{{saldo_devedor}}*\n" + _PIX +
        "Solicitamos a regularização o mais breve possível. Caso já tenha pago, envie-nos o comprovante.\n\n" + _RODAPE),
    "confirmacao": ("Confirmação de pagamento",
        "*{{empresa}}*\n@@\n*PAGAMENTO CONFIRMADO*\n\nPrezado(a) *{{cliente}}*,\n\nConfirmamos o recebimento da parcela "
        "*{{parcela}}/{{total_parcelas}}*.\n\nValor pago: *{{valor}}*\nData do pagamento: *{{data_pagamento}}*\n"
        "Saldo devedor restante: *{{saldo_devedor}}*\n@@\nAgradecemos pela confiança e pela pontualidade.\n\n" + _RODAPE),
    "extrato": ("Envio de extrato financeiro",
        "*{{empresa}}*\n@@\n*EXTRATO FINANCEIRO*\n\nPrezado(a) *{{cliente}}*,\n\nSegue o resumo das parcelas em aberto:\n\n"
        "{{lista_parcelas}}\n\nSaldo devedor: *{{saldo_devedor}}*\n" + _PIX + _RODAPE),
}
TIPOS_MSG = list(MODELOS_PADRAO)
PLACEHOLDERS = ["empresa", "cliente", "parcela", "total_parcelas", "valor", "vencimento", "data_pagamento",
                "chave_pix", "pix_copia_cola", "saldo_devedor", "dias_atraso", "lista_parcelas"]


def _brl(v) -> str:
    return "R$ " + f"{float(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _data_br(iso) -> str:
    return date.fromisoformat(str(iso)[:10]).strftime("%d/%m/%Y") if iso else ""


def _corpo_modelo(conn, tipo: str) -> str:
    row = conn.execute("SELECT corpo FROM mensagens_modelos WHERE tipo = ?", (tipo,)).fetchone()
    return row["corpo"] if row else MODELOS_PADRAO[tipo][1]


def _saldo_cliente(conn, cliente_id: int) -> float:
    r = conn.execute(
        """SELECT COALESCE(SUM(p.valor_original + COALESCE(p.juros_multa, 0) - COALESCE(p.valor_pago, 0)), 0) AS s
           FROM parcelas p JOIN vendas v ON v.id = p.venda_id
           WHERE v.cliente_id = ? AND p.status != 'PAGA'""", (cliente_id,)).fetchone()
    return round(float(r["s"]), 2)


def _montar_mensagem(tipo: str, parcela_id, cliente_id) -> dict:
    if tipo not in MODELOS_PADRAO:
        raise HTTPException(status_code=400, detail="Tipo de mensagem inválido.")
    with get_conn() as conn:
        cfg = conn.execute("SELECT * FROM config_loja WHERE id = 1").fetchone()
        dados = {"empresa": (cfg["nome_loja"] or "").upper(), "chave_pix": cfg["chave_pix"] or "", "pix_copia_cola": "",
                 "parcela": "", "total_parcelas": "", "valor": "", "vencimento": "", "data_pagamento": "",
                 "dias_atraso": "0", "lista_parcelas": ""}
        p = None
        if tipo != "extrato":
            if not parcela_id:
                raise HTTPException(status_code=400, detail="Informe a parcela.")
            p = conn.execute(
                """SELECT p.*, v.cliente_id FROM parcelas p JOIN vendas v ON v.id = p.venda_id WHERE p.id = ?""",
                (parcela_id,)).fetchone()
            if not p:
                raise HTTPException(status_code=404, detail="Parcela não encontrada.")
            cliente_id = p["cliente_id"]
        cli = conn.execute("SELECT * FROM clientes WHERE id = ?", (cliente_id,)).fetchone()
        if not cli:
            raise HTTPException(status_code=404, detail="Cliente não encontrado.")
        dados["cliente"] = cli["nome"]
        dados["saldo_devedor"] = _brl(_saldo_cliente(conn, cliente_id))
        valor_pix = None
        if p:
            dados.update(parcela=str(p["numero_parcela"]), total_parcelas=str(p["total_parcelas"]), vencimento=_data_br(p["vencimento"]))
            if tipo == "confirmacao":
                pg = conn.execute("SELECT valor, data_pagamento FROM pagamentos WHERE parcela_id = ? ORDER BY id DESC LIMIT 1", (parcela_id,)).fetchone()
                dados["valor"] = _brl(pg["valor"] if pg else (p["valor_pago"] or 0))
                dados["data_pagamento"] = _data_br(pg["data_pagamento"] if pg else p["data_pagamento"])
            else:
                enc = encargos_parcela(parcela_id)  # leitura: não altera nenhum cálculo
                valor_pix = enc["saldo_com_encargos"]
                dados["valor"] = _brl(valor_pix)
                dados["dias_atraso"] = str(enc["dias_atraso"])
        else:
            abertas = conn.execute(
                """SELECT p.numero_parcela, p.total_parcelas, p.vencimento,
                          p.valor_original + COALESCE(p.juros_multa, 0) - COALESCE(p.valor_pago, 0) AS saldo
                   FROM parcelas p JOIN vendas v ON v.id = p.venda_id
                   WHERE v.cliente_id = ? AND p.status != 'PAGA' ORDER BY p.vencimento LIMIT 24""", (cliente_id,)).fetchall()
            dados["lista_parcelas"] = "\n".join(
                f"• Parcela {a['numero_parcela']}/{a['total_parcelas']} — {_data_br(a['vencimento'])} — *{_brl(a['saldo'])}*" for a in abertas
            ) or "Nenhuma parcela em aberto."
        if tipo not in ("confirmacao",) and (cfg["chave_pix"] or ""):
            try:
                dados["pix_copia_cola"] = gerar_brcode_pix(cfg["chave_pix"], cfg["recebedor_pix"] or cfg["nome_loja"] or "",
                                                          cfg["cidade_pix"] or "COARI", valor_pix, f"P{parcela_id or 0}")
            except HTTPException:
                pass
        corpo = _corpo_modelo(conn, tipo).replace("@@", SEP)
        texto = re.sub(r"\{\{(\w+)\}\}", lambda mt: str(dados.get(mt.group(1), "")), corpo)
        digitos = re.sub(r"\D", "", cli["telefone"] or "")
        if digitos and not (digitos.startswith("55") and len(digitos) >= 12):
            digitos = "55" + digitos
        return {"tipo": tipo, "mensagem": texto, "cliente_id": cliente_id, "cliente_nome": cli["nome"],
                "parcela_id": parcela_id, "telefone": digitos, "telefone_valido": len(digitos) >= 12}


class PreviaIn(BaseModel):
    tipo: str
    parcela_id: Optional[int] = None
    cliente_id: Optional[int] = None


class RegistroMsgIn(BaseModel):
    tipo: str
    parcela_id: Optional[int] = None
    cliente_id: int
    cliente_nome: str = ""
    telefone: str = ""
    mensagem: str = Field(..., min_length=1)
    forcar: bool = False


class StatusMsgIn(BaseModel):
    status: Literal["ENVIADA", "FALHOU", "CANCELADA"]
    erro: Optional[str] = None


class ModeloIn(BaseModel):
    corpo: str = Field(..., min_length=5, max_length=4000)


@app.get("/mensagens/modelos")
def listar_modelos():
    with get_conn() as conn:
        itens = [{"tipo": t, "titulo": MODELOS_PADRAO[t][0], "padrao": MODELOS_PADRAO[t][1].replace("@@", SEP),
                  "corpo": _corpo_modelo(conn, t).replace("@@", SEP),
                  "personalizado": conn.execute("SELECT 1 FROM mensagens_modelos WHERE tipo = ?", (t,)).fetchone() is not None}
                 for t in TIPOS_MSG]
    return {"modelos": itens, "campos": PLACEHOLDERS}


@app.put("/mensagens/modelos/{tipo}")
def salvar_modelo(tipo: str, dados: ModeloIn):
    if tipo not in MODELOS_PADRAO:
        raise HTTPException(status_code=404, detail="Modelo inexistente.")
    with get_conn() as conn:
        conn.execute("INSERT INTO mensagens_modelos (tipo, corpo) VALUES (?, ?) ON CONFLICT(tipo) DO UPDATE SET corpo = excluded.corpo, atualizado_em = CURRENT_TIMESTAMP",
                     (tipo, dados.corpo))
    return {"mensagem": "Modelo salvo."}


@app.delete("/mensagens/modelos/{tipo}")
def restaurar_modelo(tipo: str):
    with get_conn() as conn:
        conn.execute("DELETE FROM mensagens_modelos WHERE tipo = ?", (tipo,))
    return {"mensagem": "Modelo padrão restaurado."}


@app.post("/mensagens/previa")
def previa_mensagem(dados: PreviaIn):
    return _montar_mensagem(dados.tipo, dados.parcela_id, dados.cliente_id)


@app.post("/mensagens/registrar", status_code=201)
def registrar_mensagem(dados: RegistroMsgIn):
    if dados.tipo not in MODELOS_PADRAO:
        raise HTTPException(status_code=400, detail="Tipo de mensagem inválido.")
    with get_conn() as conn:
        if not dados.forcar:
            ja = conn.execute(
                """SELECT criado_em FROM mensagens_historico WHERE tipo = ? AND status = 'ENVIADA'
                   AND COALESCE(parcela_id, 0) = ? AND cliente_id = ? AND date(criado_em) = date('now', 'localtime') LIMIT 1""",
                (dados.tipo, dados.parcela_id or 0, dados.cliente_id)).fetchone()
            if ja:
                raise HTTPException(status_code=409, detail=f"Esta mensagem já foi enviada hoje às {str(ja['criado_em'])[11:16]}. Deseja enviar novamente?")
        cur = conn.execute(
            """INSERT INTO mensagens_historico (parcela_id, cliente_id, cliente_nome, telefone, tipo, mensagem)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (dados.parcela_id, dados.cliente_id, dados.cliente_nome, dados.telefone, dados.tipo, dados.mensagem))
        return {"id": cur.lastrowid}


@app.patch("/mensagens/historico/{msg_id}/status")
def status_mensagem(msg_id: int, dados: StatusMsgIn):
    with get_conn() as conn:
        row = conn.execute("SELECT parcela_id FROM mensagens_historico WHERE id = ?", (msg_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Registro não encontrado.")
        conn.execute("UPDATE mensagens_historico SET status = ?, erro = ? WHERE id = ?", (dados.status, dados.erro, msg_id))
        if dados.status == "ENVIADA" and row["parcela_id"]:
            conn.execute("UPDATE parcelas SET avisado_em = ?, canal_aviso = 'WHATSAPP' WHERE id = ?",
                         (datetime.now().isoformat(timespec="seconds"), row["parcela_id"]))
    return {"id": msg_id, "status": dados.status}


@app.get("/mensagens/historico")
def historico_mensagens(cliente_id: Optional[int] = None, limite: int = 300):
    q, params = "SELECT id, criado_em, parcela_id, cliente_id, cliente_nome, telefone, tipo, status, erro FROM mensagens_historico", []
    if cliente_id:
        q += " WHERE cliente_id = ?"; params.append(cliente_id)
    q += " ORDER BY id DESC LIMIT ?"; params.append(min(max(limite, 1), 1000))
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(q, params).fetchall()]


# ---------------------------------------------------------------------------
# Atualizações (releases do GitHub)
# ---------------------------------------------------------------------------

REPO_ATUALIZACOES = os.environ.get("CREDIARIO_REPO", "caio-vinicius1/crediario-api")
ARQ_INSTALADOR = "Instalador_Crediario_JS.exe"
_cache_atualizacao = {"t": 0.0, "dados": None}


def _versao_tupla(texto: str):
    mt = re.search(r"(\d+)\.(\d+)\.(\d+)", texto or "")
    return tuple(int(x) for x in mt.groups()) if mt else (0, 0, 0)


def _buscar_ultima_release() -> dict:
    req = urllib.request.Request(
        f"https://api.github.com/repos/{REPO_ATUALIZACOES}/releases/latest",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "CrediarioJS-Atualizador"})
    with urllib.request.urlopen(req, timeout=6) as r:
        return json.loads(r.read().decode("utf-8"))


@app.get("/atualizacao/verificar")
def verificar_atualizacao(forcar: bool = False):
    """Consulta a última release publicada. O resultado fica em cache por 6 horas (a menos que forcar=true)."""
    if not forcar and _cache_atualizacao["dados"] and time.time() - _cache_atualizacao["t"] < 6 * 3600:
        return _cache_atualizacao["dados"]
    base = {"versao_atual": APP_VERSION, "disponivel": False}
    try:
        rel = _buscar_ultima_release()
    except Exception:
        return {**base, "erro": "Não foi possível verificar (sem internet, ou nenhuma versão publicada)."}
    tag = rel.get("tag_name") or ""
    asset = next((a for a in rel.get("assets", []) if a.get("name", "").lower() == ARQ_INSTALADOR.lower()), None)
    corpo = rel.get("body") or ""
    achou = re.search(r"sha256:\s*([0-9a-fA-F]{64})", corpo)
    nova = _versao_tupla(tag) > _versao_tupla(APP_VERSION)
    dados = {**base, "ultima": tag.lstrip("v"), "disponivel": bool(nova and asset and achou), "notas": re.sub(r"\n*sha256:.*", "", corpo)[:1500],
             "url": asset["browser_download_url"] if asset else None, "tamanho": asset.get("size") if asset else None,
             "sha256": achou.group(1).lower() if achou else None, "publicada_em": rel.get("published_at")}
    _cache_atualizacao.update(t=time.time(), dados=dados)
    return dados


@app.post("/atualizacao/instalar")
def instalar_atualizacao():
    """Baixa o instalador da última versão, confere o sha256, faz backup e executa a atualização."""
    info = verificar_atualizacao(forcar=True)
    if not info.get("disponivel"):
        raise HTTPException(status_code=400, detail="Não há atualização disponível.")
    url = info["url"]
    if not url.startswith(f"https://github.com/{REPO_ATUALIZACOES}/releases/download/"):
        raise HTTPException(status_code=400, detail="Endereço de download não permitido.")
    pasta = Path(tempfile.gettempdir()) / "CrediarioJS_atualizacao"
    pasta.mkdir(parents=True, exist_ok=True)
    destino = pasta / ARQ_INSTALADOR
    h = hashlib.sha256()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "CrediarioJS-Atualizador"})
        with urllib.request.urlopen(req, timeout=60) as r, open(destino, "wb") as f:
            total = 0
            while True:
                bloco = r.read(1024 * 256)
                if not bloco:
                    break
                total += len(bloco)
                if total > 400 * 1024 * 1024:
                    raise ValueError("arquivo grande demais")
                h.update(bloco)
                f.write(bloco)
    except Exception as exc:
        destino.unlink(missing_ok=True)
        raise HTTPException(status_code=502, detail=f"Falha ao baixar a atualização: {exc}")
    if h.hexdigest().lower() != info["sha256"]:
        destino.unlink(missing_ok=True)
        raise HTTPException(status_code=502, detail="O arquivo baixado não confere com o publicado (sha256). A atualização foi cancelada.")
    try:
        backup_automatico()
    except Exception:
        pass
    flags = (0x00000008 | 0x00000200) if os.name == "nt" else 0  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([str(destino), "/SILENT", "/NOCANCEL", "/SP-"], creationflags=flags, close_fds=True)
    threading.Timer(1.5, lambda: os._exit(0)).start()
    return {"mensagem": "Instalando a atualização. O sistema vai fechar e abrir de novo sozinho."}


@app.get("/backup/status")
def backup_status():
    arquivos = sorted(BACKUP_DIR.glob("crediario_*.db"))
    return {
        "pasta_local": str(BACKUP_DIR),
        "quantidade": len(arquivos),
        "ultimo_local": ULTIMO_BACKUP["local"],
        "ultimo_extra": ULTIMO_BACKUP["extra"],
        "erro_extra": ULTIMO_BACKUP["erro_extra"],
        "pasta_extra": _pasta_backup_extra(),
    }


@app.post("/backup/agora")
def backup_agora():
    backup_automatico()
    return backup_status()


@app.get("/backup/baixar-db")
def baixar_backup_db():
    nome = f"backup_crediario_{datetime.now().strftime('%Y-%m-%d_%H%M')}.db"
    tmp = DATA_DIR / "download_tmp.db"
    copiar_banco(tmp)
    return FileResponse(
        tmp, media_type="application/octet-stream", filename=nome,
        headers={"Cache-Control": "no-store"},
    )


@app.post("/backup/restaurar-db")
async def restaurar_backup_db(request: Request):
    dados = await request.body()
    if len(dados) < 1024 or not dados.startswith(b"SQLite format 3"):
        raise HTTPException(status_code=400, detail="Arquivo inválido: não é um backup (.db) do sistema.")

    tmp = DATA_DIR / "restaurar_tmp.db"
    tmp.write_bytes(dados)
    try:
        chk = sqlite3.connect(str(tmp))
        try:
            tabelas = {r[0] for r in chk.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if not {"clientes", "vendas", "parcelas"}.issubset(tabelas):
                raise HTTPException(status_code=400, detail="Este arquivo não é um backup do sistema de crediário.")
            if chk.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise HTTPException(status_code=400, detail="O arquivo de backup está corrompido.")
        finally:
            chk.close()

        stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        copiar_banco(BACKUP_DIR / f"antes_restaurar_{stamp}.db")

        with get_conn() as conn:
            row = conn.execute("SELECT senha_hash, senha_salt FROM config_loja WHERE id = 1").fetchone()
            cred = (row["senha_hash"], row["senha_salt"]) if row else (None, None)

        src = sqlite3.connect(str(tmp))
        dst = sqlite3.connect(DB_PATH, timeout=15)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()

        init_db()
        with get_conn() as conn:
            conn.execute("UPDATE config_loja SET senha_hash = ?, senha_salt = ? WHERE id = 1", cred)
    finally:
        try:
            tmp.unlink()
        except Exception:
            pass
    return {"mensagem": "Backup restaurado com sucesso."}


@app.post("/backup/importar")
def importar_backup(payload: dict = Body(...)):
    """Importa backup .json (formato antigo ou novo). Faz uma cópia de segurança antes."""
    clientes_in = payload.get("clientes", []) or []
    parcelas_in = payload.get("parcelas", []) or []
    agend_in = payload.get("agendamentos_galpao")
    cfg_in = payload.get("config_loja")

    if not isinstance(clientes_in, list) or not isinstance(parcelas_in, list):
        raise HTTPException(status_code=400, detail="Arquivo de backup inválido.")

    copiar_banco(BACKUP_DIR / f"antes_importar_{datetime.now().strftime('%Y-%m-%d_%H%M%S')}.db")

    with get_conn() as conn:
        conn.execute("DELETE FROM parcelas")
        conn.execute("DELETE FROM vendas")
        conn.execute("DELETE FROM clientes")

        mapa_clientes = {}
        for c in clientes_in:
            cpf = (c.get("cpf") or "").strip() or None
            cur = conn.execute(
                """INSERT INTO clientes (nome, cpf, telefone, email, observacao)
                   VALUES (?, ?, ?, ?, ?)""",
                (c.get("nome"), cpf, c.get("telefone", ""), c.get("email"), c.get("observacao")),
            )
            if c.get("id") is not None:
                mapa_clientes[c["id"]] = cur.lastrowid

        # agrupa parcelas por venda para recalcular o valor total corretamente
        grupos: dict = {}
        for p in parcelas_in:
            grupos.setdefault(p.get("venda_id"), []).append(p)

        for _vid_antigo, lista in grupos.items():
            primeira = lista[0]
            cid_novo = mapa_clientes.get(primeira.get("cliente_id"))
            if not cid_novo:
                continue
            valor_total = primeira.get("venda_valor_total") or round(
                sum(float(x.get("valor_original", 0) or 0) for x in lista), 2
            )
            cur_v = conn.execute(
                """INSERT INTO vendas (cliente_id, produto, tipo_compra, valor_total, qtd_parcelas)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    cid_novo,
                    primeira.get("produto", "Item importado"),
                    primeira.get("tipo_compra", "Crediário Próprio"),
                    valor_total,
                    primeira.get("total_parcelas", len(lista)),
                ),
            )
            vid_novo = cur_v.lastrowid
            for p in lista:
                conn.execute(
                    """INSERT INTO parcelas
                       (venda_id, numero_parcela, total_parcelas, vencimento, valor_original,
                        valor_pago, juros_multa, status, data_pagamento, avisado_em, canal_aviso)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        vid_novo,
                        p.get("numero_parcela", 1),
                        p.get("total_parcelas", 1),
                        p.get("vencimento"),
                        p.get("valor_original", 0),
                        p.get("valor_pago", 0),
                        p.get("juros_multa", 0),
                        p.get("status", "PENDENTE"),
                        p.get("data_pagamento"),
                        p.get("avisado_em"),
                        p.get("canal_aviso"),
                    ),
                )

        if isinstance(agend_in, list):
            conn.execute("DELETE FROM agendamentos_galpao")
            for a in agend_in:
                if a.get("tipo") not in ("chegada", "entrega") or not a.get("item") or not a.get("data_prevista"):
                    continue
                conn.execute(
                    """INSERT INTO agendamentos_galpao
                       (tipo, item, quantidade, data_prevista, referencia, status, observacao)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        a["tipo"], a["item"], max(1, int(a.get("quantidade") or 1)), a["data_prevista"],
                        a.get("referencia") or "",
                        a.get("status") if a.get("status") in ("pendente", "concluido", "cancelado") else "pendente",
                        a.get("observacao") or "",
                    ),
                )

        if isinstance(cfg_in, dict) and cfg_in.get("nome_loja"):
            conn.execute(
                """UPDATE config_loja SET nome_loja = ?, logo_base64 = ?, qrcode_base64 = ?,
                          chave_pix = ?, recebedor_pix = ?, cidade_pix = ? WHERE id = 1""",
                (
                    cfg_in.get("nome_loja"), cfg_in.get("logo_base64") or "", cfg_in.get("qrcode_base64") or "",
                    cfg_in.get("chave_pix") or "", (cfg_in.get("recebedor_pix") or "JS ARAUJO LTDA").upper(),
                    (cfg_in.get("cidade_pix") or "COARI").upper(),
                ),
            )

        _preencher_pagamentos(conn)

    return {"mensagem": "Backup importado com sucesso."}
