import requests
from datetime import datetime, timezone
import os
from dotenv import load_dotenv
import subprocess

load_dotenv()
github_username = os.getenv("github_username")
github_token = os.getenv("github_token")

blocked_sites = [
    "instagram.com",
    "www.instagram.com",
    "tiktok.com",
    "www.tiktok.com",
    "x.com",
    "www.x.com"
]

hosts_path = "/etc/hosts"
redirect_ip = "127.0.0.1"
marker = "# tes"

# Cek hari ini ada commit atau tidak
def has_committed_today():
    url = f"https://api.github.com/users/{github_username}/events"
    headers = {"Accept": "application/vnd.github.v3+json"}
    if github_token:
        headers["Authorization"] = f"token {github_token}"

    try:
        response = requests.get(url, headers=headers, timeout=10)
        response.raise_for_status()
        events = response.json()

        # Ambil tanggal (zona WIB)
        today_local = datetime.now().date()

        for event in events:
            if event.get("type") == "PushEvent":
                # GitHub balikin waktu dalam format UTC
                created_at_str = event.get("created_at")
                created_at_utc = datetime.strptime(created_at_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                created_at_local = created_at_utc.astimezone().date()

                if created_at_local == today_local:
                    return True
        return False
    except Exception as e:
        print(f"Gagal cek GitHub API: {e}")
        return None

def update_hosts(block: bool):
    # Menambahkan atau menghapus domain dari hosts_path
    with open(hosts_path, "r") as file:
        lines = file.readlines()

    # Hapus entri lama yang dibuat oleh skrip ini
    new_lines = [line for line in lines if marker not in line]

    if block:
        # baris terakhir diberi newline
        if new_lines and not new_lines[-1].endswith("\n"):
            new_lines[-1] += "\n"
        for site in blocked_sites:
            new_lines.append(f"{redirect_ip} {site} {marker}\n")
        status = "DIBLOKIR (Belum ada commit hari ini)"
    else:
        status = "DIBUKA (Terimakasih sudah commit 😊🙏)"

    # Tulis ulang jika ada perubahan
    if new_lines != lines:
        with open(hosts_path, "w") as file:
            file.writelines(new_lines)
        flush_dns()
        print(f"Status diperbarui: {status}")
    else:
        print(f"Gak ada perubahan. Status: {status}")

def flush_dns():
    # Membersihkan DNS cache secara total agar ada perubahan
    try:
        subprocess.run(["resolvectl", "flush-caches"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except FileNotFoundError:
        pass

if __name__ == "__main__":
    committed = has_committed_today()
    if committed is True:
        update_hosts(block=False)
    elif committed is False:
        update_hosts(block=True)