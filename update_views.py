"""Update X comment view counts in students.json using a local Playwright browser."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

ROOT_DIR = Path(__file__).resolve().parent
STUDENTS_FILE = ROOT_DIR / "students.json"
PROFILE_DIR = ROOT_DIR / ".x_browser_profile"

COUNT_RE = re.compile(r"([\d,.]+)\s*([KMB])?", re.IGNORECASE)
VIEWS_TEXT_RE = re.compile(r"([\d,.]+\s*[KMB]?)\s+Views?", re.IGNORECASE)


def parse_count(raw: str) -> int | None:
    """Convert a compact or comma-formatted count string (e.g. '4.2K') to an integer."""
    match = COUNT_RE.search(raw.strip())
    if not match:
        return None
    num = float(match.group(1).replace(",", ""))
    suffix = (match.group(2) or "").upper()
    multiplier = {"K": 1_000, "M": 1_000_000, "B": 1_000_000_000}.get(suffix, 1)
    return int(round(num * multiplier))


def extract_views_from_page(page: Page) -> int | None:
    """Extract the view count from an opened X status page."""
    # Primary: X renders view counts inside an analytics link on the status page.
    analytics = page.locator('a[href$="/analytics"]').first
    if analytics.count() > 0:
        text = analytics.inner_text(timeout=3000) or ""
        parsed = parse_count(text)
        if parsed is not None:
            return parsed

    # Fallback: match "<count> Views" in aria-labels or visible text on the primary tweet.
    views_loc = page.locator('article [aria-label*="View"], article span:has-text("Views")')
    for idx in range(min(views_loc.count(), 10)):
        candidate = views_loc.nth(idx)
        for source in (candidate.get_attribute("aria-label") or "", candidate.inner_text() or ""):
            m = VIEWS_TEXT_RE.search(source)
            if m:
                parsed = parse_count(m.group(1))
                if parsed is not None:
                    return parsed

    return None


def run_login(profile_dir: Path) -> None:
    """Open a visible browser window so the user can sign in to X once."""
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(str(profile_dir), headless=False)
        page = context.pages[0] if context.pages else context.new_page()
        page.goto("https://x.com/login", wait_until="domcontentloaded")
        print("Log in to X in the opened browser window.")
        input("Press Enter here after you finish logging in...")
        context.close()


def refresh_views(show_browser: bool) -> int:
    """Visit each populated commentUrl in students.json and update its views count."""
    data = json.loads(STUDENTS_FILE.read_text(encoding="utf-8"))
    students = data.get("students", [])
    targets = [s for s in students if str(s.get("commentUrl") or "").strip()]

    if not targets:
        print("No students have a commentUrl set in students.json.")
        return 0

    updated_count = 0
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            str(PROFILE_DIR),
            headless=not show_browser,
        )
        page = context.pages[0] if context.pages else context.new_page()

        for student in targets:
            url = str(student["commentUrl"]).strip()
            name = student.get("name") or student.get("xHandle") or f"#{student.get('id')}"
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=30_000)
                page.wait_for_selector("article", timeout=15_000)
                page.wait_for_timeout(1500)

                if "/i/flow/login" in page.url or "/login" in page.url:
                    print("X requires login. Run: python update_views.py --login")
                    break

                views = extract_views_from_page(page)
                if views is not None:
                    student["views"] = views
                    updated_count += 1
                    print(f"[OK] {name}: {views:,} views")
                else:
                    print(f"[SKIP] {name}: could not find view count on {url}")
            except Exception as exc:
                print(f"[ERR] {name} ({url}): {exc}")

        context.close()

    if updated_count > 0:
        data.setdefault("meta", {})["lastUpdated"] = date.today().isoformat()
        STUDENTS_FILE.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"\nUpdated {updated_count} student(s) in {STUDENTS_FILE.name}.")

    return updated_count


def git_push_students() -> None:
    """Commit and push students.json to the current git remote."""
    subprocess.run(["git", "add", "students.json"], cwd=ROOT_DIR, check=True)
    subprocess.run(
        ["git", "commit", "-m", f"Update X comment views ({date.today().isoformat()})"],
        cwd=ROOT_DIR,
        check=True,
    )
    subprocess.run(["git", "push"], cwd=ROOT_DIR, check=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Refresh X comment views in students.json")
    parser.add_argument("--login", action="store_true", help="Open browser to log in to X")
    parser.add_argument("--show", action="store_true", help="Show browser window while fetching")
    parser.add_argument("--push", action="store_true", help="Commit and push students.json after update")
    args = parser.parse_args()

    if args.login:
        run_login(PROFILE_DIR)
        return 0

    if not STUDENTS_FILE.exists():
        print(f"Missing {STUDENTS_FILE}", file=sys.stderr)
        return 1

    updated = refresh_views(show_browser=args.show)
    if args.push and updated > 0:
        git_push_students()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
