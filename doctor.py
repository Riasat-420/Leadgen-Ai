r"""Run in a normal Windows terminal: .venv313\Scripts\python.exe doctor.py"""
import asyncio
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent / 'backend'))
from config import DATABASE_URL
from config import PORT


class ReportOutput:
    def __init__(self, console, report):
        self.console, self.report = console, report

    def write(self, text):
        self.console.write(text)
        self.report.write(text)
        self.flush()

    def flush(self):
        self.console.flush()
        self.report.flush()


async def check():
    import httpx
    from playwright.async_api import async_playwright
    ok = True
    print('Python:', sys.version.split()[0])
    print('Database:', 'SQLite' if DATABASE_URL.startswith('sqlite') else 'Configured external database')
    print('Proxy variables set:', ', '.join(k for k in ('HTTP_PROXY','HTTPS_PROXY','ALL_PROXY') if os.getenv(k)) or 'none')
    async with httpx.AsyncClient(timeout=3) as local:
        try:
            health = (await local.get(f'http://127.0.0.1:{PORT}/api/health')).json()
            version = health.get('runtime_version')
            print('Running server:', version or 'OLD VERSION: stop the old server and run start.bat again')
        except (httpx.HTTPError, ValueError):
            print('Running server: no reachable LeadGen health endpoint')
    async with httpx.AsyncClient(timeout=12,follow_redirects=True) as client:
        for url in ('https://www.google.com/maps/', 'https://api.apify.com/v2/health'):
            print('Checking:', url)
            try:
                response=await asyncio.wait_for(client.get(url), timeout=20)
                print(url, 'HTTP',response.status_code)
                if response.status_code>=500: ok=False
            except Exception as exc:
                print(url, type(exc).__name__, '- check your network, proxy and firewall configuration')
                ok=False
    try:
        print('Checking browser launch and live Google Maps (up to 90 seconds)...')
        async with async_playwright() as p:
            browser=await p.chromium.launch(headless=True)
            try:
                page=await browser.new_page()
                await page.goto('https://www.google.com/maps/search/courier+Glasgow/?hl=en',wait_until='domcontentloaded',timeout=30000)
                for label in ('Reject all','Accept all','I agree'):
                    button=page.get_by_role('button',name=label,exact=True).first
                    if await button.is_visible():
                        await button.click(); break
                await page.wait_for_selector('[role="feed"], h1.DUwDvf',timeout=20000)
                print('Playwright and live Google Maps: OK')
            finally: await browser.close()
    except Exception as exc:
        print('Playwright check:',type(exc).__name__, str(exc).splitlines()[0])
        print('Run install.bat for a missing browser. For access denied, check Windows application control permissions for Python, Node and Chromium.')
        ok=False
    print('READY' if ok else 'NOT READY: resolve the failed checks above before scraping.')
    return ok


if __name__=='__main__':
    path = Path(__file__).resolve().parent / 'outputs' / 'scraper-diagnostic.txt'
    path.parent.mkdir(parents=True, exist_ok=True)
    console = sys.stdout
    with path.open('w', encoding='utf-8') as report:
        sys.stdout = ReportOutput(console, report)
        try:
            print('Diagnostic report:', path)
            success = asyncio.run(asyncio.wait_for(check(), timeout=150))
        except (TimeoutError, KeyboardInterrupt):
            print('NOT READY: diagnostic timed out or was interrupted. See the last check above.')
            success = False
        finally:
            sys.stdout = console
    raise SystemExit(0 if success else 1)
