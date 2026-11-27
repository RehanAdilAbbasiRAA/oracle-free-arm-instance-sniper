#!/usr/bin/env python3
"""
OCI Free ARM Sniper.

Keeps asking Oracle Cloud for an Always Free VM.Standard.A1.Flex instance
(default 2 OCPU / 12 GB) until capacity appears. Tries every availability
domain in your home region. Emails you on success. Never prints secrets.
"""
import os
import re
import smtplib
import ssl
import sys
import time
from email.message import EmailMessage

import oci
from oci.exceptions import ServiceError

# ---------------------------------------------------------------- logging
_SCRUB = [
    re.compile(r"-----BEGIN[\s\S]*?-----END[^-]*-----"),
    re.compile(r"ocid1\.[A-Za-z0-9_.\-]+"),
    re.compile(r"(?:[0-9a-fA-F]{2}:){15}[0-9a-fA-F]{2}"),
    re.compile(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+"),
    re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b"),
    re.compile(r"https?://\S+"),
]


def scrub(text):
    text = str(text)
    for pat in _SCRUB:
        text = pat.sub("***", text)
    return text


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {scrub(msg)}", flush=True)


# ---------------------------------------------------------------- settings
def env(name, default=None, required=False):
    val = os.environ.get(name, "").strip()
    if not val:
        if required:
            log(f"Missing required setting: {name}")
            sys.exit(1)
        return default
    return val


def load_settings():
    s = {
        "user": env("OCI_USER_OCID", required=True),
        "tenancy": env("OCI_TENANCY_OCID", required=True),
        "fingerprint": env("OCI_FINGERPRINT", required=True),
        "private_key": env("OCI_PRIVATE_KEY", required=True),
        "ssh_key": env("SSH_PUBLIC_KEY", required=True),
        "region": env("OCI_REGION", "us-ashburn-1"),
        "shape": env("SHAPE", "VM.Standard.A1.Flex"),
        "name": env("DISPLAY_NAME", "free-arm-server"),
        "boot_gb": int(env("BOOT_VOLUME_GB", "50")),
        "run_minutes": float(env("RUN_MINUTES", "25")),
        "interval": int(env("RETRY_INTERVAL_SECONDS", "60")),
        "configs": [],
        "smtp_user": env("SMTP_USER"),
        "smtp_pass": env("SMTP_PASS"),
    }
    s["email_to"] = env("EMAIL_TO", s["smtp_user"])
    for part in env("SHAPE_CONFIGS", "2:12").split(","):
        o, m = part.strip().split(":")
        s["configs"].append((float(o), float(m)))
    if "PRIVATE KEY" not in s["ssh_key"] and s["ssh_key"].startswith("ssh-"):
        pass
    else:
        log("SSH_PUBLIC_KEY must be the contents of your .pub file")
        sys.exit(1)
    return s


# ---------------------------------------------------------------- OCI helpers
def all_pages(fn, *a, **kw):
    return oci.pagination.list_call_get_all_results(fn, *a, **kw).data


def classify(err):
    msg = (err.message or "").lower()
    if err.status == 429:
        return "rate"
    if "out of host capacity" in msg or "out of capacity" in msg:
        return "capacity"
    if err.status in (500, 502, 503, 504):
        return "capacity"
    if err.code == "LimitExceeded" or "limit" in msg:
        return "limit"
    return "fatal"


def find_existing(compute, s):
    for i in all_pages(compute.list_instances, s["tenancy"]):
        if i.lifecycle_state in ("TERMINATED", "TERMINATING"):
            continue
        if i.display_name == s["name"] or i.shape == s["shape"]:
            return i
    return None


def find_public_subnet(net, s):
    for vcn in all_pages(net.list_vcns, s["tenancy"]):
        if vcn.lifecycle_state != "AVAILABLE":
            continue
        igws = [
            g.id
            for g in all_pages(net.list_internet_gateways, s["tenancy"], vcn_id=vcn.id)
            if g.lifecycle_state == "AVAILABLE" and g.is_enabled
        ]
        if not igws:
            continue
        for sub in all_pages(net.list_subnets, s["tenancy"], vcn_id=vcn.id):
            if sub.lifecycle_state != "AVAILABLE" or sub.prohibit_public_ip_on_vnic:
                continue
            rt = net.get_route_table(sub.route_table_id).data
            if any(r.network_entity_id in igws for r in rt.route_rules):
                return sub
    return None


def find_image(compute, s):
    imgs = compute.list_images(
        s["tenancy"],
        operating_system="Canonical Ubuntu",
        operating_system_version="24.04",
        shape=s["shape"],
        sort_by="TIMECREATED",
        sort_order="DESC",
    ).data
    return imgs[0] if imgs else None


def launch(compute, s, ad, subnet_id, image_id, ocpus, mem):
    d = oci.core.models.LaunchInstanceDetails(
        availability_domain=ad,
        compartment_id=s["tenancy"],
        display_name=s["name"],
        shape=s["shape"],
        shape_config=oci.core.models.LaunchInstanceShapeConfigDetails(
            ocpus=ocpus, memory_in_gbs=mem
        ),
        source_details=oci.core.models.InstanceSourceViaImageDetails(
            image_id=image_id, boot_volume_size_in_gbs=s["boot_gb"]
        ),
        create_vnic_details=oci.core.models.CreateVnicDetails(
            subnet_id=subnet_id, assign_public_ip=True
        ),
        metadata={"ssh_authorized_keys": s["ssh_key"]},
    )
    return compute.launch_instance(d).data


def wait_running(compute, instance_id, timeout=600):
    end = time.time() + timeout
    while time.time() < end:
        state = compute.get_instance(instance_id).data.lifecycle_state
        if state == "RUNNING":
            return True
        if state in ("TERMINATING", "TERMINATED"):
            return False
        time.sleep(10)
    return False


def public_ip(compute, net, s, instance_id):
    for att in all_pages(
        compute.list_vnic_attachments, s["tenancy"], instance_id=instance_id
    ):
        ip = net.get_vnic(att.vnic_id).data.public_ip
        if ip:
            return ip
    return "unknown"


# ---------------------------------------------------------------- output
def send_email(s, ip, ocpus, mem):
    if not (s["smtp_user"] and s["smtp_pass"] and s["email_to"]):
        log("Email skipped: SMTP settings not set.")
        return
    msg = EmailMessage()
    msg["Subject"] = "Your Oracle Cloud instance is ready"
    msg["From"] = s["smtp_user"]
    msg["To"] = s["email_to"]
    msg.set_content(
        f"Instance: {s['name']}\n"
        f"Shape: {s['shape']} ({ocpus:g} OCPU / {mem:g} GB)\n"
        f"Public IP: {ip}\n\n"
        f"SSH: ssh -i ~/.ssh/oci_sniper_ssh ubuntu@{ip}\n\n"
        "Deploy something today. Idle instances get reclaimed."
    )
    try:
        with smtplib.SMTP_SSL(
            "smtp.gmail.com", 465, context=ssl.create_default_context()
        ) as srv:
            srv.login(s["smtp_user"], s["smtp_pass"])
            srv.send_message(msg)
        log("Email sent.")
    except Exception as e:  # noqa: BLE001
        log(f"Email failed: {type(e).__name__}")


def mark_done():
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as f:
            f.write("done=true\n")


# ---------------------------------------------------------------- main
def main():
    s = load_settings()
    cfg = {
        "user": s["user"],
        "tenancy": s["tenancy"],
        "fingerprint": s["fingerprint"],
        "key_content": s["private_key"].replace("\\n", "\n").strip() + "\n",
        "region": s["region"],
    }
    oci.config.validate_config(cfg)
    compute = oci.core.ComputeClient(cfg)
    net = oci.core.VirtualNetworkClient(cfg)
    ident = oci.identity.IdentityClient(cfg)

    try:
        if find_existing(compute, s):
            log("Instance already exists. Nothing to do.")
            mark_done()
            return 0

        ads = [a.name for a in ident.list_availability_domains(s["tenancy"]).data]
        subnet = find_public_subnet(net, s)
        if not subnet:
            log("No public subnet with an internet gateway found. Run the VCN wizard.")
            return 1
        image = find_image(compute, s)
        if not image:
            log("No Ubuntu 24.04 image found for this shape.")
            return 1
    except ServiceError as e:
        log(f"Setup failed: HTTP {e.status} {e.code}")
        return 1

    log(f"Region {s['region']} | {s['shape']} | {len(ads)} availability domains")
    log(f"Image: {image.display_name}")
    log("Sizes: " + ", ".join(f"{o:g} OCPU/{m:g} GB" for o, m in s["configs"]))

    deadline = time.time() + s["run_minutes"] * 60
    attempt = 0
    while time.time() < deadline:
        backoff = 1
        for ad in ads:
            if subnet.availability_domain and subnet.availability_domain != ad:
                continue
            for ocpus, mem in s["configs"]:
                attempt += 1
                try:
                    inst = launch(compute, s, ad, subnet.id, image.id, ocpus, mem)
                except ServiceError as e:
                    kind = classify(e)
                    if kind == "capacity":
                        log(f"#{attempt} {ad[-4:]} {ocpus:g}/{mem:g}: out of capacity")
                    elif kind == "rate":
                        log(f"#{attempt} rate limited (429). Backing off.")
                        backoff = 3
                    elif kind == "limit":
                        log(f"Limit error: {e.message}. Free A1 quota maybe used.")
                        return 1
                    else:
                        log(f"Fatal: HTTP {e.status} {e.code} {e.message}")
                        return 1
                    time.sleep(3)
                    continue

                log(f"#{attempt} launch accepted. Waiting for RUNNING.")
                if not wait_running(compute, inst.id):
                    log("Oracle took capacity back before RUNNING. Retrying.")
                    continue
                ip = public_ip(compute, net, s, inst.id)
                log("Instance RUNNING.")
                send_email(s, ip, ocpus, mem)
                mark_done()
                return 0
        time.sleep(s["interval"] * backoff)

    log("Run time over. Next scheduled run continues.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
