# Política de segurança

## Versões suportadas

Apenas a versão mais recente publicada recebe correções de segurança.

| Versão | Suporte |
| --- | --- |
| 1.1.x | Sim |
| < 1.1 | Não |

## Como relatar uma vulnerabilidade

**Não abra issue pública** para vulnerabilidades. Use a aba **Security** do
repositório no GitHub e clique em **Report a vulnerability** (GitHub Security
Advisories). Se esse recurso não estiver disponível, entre em contato com o
mantenedor pelo perfil do GitHub.

Inclua, se possível:

- versão do RoboTrade e sistema operacional;
- passos para reproduzir;
- impacto esperado (exposição de chaves, execução de ordens, acesso ao painel);
- logs sem dados sensíveis.

## Escopo

O RoboTrade é um app local que:

- escuta em `127.0.0.1:8090` por padrão, **sem autenticação própria**;
- guarda API key/secret da MEXC no SQLite local (`data/robotrade.db`);
- pode executar ordens reais quando `mode=real` e `live_enabled=true`.

Fazem parte do escopo: exposição indevida de credenciais, bypass das confirmações
de modo real, injeção no painel/API, path traversal em arquivos estáticos e falhas
que permitam ordens não autorizadas.

Não fazem parte do escopo: perdas financeiras decorrentes da estratégia,
configuração incorreta pelo usuário, MEXC fora do ar ou acesso por quem já controla
a máquina/porta do painel.

## Boas práticas para usuários

- Mantenha o painel em `127.0.0.1` ou atrás de VPN/proxy autenticado.
- Use API keys sem permissão de saque, restritas por IP quando possível.
- Nunca faça commit de `.env`, `data/` ou chaves.
- Faça backup do banco e revogue as chaves em caso de suspeita.
