"""
ChirpStack v4 — Device Import
────────────────────────────────────────────────────────────────────────────────
Imports devices from a JSON backup into a ChirpStack v4 tenant.

  python3 import_devices.py
  python3 import_devices.py --source my_backup.json
"""

import argparse
import json
import os
import sys
import time

import requests
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm, Prompt
from rich.table import Table
from rich import box

console = Console()

DEFAULT_URL   = "https://chirpstack-rest-api.udp.senseering.io"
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


def prompt_credentials() -> dict:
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
            if "base_url" not in p:
                p["base_url"] = Prompt.ask("  ChirpStack base URL", default=DEFAULT_URL)
                save_profiles(profiles)
            return p

    console.print()
    base_url  = Prompt.ask("  ChirpStack base URL", default=DEFAULT_URL)
    label     = Prompt.ask("  Profile label", default="unnamed")
    api_key   = Prompt.ask("  API key")
    tenant_id = Prompt.ask("  Tenant ID")
    profile   = {"label": label, "base_url": base_url.rstrip("/"), "api_key": api_key, "tenant_id": tenant_id}
    if profile not in profiles:
        profiles.append(profile)
        save_profiles(profiles)
        console.print(f"  [dim]Profile '{label}' saved.[/dim]")
    return profile


# ─── API helpers ──────────────────────────────────────────────────────────────

def make_headers(api_key: str) -> dict:
    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def paginate(base_url: str, headers: dict, path: str, result_key: str, params: dict = None):
    offset, limit = 0, 100
    params = params or {}
    while True:
        params.update({"limit": limit, "offset": offset})
        r = requests.get(f"{base_url}{path}", headers=headers, params=params)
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


def fetch_applications(base_url: str, headers: dict, tenant_id: str) -> list[dict]:
    return list(paginate(base_url, headers, "/api/applications", "result", {"tenantId": tenant_id}))


def fetch_device_profiles(base_url: str, headers: dict, tenant_id: str) -> list[dict]:
    return list(paginate(base_url, headers, "/api/device-profiles", "result", {"tenantId": tenant_id}))


def create_device(base_url: str, headers: dict, device: dict, app_id: str, profile_id: str, extra_tags: dict = None):
    dev = {
        "applicationId": app_id,
        "devEui":        device["devEui"],
        "name":          device["name"],
        "description":   device.get("description", ""),
        "isDisabled":    False,
        "skipFcntCheck": False,
        "tags": {**(device.get("tags") or {}), **(extra_tags or {})},
    }
    if profile_id:
        dev["deviceProfileId"] = profile_id
    return requests.post(f"{base_url}/api/devices", headers=headers, json={"device": dev})


_ALL_ZERO_KEY = "0" * 32


def _clean_key(k: str) -> str:
    k = (k or "").strip()
    return "" if k == _ALL_ZERO_KEY else k


def set_device_keys(base_url: str, headers: dict, dev_eui: str, app_key: str, nwk_key: str):
    app_key = _clean_key(app_key)
    nwk_key = _clean_key(nwk_key)
    effective_nwk = nwk_key or app_key
    if not effective_nwk:
        return None
    payload = {
        "deviceKeys": {
            "devEui":  dev_eui,
            "nwkKey":  effective_nwk,
            "appKey":  app_key or effective_nwk,
        }
    }
    return requests.post(f"{base_url}/api/devices/{dev_eui}/keys", headers=headers, json=payload)


# ─── UI helpers ───────────────────────────────────────────────────────────────

def _fmt_tags(tags: dict | None) -> str:
    if not tags:
        return "–"
    return " ".join(f"{k}={v}" for k, v in tags.items())


def pick_source_file(default: str | None) -> str:
    here = os.path.dirname(__file__) or "."
    candidates = sorted(
        f for f in os.listdir(here)
        if f.endswith(".json") and ("backup" in f.lower() or f == "test_backup.json")
        and "profile" not in f.lower()
    )
    if not candidates:
        return default or Prompt.ask("\n  Path to device backup JSON")

    console.print("\n[bold]Available device backup files:[/bold]")
    tbl = Table(box=box.SIMPLE, show_header=False)
    tbl.add_column("#",    justify="right", style="dim", width=3)
    tbl.add_column("File", style="cyan")
    for i, name in enumerate(candidates, 1):
        tbl.add_row(str(i), name)
    tbl.add_row("m", "[yellow]Enter path manually[/yellow]")
    console.print(tbl)

    choices = [str(i) for i in range(1, len(candidates) + 1)] + ["m"]
    answer  = Prompt.ask("  Select file", choices=choices, default="1")
    if answer == "m":
        return Prompt.ask("  Path to JSON backup")
    return os.path.join(here, candidates[int(answer) - 1])


def show_source_summary(devices: list[dict]):
    apps: dict[str, int] = {}
    for d in devices:
        apps[d["applicationName"]] = apps.get(d["applicationName"], 0) + 1
    table = Table(title="Applications in backup", box=box.ROUNDED, border_style="blue")
    table.add_column("#",           justify="right", style="dim", width=3)
    table.add_column("Application", style="cyan")
    table.add_column("Devices",     justify="right", style="green")
    for i, (name, count) in enumerate(sorted(apps.items()), 1):
        table.add_row(str(i), name, str(count))
    console.print(table)
    return sorted(apps.keys())


def pick_source_apps(app_names: list[str]) -> list[str] | None:
    console.print(
        "\n  Import [bold]all[/bold] applications, or select specific ones?\n"
        "  Enter comma-separated numbers (e.g. 1,3) or press Enter for all."
    )
    answer = Prompt.ask("  Your choice", default="all").strip()
    if answer.lower() in ("", "all"):
        return None
    indices = [int(x.strip()) - 1 for x in answer.split(",") if x.strip().isdigit()]
    chosen  = [app_names[i] for i in indices if 0 <= i < len(app_names)]
    return chosen or None


def pick_devices_early(devices: list[dict]) -> list[dict]:
    tbl = Table(box=box.SIMPLE, show_header=True)
    tbl.add_column("#",       justify="right", style="dim", width=4)
    tbl.add_column("DevEUI",  style="bold white", width=18)
    tbl.add_column("Name",    style="cyan")
    tbl.add_column("App",     style="yellow")
    tbl.add_column("Profile", style="magenta")
    tbl.add_column("Tags",    style="dim",     max_width=28)
    for i, d in enumerate(devices, 1):
        tbl.add_row(
            str(i),
            d["devEui"],
            d["name"],
            d["applicationName"],
            d.get("deviceProfileName", "–"),
            _fmt_tags(d.get("tags")),
        )
    console.print(tbl)
    console.print(
        "  Select [bold]specific rows[/bold] (e.g. [cyan]1,3,5[/cyan]) "
        "or press Enter for [bold]all[/bold]."
    )
    answer = Prompt.ask("  Your choice", default="all").strip()
    if answer.lower() in ("", "all"):
        return devices
    indices = [int(p.strip()) - 1 for p in answer.split(",") if p.strip().isdigit()]
    chosen  = [devices[i] for i in indices if 0 <= i < len(devices)]
    if not chosen:
        console.print("  [yellow]No valid rows — keeping all.[/yellow]")
        return devices
    console.print(f"  Selected [green]{len(chosen)}[/green] device(s)")
    return chosen


def prompt_extra_tags() -> dict[str, str]:
    console.print(
        "\n  Add extra tags to [bold]all[/bold] imported devices?\n"
        "  Format: [cyan]key=value,key2=value2[/cyan] — or press Enter to skip."
    )
    answer = Prompt.ask("  Extra tags", default="").strip()
    if not answer:
        return {}
    tags: dict[str, str] = {}
    for part in answer.split(","):
        part = part.strip()
        if "=" in part:
            k, _, v = part.partition("=")
            tags[k.strip()] = v.strip()
        elif part:
            tags[part] = "true"
    if tags:
        console.print("  Adding: " + " ".join(f"[cyan]{k}={v}[/cyan]" for k, v in tags.items()))
    return tags


def build_app_map_interactive(source_app_names: list[str], target_apps: list[dict]) -> dict[str, str]:
    console.print("\n[bold]Map source applications → target applications:[/bold]")
    tbl = Table(box=box.SIMPLE, show_header=True)
    tbl.add_column("#",   justify="right", style="dim", width=3)
    tbl.add_column("Target application", style="cyan")
    tbl.add_column("ID",  style="dim")
    for i, a in enumerate(target_apps, 1):
        tbl.add_row(str(i), a["name"], a["id"])
    console.print(tbl)

    mapping: dict[str, str] = {}
    for src_app in source_app_names:
        choices = [str(i) for i in range(1, len(target_apps) + 1)] + ["skip"]
        answer  = Prompt.ask(f"  [yellow]{src_app}[/yellow] → target #", choices=choices, default="skip")
        if answer == "skip":
            console.print(f"    [dim]Skipping {src_app}[/dim]")
        else:
            chosen = target_apps[int(answer) - 1]
            mapping[src_app] = chosen["id"]
            console.print(f"    [green]→ {chosen['name']}[/green]")
    return mapping


def build_profile_map_interactive(source_profile_names: list[str], target_profiles: list[dict]) -> dict[str, str]:
    console.print("\n[bold]Map device profiles → target profiles:[/bold]")
    if not target_profiles:
        console.print("  [yellow]No device profiles on target — skipping.[/yellow]")
        return {}

    name_to_id = {p["name"]: p["id"] for p in target_profiles}
    tbl = Table(box=box.SIMPLE, show_header=True)
    tbl.add_column("#",   justify="right", style="dim", width=3)
    tbl.add_column("Target profile", style="cyan")
    tbl.add_column("ID",  style="dim")
    for i, p in enumerate(target_profiles, 1):
        tbl.add_row(str(i), p["name"], p["id"])
    console.print(tbl)

    mapping: dict[str, str] = {}
    choices = [str(i) for i in range(1, len(target_profiles) + 1)] + ["skip"]
    for src_name in source_profile_names:
        if src_name in name_to_id:
            mapping[src_name] = name_to_id[src_name]
            console.print(f"  [green]Auto-matched:[/green] {src_name}")
            continue
        answer = Prompt.ask(f"  [yellow]{src_name}[/yellow] → target # (or skip)", choices=choices, default="skip")
        if answer != "skip":
            chosen = target_profiles[int(answer) - 1]
            mapping[src_name] = chosen["id"]
            console.print(f"    [green]→ {chosen['name']}[/green]")
        else:
            console.print(f"    [dim]No profile for {src_name}[/dim]")
    return mapping


def show_import_preview(
    devices: list[dict],
    app_map: dict[str, str],
    app_id_to_name: dict[str, str],
    profile_map: dict[str, str],
    profile_id_to_name: dict[str, str],
):
    table = Table(
        title=f"Import Preview — {len(devices)} device(s)",
        box=box.ROUNDED, border_style="green", show_lines=False,
    )
    table.add_column("#",              justify="right", style="dim",       width=4)
    table.add_column("DevEUI",         style="bold white",                 width=18)
    table.add_column("Name",           style="cyan",    max_width=26)
    table.add_column("Source App",     style="yellow",  max_width=20)
    table.add_column("Target App",     style="green",   max_width=20)
    table.add_column("Target Profile", style="magenta", max_width=22)
    table.add_column("Tags",           style="dim",     max_width=28)
    table.add_column("Key",            style="dim",     max_width=5)

    for i, d in enumerate(devices, 1):
        target_app_id       = app_map.get(d["applicationName"], "")
        target_app_name     = app_id_to_name.get(target_app_id, "[red]UNMAPPED[/red]")
        target_profile_id   = profile_map.get(d.get("deviceProfileName", ""), "")
        target_profile_name = profile_id_to_name.get(target_profile_id, "–") if target_profile_id else "–"
        has_key = "✓" if d.get("appKey") or d.get("nwkKey") else "–"
        table.add_row(
            str(i), d["devEui"], d["name"],
            d["applicationName"], target_app_name, target_profile_name,
            _fmt_tags(d.get("tags")), has_key,
        )
    console.print(table)

    unmapped_app = [d for d in devices if d["applicationName"] not in app_map]
    if unmapped_app:
        console.print(f"[bold red]⚠  {len(unmapped_app)} device(s) no target app → SKIPPED.[/bold red]")
    unmapped_prof = [d for d in devices if d["applicationName"] in app_map and not profile_map.get(d.get("deviceProfileName", ""))]
    if unmapped_prof:
        console.print(f"[bold yellow]⚠  {len(unmapped_prof)} device(s) no mapped profile → SKIPPED.[/bold yellow]")


# ─── Main ─────────────────────────────────────────────────────────────────────

def parse_args():
    p = argparse.ArgumentParser(description="Import devices into a ChirpStack v4 tenant.")
    p.add_argument("--source", default=None, help="Path to device JSON backup (skips file picker)")
    return p.parse_args()


def main():
    args = parse_args()

    console.print(Panel.fit(
        "[bold cyan]ChirpStack v4 — Device Import[/bold cyan]",
        border_style="cyan",
    ))

    # ── Source file ───────────────────────────────────────────────────────────
    source_path = args.source or pick_source_file(None)
    console.print(f"\n[bold]Loading:[/bold] {source_path}")
    with open(source_path) as f:
        all_devices: list[dict] = json.load(f)
    console.print(f"  Loaded [green]{len(all_devices)}[/green] devices")

    app_names = show_source_summary(all_devices)

    # ── Filter by app ─────────────────────────────────────────────────────────
    selected_apps = pick_source_apps(app_names)
    if selected_apps:
        all_devices = [d for d in all_devices if d["applicationName"] in selected_apps]
        console.print(f"  Filtered to [green]{len(all_devices)}[/green] devices")

    if not all_devices:
        console.print("[red]No devices selected. Exiting.[/red]")
        sys.exit(0)

    # ── Row selection ─────────────────────────────────────────────────────────
    all_devices = pick_devices_early(all_devices)
    if not all_devices:
        console.print("[red]No devices selected. Exiting.[/red]")
        sys.exit(0)

    # ── Extra tags ────────────────────────────────────────────────────────────
    extra_tags = prompt_extra_tags()

    # ── Credentials & connect ─────────────────────────────────────────────────
    cred      = prompt_credentials()
    api_key   = cred["api_key"]
    tenant_id = cred["tenant_id"]
    base_url  = cred["base_url"].rstrip("/")
    headers   = make_headers(api_key)

    console.print(f"\n[bold]Connecting to:[/bold] {base_url}  [dim](tenant {tenant_id})[/dim]")
    try:
        target_apps     = fetch_applications(base_url, headers, tenant_id)
        target_profiles = fetch_device_profiles(base_url, headers, tenant_id)
    except requests.HTTPError as e:
        console.print(f"[red]Connection failed: {e}[/red]")
        sys.exit(1)
    console.print(
        f"  [green]{len(target_apps)}[/green] applications, "
        f"[green]{len(target_profiles)}[/green] device profiles found on target"
    )

    app_id_to_name     = {a["id"]: a["name"] for a in target_apps}
    profile_id_to_name = {p["id"]: p["name"] for p in target_profiles}

    # ── Map apps ──────────────────────────────────────────────────────────────
    source_app_names = sorted(set(d["applicationName"] for d in all_devices))
    if len(target_apps) == 1:
        app_map = {name: target_apps[0]["id"] for name in source_app_names}
        console.print(f"  Auto-selected only target app: [green]{target_apps[0]['name']}[/green]")
    else:
        app_map = build_app_map_interactive(source_app_names, target_apps)

    # ── Map profiles ──────────────────────────────────────────────────────────
    source_profile_names = sorted(set(d.get("deviceProfileName", "") for d in all_devices if d.get("deviceProfileName")))
    profile_map = build_profile_map_interactive(source_profile_names, target_profiles)

    # ── Preview ───────────────────────────────────────────────────────────────
    importable = [
        d for d in all_devices
        if d["applicationName"] in app_map
        and profile_map.get(d.get("deviceProfileName", ""))
    ]
    console.print()
    show_import_preview(all_devices, app_map, app_id_to_name, profile_map, profile_id_to_name)

    if not importable:
        console.print("[red]Nothing to import — check app & profile mapping.[/red]")
        sys.exit(0)

    console.print(f"\n[bold]Summary:[/bold]")
    console.print(f"  To import : [green]{len(importable)}[/green]")
    console.print(f"  Skipped   : [yellow]{len(all_devices) - len(importable)}[/yellow]")

    # ── Confirm ───────────────────────────────────────────────────────────────
    console.print()
    if not Confirm.ask(f"[bold yellow]Create {len(importable)} device(s) on {base_url}?[/bold yellow]"):
        console.print("[red]Aborted.[/red]")
        sys.exit(0)

    # ── Execute ───────────────────────────────────────────────────────────────
    created = skipped = failed = 0
    results: list[dict] = []

    with console.status("[bold green]Importing devices...") as status:
        for i, device in enumerate(importable, 1):
            status.update(f"[bold green]Importing {i}/{len(importable)}: {device['name']}")
            app_id     = app_map[device["applicationName"]]
            dev_eui    = device["devEui"]
            profile_id = profile_map.get(device.get("deviceProfileName", ""), "")

            r = create_device(base_url, headers, device, app_id, profile_id, extra_tags)

            if r.status_code in (200, 201):
                key_status = ""
                kr = set_device_keys(base_url, headers, dev_eui, device.get("appKey", ""), device.get("nwkKey", ""))
                if kr is not None and kr.status_code not in (200, 201):
                    key_status = f" (key error {kr.status_code}: {kr.text[:120]})"
                created += 1
                results.append({"devEui": dev_eui, "name": device["name"], "status": f"created{key_status}"})
            elif r.status_code == 409:
                skipped += 1
                results.append({"devEui": dev_eui, "name": device["name"], "status": "already exists"})
            else:
                failed += 1
                results.append({"devEui": dev_eui, "name": device["name"], "status": f"error {r.status_code}: {r.text[:200]}"})

            time.sleep(0.05)

    # ── Results ───────────────────────────────────────────────────────────────
    res_table = Table(title="Import Results", box=box.ROUNDED)
    res_table.add_column("DevEUI", style="white")
    res_table.add_column("Name",   style="cyan")
    res_table.add_column("Status", style="green")
    for row in results:
        s = row["status"]
        color = "green" if s == "created" else ("yellow" if "created" in s or "exists" in s else "red")
        res_table.add_row(row["devEui"], row["name"], f"[{color}]{s}[/{color}]")
    console.print(res_table)

    console.print(
        f"\n[bold]Done.[/bold]  Created: [green]{created}[/green]  "
        f"Already existed: [yellow]{skipped}[/yellow]  "
        f"Failed: [red]{failed}[/red]"
    )

    log_file = "import_results.json"
    with open(log_file, "w") as f:
        json.dump(results, f, indent=2)
    console.print(f"[dim]Results log: {log_file}[/dim]")


if __name__ == "__main__":
    main()
