# Deploying Noor LMS on Azure (one VM, Docker Compose, free credits)

Why one VM: managed Postgres/Redis/Container Apps cost more than a $100-200 credit lasts. One
2 vCPU / 8 GB VM runs every container. Stop it when you are not using it and you only pay for the disk.

## 0. Files in the repo
- `docker-compose.prod.yml`, `Caddyfile`, `.env.prod.example`
- `backend/.env` is created ON the VM (copy from `backend/.env.example`, strong secrets, production values)

## 1. Create the VM (Azure CLI or Cloud Shell)
```bash
az login
az group create -n noor-rg -l eastus
az vm create -g noor-rg -n noor-vm --image Ubuntu2204 --size Standard_B2ms \
  --os-disk-size-gb 64 --admin-username azureuser --generate-ssh-keys \
  --public-ip-address-dns-name <yourlabel>
az vm open-port -g noor-rg -n noor-vm --port 80  --priority 1010
az vm open-port -g noor-rg -n noor-vm --port 443 --priority 1020
```
Your address is `<yourlabel>.eastus.cloudapp.azure.com` (this is the `DOMAIN`). Check the B2ms price
in the Azure pricing calculator first; use another region if it is cheaper or not offered.

## 2. Install Docker on the VM
```bash
ssh azureuser@<yourlabel>.eastus.cloudapp.azure.com
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker azureuser && exit        # log in again
```

## 3. Get the code and configure
```bash
git clone https://github.com/AimaArshad/Noor-LMS.git && cd Noor-LMS
git checkout feature-fullstack-ai
cp .env.prod.example .env.prod && nano .env.prod       # DOMAIN, POSTGRES_PASSWORD
cp backend/.env.example backend/.env && nano backend/.env   # strong JWT secret, production settings
```
(If the repo is private, use a GitHub personal access token or copy the folder with `scp`.)

## 4. Start
```bash
docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --build
docker compose -f docker-compose.prod.yml --env-file .env.prod exec backend alembic upgrade head
docker compose -f docker-compose.prod.yml --env-file .env.prod ps
```
Open `https://<yourlabel>.eastus.cloudapp.azure.com`. Caddy gets the HTTPS certificate on first visit.

## 5. Daily use and saving credits
```bash
az vm deallocate -g noor-rg -n noor-vm     # stop billing for compute
az vm start      -g noor-rg -n noor-vm     # start again (data is kept)
```
Update: `git pull` then the `up -d --build` command above.
Logs: `docker compose -f docker-compose.prod.yml logs -f backend worker`.
Backup: `docker compose -f docker-compose.prod.yml exec postgres pg_dump -U educonnect educonnect > backup.sql`.
Never run `down -v`.

## 6. Record of what was actually run (fill in as you go)
| Date | Step | Exact command / value used | Result / problem |
|---|---|---|---|
| | VM size and region | | |
| | DNS label / DOMAIN | | |
| | First build time | | |
| | Problems and fixes | | |
