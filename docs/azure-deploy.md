# Azure deployment - commands that worked (Noor LMS, one VM + Docker Compose)

Region `centralindia` (zone 2), size `Standard_B2s_v2` (2 vCPU, 8 GB), Ubuntu 22.04, DNS label `noorlms2026`.
Site: https://noorlms2026.centralindia.cloudapp.azure.com
(`Standard_B2ms` was not available in eastus for this subscription; check sizes with
`az vm list-skus -l <region> --size Standard_B2 --resource-type virtualMachines -o table`.)

## 1. Laptop: Azure CLI and login (PowerShell)
```powershell
winget install -e --id Microsoft.AzureCLI      # then open a NEW PowerShell window
az login --tenant <tenant-id>                  # complete MFA in the browser
az account show -o table
```
Set a budget alert in the portal: Cost Management -> Budgets.

## 2. Laptop: create the server (PowerShell)
```powershell
az group create -n noor-rg -l eastus
az vm create -g noor-rg -n noor-vm -l centralindia --zone 2 --image Ubuntu2204 --size Standard_B2s_v2 --os-disk-size-gb 64 --admin-username azureuser --generate-ssh-keys --public-ip-address-dns-name noorlms2026
az vm open-port -g noor-rg -n noor-vm --port 80 --priority 1010
az vm open-port -g noor-rg -n noor-vm --port 443 --priority 1020
```
SSH key: `C:\Users\<you>\.ssh\id_rsa` - back it up.

## 3. Server: Docker (ssh azureuser@noorlms2026.centralindia.cloudapp.azure.com)
```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker azureuser
exit            # then ssh in again
docker --version && docker compose version
```

## 4. Server: code and settings
```bash
git clone https://github.com/AimaArshad/Noor-LMS.git && cd Noor-LMS
git checkout feature-fullstack-ai

DOMAIN=noorlms2026.centralindia.cloudapp.azure.com
printf "DOMAIN=$DOMAIN\nPOSTGRES_PASSWORD=$(python3 -c 'import secrets;print(secrets.token_hex(16))')\n" > .env.prod
cp backend/.env.example backend/.env
SECRET=$(python3 -c 'import secrets;print(secrets.token_urlsafe(64))')
sed -i "s|^ENVIRONMENT=.*|ENVIRONMENT=production|" backend/.env
sed -i "s|^DEBUG=.*|DEBUG=false|" backend/.env
sed -i "s|^JWT_SECRET=.*|JWT_SECRET=$SECRET|" backend/.env
sed -i "s|^CORS_ORIGINS=.*|CORS_ORIGINS=https://$DOMAIN|" backend/.env
```

## 5. Server: build and start
```bash
docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --build
docker compose -f docker-compose.prod.yml --env-file .env.prod ps
docker compose -f docker-compose.prod.yml --env-file .env.prod exec backend alembic upgrade head
```
Then open the site in Chrome, register accounts, test.

## 6. Update after changing the UI
Laptop: test, `git add -A; git commit -m "..."; git push`. Server:
```bash
cd ~/Noor-LMS && git pull
docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --build frontend
```
Backend change: `up -d --build backend worker` (add `exec backend alembic upgrade head` if there is a migration).

## 7. Stop and start billing
```powershell
az vm deallocate -g noor-rg -n noor-vm       # stops compute billing, keeps data
az vm start -g noor-rg -n noor-vm            # start ~15 min before a demo
az vm show -d -g noor-rg -n noor-vm --query powerState -o tsv
```
After start: ssh in and run the `ps` command above; all services should be Up.
Delete everything (data too): `az group delete -n noor-rg --yes`.

## 8. Useful checks
```bash
docker compose -f docker-compose.prod.yml --env-file .env.prod logs backend --tail 40
docker compose -f docker-compose.prod.yml --env-file .env.prod logs worker --tail 40
docker compose -f docker-compose.prod.yml --env-file .env.prod exec postgres pg_dump -U educonnect educonnect > backup.sql
```
Never run `docker compose down -v` (deletes database and audio).

<!--                            ////////////////////////////////// -->

<!--                               ///////////////////////////////////////// -->




Almost nothing in the production setup is optional-heavy for a solo demo. What you can skip: the rate-limit changes (only you are using it), and the "where am I" command. Below is the shortest path, in order.

You do these once: Steps 1–8. After that, redeploying is a single command (Step 9).

Step 1: Push the files to GitHub (your laptop, repo root)
powershell
git pull
git status

Make sure docker-compose.prod.yml, Caddyfile and .env.prod.example are in the repo. The Dockerfile fixes must be done too: node:22-alpine in frontend/Dockerfile, and whisper_cache in the mkdir line of backend/Dockerfile. If not:

powershell
python apply_docker_fixes.py
git add -A; git commit -m "chore: production deploy files"; git push

Replace docker-compose.prod.yml with the updated one I sent last, then commit and push again.

Step 2: Azure account and spending alert
Sign in at portal.azure.com with the account that has your $100 credit.
Search for Cost Management → Budgets → Add. Set the amount to $50 and add your email for alerts.
Install the Azure CLI on your laptop, then restart PowerShell:
powershell
winget install -e --id Microsoft.AzureCLI
az login
Step 3: Create the server

Pick a unique lowercase label, for example noorlms2026. It becomes your website address.

powershell
az group create -n noor-rg -l eastus
az vm create -g noor-rg -n noor-vm --image Ubuntu2204 --size Standard_B2ms --os-disk-size-gb 64 --admin-username azureuser --generate-ssh-keys --public-ip-address-dns-name noorlms2026
az vm open-port -g noor-rg -n noor-vm --port 80 --priority 1010
az vm open-port -g noor-rg -n noor-vm --port 443 --priority 1020
Your site will be https://noorlms2026.eastus.cloudapp.azure.com (use your own label).
If Azure says the size isn't available in this region, try -l westeurope or -l centralus. Delete the failed group first with az group delete -n noor-rg --yes. Keep at least 8 GB RAM.
Step 4: Connect to the server and install Docker
powershell
ssh azureuser@noorlms2026.eastus.cloudapp.azure.com

Type yes if it asks. Now you're on the server. Run:

bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker azureuser
exit

Then connect again with the same ssh command.

Step 5: Download the code
bash
git clone https://github.com/AimaArshad/Noor-LMS.git
cd Noor-LMS
git checkout feature-fullstack-ai

If the repo is private, GitHub asks for a username and a password. Use a personal access token as the password: GitHub → Settings → Developer settings → Tokens, with read access to the repo.

Step 6: Create the two settings files (copy and paste, no editor needed)

Set your own label on the first line:

bash
DOMAIN=noorlms2026.eastus.cloudapp.azure.com
printf "DOMAIN=$DOMAIN\nPOSTGRES_PASSWORD=$(python3 -c 'import secrets;print(secrets.token_hex(16))')\n" > .env.prod

cp backend/.env.example backend/.env
SECRET=$(python3 -c 'import secrets;print(secrets.token_urlsafe(64))')
sed -i "s|^ENVIRONMENT=.*|ENVIRONMENT=production|" backend/.env
sed -i "s|^DEBUG=.*|DEBUG=false|" backend/.env
sed -i "s|^JWT_SECRET=.*|JWT_SECRET=$SECRET|" backend/.env
sed -i "s|^CORS_ORIGINS=.*|CORS_ORIGINS=https://$DOMAIN|" backend/.env
cat .env.prod
grep -E "^(ENVIRONMENT|DEBUG|CORS_ORIGINS)=" backend/.env

The last two lines print what you set, so you can check them. Don't paste your secrets here or anywhere public.

Step 7: Start everything
bash
docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --build

The first build takes 10–20 minutes. Wait for the prompt to return, then run:

bash
docker compose -f docker-compose.prod.yml --env-file .env.prod ps
docker compose -f docker-compose.prod.yml --env-file .env.prod exec backend alembic upgrade head

All services should show "Up" (the backend "healthy"). If one is restarting, run docker compose -f docker-compose.prod.yml --env-file .env.prod logs backend and paste the last lines here.

Step 8: Test the site
In Chrome, open https://noorlms2026.eastus.cloudapp.azure.com. The first visit may take a few seconds while Caddy gets the certificate.
Register a teacher and a student account. Create a class, then upload a short PDF and wait for "Ready".
As the student, turn on A11y and test the mic. HTTPS is what lets Chrome use it.
Your long physics book: upload it the day before the pitch and wait for "Ready". It took about 80 minutes on your laptop and may take longer here. Don't upload it live.
Step 9: Update the site after you change the UI

On your laptop, test the change, then git push. On the server:

bash
ssh azureuser@noorlms2026.eastus.cloudapp.azure.com
cd Noor-LMS && git pull
docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --build frontend

Backend changes use up -d --build backend worker instead.

Step 10: Save your credits

When you're not using it (from your laptop):

powershell
az vm deallocate -g noor-rg -n noor-vm

Start it again about 15 minutes before a pitch:

powershell
az vm start -g noor-rg -n noor-vm

Your data is kept and the address stays the same. Once everything is up, check the site again before you present.

Common problems
Problem	What to do
Site won't open	Ports 80/443 not open (Step 3), or the label in DOMAIN is wrong
502 error	Backend still starting. Wait a minute, then check the backend logs
Mic does nothing	Use https:// in Chrome, and turn on A11y
Audiobook stuck on "queued"	Check the worker logs

Never run docker compose down -v. It deletes the database and audio.

Tell me which step you're on and paste any error. I can fix it from the output.