"""Make sure the Ozonetel API host resolves before the pull starts.

1. Retry the runner's normal DNS several times (transient failures are common).
2. If it still fails, resolve through public DNS-over-HTTPS (Cloudflare, then Google)
   and pin the answer in /etc/hosts.
3. If everything fails, emit a warning and exit 0: the pull script has its own
   retry/backoff and will fail loudly if the host is truly unreachable.
"""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request

DOH_PROVIDERS = (
    ("Cloudflare", "https://cloudflare-dns.com/dns-query"),
    ("Google", "https://dns.google/resolve"),
)
SYSTEM_DNS_ATTEMPTS = 5
SYSTEM_DNS_WAIT = 12


def normalise_host(raw):
    raw = (raw or "in1-ccaas-api.ozonetel.com").strip()
    for prefix in ("https://", "http://"):
        if raw.startswith(prefix):
            raw = raw[len(prefix):]
    return raw.split("/")[0].split(":")[0]


def resolves(host):
    try:
        socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        return True
    except OSError as exc:
        print(f"  system DNS lookup failed for {host}: {exc}", flush=True)
        return False


def doh_lookup(host):
    for name, base in DOH_PROVIDERS:
        for attempt in range(1, 4):
            try:
                url = base + "?" + urllib.parse.urlencode({"name": host, "type": "A"})
                req = urllib.request.Request(url, headers={
                    "accept": "application/dns-json", "user-agent": "GitHubActions-Ozonetel-CDR"})
                with urllib.request.urlopen(req, timeout=20) as r:
                    payload = json.loads(r.read().decode("utf-8"))
                ips = sorted({a["data"] for a in payload.get("Answer", []) if a.get("type") == 1})
                if ips:
                    print(f"  {name} DNS-over-HTTPS resolved {host} -> {', '.join(ips)}", flush=True)
                    return ips
                print(f"  {name} returned no A record for {host}", flush=True)
                break
            except Exception as exc:  # noqa: BLE001
                print(f"  {name} DoH attempt {attempt}/3 failed: {exc}", flush=True)
                time.sleep(5)
    return []


def main():
    host = normalise_host(os.environ.get("OZONETEL_HOST"))
    print(f"Checking Ozonetel API DNS: {host}", flush=True)
    for attempt in range(1, SYSTEM_DNS_ATTEMPTS + 1):
        if resolves(host):
            print(f"DNS OK: {host}", flush=True)
            return 0
        if attempt < SYSTEM_DNS_ATTEMPTS:
            print(f"  retry {attempt}/{SYSTEM_DNS_ATTEMPTS - 1} in {SYSTEM_DNS_WAIT}s", flush=True)
            time.sleep(SYSTEM_DNS_WAIT)
    ips = doh_lookup(host)
    if ips:
        entries = "".join(f"{ip} {host}\n" for ip in ips)
        subprocess.run(["sudo", "tee", "-a", "/etc/hosts"], input=entries, text=True,
                       check=True, stdout=subprocess.DEVNULL)
        if resolves(host):
            print(f"DNS fallback OK: {host} -> {', '.join(ips)}", flush=True)
            return 0
    print(f"::warning::Could not resolve {host} before the pull. The pull step will retry "
          "with backoff and fail loudly if it is still unreachable.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
