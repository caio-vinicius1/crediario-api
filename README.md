# CrediarioJS — Sistema de Gestão de Vendas e Crediário (v1.6.5)

Aplicação desktop/web local desenvolvida para automatizar o controle de vendas, clientes, parcelas de crediário, cobranças via PIX, mensagens de WhatsApp, agendamento de galpão e backups de lojas de varejo. O projeto combina requisitos reais do comércio com **vibe coding** (desenvolvimento ágil assistido por IA), substituindo planilhas e cadernos manuais por uma interface rápida, com banco de dados local em SQLite e geração automática de QR Code / payload PIX (BR Code).

---

## Para que o projeto serve?

Comércios que vendem no crediário próprio precisam acompanhar parcelas em aberto, calcular multa e juros por atraso, manter histórico de clientes e gerar cobranças rápidas. O **CrediarioJS** centraliza essa operação em um sistema local para Windows (com janela desktop/web e opção de abertura no navegador), sem depender de mensalidades ou internet constante.

---

## O que foi desenvolvido na versão 1.6.5

* **Desenvolvimento via Vibe Coding:**
  * Todo o sistema (back-end, front-end, integração com banco de dados e scripts de empacotamento) foi **vibe codado**, unindo prototipação rápida com IA, regras reais da operação, revisão de código, testes locais e ajustes contínuos.
* **Segurança, Acesso e Backups (Back-end):**
  * API em **Python (FastAPI)** (`main.py`) com autenticação por senha (hash PBKDF2-HMAC-SHA256 com salt), controle de sessão e proteção contra acesso externo.
  * Persistência em banco relacional **SQLite** (`crediario.db`) com backups automáticos periódicos na pasta local (`%LOCALAPPDATA%\CrediarioJS\backups`), opção de pasta extra (pendrive ou nuvem), backup manual e restauração de arquivos `.db` ou `.json`.
  * Utilitário `redefinir_senha.py` para redefinir a senha de acesso sem apagar clientes, vendas ou parcelas.
* **Cobrança PIX, Encargos, Galpão e WhatsApp:**
  * Geração dinâmica de **BR Code (PIX Copia e Cola)** padrão EMV/TLV com CRC16 e **QR Code** real com o valor da parcela.
  * Cálculo automático e editável de multa e juros pró-rata por dia de atraso, além de suporte a pagamentos parciais preservando encargos anteriores.
  * Abas de **Vencimentos**, **Cobrança Externa** (rota para visitas com cópia e impressão), **Clientes** (com extrato imprimível), **Nova Venda**, **Galpão / Estoque**, **Relatórios** mensais e **Mensagens**.
  * Pré-visualização editável de mensagens de WhatsApp com 5 modelos personalizáveis (`lembrete`, `vencimento_hoje`, `atraso`, `confirmacao` e `extrato`), placeholders automáticos e histórico com confirmação de envio.
* **Execução Desktop/Web e Empacotamento Windows:**
  * Inicializador local (`server_runner.py`) que sobe o servidor FastAPI/Uvicorn em porta livre (8000–8010) e abre a interface em janela desktop/web (modo aplicativo do Edge ou `pywebview` com `--janela`) ou no navegador (`--navegador`), com ícone atualizado (`icone.ico` / `icones/`) e identidade visual (`Logotipo JS.png`).
  * Empacotamento com **PyInstaller** (`CrediarioJS.spec`) e instalador Windows via **Inno Setup** (`instalador_crediario_js.iss`), encerrando instâncias abertas antes da atualização sem perder os dados do usuário.

---

## Tecnologias Utilizadas

| Camada | Tecnologias |
| :--- | :--- |
| **Back-end** | Python 3, FastAPI, Uvicorn, SQLite3, python-dateutil, segno |
| **Front-end** | HTML5, CSS3, JavaScript (Vanilla JS), Fetch API |
| **Desktop / Empacotamento** | Microsoft Edge App Mode / WebView2, PyInstaller, Inno Setup |
| **Metodologia & Versionamento** | Vibe Coding (IA), Git & GitHub |

---

## Estrutura do Projeto

```text
crediario-api/
├── main.py                      # Rotas da API FastAPI, banco SQLite, PIX BR Code, backups e WhatsApp
├── server_runner.py             # Inicializador local, janela desktop/web e controle de instância
├── redefinir_senha.py           # Utilitário para redefinir senha no banco local
├── index.html                   # Interface completa (HTML, CSS e JS)
├── CrediarioJS.spec             # Configuração de empacotamento PyInstaller
├── instalador_crediario_js.iss  # Script de criação do instalador Windows (Inno Setup)
├── LEIA-ME.txt                  # Guia operacional e notas da versão 1.6.5
├── icone.ico                    # Ícone da aplicação
├── icones/                      # Ícones quadrados em múltiplos tamanhos
└── Logotipo JS.png              # Logotipo da loja/sistema

Como Executar Localmente
1. Clone o repositório:

git clone [https://github.com/caio-vinicius1/crediario-api.git](https://github.com/caio-vinicius1/crediario-api.git)
cd crediario-api

2. Crie e ative um ambiente virtual (opcional, mas recomendado):

python -m venv venv
venv\Scripts\activate

3. Instale as dependências:

pip install fastapi uvicorn python-dateutil segno

4. Inicie a aplicação:

python server_runner.py
(Ou execute diretamente com uvicorn main:app --reload e acesse http://127.0.0.1:8000 no navegador.)

Autor
Desenvolvido por Caio Vinícius — Estudante de Engenharia de Software com foco em desenvolvimento Back-end.
