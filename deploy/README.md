# Azure test VM - one-time setup

How the pieces fit:

```
push to main -> GitHub Actions: tests -> docker build -> ghcr.io/kartikey-ag06/rag-vr-ai:<sha>
             -> SSH to the VM -> /opt/app: docker compose pull -> migrate (Neon, direct) -> up -d -> health check
internet -> Azure NSG (80, 443) -> nginx on the host (TLS, certbot) -> 127.0.0.1:8080 -> container :8765
```

> **The current test VM is already set up** (by the earlier `testing-Azure` pipeline): its app folder is
> `/home/azureuser/app`, with a hand-written `docker-compose.yml` and `.env`, and the deploy uses it by default.
> The steps below are for a **new** VM. On a new VM with the `deploy` user and `/opt/app`, set the repository
> variable `APP_DIR` = `/opt/app` (Settings -> Secrets and variables -> Actions -> Variables) and `VM_USER` = `deploy`.

Files in the repo: `Dockerfile`, `docker-compose.yml`, `nginx.conf`, `.github/workflows/deploy.yaml`,
`deploy/.env.example`, `backend/migrate.py`.

Replace these everywhere below: `vrrag.example.com` = your domain, `you@example.com` = your e-mail,
`203.0.113.10/32` = your office/VPN IP range, `rg-vrrag` / `vm-vrrag` = your resource group / VM name.
All commands are for Ubuntu 22.04 or 24.04 and are run on the VM unless marked **(your PC)**.

---

## 1. Update the system, create the deploy user

```bash
sudo apt update && sudo apt -y upgrade
sudo adduser --disabled-password --gecos "" deploy
# the docker group is created in step 2; run this line again after step 2 if it fails here
sudo usermod -aG docker deploy
```

## 2. Docker Engine + Compose v2 plugin (Docker's official apt repository)

```bash
for p in docker.io docker-doc docker-compose docker-compose-v2 podman-docker containerd runc; do sudo apt -y remove $p 2>/dev/null; done
sudo apt -y install ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt update
sudo apt -y install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
sudo usermod -aG docker deploy
docker --version && docker compose version          # Compose must say v2.x or newer
```

## 3. nginx and certbot

```bash
sudo apt -y install nginx certbot python3-certbot-nginx
sudo systemctl enable --now nginx
```

## 4. Azure network security group (NSG): open 80 and 443 only

**(your PC, Azure CLI)**. The app port (8080 / 8765) is never opened: it only listens on 127.0.0.1.

```bash
NSG=$(az network nic show --ids $(az vm show -g rg-vrrag -n vm-vrrag --query "networkProfile.networkInterfaces[0].id" -o tsv) --query "networkSecurityGroup.id" -o tsv)
NSG_NAME=$(basename "$NSG")
az network nsg rule create -g rg-vrrag --nsg-name "$NSG_NAME" -n allow-http  --priority 100 --access Allow --protocol Tcp --direction Inbound --destination-port-ranges 80  --source-address-prefixes Internet
az network nsg rule create -g rg-vrrag --nsg-name "$NSG_NAME" -n allow-https --priority 110 --access Allow --protocol Tcp --direction Inbound --destination-port-ranges 443 --source-address-prefixes Internet
# SSH only from the office/VPN range - never 0.0.0.0/0 (replace the default "default-allow-ssh" rule)
az network nsg rule create -g rg-vrrag --nsg-name "$NSG_NAME" -n allow-ssh-office --priority 120 --access Allow --protocol Tcp --direction Inbound --destination-port-ranges 22 --source-address-prefixes 203.0.113.10/32
az network nsg rule delete -g rg-vrrag --nsg-name "$NSG_NAME" -n default-allow-ssh 2>/dev/null || true
az network nsg rule list -g rg-vrrag --nsg-name "$NSG_NAME" -o table
```

**GitHub Actions deploys over SSH too.** Its runners use changing IP addresses, so with SSH restricted to your
office range the deploy job cannot connect. Pick one: (a) a self-hosted runner inside your network/VNet,
(b) also allow GitHub's published Actions IP ranges (`curl https://api.github.com/meta | jq .actions`; a long,
changing list), or (c) for this test server only, allow 22 from `Internet` and rely on key-only SSH (step 10).

## 5. DNS and a static public IP

A dynamic Azure public IP changes when the VM is deallocated: DNS then points elsewhere and certbot renewal fails.

```bash
# (your PC) make the VM's public IP static and print it
IPID=$(az network nic show --ids $(az vm show -g rg-vrrag -n vm-vrrag --query "networkProfile.networkInterfaces[0].id" -o tsv) --query "ipConfigurations[0].publicIPAddress.id" -o tsv)
az network public-ip update --ids "$IPID" --allocation-method Static
az network public-ip show --ids "$IPID" --query ipAddress -o tsv
```

At your DNS provider create an **A record**: `vrrag.example.com -> <that IP>`. Check: `dig +short vrrag.example.com`.

## 6. nginx server block

Copy `nginx.conf` from the repo to the VM (e.g. `scp nginx.conf deploy@<ip>:/tmp/`), then:

```bash
sudo cp /tmp/nginx.conf /etc/nginx/sites-available/vr-rag
sudo sed -i 's/example\.com/vrrag.example.com/g' /etc/nginx/sites-available/vr-rag
sudo rm -f /etc/nginx/sites-enabled/default
```

The full block refers to certificate files that do not exist yet, so `nginx -t` would fail. Start with only its
port-80 part (between the `>>> http-only` / `<<< http-only` markers):

```bash
sudo sh -c "sed -n '/^# >>> http-only/,/^# <<< http-only/p' /etc/nginx/sites-available/vr-rag > /etc/nginx/sites-available/vr-rag-bootstrap"
sudo ln -sf /etc/nginx/sites-available/vr-rag-bootstrap /etc/nginx/sites-enabled/vr-rag
sudo nginx -t && sudo systemctl reload nginx
```

## 7. Let's Encrypt certificate (certbot, nginx plugin)

```bash
sudo certbot --nginx -d vrrag.example.com --agree-tos -m you@example.com --redirect --non-interactive
# now switch to the full server block (it already contains TLS, the redirect, headers and the proxy)
sudo ln -sf /etc/nginx/sites-available/vr-rag /etc/nginx/sites-enabled/vr-rag
sudo rm -f /etc/nginx/sites-available/vr-rag-bootstrap
sudo nginx -t && sudo systemctl reload nginx
# renewal: the certbot package installs a systemd timer
systemctl list-timers | grep certbot
sudo certbot renew --dry-run
```

`nginx -t` prints a warning `"ssl_stapling" ignored, no OCSP responder URL`: expected with Let's Encrypt
certificates (they no longer carry OCSP URLs) and harmless.

Until the first deploy has run, `https://vrrag.example.com` answers **502**: nothing listens on 127.0.0.1:8080 yet.

## 8. Deploy directory

```bash
sudo mkdir -p /opt/app
sudo chown deploy:deploy /opt/app
# copy docker-compose.yml and deploy/.env.example from the repo, e.g. (your PC):
#   scp docker-compose.yml deploy@<ip>:/opt/app/   and   scp deploy/.env.example deploy@<ip>:/opt/app/.env
sudo -u deploy chmod 600 /opt/app/.env
sudo -u deploy nano /opt/app/.env        # fill in the values, see step 11
ls -l /opt/app                           # .env must show -rw------- deploy deploy
```

The deploy folder is the repository variable `APP_DIR` (default `/home/azureuser/app`). The deploy job overwrites `IMAGE`, `IMAGE_TAG` and, when the matching GitHub secret is set, `DATABASE_URL`,
`DATABASE_URL_DIRECT`, `GROQ_API_KEY`, `ADMIN_TOKEN`, `MCP_TOKEN` and `PUBLIC_URL`. Everything else in `.env`
(optional AI providers, TURN, limits) is only ever edited here.

**Use a Neon branch for this server** (Neon console -> Branches -> New branch), not the production database: on
its first start with an empty database the app imports the seed documents into it.

## 9. ufw (only if you use it - the NSG already filters)

```bash
sudo ufw allow OpenSSH
sudo ufw allow 'Nginx Full'
sudo ufw default deny incoming
sudo ufw enable
sudo ufw status verbose
```

Warning: Docker writes its own iptables rules for published ports, and those **bypass ufw**. A port published as
`8080:8765` would be reachable from outside even with ufw denying it. That is exactly why `docker-compose.yml`
publishes `127.0.0.1:8080:8765` (loopback only). Keep it that way.

## 10. SSH key for GitHub Actions

```bash
# (your PC) a dedicated key, no passphrase (Actions cannot type one)
ssh-keygen -t ed25519 -C "github-actions-vrrag" -f vrrag_deploy -N ""
# put the PUBLIC key on the VM for the deploy user
ssh-copy-id -i vrrag_deploy.pub deploy@<vm-ip>        # or append it to /home/deploy/.ssh/authorized_keys
ssh -i vrrag_deploy deploy@<vm-ip> 'docker ps'        # must work without sudo
```

Paste the whole PRIVATE key file `vrrag_deploy` (including the BEGIN/END lines) into the `VM_SSH_KEY` secret,
then delete it from your PC. Also turn off password logins on the VM:

```bash
sudo sed -i 's/^#\?PasswordAuthentication .*/PasswordAuthentication no/' /etc/ssh/sshd_config
sudo systemctl reload ssh
```

## 11. GitHub secrets and variables

GitHub -> repository -> **Settings -> Environments -> New environment `testing`**, then add:

| Name | Kind | Holds |
|---|---|---|
| `VM_HOST` | secret | VM public IP or DNS name |
| `VM_USER` | secret | `deploy` |
| `VM_SSH_KEY` | secret | private key from step 10 |
| `VM_SSH_PORT` | secret | `22` (optional, 22 is the default) |
| `DATABASE_URL` | secret | Neon **pooled** string (host has `-pooler`), ends with `?sslmode=require` - used by the app |
| `DATABASE_URL_DIRECT` | secret | Neon **direct** string (same DB, no `-pooler`), `?sslmode=require` - used only by `migrate.py` |
| `GROQ_API_KEY` | secret | Groq key (AI answers) |
| `ADMIN_TOKEN` | secret | `openssl rand -hex 32` - admin key; the deploy refuses to run without a long one |
| `MCP_TOKEN` | secret | `openssl rand -hex 32` - Bearer token for `/mcp` clients |
| `GHCR_READ_TOKEN` + `GHCR_READ_USER` | secrets | only if the GHCR package is private and you want manual pulls later: a PAT with `read:packages` and its owner's username |
| `APP_DOMAIN` | **variable** | `vrrag.example.com` - sets `PUBLIC_URL` and the final smoke test |

Other variables the app reads (optional; put them in `/opt/app/.env` by hand, see `deploy/.env.example`):
`XAI_API_KEY`, `AZURE_OPENAI_*`, `AZURE_FOUNDRY_*`, `AWS_BEARER_TOKEN_BEDROCK` / `AWS_REGION`,
`TURN_URLS` / `TURN_SECRET` / `TURN_USERNAME` / `TURN_CREDENTIAL` / `TURN_FORCE`, the `RATE_*` / `AI_*` limits,
`LOG_LEVEL`, and the `VR_RAG_*` settings.

The first deploy: push to `main`, or **Actions -> Deploy (testing VM) -> Run workflow**.

## 12. Rollback and logs

Manual rollback to an earlier commit (any SHA that was deployed before; list them with `docker image ls`):

```bash
cd /opt/app
docker image ls ghcr.io/kartikey-ag06/rag-vr-ai           # tags = commit SHAs
sed -i 's/^IMAGE_TAG=.*/IMAGE_TAG=<old-sha>/' .env
docker compose up -d                                       # pulls it if needed (docker login ghcr.io first if private)
docker compose ps                                          # wait for "(healthy)"
```

The automatic rollback in the workflow does the same when a new version does not become healthy.
Database migrations are additive (`backend/core/data/migrations.py`), so an older image keeps working.

Logs:

```bash
cd /opt/app && docker compose logs -f app                  # the app (rotated: 3 x 10 MB)
docker compose ps                                          # health status
sudo tail -f /var/log/nginx/error.log /var/log/nginx/access.log
journalctl -u nginx --since "1 hour ago"
journalctl -u docker --since "1 hour ago"
sudo certbot certificates                                  # certificate expiry
```
