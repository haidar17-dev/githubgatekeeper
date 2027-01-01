import json
import os
import shutil
import subprocess
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

github_username = os.getenv("github_username")
github_token = os.getenv("github_token")

# Varian domain yang dipakai Firefox (apex, www, dan subdomain mobile).
# Semua entri ini ditulis sebagai IPv4 + IPv6 di /etc/hosts supaya Firefox
# tidak jatuh ke koneksi IPv6 asli saat hanya IPv4 yang diblokir.
blocked_sites = [
    "instagram.com",
    "www.instagram.com",
    "m.instagram.com",
    "tiktok.com",
    "www.tiktok.com",
    "m.tiktok.com",
    "x.com",
    "www.x.com",
    "mobile.x.com",
    "twitter.com",
    "www.twitter.com",
    "mobile.twitter.com",
]

hosts_path = "/etc/hosts"
# Pakai 0.0.0.0 / :: (= alamat tidak valid/tidak bisa dituju), bukan
# 127.0.0.1 / ::1 yang dianggap "localhost" oleh Firefox.
redirect_ip = "0.0.0.0"
redirect_ipv6 = "::"
marker = "# tes"
wib = timezone(timedelta(hours=7))

API_BASE = "https://api.github.com"
API_VERSION = "2022-11-28"

# File policy Firefox (Linux Mint memakai Firefox dari /usr/lib/firefox).
FIREFOX_POLICY_PATHS = [
    Path("/usr/lib/firefox/distribution/policies.json"),
    Path("/usr/lib/firefox-esr/distribution/policies.json"),
    Path("/etc/firefox/policies/policies.json"),
]


def github_headers():
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": API_VERSION,
        "User-Agent": "githubgatekeeper/1.0",
    }
    if github_token:
        headers["Authorization"] = f"Bearer {github_token}"
    return headers


def parse_utc(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc
        )
    except ValueError:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None


def commit_in_range(commit_obj, start_utc, end_utc):
    """Cek tanggal author/committer commit berada di rentang hari ini (WIB)."""
    commit = commit_obj.get("commit", {}) if isinstance(commit_obj, dict) else {}
    dates = [
        parse_utc(commit.get("author", {}).get("date")),
        parse_utc(commit.get("committer", {}).get("date")),
    ]
    return any(
        d is not None and start_utc <= d <= end_utc
        for d in dates
    )


def check_search_commits(start_utc, end_utc):
    """Cek commit hari ini via GitHub REST Search Commits API (bukan GraphQL)."""
    from_utc = start_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    to_utc = end_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    api_ok = False

    # Cek berdasarkan author-date dulu, lalu committer-date.
    # Keduanya REST endpoint yang sama: GET /search/commits.
    for qualifier in ("author-date", "committer-date"):
        query = f"author:{github_username} {qualifier}:{from_utc}..{to_utc}"
        try:
            response = requests.get(
                f"{API_BASE}/search/commits",
                params={
                    "q": query,
                    "sort": "committer-date",
                    "order": "desc",
                    "per_page": 100,
                },
                headers=github_headers(),
                timeout=15,
            )
        except requests.RequestException as e:
            print(f"Gagal menghubungi GitHub Search API ({qualifier}): {e}")
            continue

        if response.status_code != 200:
            print(
                f"GitHub Search API ({qualifier}) HTTP {response.status_code}: "
                f"{response.text[:200]}"
            )
            continue

        api_ok = True
        items = response.json().get("items", [])
        matches = [
            item for item in items
            if commit_in_range(item, start_utc, end_utc)
        ]
        if matches:
            print(
                f"Commit hari ini terdeteksi via REST Search API "
                f"({qualifier}): {len(matches)} commit"
            )
            for item in matches[:3]:
                repo = item.get("repository", {}).get("full_name", "?")
                sha = item.get("sha", "")[:7]
                date = item.get("commit", {}).get("author", {}).get("date")
                print(f"  - {repo}@{sha} ({date})")
            return True, api_ok

    return False, api_ok


def check_events_commits(start_utc, end_utc):
    """Fallback via REST Events API untuk commit yang belum terindeks Search."""
    api_ok = False

    for page in range(1, 4):
        try:
            response = requests.get(
                f"{API_BASE}/users/{github_username}/events",
                params={"per_page": 100, "page": page},
                headers=github_headers(),
                timeout=15,
            )
        except requests.RequestException as e:
            print(f"Gagal menghubungi GitHub Events API: {e}")
            break

        if response.status_code != 200:
            print(
                f"GitHub Events API HTTP {response.status_code}: "
                f"{response.text[:200]}"
            )
            break

        api_ok = True
        events = response.json()
        if not events:
            break

        reached_older = False
        for event in events:
            created = parse_utc(event.get("created_at"))
            if created is None:
                continue
            if created < start_utc:
                reached_older = True
                continue
            if created > end_utc:
                continue
            if event.get("type") != "PushEvent":
                continue

            payload = event.get("payload", {})
            commits = payload.get("commits") or []
            if not commits:
                if payload.get("size", 0) > 0:
                    print("Commit hari ini terdeteksi via REST Events API.")
                    return True, api_ok
                continue

            verified = False
            unknown = False
            for commit in commits[:20]:
                url = commit.get("url")
                if not url:
                    unknown = True
                    continue
                try:
                    commit_resp = requests.get(
                        url, headers=github_headers(), timeout=10
                    )
                    if commit_resp.status_code != 200:
                        unknown = True
                        continue
                    if commit_in_range(commit_resp.json(), start_utc, end_utc):
                        verified = True
                        break
                except requests.RequestException:
                    unknown = True

            # Kalau verifikasi gagal karena error jaringan/API, anggap push hari ini
            # sebagai commit agar tidak salah blokir.
            if verified or unknown:
                print("Commit hari ini terdeteksi via REST Events API.")
                return True, api_ok

        if reached_older:
            break

    return False, api_ok


def has_committed_today():
    """Mengecek apakah ada commit hari ini (zona WIB) dari semua repo via REST API."""
    if not github_username:
        print("Error: github_username belum diisi di file .env.")
        return None

    now_wib = datetime.now(wib)
    start_wib = now_wib.replace(hour=0, minute=0, second=0, microsecond=0)
    end_wib = now_wib.replace(hour=23, minute=59, second=59, microsecond=999999)
    start_utc = start_wib.astimezone(timezone.utc)
    end_utc = end_wib.astimezone(timezone.utc)

    print(
        f"Cek commit GitHub (REST API) untuk '{github_username}' "
        f"hari ini WIB: {start_wib.isoformat()} s/d {end_wib.isoformat()}"
    )

    found, search_ok = check_search_commits(start_utc, end_utc)
    if found:
        return True

    found, events_ok = check_events_commits(start_utc, end_utc)
    if found:
        return True

    if search_ok or events_ok:
        print("Tidak ada commit hari ini (zona WIB).")
        return False

    print("Gagal mengecek GitHub REST API; status /etc/hosts dipertahankan.")
    return None


def ensure_firefox_dns_policy():
    """Pastikan Firefox tidak memakai DoH/cache DNS yang membuat blokir tidak konsisten."""
    target = None
    for path in FIREFOX_POLICY_PATHS:
        if path.exists():
            target = path
            break
    if target is None:
        for path in FIREFOX_POLICY_PATHS:
            if path.parent.is_dir():
                target = path
                break
    if target is None:
        if shutil.which("firefox") or Path("/usr/lib/firefox").exists():
            target = Path("/etc/firefox/policies/policies.json")
        else:
            return

    data = {}
    if target.exists():
        try:
            data = json.loads(target.read_text())
        except (OSError, json.JSONDecodeError):
            data = {}

    policies = data.setdefault("policies", {})
    prefs = policies.setdefault("Preferences", {})

    new_doh = {"Enabled": False, "Locked": True}
    new_prefs = {
        # Matikan DNS-over-HTTPS supaya /etc/hosts tetap dipakai Firefox.
        "network.trr.mode": {"Value": 5, "Status": "locked"},
        # Jangan cache DNS lama di Firefox.
        "network.dnsCacheExpiration": {"Value": 0, "Status": "locked"},
        "network.dnsCacheExpirationGracePeriod": {"Value": 0, "Status": "locked"},
        "network.dns.disablePrefetch": {"Value": True, "Status": "locked"},
    }

    changed = False
    if policies.get("DNSOverHTTPS") != new_doh:
        policies["DNSOverHTTPS"] = new_doh
        changed = True
    for key, value in new_prefs.items():
        if prefs.get(key) != value:
            prefs[key] = value
            changed = True

    if not changed:
        return

    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(data, indent=2) + "\n")
        print(f"Konfigurasi DNS Firefox diperbarui: {target}")
        print("Restart Firefox agar perubahan DNS ini aktif.")
    except OSError as e:
        print(f"Gagal memperbarui konfigurasi DNS Firefox ({target}): {e}")


def is_managed_hosts_line(line):
    """Deteksi entri lama milik skrip ini, termasuk yang belum punya marker."""
    if marker in line:
        return True
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return False
    parts = stripped.split("#", 1)[0].split()
    if len(parts) < 2:
        return False
    # Baris dianggap milik skrip jika semua hostname-nya ada di blocked_sites.
    return all(host in blocked_sites for host in parts[1:])


def update_hosts(block: bool):
    # Menambahkan atau menghapus domain dari hosts_path
    try:
        with open(hosts_path, "r") as file:
            lines = file.readlines()
    except OSError as e:
        print(f"Gagal membaca {hosts_path}: {e}")
        return

    # Hapus entri lama yang dibuat oleh skrip ini (termasuk format lama 127.0.0.1)
    new_lines = [
        line for line in lines
        if not is_managed_hosts_line(line)
    ]

    if block:
        if new_lines and not new_lines[-1].endswith("\n"):
            new_lines[-1] += "\n"
        for site in blocked_sites:
            new_lines.append(f"{redirect_ip} {site} {marker} ipv4\n")
            new_lines.append(f"{redirect_ipv6} {site} {marker} ipv6\n")
        status = "DIBLOKIR (Belum ada commit hari ini)"
    else:
        status = "DIBUKA (Terimakasih sudah commit 😊🙏)"

    # Tulis ulang jika ada perubahan
    if new_lines != lines:
        try:
            with open(hosts_path, "w") as file:
                file.writelines(new_lines)
        except PermissionError:
            print(
                f"Tidak punya izin menulis {hosts_path}. "
                "Jalankan skrip dengan sudo/root."
            )
            return
        except OSError as e:
            print(f"Gagal menulis {hosts_path}: {e}")
            return
        print(f"Status diperbarui: {status}")
    else:
        print(f"Gak ada perubahan. Status: {status}")

    # Pastikan Firefox tidak bypass /etc/hosts lewat DoH/cache internal.
    ensure_firefox_dns_policy()
    flush_dns()


def flush_dns():
    # Membersihkan DNS cache sistem (systemd-resolved, nscd, dll) agar
    # perubahan /etc/hosts langsung terbaca oleh Firefox.
    commands = [
        ["resolvectl", "flush-caches"],
        ["systemd-resolve", "--flush-caches"],
        ["nscd", "-i", "hosts"],
    ]
    for cmd in commands:
        executable = shutil.which(cmd[0])
        if not executable:
            continue
        try:
            subprocess.run(
                [executable, *cmd[1:]],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            pass


if __name__ == "__main__":
    committed = has_committed_today()
    if committed is True:
        update_hosts(block=False)
    elif committed is False:
        update_hosts(block=True)
    else:
        print("Status commit tidak bisa dipastikan; /etc/hosts tidak diubah.")
