"""
ChirpStack v4 — Device Profile Import
────────────────────────────────────────────────────────────────────────────────
Imports device profiles from a JSON backup into a ChirpStack v4 tenant.

  python3 import_profiles.py
  python3 import_profiles.py --source my_profiles_backup.json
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


def fetch_device_profiles(base_url: str, headers: dict, tenant_id: str) -> list[dict]:
    return list(paginate(base_url, headers, "/api/device-profiles", "result", {"tenantId": tenant_id}))


def create_device_profile(base_url: str, headers: dict, dp: dict, tenant_id: str) -> requests.Response:
    payload = {k: v for k, v in dp.items() if k not in ("id", "tenantId", "createdAt", "updatedAt")}
    payload["tenantId"] = tenant_id
    return requests.post(f"{base_url}/api/device-profiles", headers=headers, json={"deviceProfile": payload})


# ─── UI helpers ───────────────────────────────────────────────────────────────

def pick_source_file(default: str | None) -> str:
    here = os.path.dirname(__file__) or "."
    candidates = sorted(
        f for f in os.listdir(here)
        if f.endswith(".json") and "profile" in f.lower() and "backup" in f.lower()
    )
    if not candidates:
        return default or Prompt.ask("\n  Path to device-profiles backup JSON")

    console.print("\n[bold]Available profile backup files:[/bold]")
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
        return Prompt.ask("  Path to profiles JSON backup")
    return os.path.join(here, candidates[int(answer) - 1])


def pick_profiles_to_import(profiles: list[dict]) -> list[dict]:
    tbl = Table(box=box.SIMPLE, show_header=True)
    tbl.add_column("#",      justify="right", style="dim", width=3)
    tbl.add_column("Name",   style="cyan",    no_wrap=False)
    tbl.add_column("Region", style="yellow",  width=8)
    tbl.add_column("MAC",    style="dim",     max_width=18)
    tbl.add_column("OTAA",   style="green",   width=6)
    tbl.add_column("Codec",  style="dim",     width=4)
    for i, dp in enumerate(profiles, 1):
        tbl.add_row(
            str(i),
            dp.get("name", ""),
            dp.get("region", ""),
            dp.get("macVersion", ""),
            "✓" if dp.get("supportsOtaa") else "–",
            dp.get("payloadCodecRuntime", "") or "–",
        )
    console.print(tbl)
    console.print(
        "\n  Select profiles to import (e.g. [cyan]1,3[/cyan]) or press Enter for [bold]all[/bold]."
    )
    answer = Prompt.ask("  Your choice", default="all").strip()
    if answer.lower() in ("", "all"):
        return profiles
    indices = [int(x.strip()) - 1 for x in answer.split(",") if x.strip().isdigit()]
    chosen  = [profiles[i] for i in indices if 0 <= i < len(profiles)]
    return chosen or profiles


# ─── Main ─────────────────────────────────────────────────────────────────────

def parse_args():
    p = argparse.ArgumentParser(description="Import device profiles into a ChirpStack v4 tenant.")
    p.add_argument("--source", default=None, help="Path to device-profiles JSON backup (skips file picker)")
    return p.parse_args()


def main():
    args = parse_args()

    console.print(Panel.fit(
        "[bold cyan]ChirpStack v4 — Device Profile Import[/bold cyan]",
        border_style="cyan",
    ))

    # ── Source file ───────────────────────────────────────────────────────────
    source_path = args.source or pick_source_file(None)
    console.print(f"\n[bold]Loading:[/bold] {source_path}")
    with open(source_path) as f:
        all_profiles: list[dict] = json.load(f)
    console.print(f"  Loaded [green]{len(all_profiles)}[/green] device profiles")

    # ── Selection ─────────────────────────────────────────────────────────────
    all_profiles = pick_profiles_to_import(all_profiles)
    console.print(f"  Selected [green]{len(all_profiles)}[/green] profile(s)")

    # ── Credentials & connect ─────────────────────────────────────────────────
    cred      = prompt_credentials()
    api_key   = cred["api_key"]
    tenant_id = cred["tenant_id"]
    base_url  = cred["base_url"].rstrip("/")
    headers   = make_headers(api_key)

    console.print(f"\n[bold]Connecting to:[/bold] {base_url}  [dim](tenant {tenant_id})[/dim]")
    try:
        existing       = fetch_device_profiles(base_url, headers, tenant_id)
        existing_names = {p["name"] for p in existing}
    except requests.HTTPError as e:
        console.print(f"[red]Connection failed: {e}[/red]")
        sys.exit(1)
    console.print(f"  [green]{len(existing)}[/green] profiles already on target")

    # ── Confirm ───────────────────────────────────────────────────────────────
    if not Confirm.ask(f"[bold yellow]Create {len(all_profiles)} profile(s) on {base_url}?[/bold yellow]"):
        console.print("[red]Aborted.[/red]")
        sys.exit(0)

    # ── Execute ───────────────────────────────────────────────────────────────
    created = skipped = failed = 0
    results: list[dict] = []

    with console.status("[bold green]Importing profiles...") as status:
        for dp in all_profiles:
            name = dp.get("name", "?")
            status.update(f"[bold green]Creating: {name}")

            if name in existing_names:
                skipped += 1
                results.append({"name": name, "status": "already exists"})
                continue

            r = create_device_profile(base_url, headers, dp, tenant_id)
            if r.status_code in (200, 201):
                created += 1
                new_id = r.json().get("id", "?")
                results.append({"name": name, "status": f"created ({new_id})"})
            else:
                failed += 1
                results.append({"name": name, "status": f"error {r.status_code}: {r.text[:120]}"})
            time.sleep(0.05)

    # ── Results ───────────────────────────────────────────────────────────────
    res_tbl = Table(title="Profile Import Results", box=box.ROUNDED)
    res_tbl.add_column("Name",   style="cyan")
    res_tbl.add_column("Status", style="green")
    for row in results:
        s = row["status"]
        color = "green" if s.startswith("created") else ("yellow" if "exists" in s else "red")
        res_tbl.add_row(row["name"], f"[{color}]{s}[/{color}]")
    console.print(res_tbl)

    console.print(
        f"\n[bold]Done.[/bold]  Created: [green]{created}[/green]  "
        f"Already existed: [yellow]{skipped}[/yellow]  "
        f"Failed: [red]{failed}[/red]"
    )


if __name__ == "__main__":
    main()
