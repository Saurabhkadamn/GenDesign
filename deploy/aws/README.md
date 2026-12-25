# Shapevio on AWS

One server runs the website, the API, the geometry engine and all jobs. The database, sign-in and files stay in Supabase online.
Vercel is not needed.

> **Status:** written, not yet run on AWS. The images are not published yet, so use step 3 with *build on this server*.

## What it costs

Prices for Mumbai, read on 25 December 2026. Check them again in the AWS console.

| Part | Price |
| --- | --- |
| Server `m7i-flex.large` (2 CPU, 8 GB), only while it is on | $0.10 an hour |
| Disk of 40 GB, also while the server is off | $3.65 a month |
| Fixed address, also while the server is off | $3.65 a month |

With $70, a server that is on for about 2.5 hours a day lasts about 6 months. The server switches itself off after 30 minutes without use.

The AWS free plan never sends a bill, but AWS closes the account when the credit or the 6 months end. It is for trying things out.
**Change to the paid plan before the first paying customer.**

## 1. Have the Supabase values ready

setup.sh asks for five values: the project address, the publishable key, the secret key, the database address of the pooler with its
password, and the old `MODEL_ENCRYPTION_KEY`.

- **Same database as before:** copy them from the settings of the old installation (Vercel, Settings, Environment Variables). The
  installer reads the list of finished database steps that Supabase keeps, and adds only what is missing. Projects, files, people and
  saved AI keys stay.
  Vercel hides a value of the type *Secret*. If that is the database address, take it from Supabase (Connect, Session pooler) with
  the database password. A forgotten password can only be reset there, and then the old installation needs the new one too.
- **New database:** take the first four from Supabase, and press Enter for the last one. All tables are made by themselves.

In Supabase, under Authentication, URL configuration, add the address of the new site. The tests of build.sh never use this
database: they make a temporary one on the server and delete it.

## 2. Start the server in the AWS console

1. Choose the region **Mumbai (ap-south-1)**, then EC2, Launch instance.
2. Name `shapevio`, system **Ubuntu Server 24.04 LTS, 64-bit (x86)**, type **m7i-flex.large**.
3. Key pair: *Proceed without a key pair*. You will connect in the browser.
4. Network settings, Edit. Allow:
   - HTTPS (443) and HTTP (80) from anywhere
   - SSH (22) only from the prefix list `com.amazonaws.ap-south-1.ec2-instance-connect`
5. Storage: 40 GB `gp3`, encrypted.
6. Advanced details: *Shutdown behavior* must be **Stop**, never Terminate. Terminate deletes the server.
7. Launch it. Then, under Elastic IPs, allocate one address and associate it with this server.

## 3. Install

Select the server, press **Connect**, EC2 Instance Connect, and run:

    sudo git clone --depth 1 --branch server-package/aws https://github.com/Saurabhkadamn/GenDesign.git /opt/shapevio

(Leave out `--branch server-package/aws` when this is part of the main branch.)

**Build on this server.** Needed as long as there are no ready images:

    sudo bash /opt/shapevio/deploy/aws/build.sh

It installs Docker, builds the images, runs the engine tests, and then starts the whole product with a temporary database and
checks it. You can close the browser meanwhile, and look again with `sudo journalctl -fu shapevio-build`. It ends with **READY** or
**NOT READY**. The server switches off three hours after the start, whatever happens; setup.sh cancels that. After READY:

    sudo bash /opt/shapevio/deploy/aws/setup.sh --built-here

**With ready images** from GitHub, skip the build:

    sudo bash /opt/shapevio/deploy/aws/setup.sh

setup.sh asks for the Supabase values, and starts everything. Secrets stay in
`/opt/shapevio/deploy/onprem/.env` on the server. It ends with the address of the site, for example `https://1-2-3-4.sslip.io`.
That free name works without buying a domain. HTTPS certificates are made and renewed by themselves.

For a new Supabase project, create the administrator, then sign in and connect the AI model:

    cd /opt/shapevio/deploy/onprem && sudo docker compose exec api python create_admin.py

## Every day

- **On:** EC2, select the server, Instance state, *Start*. The site is back at the same address.
- **Off:** by itself after 30 minutes. Open pages without a click do not count; a running job does. Change `SWITCH_OFF_MINUTES` in
  `.env`, or set it to `0` to keep the server on. Or press *Stop* in the console.
- **A job that runs while the server stops** continues from its last saved step after the next start.
- **Daily copy of the database:** made once a day, soon after the server is on.
- **Update:** `cd /opt/shapevio && sudo git pull && sudo bash deploy/aws/setup.sh`. When you build on this server, run build.sh before it and add
  `--built-here`. On an installed server, build.sh tests the engine but leaves out the test of the whole package.
- **Your own domain:** point it to the fixed address, then change `SITE_ADDRESS` and `FORMA_ALLOWED_ORIGINS` in `.env` and run setup.sh again.
- **What happened:** `sudo docker compose logs --tail 100 api cad-worker` and `journalctl -u shapevio-switch-off`

A free Supabase project pauses after a week without use. Open it in Supabase and press *Restore*.

## Moving from Vercel

1. Install here with the same database, and test in new projects. Work on one project in only one of the two places at a time.
2. Do not start designs on Vercel any more, then remove the Vercel project. Every job belongs to the place where it was started, so
   the two do not take each other's jobs.
