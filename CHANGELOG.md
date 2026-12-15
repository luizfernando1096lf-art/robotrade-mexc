# Changelog

Todas as mudanças relevantes do RoboTrade MEXC. O formato segue as ideias do
[Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e o projeto usa
versionamento semântico.

## [1.1.3] - 2026-12-15

### Corrigido (auditoria de bugs)

- **Credenciais da MEXC**: `PUT /api/settings` recriava o cliente HTTP antes de
  salvar a configuração, então chaves e `base_url` novas só valiam após reiniciar
  o servidor. O cliente agora é reconstruído com a configuração já salva.
- **Preço de entrada do simulador**: o `PaperBroker` gravava o preço já acrescido
  da taxa, diferente do backtest e do fill real. Agora grava o preço de execução
  (com slippage) e desconta a taxa na quantidade.
- **Trailing stop no backtest**: era ativado por padrão quando `use_trailing` não
  era informado, divergindo do motor ao vivo. O padrão agora é desligado.
- **Curva de equity**: ticks encerrados cedo (posições cheias, sem caixa, limite
  diário) não registravam equity, deixando lacunas e uma base de perda diária
  desatualizada. O registro passou a ocorrer em todo tick.
- **Cache de candles**: um pedido menor podia receber a série inteira e um pedido
  maior recebia menos candles do que o solicitado. O cache agora respeita o limite
  e usa paginação para mais de 500 candles.
- **Fechamento por modo**: `close_position` aceitava qualquer ID, inclusive de
  posição real enquanto o app estava em modo paper (e vice-versa). Agora recusa
  posições de outro modo.
- **Compra manual**: o stop usava apenas o percentual fixo, enquanto o motor usa
  ATR com piso percentual. A compra manual passou a usar a mesma distância.
- **`/api/backtest`**: valores numéricos inválidos viravam erro 500; agora
  retornam 400 com mensagem clara.
- **Versão**: `app/config.py`, snapshot e `web/index.html` agora compartilham a
  mesma versão (1.1.3).

### Adicionado

- Testes de regressão para preço de entrada, trailing padrão, fechamento por
  modo e cache de candles.
- Lint e formatação com Ruff (`pyproject.toml`), dependências de desenvolvimento
  (`requirements-dev.txt`) e CI no GitHub Actions.
- `LICENSE`, `CONTRIBUTING.md`, `CHANGELOG.md` e `.gitattributes`.
- Guia de publicação e implantação em `docs/PUBLICACAO.md` (GitHub, releases,
  Windows, Linux/systemd, backup, atualização, rollback e segurança).
- `SECURITY.md` com política de relato de vulnerabilidades.

## [1.1.2] - 2026-12-04

- Backtest MEXC corrigido para paginar candles de 500 em 500 sem buracos.
- Cooldowns convertidos de minutos para candles corretamente (antes 60x maiores).
- Trailing stop desligado por padrão nos backtests e no motor.
- Universo reduzido para 12 pares líquidos; piso de ATR de 0,75%; volume 24h de
  3M USDT; alvo com `reward_risk` 2,5.
- Retomada automática do motor após reiniciar o servidor.
- Launcher destacado (`start.bat` + `scripts/start-server.ps1`) e instruções de
  inicialização automática no Windows.

## [1.0.0] - 2026-11

- Primeira versão: painel web, modo simulador e real, três estratégias,
  backtest, gestão de risco e persistência SQLite.
