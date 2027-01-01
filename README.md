# GitHub Gatekeeper

A small Linux utility that blocks access to social media websites unless you have
made at least one commit to GitHub today (in any repository).

- **Detects commits** using the GitHub **REST API**.
- **Blocks/unblocks** domains through `/etc/hosts`.
- **Keeps Firefox in sync** on Linux Mint by disabling DNS-over-HTTPS (DoH),
  neutralizing Firefox DNS caching, and flushing system DNS caches.
- **Safe on API failure** — if GitHub cannot be reached, the current hosts state
  is left unchanged.

## How It Works

1. Determines the current day in **WIB (UTC+7)** and converts the range to UTC.
2. Checks GitHub REST API for commits today:
   - `GET /search/commits` filtering by `author:<username>` and
     `author-date` / `committer-date`.
   - Falls back to `GET /users/<username>/events` for commits not yet indexed
     by GitHub Search.
3. If a commit is found today:
   - Removes the managed block entries from `/etc/hosts`.
4. If no commit is found today:
   - Adds IPv4 (`0.0.0.0`) and IPv6 (`::`) entries for blocked domains to
     `/etc/hosts`.
   - Using `0.0.0.0` / `::` prevents Firefox from redirecting to `localhost`.
5. Syncs Firefox DNS behavior:
   - Writes/merges Firefox policy to disable DoH and internal DNS caching.
   - Flushes system DNS cache via `resolvectl`, `systemd-resolve`, or `nscd`.

## Blocked Domains

Configured in `github.py` under `daftar_situs_diblokir`:

- `instagram.com`, `www.instagram.com`, `m.instagram.com`
- `tiktok.com`, `www.tiktok.com`, `m.tiktok.com`
- `x.com`, `www.x.com`, `mobile.x.com`
- `twitter.com`, `www.twitter.com`, `mobile.twitter.com`

## Requirements

- Linux (developed/tested on **Linux Mint**)
- Python 3
- `requests`
- `python-dotenv`
- Firefox (for DNS policy synchronization)
- Root privileges (`sudo`) to edit `/etc/hosts` and Firefox policy files

Install Python dependencies if needed:

```bash
sudo apt install python3-requests python3-dotenv
```

or:

```bash
python3 -m pip install requests python-dotenv
```

## Configuration

Create a `.env` file in the project root (it is already listed in `.gitignore`):

```env
github_username=your-github-username
github_token=your-github-token
```

The environment variable names **must** be `github_username` and `github_token`.

Notes:

- The token is sent as a Bearer token to the GitHub REST API.
- For private repositories, make sure your token has access to repository
  contents/metadata.
- Never commit `.env` or share your token.

## Usage

Run manually with root privileges:

```bash
sudo python3 github.py
```

Verify syntax without running:

```bash
python3 -m py_compile github.py
```

Check resulting hosts entries:

```bash
grep -E 'instagram|tiktok|x\.com|twitter' /etc/hosts
```

Blocked entries should use `0.0.0.0` and `::`, not `127.0.0.1`.


## Project Structure

```text
.
├── github.py     # Main script
├── .env          # Local credentials (ignored by Git)
├── .gitignore
└── README.md
```

## Troubleshooting

- **Firefox still resolves the domain:** restart Firefox after the policy file
  is created/updated, and make sure DoH is disabled in Firefox settings.
- **Permission denied writing `/etc/hosts`:** run the script with `sudo`/root.
- **`Invalid username or token` / authentication error:** use a valid GitHub
  Personal Access Token (or configure SSH separately for Git operations).
- **GitHub API rate limit or outage:** the script keeps the current hosts state
  unchanged and will retry on the next run.
- **A local web server is listening on ports 80/443:** connections mapped to
  `0.0.0.0`/`::` may still reach a local server. Stop the server or use firewall
  rules if strict blocking is required.
