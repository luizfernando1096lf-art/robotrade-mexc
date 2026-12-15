# Publicação e implantação

Este guia cobre a publicação do RoboTrade MEXC no GitHub e a implantação em uma
máquina local (Windows) ou servidor Linux. O app é um processo Python único com
SQLite local — não precisa de banco externo nem de etapa de build do front-end.

> **Antes de qualquer implantação real:** o modo `real` move dinheiro de verdade.
> Valide primeiro no simulador, use uma API key sem permissão de saque e mantenha
> o painel acessível apenas por `127.0.0.1` ou por uma rede privada confiável.

---

## 1. Checklist antes de publicar

```powershell
python -m unittest discover -s tests -v
python -m ruff check app tests run.py
python -m ruff format --check app tests run.py
git status --short          # deve estar vazio
```

Confirme também:

- [ ] `app/config.py` (`VERSION`), `web/index.html` (texto e `?v=`) e `CHANGELOG.md`
      estão na mesma versão.
- [ ] `data/`, `.env`, bancos, logs e chaves **não** aparecem em `git status`.
- [ ] README, LICENSE, CONTRIBUTING e SECURITY estão atualizados.
- [ ] Nenhum print, issue ou commit contém API key/secret.

---

## 2. Publicar no GitHub

O repositório já está inicializado em `main`. Para criar um repositório novo e
enviar o primeiro commit (requer [GitHub CLI](https://cli.github.com/) autenticado):

```powershell
gh auth status
gh repo create robotrade-mexc --public `
  --description "Robô de trading spot para MEXC com painel web, backtest e modo simulador"
git remote add origin https://github.com/<usuario>/robotrade-mexc.git
git push -u origin main
```

Se o repositório já existir, pule o `gh repo create` e confira o remote com
`git remote -v` antes do push.

Se preferir criar pelo site do GitHub, crie o repositório vazio e rode os dois
últimos comandos (com a URL do seu usuário).

Conferências:

```powershell
git remote -v
gh repo view --web
```

### Releases e tags

O projeto usa versionamento semântico (`MAJOR.MINOR.PATCH`). Para publicar a
versão atual:

```powershell
git tag -a v1.1.3 -m "RoboTrade MEXC 1.1.3 - auditoria de bugs e documentação"
git push origin v1.1.3
gh release create v1.1.3 --title "RoboTrade MEXC 1.1.3" --notes-from-tag
```

Para notas detalhadas, use um arquivo extraído do `CHANGELOG.md`:

```powershell
gh release create v1.1.3 --title "RoboTrade MEXC 1.1.3" --notes-file notas-1.1.3.md
```

### Proteção da branch

Depois do primeiro push, ative no GitHub:

- **Settings → Branches → Add branch protection rule** para `main`.
- Exija o check **CI** antes do merge.
- Exija pull request para alterações (opcional para projeto pessoal).

---

## 3. Implantação no Windows (recomendada para uso local)

### Instalação

```powershell
git clone https://github.com/luizfernando1096lf-art/robotrade-mexc.git
cd robotrade-mexc
python -m pip install -r requirements.txt
```

Ou dê duplo clique em `start.bat`: ele instala as dependências na primeira
execução, inicia o servidor em segundo plano e abre o navegador.

### Iniciar e verificar

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start-server.ps1
Invoke-RestMethod http://127.0.0.1:8090/api/health
```

O script é idempotente: se o servidor já estiver respondendo, não cria uma
segunda instância. Logs:

- `data/server.out.log`
- `data/server.err.log`

### Iniciar com o Windows

1. Pressione `Win+R`, digite `shell:startup` e tecle Enter.
2. Crie um atalho com destino:

   ```text
   powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "C:\caminho\robotrade\scripts\start-server.ps1"
   ```

3. Reinicie a máquina e confirme em `GET /api/health`.

O motor retoma sozinho **se o estado salvo for “rodando”**. Se você clicou em
*Parar*, ele permanece parado após reiniciar.

### Parar com segurança

1. No painel, clique em **Parar** (ou `POST /api/engine/stop`).
2. Encerre o processo que escuta na porta:

   ```powershell
   $proc = (Get-NetTCPConnection -LocalPort 8090 -State Listen).OwningProcess
   Stop-Process -Id $proc
   ```

3. Faça backup de `data/` antes de atualizar.

---

## 4. Implantação em Linux (systemd)

Exemplo com usuário de sistema, ambiente virtual e dados em `/var/lib/robotrade`.

```bash
sudo useradd --system --create-home --home-dir /opt/robotrade robotrade
sudo -u robotrade git clone https://github.com/luizfernando1096lf-art/robotrade-mexc.git /opt/robotrade/app
cd /opt/robotrade/app
sudo -u robotrade python3 -m venv .venv
sudo -u robotrade .venv/bin/pip install -r requirements.txt
sudo mkdir -p /var/lib/robotrade
sudo chown robotrade:robotrade /var/lib/robotrade
```

Crie `/etc/robotrade.env`:

```ini
HOST=127.0.0.1
PORT=8090
OPEN_BROWSER=0
PYTHONUTF8=1
ROBOTRADE_DATA_DIR=/var/lib/robotrade
```

Proteja o arquivo (`sudo chmod 600 /etc/robotrade.env`) e crie
`/etc/systemd/system/robotrade.service`:

```ini
[Unit]
Description=RoboTrade MEXC
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=robotrade
Group=robotrade
WorkingDirectory=/opt/robotrade/app
EnvironmentFile=/etc/robotrade.env
ExecStart=/opt/robotrade/app/.venv/bin/python run.py
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/var/lib/robotrade

[Install]
WantedBy=multi-user.target
```

Ative e acompanhe:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now robotrade
sudo systemctl status robotrade
sudo journalctl -u robotrade -f
curl http://127.0.0.1:8090/api/health
```

### Acesso remoto

Não exponha a porta 8090 diretamente na internet. Prefira uma destas opções:

- túnel SSH: `ssh -L 8090:127.0.0.1:8090 usuario@servidor`;
- VPN privada (Tailscale/WireGuard);
- proxy reverso com TLS e autenticação (Caddy/nginx) em uma rede controlada.

O painel não possui autenticação própria; quem acessa a porta controla o robô.

---

## 5. Variáveis de ambiente

| Variável | Padrão | Uso |
| --- | --- | --- |
| `HOST` | `127.0.0.1` | Interface do servidor. Use `0.0.0.0` só em rede confiável |
| `PORT` | `8090` | Porta HTTP |
| `OPEN_BROWSER` | `1` | `0` desativa a abertura automática do navegador |
| `ROBOTRADE_DATA_DIR` | `./data` | Pasta do SQLite e arquivos locais |
| `PYTHONUTF8` | — | Recomendado `1` no Windows para acentos nos logs |

As chaves da MEXC **não** ficam em variáveis de ambiente: são cadastradas pelo
painel e gravadas no SQLite local (`data/robotrade.db`). Trate esse arquivo como
segredo.

---

## 6. Backup, atualização e rollback

### Backup

Com o motor parado:

```bash
sqlite3 data/robotrade.db ".backup 'backup-$(date +%Y%m%d-%H%M).db'"
```

No Windows, pare o serviço/processo e copie a pasta `data/` inteira (incluindo
`robotrade.db-wal` e `robotrade.db-shm`, se existirem). O banco usa WAL; copiar
apenas o `.db` com o servidor rodando pode perder transações recentes.

### Atualizar

```bash
cd /opt/robotrade/app
sudo -u robotrade git pull --ff-only
sudo -u robotrade .venv/bin/pip install -r requirements.txt
sudo systemctl restart robotrade
curl http://127.0.0.1:8090/api/health
```

No Windows, pare o motor/processo, rode `git pull --ff-only`,
`python -m pip install -r requirements.txt` e inicie novamente com
`scripts\start-server.ps1`.

### Rollback

```bash
git checkout v1.1.2
sudo -u robotrade .venv/bin/pip install -r requirements.txt
sudo systemctl restart robotrade
```

Se a versão anterior não abrir com o banco atual, restaure o backup feito antes
da atualização. O projeto ainda não possui migrações automáticas de schema.

---

## 7. Segurança operacional

- Mantenha `HOST=127.0.0.1` sempre que possível.
- Use API key da MEXC **sem permissão de saque** e, de preferência, restrita por IP.
- Ative o modo real somente depois de validar no simulador; a interface exige
  digitar `REAL`.
- O stop é gerenciado pelo processo: **se o servidor cair, posições abertas ficam
  sem stop na exchange**. Monitore a saúde do processo.
- Faça backup antes de atualizar e guarde o backup fora da máquina.
- Revogue e recadastre as chaves se houver suspeita de vazamento.
- Relate vulnerabilidades conforme [SECURITY.md](../SECURITY.md).

---

## 8. Checklist pós-publicação

- [ ] `GET /api/health` responde `{"ok": true}` com a versão esperada.
- [ ] A tela inicial carrega sinais e cotações.
- [ ] O WebSocket conecta (rodapé do painel).
- [ ] O motor inicia/para e o estado persiste após reiniciar o servidor.
- [ ] O backup do banco foi restaurado em um ambiente de teste.
- [ ] O workflow **CI** está verde no GitHub.
- [ ] A release/tag aponta para o commit publicado.
