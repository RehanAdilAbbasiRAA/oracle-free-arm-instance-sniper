# OCI Free ARM Sniper

Fixes Oracle Cloud **"Out of host capacity"** for the Always Free ARM shape
(`VM.Standard.A1.Flex`). GitHub Actions retries for you, emails you when the
instance exists, then disables itself.

Default target: **2 OCPU / 12 GB RAM** (current Always Free A1 limit).
Tries every availability domain in your home region.

## Setup

1. **Fork / create this repo as PUBLIC.** Public repos get unlimited Actions minutes.
   Then Actions tab, enable workflows.
2. **API key.** OCI Console, profile icon, User settings, Tokens and keys, Add API key,
   Generate, download private key `.pem`. Copy the configuration preview.
3. **VCN.** Networking, Virtual Cloud Networks, Actions, Start VCN Wizard,
   *Create VCN with Internet Connectivity*. Delete unused duplicate VCNs.
4. **SSH key.**
   ```bash
   ssh-keygen -t rsa -b 4096 -f ~/.ssh/oci_sniper_ssh
   cat ~/.ssh/oci_sniper_ssh.pub
   ```
   Windows PowerShell: `ssh-keygen -t rsa -b 4096 -f $HOME\.ssh\oci_sniper_ssh`
5. **Gmail app password.** Google Account, Security, turn on 2-Step Verification,
   App passwords, create one, copy the 16 characters.
6. **Secrets.** Repo Settings, Secrets and variables, Actions, New repository secret.

| Secret | Value |
|---|---|
| `OCI_USER_OCID` | `user=` line from config preview |
| `OCI_TENANCY_OCID` | `tenancy=` line |
| `OCI_FINGERPRINT` | `fingerprint=` line |
| `OCI_PRIVATE_KEY` | full `.pem` text, BEGIN to END |
| `SSH_PUBLIC_KEY` | contents of `.pub`, one line starting `ssh-rsa` |
| `SMTP_USER` | Gmail address |
| `SMTP_PASS` | 16-character app password |
| `EMAIL_TO` | optional, defaults to `SMTP_USER` |

7. **Variables (optional).** Settings, Secrets and variables, Actions, Variables tab.

| Variable | Default | Meaning |
|---|---|---|
| `OCI_REGION` | `us-ashburn-1` | your home region id |
| `SHAPE_CONFIGS` | `2:12` | `OCPU:GB`, comma separated, tried in order |
| `BOOT_VOLUME_GB` | `50` | boot disk, free total is 200 GB |
| `DISPLAY_NAME` | `free-arm-server` | instance name |
| `SHAPE` | `VM.Standard.A1.Flex` | shape |
| `RUN_MINUTES` | `25` | one run length |
| `RETRY_INTERVAL_SECONDS` | `60` | gap between rounds, do not go lower |

8. **Run.** Actions, OCI A1 Sniper, Run workflow. Log line `out of capacity` = setup works.
   Schedule runs every 15 minutes after that.

## After email arrives

```bash
ssh -i ~/.ssh/oci_sniper_ssh ubuntu@PUBLIC_IP
```
Open port 22 (and your app port) in the subnet security list.
Deploy a real app same day. Oracle reclaims A1 instances idle 7 days
(CPU, network, memory p95 all under 20%).

## Errors

| Log line | Fix |
|---|---|
| `Missing required setting: X` | secret missing or misspelled |
| `SSH_PUBLIC_KEY must be the contents of your .pub file` | wrong file pasted |
| `HTTP 401 NotAuthenticated` | wrong user, fingerprint or key; partial `.pem` |
| `HTTP 404 NotAuthorizedOrNotFound` | wrong tenancy OCID or region |
| `No public subnet with an internet gateway` | run VCN wizard |
| `Limit error` | another A1 instance already uses your free quota |
| `Email failed: SMTPAuthenticationError` | use app password, not Gmail password |

## Safety

- All account values are secrets. Logs mask OCIDs, IPs, emails, keys, URLs.
- No `pull_request` trigger, so outside PRs cannot read secrets.
- Never commit `.pem` or ssh keys. `.gitignore` blocks them. Run `git status` first.
- Leaked key: revoke in User settings, Tokens and keys.

## Notes

- Pay As You Go upgrade reportedly improves capacity odds. Card stays on file.
  Set a budget alert first. Stay inside free limits.
- Existing `VM.Standard.E2.1.Micro` instance does not count toward A1 quota.
