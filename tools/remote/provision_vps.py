"""Provision the remote-access tunnel endpoint on the Interserver VPS.

Uploads tools/remote/vps_setup.sh to root@162.35.119.7 over SSH, runs it,
and copies the generated frps auth token into the ignored local frpc.toml
without printing the token. The VPS root password is read from the
VPS_ROOT_PASS environment variable; it is never written to disk.

Requires paramiko and a verified VPS host key in the user's known_hosts file.
Run `ssh root@162.35.119.7` once interactively and verify the host key before
using this automation.

Usage:
    set VPS_ROOT_PASS=...   (PowerShell: $env:VPS_ROOT_PASS = "...")
    py -3.13 tools\\remote\\provision_vps.py
"""

import os
import re
import sys
import time

try:
    import paramiko
except ImportError:  # optional provisioning dependency
    paramiko = None

HOST = "162.35.119.7"
REMOTE_DIR = os.path.dirname(__file__)
SETUP_LOCAL = os.path.join(REMOTE_DIR, "vps_setup.sh")
CONFIG_LOCAL = os.path.join(REMOTE_DIR, "frpc.toml")
CONFIG_EXAMPLE = os.path.join(REMOTE_DIR, "frpc.example.toml")


def extract_frps_token(text: str) -> str:
    match = re.search(r"frps token[^:]*:\s*\n\s*(\S+)", text)
    return match.group(1) if match else ""


def redacted_setup_output(text: str) -> str:
    return re.sub(r"(frps token[^:]*:\s*\n\s*)\S+", r"\1<redacted>", text)


def write_token_to_local_config(token: str) -> None:
    source = CONFIG_LOCAL if os.path.isfile(CONFIG_LOCAL) else CONFIG_EXAMPLE
    with open(source, "r", encoding="utf-8") as handle:
        config = handle.read()
    replacement = f'auth.token = "{token}"'
    if re.search(r"(?m)^auth\.token\s*=\s*\"[^\"]*\"", config):
        config = re.sub(r"(?m)^auth\.token\s*=\s*\"[^\"]*\"", replacement, config, count=1)
    else:
        config = config.rstrip() + "\n" + replacement + "\n"
    with open(CONFIG_LOCAL, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(config)


def main() -> int:
    if paramiko is None:
        print("paramiko is required for VPS provisioning: py -3.13 -m pip install paramiko", file=sys.stderr)
        return 2
    password = os.environ.get("VPS_ROOT_PASS")
    if not password:
        print("VPS_ROOT_PASS env var not set", file=sys.stderr)
        return 2

    client = paramiko.SSHClient()
    client.load_system_host_keys()
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    client.connect(HOST, username="root", password=password, timeout=25,
                   banner_timeout=25, auth_timeout=25)

    chan = client.get_transport().open_session()
    chan.exec_command("head -3 /etc/os-release; uname -m; uptime")
    print(chan.makefile().read().decode("utf-8", "replace"))

    sftp = client.open_sftp()
    data = open(SETUP_LOCAL, "rb").read().replace(b"\r\n", b"\n")
    with sftp.open("/root/vps_setup.sh", "wb") as f:
        f.write(data)
    sftp.chmod("/root/vps_setup.sh", 0o755)
    sftp.close()
    print(f"uploaded {SETUP_LOCAL} ({len(data)} bytes) -> /root/vps_setup.sh")

    chan = client.get_transport().open_session()
    chan.exec_command("bash /root/vps_setup.sh 2>&1")
    buf = b""
    start = time.time()
    while time.time() - start < 900:
        if chan.recv_ready():
            buf += chan.recv(65536)
        if chan.exit_status_ready() and not chan.recv_ready():
            break
        time.sleep(0.5)
    text = buf.decode("utf-8", "replace")
    print(redacted_setup_output(text))
    code = chan.recv_exit_status()
    print(f"[setup exit={code}]")

    token = ""
    if code == 0:
        chan = client.get_transport().open_session()
        chan.exec_command("cat /root/.frps_token")
        token = chan.makefile().read().decode("utf-8", "replace").strip()
        chan = client.get_transport().open_session()
        chan.exec_command("systemctl is-active frps caddy; ss -tlnp | grep -E ':(80|443|7000|8000)'")
        print(chan.makefile().read().decode("utf-8", "replace"))

    client.close()

    token = token or extract_frps_token(text)
    if token:
        write_token_to_local_config(token)
        print("frps token written to tools/remote/frpc.toml; token output was redacted")
        return 0
    print("could not find frps token in setup output", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
