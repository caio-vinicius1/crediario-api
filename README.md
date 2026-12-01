 # CrediarioJS — Sistema de Gestão de Vendas e Crediário

Aplicação desktop/web local desenvolvida para automatizar o controle de vendas, clientes, parcelas de crediário e cobranças via PIX de lojas de varejo. O projeto foi construído combinando engenharia de requisitos reais do comércio com **vibe coding** (desenvolvimento ágil assistido por IA), substituindo planilhas e cadernos manuais por uma interface rápida, com banco de dados local e geração automática de QR Code / payload PIX (BR Code).

---

## Para que o projeto serve?

Pequenos e médios comércios que vendem no crediário próprio enfrentam dificuldades para acompanhar parcelas em aberto, calcular juros/atrasos, manter histórico de clientes e gerar cobranças rápidas. O **CrediarioJS** centraliza toda essa operação em um sistema leve que roda localmente no Windows, sem depender de mensalidades ou internet constante.

---

## O que foi desenvolvido

* **Desenvolvimento via Vibe Coding:**
  * Todo o sistema (back-end, front-end, integração com banco de dados e scripts de empacotamento) também foi **vibe codado**, unindo prototipação rápida com IA, definição das regras de negócio reais da operação, revisão de código, testes locais e ajustes contínuos.

* **API REST e Regras de Negócio (Back-end):**
  * Construção da API em **Python (FastAPI)** (`main.py`) com validação de dados, controle de status de parcelas e persistência em banco de dados relacional **SQLite** (`crediario.db`, gerado automaticamente na primeira execução).
  * Implementação do algoritmo de geração de **BR Code (PIX Copia e Cola)** seguindo o padrão EMV/TLV do Banco Central, com cálculo dinâmico de valor, recebedor e identificador.
  * Criação do launcher de execução local (`server_runner.py`) para iniciar o servidor e abrir a interface automaticamente para o usuário final.

* **Interface Web Responsiva (Front-end):**
  * Desenvolvimento completo da interface em **HTML5, CSS3 e JavaScript puro (Vanilla JS)** (`index.html`), sem dependência de frameworks pesados.
  * Cadastro e busca de clientes com máscara automática de **CPF** e validação de campos.
  * Controle de vendas, parcelas, histórico de pagamentos e painel de configurações da loja (chave PIX, nome do recebedor e cidade).
  * Modal de cobrança PIX com exibição de QR Code, botão de cópia rápida do código e envio direto via WhatsApp.

* **Empacotamento e Distribuição Windows:**
  * Configuração de build standalone com **PyInstaller** (`CrediarioJS.spec`) e criação de instalador nativo para Windows com **Inno Setup** (`instalador_crediario_js.iss`), incluindo ícone personalizado (`icone.ico`) e identidade visual (`Logotipo JS.png`).

---

## Tecnologias Utilizadas

| Camada | Tecnologias |
| :--- | :--- |
| **Back-end** | Python 3, FastAPI, Uvicorn, SQLite3 |
| **Front-end** | HTML5, CSS3, JavaScript (ES6+), Fetch API |
| **Empacotamento** | PyInstaller, Inno Setup |
| **Metodologia & Versionamento** | Vibe Coding (IA), Git & GitHub |

---

## Estrutura do Projeto

```text
crediario-api/
├── main.py                      # Rotas da API FastAPI, banco SQLite e gerador BR Code PIX
├── server_runner.py             # Inicializador do servidor local e abertura da interface
├── index.html                   # Interface completa (HTML, CSS e JS)
├── CrediarioJS.spec             # Configuração de empacotamento PyInstaller
├── instalador_crediario_js.iss  # Script de criação do instalador Windows (Inno Setup)
├── icone.ico                    # Ícone da aplicação
├── Logotipo JS.png              # Logotipo da loja/sistema
└── .gitignore                   # Exclusão de bancos locais, cache e artefatos de build

Como Executar Localmente
1. Clone o repositório:
git clone [https://github.com/caio-vinicius1/crediario-api.git](https://github.com/caio-vinicius1/crediario-api.git)
cd crediario-api

2. Crie e ative um ambiente virtual (opcional, mas recomendado):
python -m venv venv
venv\Scripts\activate

3. Instale as dependências:
pip install fastapi uvicorn

4. inicie a aplicação:
python server_runner.py
(Ou execute diretamente com uvicorn main:app --reload e acesse http://127.0.0.1:8000 no navegador.)

Autor
Desenvolvido por Caio Vinícius — Estudante de Engenharia de Software com foco em desenvolvimento Back-end.
