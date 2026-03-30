"""
ChirpStack v4 — Device Profile Export
────────────────────────────────────────────────────────────────────────────────
Exports device profiles (including codec scripts) to a timestamped JSON backup.

  python3 export_profiles.py
  python3 export_profiles.py --base-url https://... --api-key ... --tenant-id ...
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone

import requests
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table
from rich import box

console = Console()

LIMIT         = 100
PROFILES_FILE = os.path.join(os.path.dirname(__file__), "import_profiles.json")


# ─── Saved credentials ────────────────────────────────────────────────────────

def load_profiles() -> list[dict]:
    if os.path.exists(PROFILES_FILE):
        with open(PROFILES_FILE) as f:
            return json.load(f)
    return []


def save_profiles(profiles: list[dict]):
    with open(PROFILES_FILE, "w") as f:
        json.dump(profiles, f, indent=2)


def prompt_credentials(args) -> tuple[str, str, str]:
    """Return (base_url, api_key, tenant_id)."""
    if args.base_url and args.api_key and args.tenant_id:
        return args.base_url.rstrip("/"), args.api_key, args.tenant_id

    profiles = load_profiles()
    if profiles:
        console.print("\n[bold]Saved profiles:[/bold]")
        tbl = Table(box=box.SIMPLE, show_header=True)
        tbl.add_column("#",      justify="right", style="dim", width=3)
        tbl.add_column("Label",  style="cyan")
        tbl.add_column("URL",    style="blue")
        tbl.add_column("Tenant ID", style="dim")
        tbl.add_column("API key (preview)", style="dim")
        for i, p in enumerate(profiles, 1):
            tbl.add_row(str(i), p.get("label", "—"), p.get("base_url", "—"), p["tenant_id"], p["api_key"][:16] + "…")
        tbl.add_row("n", "[yellow]Enter new credentials[/yellow]", "", "", "")
        console.print(tbl)

        choices = [str(i) for i in range(1, len(profiles) + 1)] + ["n"]
        answer  = Prompt.ask("  Select profile", choices=choices, default="n")
        if answer != "n":
            p = profiles[int(answer) - 1]
            saved_url = p.get("base_url", "https://console.helium.datamatters.io")
            return saved_url.rstrip("/"), p["api_key"], p["tenant_id"]

    console.print()
    base_url  = Prompt.ask("  ChirpStack base URL", default="https://console.helium.datamatters.io")
    label     = Prompt.ask("  Profile label", default="unnamed")
    api_key   = Prompt.ask("  API key")
    tenant_id = Prompt.ask("  Tenant ID")

    profile = {"label": label, "base_url": base_url.rstrip("/"), "api_key": api_key, "tenant_id": tenant_id}
    if profile not in profiles:
        profiles.append(profile)
        save_profiles(profiles)
        console.print(f"  [dim]Profile '{label}' saved to {PROFILES_FILE}[/dim]")

    return base_url.rstrip("/"), api_key, tenant_id


# ─── API helpers ──────────────────────────────────────────────────────────────

def make_headers(api_key: str) -> dict:
    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def paginate(base_url: str, headers: dict, url_path: str, result_key: str, params: dict = None):
    offset = 0
    params = params or {}
    while True:
        params.update({"limit": LIMIT, "offset": offset})
        r = requests.get(f"{base_url}{url_path}", headers=headers, params=params)
        r.raise_for_status()
        data  = r.json()
        items = data.get(result_key, [])
        if not items:
            break
        yield from items
        total  = int(data.get("totalCount", 0))
        offset += len(items)
        if offset >= total:
            break


def get_device_profile_detail(base_url: str, headers: dict, dp_id: str) -> dict:
    r = requests.get(f"{base_url}/api/device-profiles/{dp_id}", headers=headers)
    if r.status_code == 200:
        return r.json().get("deviceProfile", {})
    return {}


# ─── UI helpers ───────────────────────────────────────────────────────────────

def slug(base_url: str) -> str:
    host = base_url.replace("https://", "").replace("http://", "").split("/")[0]
    for prefix in ("console.", "chirpstack.", "chirpstack-rest-api."):
        if host.startswith(prefix):
            host = host[len(prefix):]
            break
    return "-".join(host.split(".")[:2]).replace(":", "-")


def pick_profiles(dp_list: list[dict], profile_apps: dict[str, set]) -> list[dict]:
    """Show profiles with their app usage and let user select."""
    tbl = Table(box=box.SIMPLE, show_header=True)
    tbl.add_column("#",            justify="right", style="dim", width=3)
    tbl.add_column("Name",         style="cyan",   no_wrap=False)
    tbl.add_column("Region",       style="yellow", width=8)
    tbl.add_column("MAC",          style="dim",    max_width=16)
    tbl.add_column("OTAA",         style="green",  width=6)
    tbl.add_column("Codec",        style="dim",    width=4)
    tbl.add_column("Used by apps", style="dim",    max_width=40)
    for i, p in enumerate(dp_list, 1):
        apps_str = ", ".join(sorted(profile_apps.get(p["id"], []))) or "–"
        tbl.add_row(
            str(i),
            p.get("name", ""),
            p.get("region", ""),
            p.get("macVersion", ""),
            "✓" if p.get("supportsOtaa") else "–",
            p.get("payloadCodecRuntime", "") or "–",
            apps_str,
        )
    console.print(tbl)
    console.print(
        "  Select profiles (e.g. [cyan]1,3[/cyan]) or press Enter for [bold]all[/bold].\n"
        "  Tip: type an [cyan]app name substring[/cyan] (e.g. [cyan]SWH[/cyan]) "
        "to auto-select all profiles used by matching apps."
    )
    answer = Prompt.ask("  Your choice", default="all").strip()
    if answer.lower() in ("", "all"):
        return dp_list
    # numeric
    if any(c.isdigit() for c in answer):
        indices = [int(x.strip()) - 1 for x in answer.split(",") if x.strip().isdigit()]
        chosen  = [dp_list[i] for i in indices if 0 <= i < len(dp_list)]
        return chosen or dp_list
    # app-name substring
    sub    = answer.lower()
    chosen = [p for p in dp_list if any(sub in app.lower() for app in profile_apps.get(p["id"], []))]
    if chosen:
        console.print(f"  Auto-selected [green]{len(chosen)}[/green] profile(s) matching '[cyan]{answer}[/cyan]'")
        return chosen
    console.print("  [yellow]No match — exporting all.[/yellow]")
    return dp_list


# ─── Main ─────────────────────────────────────────────────────────────────────

def parse_args():
    p = argparse.ArgumentParser(description="Export device profiles from a ChirpStack v4 tenant.")
    p.add_argument("--base-url",  default=None)
    p.add_argument("--api-key",   default=None)
    p.add_argument("--tenant-id", default=None)
    return p.parse_args()


def main():
    args = parse_args()

    console.print(Panel.fit(
        "[bold cyan]ChirpStack v4 — Device Profile Export[/bold cyan]\n"
        "[dim]Exports device profiles (with codec scripts) to JSON backup.[/dim]",
        border_style="cyan",
    ))

    base_url, api_key, tenant_id = prompt_credentials(args)
    headers = make_headers(api_key)

    console.print(f"\n[bold]Connecting to:[/bold] {base_url}  [dim](tenant {tenant_id})[/dim]")
    try:
        dp_list      = list(paginate(base_url, headers, "/api/device-profiles", "result", {"tenantId": tenant_id}))
        applications = list(paginate(base_url, headers, "/api/applications",    "result", {"tenantId": tenant_id}))
    except requests.HTTPError as e:
        console.print(f"[red]Connection failed: {e}[/red]")
        sys.exit(1)
    console.print(f"  Found [green]{len(dp_list)}[/green] device profile(s)")

    # ── Build profile → apps map ──────────────────────────────────────────────
    profile_apps: dict[str, set] = {}
    with console.status("[bold green]Scanning devices for app usage...") as status:
        for app in applications:
            app_name = app.get("name", "")
            for device in paginate(base_url, headers, "/api/devices", "result", {"applicationId": app["id"]}):
                dp_id = device.get("deviceProfileId", "")
                if dp_id:
                    profile_apps.setdefault(dp_id, set()).add(app_name)

    # ── Selection ─────────────────────────────────────────────────────────────
    console.print(f"\n[bold]Select device profiles to export:[/bold]")
    selected = pick_profiles(dp_list, profile_apps)

    # ── Fetch full detail ─────────────────────────────────────────────────────
    all_profiles: list[dict] = []
    with console.status("[bold green]Fetching profile details...") as status:
        for dp in selected:
            status.update(f"[bold green]Fetching: {dp['name']}")
            full = get_device_profile_detail(base_url, headers, dp["id"])
            if full:
                all_profiles.append(full)
            time.sleep(0.05)

    console.print(f"  Fetched [green]{len(all_profiles)}[/green] profile(s)")

    # ── Write file ────────────────────────────────────────────────────────────
    ts        = datetime.now(timezone.utc).strftime("%Y-%m-%d_%H%M%S")
    name_slug = slug(base_url)
    out_file  = f"{ts}_{name_slug}_device_profiles_backup.json"

    with open(out_file, "w") as f:
        json.dump(all_profiles, f, indent=2)

    console.print(f"\n[bold green]✓[/bold green] Saved : [cyan]{out_file}[/cyan]")
    console.print(f"[bold green]✓[/bold green] Total : [green]{len(all_profiles)}[/green] profiles")


if __name__ == "__main__":
    main()
