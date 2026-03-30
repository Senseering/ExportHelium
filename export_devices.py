"""
ChirpStack v4 — Device Export
────────────────────────────────────────────────────────────────────────────────
Exports devices + keys from a ChirpStack tenant to timestamped JSON + CSV.

  python3 export_devices.py
  python3 export_devices.py --base-url https://... --api-key ... --tenant-id ...
"""

import argparse
import csv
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


def get_device_detail(base_url: str, headers: dict, dev_eui: str) -> dict:
    r = requests.get(f"{base_url}/api/devices/{dev_eui}", headers=headers)
    if r.status_code == 200:
        detail = r.json().get("device", {})
        return {
            "tags":        detail.get("tags") or {},
            "joinEui":     detail.get("joinEui", ""),
            "description": detail.get("description", ""),
        }
    return {"tags": {}, "joinEui": "", "description": ""}


def get_device_keys(base_url: str, headers: dict, dev_eui: str) -> dict:
    r = requests.get(f"{base_url}/api/devices/{dev_eui}/keys", headers=headers)
    if r.status_code == 200:
        return r.json().get("deviceKeys", {})
    return {}


def get_device_activation(base_url: str, headers: dict, dev_eui: str) -> dict:
    r = requests.get(f"{base_url}/api/devices/{dev_eui}/activation", headers=headers)
    if r.status_code == 200:
        return r.json().get("deviceActivation") or {}
    return {}


# ─── UI helpers ───────────────────────────────────────────────────────────────

def slug(base_url: str) -> str:
    host = base_url.replace("https://", "").replace("http://", "").split("/")[0]
    for prefix in ("console.", "chirpstack.", "chirpstack-rest-api."):
        if host.startswith(prefix):
            host = host[len(prefix):]
            break
    return "-".join(host.split(".")[:2]).replace(":", "-")


def pick_source_apps(app_names: list[str]) -> list[str] | None:
    console.print("\n[bold]Applications found:[/bold]")
    tbl = Table(box=box.SIMPLE, show_header=False)
    tbl.add_column("#",    justify="right", style="dim", width=3)
    tbl.add_column("Name", style="cyan")
    for i, name in enumerate(app_names, 1):
        tbl.add_row(str(i), name)
    console.print(tbl)
    console.print(
        "  Export [bold]all[/bold] applications, or select specific ones?\n"
        "  Enter comma-separated numbers (e.g. [cyan]1,3[/cyan]) or press Enter for all."
    )
    answer = Prompt.ask("  Your choice", default="all").strip()
    if answer.lower() in ("", "all"):
        return None
    indices = [int(x.strip()) - 1 for x in answer.split(",") if x.strip().isdigit()]
    chosen  = [app_names[i] for i in indices if 0 <= i < len(app_names)]
    return chosen or None


def write_csv(all_devices: list[dict], csv_file: str):
    all_keys = sorted({k for d in all_devices for k in d.keys()})
    with open(csv_file, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(all_keys)
        for d in all_devices:
            row = []
            for key in all_keys:
                value = d.get(key)
                if isinstance(value, list):
                    value = ",".join(map(str, value))
                elif isinstance(value, dict):
                    value = json.dumps(value)
                row.append(value)
            writer.writerow(row)


# ─── Main ─────────────────────────────────────────────────────────────────────

def parse_args():
    p = argparse.ArgumentParser(description="Export devices from a ChirpStack v4 tenant.")
    p.add_argument("--base-url",  default=None)
    p.add_argument("--api-key",   default=None)
    p.add_argument("--tenant-id", default=None)
    return p.parse_args()


def main():
    args = parse_args()

    console.print(Panel.fit(
        "[bold cyan]ChirpStack v4 — Device Export[/bold cyan]\n"
        "[dim]Exports devices + keys (JSON backup + CSV).[/dim]",
        border_style="cyan",
    ))

    base_url, api_key, tenant_id = prompt_credentials(args)
    headers = make_headers(api_key)

    console.print(f"\n[bold]Connecting to:[/bold] {base_url}  [dim](tenant {tenant_id})[/dim]")
    try:
        applications = list(paginate(base_url, headers, "/api/applications", "result", {"tenantId": tenant_id}))
    except requests.HTTPError as e:
        console.print(f"[red]Connection failed: {e}[/red]")
        sys.exit(1)
    console.print(f"  Found [green]{len(applications)}[/green] application(s)")

    # ── Optional app filter ───────────────────────────────────────────────────
    app_names    = sorted(a.get("name", "") for a in applications)
    selected     = pick_source_apps(app_names)
    if selected:
        applications = [a for a in applications if a.get("name") in selected]
        console.print(f"  Exporting [green]{len(applications)}[/green] application(s)")

    # ── Fetch devices ─────────────────────────────────────────────────────────
    all_devices: list[dict] = []

    with console.status("[bold green]Exporting devices...") as status:
        for app in applications:
            app_id   = app["id"]
            app_name = app.get("name", "")
            for device in paginate(base_url, headers, "/api/devices", "result", {"applicationId": app_id}):
                dev_eui = device.get("devEui", "")
                status.update(f"[bold green]{app_name} — {dev_eui} ({len(all_devices)+1})")
                device["applicationName"] = app_name
                device["tenantId"]        = tenant_id

                detail = get_device_detail(base_url, headers, dev_eui)
                device["tags"]        = detail["tags"]
                device["joinEui"]     = detail["joinEui"]
                if detail["description"]:
                    device["description"] = detail["description"]

                keys = get_device_keys(base_url, headers, dev_eui)
                device["appKey"] = keys.get("appKey", "")
                device["nwkKey"] = keys.get("nwkKey", "")

                activation = get_device_activation(base_url, headers, dev_eui)
                device["devAddr"]     = activation.get("devAddr", "")
                device["appSKey"]     = activation.get("appSKey", "")
                device["nwkSEncKey"]  = activation.get("nwkSEncKey", "")
                device["sNwkSIntKey"] = activation.get("sNwkSIntKey", "")
                device["fNwkSIntKey"] = activation.get("fNwkSIntKey", "")

                all_devices.append(device)
                time.sleep(0.05)

    console.print(f"  Exported [green]{len(all_devices)}[/green] devices total")

    # ── Summary ───────────────────────────────────────────────────────────────
    app_counts: dict[str, int] = {}
    for d in all_devices:
        app_counts[d["applicationName"]] = app_counts.get(d["applicationName"], 0) + 1
    tbl = Table(title="Applications exported", box=box.ROUNDED, border_style="blue")
    tbl.add_column("Application", style="cyan")
    tbl.add_column("Devices", justify="right", style="green")
    for name, count in sorted(app_counts.items()):
        tbl.add_row(name, str(count))
    console.print(tbl)

    # ── Write files ───────────────────────────────────────────────────────────
    ts        = datetime.now(timezone.utc).strftime("%Y-%m-%d_%H%M%S")
    name_slug = slug(base_url)
    json_file = f"{ts}_{name_slug}_devices_backup.json"
    csv_file  = f"{ts}_{name_slug}_devices_backup.csv"

    with open(json_file, "w") as f:
        json.dump(all_devices, f, indent=2)
    write_csv(all_devices, csv_file)

    console.print(f"\n[bold green]✓[/bold green] JSON : [cyan]{json_file}[/cyan]")
    console.print(f"[bold green]✓[/bold green] CSV  : [cyan]{csv_file}[/cyan]")
    console.print(f"[bold green]✓[/bold green] Total: [green]{len(all_devices)}[/green] devices")


if __name__ == "__main__":
    main()
