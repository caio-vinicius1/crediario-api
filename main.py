from datetime import date, datetime
from dateutil.relativedelta import relativedelta  # pip install python-dateutil
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
from typing import Literal, Optional
from fastapi import Body, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
    DATA_DIR = Path(os.environ.get("LOCALAPPDATA", str(APP_DIR))) / "CrediarioJS"
else:
    APP_DIR = Path(__file__).resolve().parent
    DATA_DIR = APP_DIR

DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = str(DATA_DIR / "crediario.db")
BASE_DIR = APP_DIR

_seed_db = APP_DIR / "crediario.db"
if not Path(DB_PATH).exists() and _seed_db.exists():
    try:
        shutil.copy2(_seed_db, DB_PATH)
    except Exception:
        pass

app = FastAPI(title="API Crediário", version="1.4.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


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

        cols = [r["name"] for r in conn.execute("PRAGMA table_info(config_loja)").fetchall()]
        if "qrcode_base64" not in cols:
            conn.execute("ALTER TABLE config_loja ADD COLUMN qrcode_base64 TEXT DEFAULT ''")

        conn.execute("""
            UPDATE config_loja
            SET chave_pix = CASE WHEN COALESCE(chave_pix, '') = '' THEN '50925272000170' ELSE chave_pix END,
                nome_loja = CASE WHEN COALESCE(nome_loja, '') = '' THEN 'JS ARAÚJO LTDA' ELSE nome_loja END
            WHERE id = 1
        """)


@app.on_event("startup")
def startup():
    init_db()


@app.get("/")
def abrir_sistema():
    index_path = BASE_DIR / "index.html"
    if index_path.exists():
        return FileResponse(index_path)
    return {"mensagem": "API Crediário ativa"}


# ---------- Funções Auxiliares Pix (EMV / BRCode / CRC16) ----------

def _tlv(tag: str, value: str) -> str:
    return f"{tag}{len(value):02d}{value}"


def _normalizar_ascii_emv(texto: str, max_len: int) -> str:
    limpo = re.sub(r"[^A-Za-z0-9 .\-]", "", (texto or "").strip()).upper()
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


# ---------- Schemas ----------

class ClienteIn(BaseModel):
    nome: str = Field(..., min_length=2)
    cpf: Optional[str] = None
    telefone: str = Field(..., min_length=8)
    email: Optional[str] = None
    observacao: Optional[str] = None


class VendaIn(BaseModel):
    cliente_id: int
    produto: str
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


# ---------- Rotas de Configuração da Loja e Pix ----------

@app.get("/config/loja")
def obter_config_loja():
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM config_loja WHERE id = 1").fetchone()
        return dict(row) if row else {}


@app.put("/config/loja")
def salvar_config_loja(dados: ConfigLojaIn):
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE config_loja
            SET nome_loja = ?,
                logo_base64 = ?,
                qrcode_base64 = ?,
                chave_pix = ?,
                recebedor_pix = ?,
                cidade_pix = ?,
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
            ),
        )
        row = conn.execute("SELECT * FROM config_loja WHERE id = 1").fetchone()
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
            "valor": round(float(valor), 2) if valor is not None else None,
            "brcode": brcode,
        }


# ---------- Rotas de Clientes ----------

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
        cur = conn.execute(
            """UPDATE clientes
               SET nome = ?, cpf = ?, telefone = ?, email = ?, observacao = ?
               WHERE id = ?""",
            (dados.nome, dados.cpf, dados.telefone, dados.email, dados.observacao, cliente_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Cliente não encontrado.")
        return {"id": cliente_id, **dados.model_dump()}


# ---------- Rotas de Vendas e Parcelas ----------

@app.post("/vendas", status_code=201)
def criar_venda(dados: VendaIn):
    with get_conn() as conn:
        cliente = conn.execute("SELECT id FROM clientes WHERE id = ?", (dados.cliente_id,)).fetchone()
        if not cliente:
            raise HTTPException(status_code=404, detail="Cliente não encontrado.")

        cur = conn.execute(
            """INSERT INTO vendas (cliente_id, produto, tipo_compra, valor_total, qtd_parcelas)
               VALUES (?, ?, ?, ?, ?)""",
            (dados.cliente_id, dados.produto, dados.tipo_compra, dados.valor_total, dados.qtd_parcelas),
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


@app.delete("/vendas/{venda_id}")
def excluir_venda(venda_id: int, forcar: bool = False):
    with get_conn() as conn:
        pagas = conn.execute(
            "SELECT COUNT(*) AS total FROM parcelas WHERE venda_id = ? AND status = 'PAGA'",
            (venda_id,),
        ).fetchone()["total"]

        if pagas > 0 and not forcar:
            raise HTTPException(
                status_code=409,
                detail="Esta venda possui parcelas pagas. Envie ?forcar=true para confirmar a exclusão.",
            )

        cur = conn.execute("DELETE FROM vendas WHERE id = ?", (venda_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Venda não encontrada.")
        return {"mensagem": "Venda excluída."}


@app.get("/parcelas")
def listar_parcelas(status: Optional[str] = None, busca: Optional[str] = None):
    query = """
        SELECT p.*, v.produto, v.tipo_compra, v.cliente_id,
               c.nome AS cliente_nome, c.cpf AS cliente_cpf,
               c.telefone AS cliente_telefone, c.observacao AS cliente_observacao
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


@app.patch("/parcelas/{parcela_id}/pagar")
def registrar_pagamento(parcela_id: int, dados: PagamentoIn):
    with get_conn() as conn:
        parcela = conn.execute("SELECT * FROM parcelas WHERE id = ?", (parcela_id,)).fetchone()
        if not parcela:
            raise HTTPException(status_code=404, detail="Parcela não encontrada.")

        novo_pago = round((parcela["valor_pago"] or 0) + dados.valor_pago, 2)
        total_devido = round(parcela["valor_original"] + dados.juros_multa, 2)
        novo_status = "PAGA" if novo_pago >= total_devido else "PARCIAL"

        conn.execute(
            """UPDATE parcelas
               SET valor_pago = ?, juros_multa = ?, status = ?, data_pagamento = ?
               WHERE id = ?""",
            (novo_pago, dados.juros_multa, novo_status, dados.data_pagamento.isoformat(), parcela_id),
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


# ---------- Rotas de Agendamento de Estoque / Galpão ----------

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


# ---------- Relatórios, Extrato e Backup ----------

@app.get("/relatorios/mensal")
def relatorio_mensal(ano_mes: str):
    """Ex.: ano_mes = '2026-11'"""
    with get_conn() as conn:
        recebido = conn.execute(
            """
            SELECT COALESCE(SUM(valor_pago), 0) AS total_recebido,
                   COALESCE(SUM(juros_multa), 0) AS total_juros
            FROM parcelas
            WHERE data_pagamento IS NOT NULL
              AND strftime('%Y-%m', data_pagamento) = ?
            """,
            (ano_mes,),
        ).fetchone()

        por_cliente = conn.execute(
            """
            SELECT c.id AS cliente_id,
                   c.nome AS cliente_nome,
                   c.telefone,
                   COALESCE(SUM(CASE WHEN p.status != 'PAGA' THEN p.valor_original - COALESCE(p.valor_pago, 0) ELSE 0 END), 0) AS saldo_aberto,
                   COALESCE(SUM(CASE WHEN p.status != 'PAGA' AND date(p.vencimento) < date('now', 'localtime') THEN p.valor_original - COALESCE(p.valor_pago, 0) ELSE 0 END), 0) AS valor_atrasado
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
            SELECT p.*, v.produto, v.tipo_compra, v.valor_total AS venda_valor_total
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


@app.post("/backup/importar")
def importar_backup(payload: dict = Body(...)):
    clientes_in = payload.get("clientes", [])
    parcelas_in = payload.get("parcelas", [])

    with get_conn() as conn:
        conn.execute("DELETE FROM parcelas")
        conn.execute("DELETE FROM vendas")
        conn.execute("DELETE FROM clientes")

        mapa_clientes = {}
        for c in clientes_in:
            cur = conn.execute(
                """INSERT INTO clientes (nome, cpf, telefone, email, observacao)
                   VALUES (?, ?, ?, ?, ?)""",
                (c.get("nome"), c.get("cpf"), c.get("telefone", ""), c.get("email"), c.get("observacao")),
            )
            if c.get("id") is not None:
                mapa_clientes[c["id"]] = cur.lastrowid

        vendas_map = {}
        for p in parcelas_in:
            vid_antigo = p.get("venda_id")
            if vid_antigo not in vendas_map:
                cid_novo = mapa_clientes.get(p.get("cliente_id"))
                if not cid_novo and clientes_in:
                    cid_novo = conn.execute("SELECT id FROM clientes LIMIT 1").fetchone()["id"]
                if not cid_novo:
                    continue
                cur_v = conn.execute(
                    """INSERT INTO vendas (cliente_id, produto, tipo_compra, valor_total, qtd_parcelas)
                       VALUES (?, ?, ?, ?, ?)""",
                    (
                        cid_novo,
                        p.get("produto", "Item importado"),
                        p.get("tipo_compra", "Crediário Próprio"),
                        p.get("venda_valor_total") or p.get("valor_original", 0),
                        p.get("total_parcelas", 1),
                    ),
                )
                vendas_map[vid_antigo] = cur_v.lastrowid

            vid_novo = vendas_map.get(vid_antigo)
            if vid_novo:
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

    return {"mensagem": "Backup importado com sucesso."}