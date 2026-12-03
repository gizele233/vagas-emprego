import asyncio
import logging
from urllib.parse import quote_plus

from collector.base import as_job
from models import JobPosting

logger = logging.getLogger(__name__)


async def collect_indeed(keywords: list[str], location: str) -> list[JobPosting]:
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Indeed está ativado, mas Playwright não está instalado. "
            "Instale playwright e execute `playwright install chromium`."
        ) from exc

    jobs: list[JobPosting] = []
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            for keyword in keywords:
                url = (
                    "https://br.indeed.com/jobs?q="
                    f"{quote_plus(keyword)}&l={quote_plus(location)}"
                )
                response = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
                if response and response.status in (403, 429):
                    raise RuntimeError(f"Indeed bloqueou temporariamente a busca ({response.status})")
                await page.wait_for_timeout(1500)
                cards = await page.locator("div.job_seen_beacon").all()
                for card in cards:
                    title_node = card.locator("h2 a").first
                    title = (await title_node.inner_text()).strip()
                    href = await title_node.get_attribute("href") or ""
                    company = (await card.locator("[data-testid='company-name']").all_inner_texts())
                    location_text = (
                        await card.locator("[data-testid='text-location']").all_inner_texts()
                    )
                    job = as_job(
                        "Indeed",
                        company[0] if company else "Empresa não informada",
                        title,
                        f"https://br.indeed.com{href}" if href.startswith("/") else href,
                        location=location_text[0] if location_text else "",
                    )
                    if job:
                        jobs.append(job)
        finally:
            await browser.close()
    return jobs
