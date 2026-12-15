# RoboTrade MEXC

![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)
[![CI](https://github.com/luizfernando1096lf-art/robotrade-mexc/actions/workflows/ci.yml/badge.svg)](https://github.com/luizfernando1096lf-art/robotrade-mexc/actions/workflows/ci.yml)
![Modo](https://img.shields.io/badge/mercado-spot%20MEXC-00b897)

Robô de trading **spot** para a [MEXC](https://www.mexc.com) com interface web de gerenciamento.
Analisa o mercado automaticamente (EMA, RSI, ATR, volume e canais de Donchian), abre e fecha
posições com gestão de risco e registra tudo em um banco local.

Dois modos, mesma estrutura de mercado:

| Modo | Dados | Execução | Objetivo |
| --- | --- | --- | --- |
| **Simulador** (padrão) | Cotações e candles reais da MEXC | Ordens virtuais com banca fictícia, taxas e slippage configuráveis | Estudar e validar a estratégia sem risco |
| **Real** | Cotações e candles reais da MEXC | Ordens a mercado reais na sua conta spot | Operar com capital real |

> **Aviso:** nenhum robô garante lucro. Resultados de backtest e do simulador não se repetem
> necessariamente no mercado real. Comece com valores pequenos e use as travas de risco.

---

## 1. Requisitos

- Python **3.11+** (testado em 3.13) com `pip`
- Conexão com a internet (API pública da MEXC para cotações)
- Conta na MEXC **apenas para o modo real** (o simulador funciona sem conta)

Dependências: `fastapi`, `uvicorn`, `httpx`, `numpy`. Não há etapa de build (o front-end é
HTML/CSS/JS puro, servido pelo próprio backend).

## 2. Instalação

```powershell
cd robotrade
python -m pip install -r requirements.txt
```

No Windows também é possível dar duplo clique em `start.bat` — ele instala as dependências na
primeira execução, inicia o servidor **em segundo plano** e abre o navegador. Fechar a janela do
`start.bat` não derruba mais o robô: o processo fica destacado e escreve os logs em
`data/server.out.log` e `data/server.err.log`.

Para o servidor subir sozinho quando você entrar no Windows, rode uma vez:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start-server.ps1
```

e crie um atalho para esse script em `shell:startup` (Win+R → `shell:startup`). O script não inicia
uma segunda instância se o servidor já estiver respondendo. O robô só retoma as operações se o
estado salvo for "rodando" — se você tiver clicado em *Parar*, ele continua parado após reiniciar.

> O processo em segundo plano sobrevive ao fechamento do terminal, mas **não** a um desligamento do
> Windows: por isso o atalho de inicialização é recomendado. Enquanto o servidor estiver fora do ar,
> posições abertas não têm stop gerenciado.

Para implantação em servidor Linux, publicação de releases, backup e rollback, consulte
[docs/PUBLICACAO.md](docs/PUBLICACAO.md).


## 3. Execução

```powershell
python run.py
```

Acesse **http://127.0.0.1:8090**.

Variáveis de ambiente opcionais:

| Variável | Padrão | Descrição |
| --- | --- | --- |
| `HOST` | `127.0.0.1` | Interface de rede. Use `0.0.0.0` só em rede confiável |
| `PORT` | `8090` | Porta HTTP |
| `OPEN_BROWSER` | `1` | `0` desativa a abertura automática do navegador |
| `ROBOTRADE_DATA_DIR` | `./data` | Pasta do banco SQLite e dados locais |

```powershell
$env:PORT="9000"; $env:OPEN_BROWSER="0"; python run.py
```

Alternativamente, copie `.env.example` para `.env` e edite os valores — o `run.py` carrega esse
arquivo automaticamente (sem dependências extras).

Para expor na rede local (ex.: acessar do celular):

```powershell
$env:HOST="0.0.0.0"; python run.py
```

> A interface não tem autenticação. **Não exponha a porta na internet.** Se precisar de acesso
> remoto, use um túnel/VPN e mantenha a MEXC restrita por IP.

## 4. Primeiros passos (recomendado)

1. **Dashboard** — confira cotações, sinais da watchlist e a curva de patrimônio.
2. **Backtest** — rode a estratégia em 2.000–5.000 candles de 15m/1h e compare retorno,
   drawdown, win rate e profit factor. Ajuste os parâmetros.
3. **Robô** — escolha timeframe, estratégia, pares e risco. O botão *Usar pares de maior fluxo*
   preenche a lista com as moedas de maior volume 24h que passam pelos filtros. Salve.
4. **Simulador** — inicie o robô e acompanhe por alguns dias com a banca virtual.
5. **Configurações** — só depois de validar, cadastre as chaves da MEXC.
6. **Modo real** — troque o modo (digitando `REAL`), ative *Trading real* (digitando `REAL`
   novamente) e então inicie o robô.

## 5. Chaves da MEXC (modo real)

1. Entre na MEXC → **Perfil → API Management → Create API Key**.
2. Permissões: **Read** + **Spot Trading**. **Não habilite saques** — o robô não precisa.
3. Restrinja por **IP** (o IP da máquina que executa o RoboTrade).
4. Cole **API Key** e **Secret** em *Configurações → API MEXC* e clique em **Salvar credenciais**.
5. Clique em **Testar conexão** para validar assinatura, permissões e latência.

As chaves ficam **somente no servidor**, no SQLite local (`data/robotrade.db`). A API do app
devolve a key mascarada e nunca devolve o secret. Campos vazios na tela mantêm o valor salvo.

Se a MEXC recusar ordens, verifique: permissão de spot trading, restrição de IP, saldo USDT,
valor mínimo do par (a interface mostra o mínimo configurado) e precisão da quantidade.

## 6. Modo simulador

- A banca virtual começa em **1.000 USDT** (ajustável em *Configurações*).
- As compras usam **preço real** da MEXC + slippage e taxa configurados (padrão 0,1% e 5 bps),
  simulando a execução.
- Posições, operações, PnL e curva de patrimônio são registrados separadamente do modo real.
- **Reiniciar simulador** zera posições, trades e histórico do modo simulador (o modo real não é
  afetado). O robô é parado antes do reset.

## 7. Universo de pares

O padrão são **12 pares USDT estabelecidos**: BTC, ETH, SOL, BNB, XRP, DOGE, ADA, LTC, BCH, TRX,
INJ e ENA. O universo é editável em *Robô → Pares monitorados*.

A lista foi reduzida ao conjunto usado nos backtests corrigidos. Pares de baixo fluxo ou meme coins
(LIT, ETHFI, PUMP, FIL, UPC, DGAI, NEAR, CT) ficaram de fora porque, nos testes de 208 dias com o
filtro de ATR, concentraram os maiores prejuízos. Ainda é uma decisão baseada em dados históricos,
não uma garantia: o usuário pode adicionar pares manualmente se quiser testá-los.

Além da lista, o robô aplica um **filtro próprio antes de cada nova entrada**: volume 24h mínimo de
3 milhões USDT e variação máxima de 15% no dia (ambos configuráveis em *Robô → Gestão de risco*).
Pares fora desses limites continuam na watchlist e têm posições abertas gerenciadas normalmente —
apenas não recebem compras novas. Na amostra de 26 operações reais, esse filtro teria evitado as
maiores perdas (pares de baixa liquidez) — é evidência limitada, não uma garantia.

O botão **Usar maiores fluxos** consulta `/api/market/top` e preenche a lista com a quantidade
escolhida no campo ao lado (5 a 60; padrão 25) de pares de maior volume 24h que passam por filtros
de segurança. O campo de volume (padrão 3M) define o piso de liquidez: reduza para observar mais
pares, aumente para operar só nos mais líquidos.

Filtros aplicados:

- fora stablecoins (USDC, USD1, USDT, DAI, FDUSD…), que não têm tendência;
- fora símbolos não alfanuméricos e pares não negociáveis na MEXC;
- fora variações extremas no dia (|24h| > 20%) — listagens novas, dumps e pumps;
- volume mínimo configurável (padrão 3 milhões USDT em 24h);
- histórico mínimo de 30 candles diários (evita moeda recém-listada).

A lista é dinâmica: rode o botão de novo de tempos em tempos para acompanhar as moedas que estão
recebendo fluxo. O **Fluxo 24h** aparece na watchlist do Dashboard. Até 60 pares são aceitos.

## 8. Estratégias

Todas são **long-only** (spot). A saída também é feita por stop, alvo, trailing, tempo máximo ou
sinal contrário. As decisões usam **somente a última vela fechada**, igual ao backtest — evitando
sinais que aparecem e desaparecem enquanto o candle está em formação.

### `ema_momentum` — EMA Momentum
- **Entrada:** cruzamento da EMA rápida (12) acima da lenta (26), preço acima da EMA de tendência
  (100) e RSI abaixo de 72.
- **Opcional:** *Entrada por pullback* (`use_pullback`), desligada por padrão. Liga uma segunda
  entrada quando o preço corrige até a EMA rápida e retoma a alta com RSI entre `pullback_rsi_min`
  (45) e `rsi_max`, desde que a EMA rápida não esteja mais de 2,5% acima da lenta.
- **Saída:** cruzamento inverso, perda da EMA de tendência com RSI fraco, RSI > 82, stop/alvo.
- Boa para tendências definidas; sofre em mercado lateral.

### `rsi_reversion` — RSI Reversão
- **Entrada:** RSI abaixo de 30 com vela de reversão (fecha acima da abertura) e preço acima da
  EMA de tendência. Também compra quando o RSI **sai da sobrevenda** (cruza 30 para cima) com vela
  de alta — entrada um pouco mais cedo que esperar a reversão já formada.
- **Saída:** RSI recupera para 68, perda da tendência, stop/alvo.
- Compra excesso de baixa em tendência de alta; evite em quedas fortes.

### `breakout` — Rompimento Donchian
- **Entrada:** máxima do candle supera a máxima dos últimos 20 candles, com volume ≥ 1,4× a média
  e ATR ≥ 0,75% do preço (evita rompimentos em pares mortos).
- **Saída:** preço perde a mínima dos últimos 10 candles, stop/alvo.
- Captura explosões de volatilidade; cuidado com falsos rompimentos.
- Nos backtests corrigidos com 12 pares líquidos e três janelas de histórico, 60m foi o único
  timeframe que não afundou; 15m foi consistentemente negativo. Por isso o padrão do robô agora é
  60m, sem trailing. O volume mínimo pode ser ajustado em *Parâmetros* (ex.: 1,3), mas 1,4× teve
  o melhor resultado nos testes.
- O piso de ATR (`min_atr_pct`) foi adicionado depois: com 0,75%, as três janelas de 60m ficaram
  positivas no universo de 12 pares líquidos (+1,28% / +1,11% / +0,57%) e a janela longa do universo
  de 20 pares melhorou de −2,09% para −1,17%. Ainda é uma melhora modesta, não uma garantia.
  Zere o parâmetro para desativar.

Em *Robô → Parâmetros da estratégia* é possível ajustar períodos, multiplicador de ATR,
relação risco/retorno, limites de RSI e filtros. Os parâmetros salvos são usados pelo motor, pelo
scanner e pelo backtest.

## 9. Gestão de risco

| Controle | Padrão | Efeito |
| --- | --- | --- |
| Capital do robô | todo o saldo | Máximo de capital que o robô pode alocar (0 = saldo inteiro). Vale para ordens automáticas e manuais |
| Risco por trade | 0,5% | Quantidade calculada para perder no máximo 0,5% do capital no stop |
| Posição máxima | 10% | Limite de capital por posição (percentual do capital do robô) |
| Valor mínimo por compra | 5 USDT | Ignora sinais menores que isso |
| Valor máximo por compra | sem limite | Teto absoluto por ordem (0 = usa só os limites percentuais) |
| Volume mínimo 24h | 3 milhões USDT | Ignora novas compras em pares com pouco fluxo (0 = sem filtro) |
| Variação máxima 24h | 15% | Ignora novas compras em pares que já se moveram demais no dia (0 = sem filtro) |
| Stop loss | 3% | Stop inicial (também usa `ATR × multiplicador` se for maior) |
| Alvo de lucro | automático | 0 = alvo calculado por `stop × risco/retorno`; > 0 = alvo fixo em % acima da entrada |
| Trailing stop | desligado | Sobe o stop conforme o preço faz novas máximas. Nos testes, piorou o resultado de forma consistente |
| Ativar trailing após lucro | 0% | 0 = trailing ativo desde a entrada; > 0 = só arma depois do lucro informado |
| Tempo máximo | 24h | Fecha posições antigas |
| Perda diária máxima | 3% | Bloqueia novas entradas até o dia seguinte (UTC) |
| Cooldown após stop | 60 min | Evita reentrar no par logo após stop/trailing |
| Cooldown após lucro | 30 min | Libera reentrada mais rápida depois de take profit |
| Máx. posições | 4 | Limite simultâneo (ajustável de 1 a 50) |

O filtro de liquidez é aplicado **só em novas entradas**: posições já abertas continuam sendo
gerenciadas normalmente. Pares com volume abaixo do piso ou variação acima do teto aparecem no
log como `Compra X ignorada: volume 24h ...` / `variação 24h ...`.

O botão **Mais trades** preenche 15m, alvo fixo de 1,5%, stop de 2%, sem trailing, 6 posições de
até 8% e cooldown de 15 min após lucro. Ele gera mais operações, mas nos backtests de 15m o retorno
líquido foi **pior** que no 60m: alvos curtos aumentam o acerto, porém as taxas pesam mais.

O botão **Equilibrado** é o perfil recomendado: 60m, alvo automático (risco/retorno 2.5), stop de
3%, **sem trailing**, 4 posições de até 10% do capital, filtro de 3M/15% e cooldown de 60/30 min.

Nos backtests com 12 pares líquidos e três janelas de histórico, o trailing stop derrubou o retorno
de forma consistente (em 60m, de cerca de +0,4% para -3,2% em 125 dias). O melhor conjunto testado
ficou **próximo de zero**, não positivo com folga: não há garantia de lucro. O objetivo das mudanças
é reduzir o risco de cauda (pares ilíquidos) e o custo do trailing, não prometer retorno.

Hipóteses testadas e **rejeitadas** com os dados corrigidos:

- **Piso de volume de 10M**: na amostra real, 9 trades e −0,80 USDT contra 12 trades e +1,36 USDT
  com o piso de 5M então vigente. Menos trades não compensou;
- **Score mínimo no sinal** (76 a 84) e **limite de extensão sobre o rompimento** (0,5% a 2%):
  testados no universo de 12 pares, não melhoraram de forma consistente — uns ganhavam na janela
  curta e perdiam na longa;
- **Piso de volume de 5M** no universo já limpo de 12 pares: melhorou a média nas janelas curtas, mas
  na janela de 208 dias a mediana caiu para −0,45% (contra +0,41% com 3M). Por isso o padrão passou
  a ser **3M**: mantém a maior parte da liquidez e não bloqueia pares como INJ e ADA;
- **Filtro de tendência no próprio par** (comprar só com preço acima da EMA200): misto e sem
  robustez — piorou na janela curta (−0,27% vs +1,22%), ficou levemente abaixo na média
  (+0,52% vs +0,60%) e melhorou na longa (−0,36% vs −0,91%);
- **Regime do BTC acima da EMA200**: resultado misto, sem consistência entre janelas.

A única adição aprovada nos testes foi o **piso de ATR de 0,75%** no rompimento, que melhorou a
janela longa nos dois universos testados. A troca do piso de volume de 5M para 3M foi feita no
universo limpo, onde a mediana da janela longa passou de −0,45% para +0,41%. Ainda assim, o resultado
segue perto de zero ou negativo no universo completo — é redução de ruído e custo, não uma promessa
de lucro.

O **alvo automático** passou de 2,0R para 2,5R. Em seis janelas de 60m (1.500 a 5.000 candles) no
universo de 12 pares, 2,5R superou 2,0R na média e na mediana de todas elas, com o mesmo stop e o
mesmo número de entradas (PF mediano 1,40–1,41 contra 1,23–1,24). No universo de 20 pares a melhora
aparece em cinco das seis janelas; a mais longa segue negativa. É um ajuste de alvo, não uma
estratégia nova, e continua sem garantia de lucro.

O motor roda em ciclos (padrão 20 s): busca cotações, analisa todos os pares, gerencia saídas,
depois avalia entradas ordenadas por confiança do sinal. A cada 15 ciclos ele grava no log um
resumo do tipo `Análise 60m: 0 compra(s), 0 venda(s), 20 neutro(s) ... melhor: ENAUSDT 30/100 —
Rompimento sem volume confirmado (0,4x)`, para deixar claro **por que não comprou**.

### Resultado do modo paper (encerrado em 04/12/2026)

- 54 operações fechadas no total: **−96,63 USDT** sobre 1.000 iniciais (patrimônio 903,37).
- Com a configuração final (ATR 0,75%, volume 3M, alvo 2,5R): **20 operações, −35,16 USDT,
  3 acertos (15%)**. Nenhum alvo de 2R/2,5R foi atingido; os três acertos saíram por tempo.
- O padrão dominante foi **correlação**: 4 a 5 entradas no mesmo dia e até 4 posições simultâneas,
  quase sempre no mesmo movimento de mercado. Os backtests são por par e não capturam esse risco,
  o que explica boa parte da diferença entre os ~40% de acerto do backtest e os 15% reais.
- **O robô foi pausado** ao atingir o gatilho combinado (≈20 operações negativas na config nova).
  Retomar exige antes tratar a exposição correlacionada (ex.: teto de entradas por dia), não apenas
  ajustar parâmetros.

## 10. Backtest

Página **Backtest**: escolha par, timeframe, estratégia, quantidade de candles (até 10.000) e
capital. O resultado traz retorno, buy & hold, drawdown máximo, win rate, profit factor, Sharpe,
taxas pagas, curva de patrimônio e a lista de operações (com motivo da saída).

O backtest usa as mesmas regras de risco do motor, taxas e slippage do simulador, e candles
históricos paginados da MEXC. Ele é uma aproximação: não modela book de ofertas, liquidez real
nem gaps de execução.

## 11. API HTTP

Todas as rotas são locais e devolvem JSON. WebSocket em `/ws` transmite snapshots do estado.

| Método | Rota | Descrição |
| --- | --- | --- |
| GET | `/api/health` | Saúde do app |
| GET | `/api/state` | Snapshot completo (conta, posições, sinais, equity, logs) |
| GET | `/api/config` | Configuração sanitizada, estratégias e timeframes |
| PUT | `/api/settings` | Salva engine/estratégia/risco/paper/MEXC |
| POST | `/api/mode` | Alterna `paper`/`real` (real exige `confirm: "REAL"`) |
| POST | `/api/engine/start` | Inicia o robô (valida chaves e `live_enabled` no modo real) |
| POST | `/api/engine/stop` | Para o robô |
| GET | `/api/market/candles` | Candles + overlays + sinal + ticker |
| GET | `/api/market/search` | Busca pares USDT na MEXC |
| GET | `/api/market/top` | Pares de maior fluxo 24h (filtros de risco) |
| POST | `/api/trade/manual` | Compra/venda manual (`symbol`, `side`, `quote_amount`) |
| POST | `/api/positions/{id}/close` | Fecha uma posição |
| POST | `/api/paper/reset` | Reinicia a banca virtual |
| POST | `/api/backtest` | Executa o backtest |
| POST | `/api/test-connection` | Valida conectividade e credenciais |
| GET/DELETE | `/api/logs` | Lista/limpa logs |

## 12. Estrutura do projeto

```
robotrade/
├─ app/
│  ├─ main.py         FastAPI, rotas REST e WebSocket
│  ├─ state.py        Estado compartilhado, caches, scanner de mercado
│  ├─ engine.py       Loop autônomo, entradas/saídas, dimensionamento
│  ├─ brokers.py      PaperBroker (virtual) e RealBroker (MEXC spot)
│  ├─ mexc.py         Cliente assíncrono da API MEXC (assinatura, klines, regras)
│  ├─ strategies.py   Três estratégias + overlays do gráfico
│  ├─ indicators.py   EMA, RSI, ATR, Donchian, drawdown, Sharpe (numpy)
│  ├─ backtest.py     Backtester long-only orientado a eventos
│  ├─ market.py       Série de candles
│  ├─ db.py           SQLite (config, posições, trades, equity, logs)
│  └─ config.py       Padrões, timeframes, universo, versão
├─ web/               index.html, styles.css, app.js, charts.js
├─ tests/             Testes de unidade e regressão (unittest)
├─ scripts/           start-server.ps1 (inicialização em segundo plano)
├─ docs/              Guia de publicação e implantação
├─ .github/workflows/ CI (lint + formatação + testes)
├─ run.py             Launcher (porta/abertura do navegador)
├─ start.bat          Instalação + execução no Windows
├─ pyproject.toml     Configuração do Ruff
├─ requirements.txt   Dependências de execução
├─ requirements-dev.txt  Dependências de desenvolvimento (Ruff)
├─ README.md / CONTRIBUTING.md / CHANGELOG.md / SECURITY.md / LICENSE
└─ data/              Banco SQLite local (criado na primeira execução)
```

O banco fica em `data/robotrade.db`. Apagar a pasta `data` zera configurações, histórico e banca
virtual (as chaves da MEXC também são removidas).

## 13. Limitações e segurança

- **Somente spot e somente comprado.** Não há futuros, alavancagem ou venda a descoberto.
- O robô gerencia **apenas posições que ele mesmo abriu** (tabela `positions`). Ordens manuais
  feitas na MEXC ou ativos antigos na conta não são tocados.
- O motor **retoma sozinho** após reiniciar o servidor **se estava rodando antes**: o estado é
  salvo no banco. Se você clicar em *Parar*, ele permanece parado nos próximos inícios. No modo real,
  a retomada só acontece com chaves configuradas e `Trading real` ativo; caso contrário, o log avisa
  e o servidor sobe normalmente.
- No modo real, a troca de modo, a ativação de `Trading real` e o início do motor exigem
  confirmação `REAL` e chaves válidas.
- Mantenha o app em `127.0.0.1`, com backup de `data/robotrade.db` se necessário.
- O projeto é uma ferramenta educacional; use por sua conta e risco.

## 14. Solução de problemas

| Sintoma | Causa provável / solução |
| --- | --- |
| `MEXC indisponível` / erros 429 | Rate limit; aguarde e reduza a watchlist |
| `Par não encontrado` | O par não existe na MEXC ou não é USDT; confira o nome |
| `Quantidade abaixo do mínimo` | Aumente o valor da ordem ou reduza o número de posições |
| **Robô não compra** | Confira o indicador *Ativo/Parado*. O motor retoma sozinho após reiniciar se estava ativo, mas fica parado se você clicou em *Parar*. Veja no log o resumo `Análise 60m: 0 compra(s)... melhor: ...` - ele mostra o motivo do sinal mais forte. Também pode ser cooldown, limite de 4 posições, perda diária atingida, volume 24h abaixo do mínimo ou variação acima do teto |
| Sinais vazios | Aguarde o scanner (45 s) ou clique em *Atualizar* |
| Pullback nunca entra | A entrada por pullback é opcional e vem desligada; ative em *Parâmetros* |
| Painel sem atualizar | Verifique o WebSocket no rodapé da sidebar |
| Acentuação estranha no console | Use `start.bat` ou `set PYTHONUTF8=1` antes de `python run.py` |
| Porta ocupada | `$env:PORT="8092"; python run.py` |

## 15. Testes, lint e contribuição

```powershell
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m unittest discover -s tests -v   # testes
python -m ruff check app tests run.py     # lint
python -m ruff format --check app tests run.py
```

O CI do GitHub Actions roda os mesmos comandos em Python 3.11 e 3.13 a cada push
ou pull request para `main`. O histórico de mudanças está em
[CHANGELOG.md](CHANGELOG.md) e as orientações para contribuir em
[CONTRIBUTING.md](CONTRIBUTING.md).

## 16. Publicação e implantação

O guia completo está em [docs/PUBLICACAO.md](docs/PUBLICACAO.md): checklist de
publicação, criação do repositório e releases no GitHub, implantação no Windows
e em Linux com systemd, backup, atualização, rollback e segurança operacional.
Vulnerabilidades devem ser relatadas conforme [SECURITY.md](SECURITY.md).

## 17. Licença

Distribuído sob a licença MIT. Veja [LICENSE](LICENSE).

