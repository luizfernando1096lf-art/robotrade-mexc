# Como contribuir

Obrigado pelo interesse no RoboTrade MEXC. O projeto é uma ferramenta educacional
de trading spot; contribuições são bem-vindas desde que preservem a clareza do
código e a segurança das chaves de API.

## Antes de abrir um PR

1. Crie uma branch a partir de `main`:
   ```powershell
   git checkout -b feat/minha-melhoria
   ```
2. Instale as dependências de desenvolvimento:
   ```powershell
   python -m pip install -r requirements.txt -r requirements-dev.txt
   ```
3. Rode os testes e o lint:
   ```powershell
   python -m unittest discover -s tests -v
   python -m ruff check app tests run.py
   python -m ruff format --check app tests run.py
   ```
4. Descreva o problema, a solução e como validou (testes, backtest, print do painel).

## Padrões do projeto

- **Português (pt-BR)** em mensagens de interface, logs, documentação e comentários.
- Python 3.11+, `from __future__ import annotations`, tipagem quando ajudar.
- Sem dependências pesadas novas (pandas, TA-Lib etc.) sem discussão prévia.
- Toda correção de comportamento deve vir com um teste de regressão em `tests/`.
- Não altere parâmetros de risco/estratégia sem apresentar os backtests comparativos
  e o racional. O projeto evita "ajuste fino" guiado por poucos trades.
- Nunca faça commit de `data/`, `.env`, chaves, banco SQLite ou logs.

## Segurança

- O modo real move dinheiro de verdade. Teste primeiro no simulador.
- Não inclua chaves de API em issues, prints, commits ou pull requests.
- Vulnerabilidades: descreva em particular para o mantenedor, não em issue pública.

## Commits

Mensagens curtas no imperativo, em português ou inglês, por exemplo:

- `corrige cache de candles para respeitar o limite pedido`
- `adiciona teste de fechamento por modo`
- `atualiza README com atalho de inicialização`
