import json
import os
import shutil
import subprocess
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests
from dotenv import load_dotenv

direktori_skrip = Path(__file__).resolve().parent
load_dotenv(direktori_skrip / ".env")

# Nama variabel environment tetap mengikuti isi .env.
username_github = os.getenv("github_username")
token_github = os.getenv("github_token")

daftar_situs_diblokir = [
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

lokasi_hosts = "/etc/hosts"
# 0.0.0.0 / :: dipakai agar Firefox tidak menganggapnya localhost.
ip_pengalihan = "0.0.0.0"
ip_pengalihan_ipv6 = "::"
penanda = "# tes"
zona_wib = timezone(timedelta(hours=7))

alamat_dasar_api = "https://api.github.com"
versi_api = "2022-11-28"

daftar_lokasi_policy_firefox = [
    Path("/usr/lib/firefox/distribution/policies.json"),
    Path("/usr/lib/firefox-esr/distribution/policies.json"),
    Path("/etc/firefox/policies/policies.json"),
]


def header_github():
    header = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": versi_api,
        "User-Agent": "githubgatekeeper/1.0",
    }
    if token_github:
        header["Authorization"] = f"Bearer {token_github}"
    return header


def urai_waktu_utc(nilai):
    if not nilai:
        return None
    try:
        return datetime.strptime(nilai, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc
        )
    except ValueError:
        try:
            return datetime.fromisoformat(nilai.replace("Z", "+00:00"))
        except ValueError:
            return None


def commit_dalam_rentang(objek_commit, mulai_utc, selesai_utc):
    # Cek tanggal author/committer commit berada di rentang hari ini (WIB).
    commit = objek_commit.get("commit", {}) if isinstance(objek_commit, dict) else {}
    daftar_tanggal = [
        urai_waktu_utc(commit.get("author", {}).get("date")),
        urai_waktu_utc(commit.get("committer", {}).get("date")),
    ]
    return any(
        tanggal is not None and mulai_utc <= tanggal <= selesai_utc
        for tanggal in daftar_tanggal
    )


def cek_commit_pencarian(mulai_utc, selesai_utc):
    # Cek commit hari ini via GitHub REST Search Commits API (bukan GraphQL).
    dari_utc = mulai_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    sampai_utc = selesai_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    api_berhasil = False

    for kualifikasi in ("author-date", "committer-date"):
        kueri = (
            f"author:{username_github} "
            f"{kualifikasi}:{dari_utc}..{sampai_utc}"
        )
        try:
            respons = requests.get(
                f"{alamat_dasar_api}/search/commits",
                params={
                    "q": kueri,
                    "sort": "committer-date",
                    "order": "desc",
                    "per_page": 100,
                },
                headers=header_github(),
                timeout=15,
            )
        except requests.RequestException as galat:
            print(f"Gagal menghubungi GitHub Search API ({kualifikasi}): {galat}")
            continue

        if respons.status_code != 200:
            print(
                f"GitHub Search API ({kualifikasi}) HTTP {respons.status_code}: "
                f"{respons.text[:200]}"
            )
            continue

        api_berhasil = True
        butir = respons.json().get("items", [])
        cocok = [
            item for item in butir
            if commit_dalam_rentang(item, mulai_utc, selesai_utc)
        ]
        if cocok:
            print(
                f"Commit hari ini terdeteksi via REST Search API "
                f"({kualifikasi}): {len(cocok)} commit"
            )
            for item in cocok[:3]:
                repositori = item.get("repository", {}).get("full_name", "?")
                sha = item.get("sha", "")[:7]
                tanggal = item.get("commit", {}).get("author", {}).get("date")
                print(f"  - {repositori}@{sha} ({tanggal})")
            return True, api_berhasil

    return False, api_berhasil


def cek_commit_event(mulai_utc, selesai_utc):
    # Fallback via REST Events API untuk commit yang belum terindeks Search.
    api_berhasil = False

    for halaman in range(1, 4):
        try:
            respons = requests.get(
                f"{alamat_dasar_api}/users/{username_github}/events",
                params={"per_page": 100, "page": halaman},
                headers=header_github(),
                timeout=15,
            )
        except requests.RequestException as galat:
            print(f"Gagal menghubungi GitHub Events API: {galat}")
            break

        if respons.status_code != 200:
            print(
                f"GitHub Events API HTTP {respons.status_code}: "
                f"{respons.text[:200]}"
            )
            break

        api_berhasil = True
        daftar_peristiwa = respons.json()
        if not daftar_peristiwa:
            break

        sudah_lebih_lama = False
        for peristiwa in daftar_peristiwa:
            dibuat = urai_waktu_utc(peristiwa.get("created_at"))
            if dibuat is None:
                continue
            if dibuat < mulai_utc:
                sudah_lebih_lama = True
                continue
            if dibuat > selesai_utc:
                continue
            if peristiwa.get("type") != "PushEvent":
                continue

            muatan = peristiwa.get("payload", {})
            daftar_commit = muatan.get("commits") or []
            if not daftar_commit:
                if muatan.get("size", 0) > 0:
                    print("Commit hari ini terdeteksi via REST Events API.")
                    return True, api_berhasil
                continue

            terverifikasi = False
            tidak_diketahui = False
            for commit in daftar_commit[:20]:
                url = commit.get("url")
                if not url:
                    tidak_diketahui = True
                    continue
                try:
                    respons_commit = requests.get(
                        url, headers=header_github(), timeout=10
                    )
                    if respons_commit.status_code != 200:
                        tidak_diketahui = True
                        continue
                    if commit_dalam_rentang(
                        respons_commit.json(), mulai_utc, selesai_utc
                    ):
                        terverifikasi = True
                        break
                except requests.RequestException:
                    tidak_diketahui = True

            # Jika verifikasi gagal karena error jaringan/API, anggap push sebagai
            # commit agar tidak salah blokir.
            if terverifikasi or tidak_diketahui:
                print("Commit hari ini terdeteksi via REST Events API.")
                return True, api_berhasil

        if sudah_lebih_lama:
            break

    return False, api_berhasil


def sudah_commit_hari_ini():
    # Cek apakah ada commit hari ini (zona WIB) dari semua repo via REST API.
    if not username_github:
        print("Kesalahan: github_username belum diisi di file .env.")
        return None

    sekarang_wib = datetime.now(zona_wib)
    mulai_wib = sekarang_wib.replace(hour=0, minute=0, second=0, microsecond=0)
    selesai_wib = sekarang_wib.replace(
        hour=23, minute=59, second=59, microsecond=999999
    )
    mulai_utc = mulai_wib.astimezone(timezone.utc)
    selesai_utc = selesai_wib.astimezone(timezone.utc)

    print(
        f"Cek commit GitHub (REST API) untuk '{username_github}' "
        f"hari ini WIB: {mulai_wib.isoformat()} s/d {selesai_wib.isoformat()}"
    )

    ditemukan, pencarian_berhasil = cek_commit_pencarian(mulai_utc, selesai_utc)
    if ditemukan:
        return True

    ditemukan, event_berhasil = cek_commit_event(mulai_utc, selesai_utc)
    if ditemukan:
        return True

    if pencarian_berhasil or event_berhasil:
        print("Tidak ada commit hari ini (zona WIB).")
        return False

    print("Gagal mengecek GitHub REST API; status /etc/hosts dipertahankan.")
    return None


def pastikan_policy_dns_firefox():
    # Pastikan Firefox tidak memakai DoH/cache DNS yang membuat blokir tidak konsisten.
    target = None
    for lokasi in daftar_lokasi_policy_firefox:
        if lokasi.exists():
            target = lokasi
            break
    if target is None:
        for lokasi in daftar_lokasi_policy_firefox:
            if lokasi.parent.is_dir():
                target = lokasi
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

    policy = data.setdefault("policies", {})
    preferensi = policy.setdefault("Preferences", {})

    doh_baru = {"Enabled": False, "Locked": True}
    preferensi_baru = {
        # Matikan DoH dan cache DNS agar /etc/hosts tetap dipakai Firefox.
        "network.trr.mode": {"Value": 5, "Status": "locked"},
        "network.dnsCacheExpiration": {"Value": 0, "Status": "locked"},
        "network.dnsCacheExpirationGracePeriod": {"Value": 0, "Status": "locked"},
        "network.dns.disablePrefetch": {"Value": True, "Status": "locked"},
    }

    berubah = False
    if policy.get("DNSOverHTTPS") != doh_baru:
        policy["DNSOverHTTPS"] = doh_baru
        berubah = True
    for kunci, nilai in preferensi_baru.items():
        if preferensi.get(kunci) != nilai:
            preferensi[kunci] = nilai
            berubah = True

    if not berubah:
        return

    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(data, indent=2) + "\n")
        print(f"Konfigurasi DNS Firefox diperbarui: {target}")
        print("Restart Firefox agar perubahan DNS ini aktif.")
    except OSError as galat:
        print(f"Gagal memperbarui konfigurasi DNS Firefox ({target}): {galat}")


def baris_hosts_terkelola(baris):
    # Deteksi entri lama milik skrip ini, termasuk yang belum punya penanda.
    if penanda in baris:
        return True
    baris_bersih = baris.strip()
    if not baris_bersih or baris_bersih.startswith("#"):
        return False
    bagian = baris_bersih.split("#", 1)[0].split()
    if len(bagian) < 2:
        return False
    return all(host in daftar_situs_diblokir for host in bagian[1:])


def perbarui_hosts(blokir: bool):
    try:
        with open(lokasi_hosts, "r") as file:
            daftar_baris = file.readlines()
    except OSError as galat:
        print(f"Gagal membaca {lokasi_hosts}: {galat}")
        return

    baris_baru = [
        baris for baris in daftar_baris
        if not baris_hosts_terkelola(baris)
    ]

    if blokir:
        if baris_baru and not baris_baru[-1].endswith("\n"):
            baris_baru[-1] += "\n"
        for situs in daftar_situs_diblokir:
            baris_baru.append(f"{ip_pengalihan} {situs} {penanda} ipv4\n")
            baris_baru.append(f"{ip_pengalihan_ipv6} {situs} {penanda} ipv6\n")
        status = "DIBLOKIR (Gak ada commit hari ini)"
    else:
        status = "DIBUKA (Terimakasih sudah commit 😊🙏)"

    if baris_baru != daftar_baris:
        try:
            with open(lokasi_hosts, "w") as file:
                file.writelines(baris_baru)
        except PermissionError:
            print(
                f"Tidak punya izin menulis {lokasi_hosts}. "
                "Jalankan skrip dengan sudo/root."
            )
            return
        except OSError as galat:
            print(f"Gagal menulis {lokasi_hosts}: {galat}")
            return
        print(f"Status diperbarui: {status}")
    else:
        print(f"Tidak ada perubahan. Status: {status}")

    pastikan_policy_dns_firefox()
    bersihkan_cache_dns()


def bersihkan_cache_dns():
    # Flush cache DNS sistem agar perubahan /etc/hosts langsung terbaca.
    daftar_perintah = [
        ["resolvectl", "flush-caches"],
        ["systemd-resolve", "--flush-caches"],
        ["nscd", "-i", "hosts"],
    ]
    for perintah in daftar_perintah:
        executable = shutil.which(perintah[0])
        if not executable:
            continue
        try:
            subprocess.run(
                [executable, *perintah[1:]],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            pass


if __name__ == "__main__":
    hasil_commit = sudah_commit_hari_ini()
    if hasil_commit is True:
        perbarui_hosts(blokir=False)
    elif hasil_commit is False:
        perbarui_hosts(blokir=True)
    else:
        print("Status commit tidak bisa dipastikan; /etc/hosts tidak diubah.")
